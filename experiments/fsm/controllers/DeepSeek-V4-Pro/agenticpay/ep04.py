# SUBMIT
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Set

# ---------------------------------------------------------------------------
# Labels derived from the original skills
# ---------------------------------------------------------------------------
FUND_ESCROW = "FundEscrow"
FUNDS_SECURED = "FundsSecured"
SHIP_GOODS = "ShipGoods"
DELIVER_GOODS = "DeliverGoods"
CONFIRM_RECEIPT = "ConfirmReceipt"
RELEASE_PAYMENT = "ReleasePayment"
PAYMENT_RECEIVED = "PaymentReceived"
SETTLEMENT_COMPLETE = "SettlementComplete"

ALL_LABELS = {
    FUND_ESCROW,
    FUNDS_SECURED,
    SHIP_GOODS,
    DELIVER_GOODS,
    CONFIRM_RECEIPT,
    RELEASE_PAYMENT,
    PAYMENT_RECEIVED,
    SETTLEMENT_COMPLETE,
}

# Which role may ever be the sender of a given label
LABEL_SENDER: Dict[str, str] = {
    FUND_ESCROW: "Buyer",
    FUNDS_SECURED: "Escrow",
    SHIP_GOODS: "Seller",
    DELIVER_GOODS: "Carrier",
    CONFIRM_RECEIPT: "Buyer",
    RELEASE_PAYMENT: "Escrow",
    PAYMENT_RECEIVED: "Seller",
    SETTLEMENT_COMPLETE: "Escrow",
}

# Which role is the *sole* receiver for each label (derived from skill texts)
LABEL_RECEIVER: Dict[str, str] = {
    FUND_ESCROW: "Escrow",
    FUNDS_SECURED: "Seller",
    SHIP_GOODS: "Carrier",
    DELIVER_GOODS: "Buyer",
    CONFIRM_RECEIPT: "Escrow",
    RELEASE_PAYMENT: "Seller",
    PAYMENT_RECEIVED: "Escrow",
    SETTLEMENT_COMPLETE: "Buyer",
}

# ---------------------------------------------------------------------------
# State shape
# ---------------------------------------------------------------------------
# sent : Dict[str, bool]          – has this label been successfully delivered?
# fund_escrow_count : int         – how many FundEscrow messages Buyer has sent
# funds_secured_count : int       – how many FundEscrow messages Escrow has
#                                   acknowledged via FundsSecured
# delivery_acknowledged : bool    – Escrow has seen ConfirmReceipt
# payment_released : bool         – Escrow has sent ReleasePayment
# payment_received_acked : bool   – Escrow has seen PaymentReceived
# settlement_sent : bool          – Escrow sent SettlementComplete
# ---------------------------------------------------------------------------

def _fresh_state() -> Dict[str, Any]:
    return {
        "sent": {lbl: False for lbl in ALL_LABELS},
        "fund_escrow_count": 0,
        "funds_secured_count": 0,
    }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _allowed_labels(state: Dict[str, Any], role: str) -> List[str]:
    """
    Return the labels that `role` is allowed to send right now,
    based solely on the business rules in the skills.
    """
    sent = state["sent"]
    allowed: List[str] = []

    if role == "Buyer":
        # Buyer may send FundEscrow only after Carrier delivered goods,
        # AND only if Escrow has not yet acknowledged the current count.
        if sent[DELIVER_GOODS]:
            if state["fund_escrow_count"] == state["funds_secured_count"]:
                allowed.append(FUND_ESCROW)
        # Buyer may send ConfirmReceipt only after goods delivered
        # AND only once before next FundEscrow cycle resets it.
        if sent[DELIVER_GOODS] and not sent[CONFIRM_RECEIPT]:
            allowed.append(CONFIRM_RECEIPT)

    elif role == "Seller":
        # ShipGoods only after FundsSecured received and not yet shipped
        if sent[FUNDS_SECURED] and not sent[SHIP_GOODS]:
            allowed.append(SHIP_GOODS)
        # PaymentReceived only after ReleasePayment received
        if sent[RELEASE_PAYMENT] and not sent[PAYMENT_RECEIVED]:
            allowed.append(PAYMENT_RECEIVED)

    elif role == "Escrow":
        # FundsSecured: only after Buyer sent a new FundEscrow that Escrow
        # has not yet acknowledged.
        if state["fund_escrow_count"] > state["funds_secured_count"]:
            # Escrow will not re-send FundsSecured if it was already sent
            # for the *current* version. The predicate above prevents that
            # because funds_secured_count is incremented only when
            # FundsSecured is accepted.
            if not sent[FUNDS_SECURED]:
                allowed.append(FUNDS_SECURED)
        # ReleasePayment: only after ConfirmReceipt received
        if sent[CONFIRM_RECEIPT] and not sent[RELEASE_PAYMENT]:
            allowed.append(RELEASE_PAYMENT)
        # SettlementComplete: only after PaymentReceived received
        if sent[PAYMENT_RECEIVED] and not sent[SETTLEMENT_COMPLETE]:
            allowed.append(SETTLEMENT_COMPLETE)

    elif role == "Carrier":
        # DeliverGoods only after ShipGoods received
        if sent[SHIP_GOODS] and not sent[DELIVER_GOODS]:
            allowed.append(DELIVER_GOODS)

    return allowed


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """Return a JSON‑serializable state with no pre‑delivered evidence."""
    return _fresh_state()


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """Return distinct role names that can legally send at least one message now."""
    roles = {"Buyer", "Seller", "Escrow", "Carrier"}
    eligible: List[str] = []
    for r in sorted(roles):
        if _allowed_labels(state, r):
            eligible.append(r)
    return eligible


def evaluate(
    state: Dict[str, Any], message: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Validate a proposed message envelope.

    Returns {"accepted": bool, "reason": str, "state": next_state}
    On rejection state is the original object; on acceptance it is a
    safe deep copy.
    """
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    # payload is opaque – we do NOT inspect or require specific content

    # ---- structural checks ----
    if sender not in {"Buyer", "Seller", "Escrow", "Carrier"}:
        return {"accepted": False, "reason": f"Unknown sender '{sender}'.", "state": state}

    expected_rcv = LABEL_RECEIVER.get(label)
    if expected_rcv and receiver != expected_rcv:
        return {
            "accepted": False,
            "reason": f"Label '{label}' must be sent to '{expected_rcv}', not '{receiver}'.",
            "state": state,
        }

    expected_snd = LABEL_SENDER.get(label)
    if expected_snd and sender != expected_snd:
        return {
            "accepted": False,
            "reason": f"Only '{expected_snd}' may send '{label}', not '{sender}'.",
            "state": state,
        }

    # ---- business rule check ----
    allowed_now = _allowed_labels(state, sender)
    if label not in allowed_now:
        avail = ", ".join(allowed_now) if allowed_now else "none"
        return {
            "accepted": False,
            "reason": (
                f"'{sender}' cannot send '{label}' right now. "
                f"Allowed labels: {avail}."
            ),
            "state": state,
        }

    # ---- duplicate / re-play prevention ----
    # For every label except FUND_ESCROW (which supports explicit revision
    # by incrementing the count), a label may be sent at most once.
    if label != FUND_ESCROW and state["sent"].get(label, False):
        return {
            "accepted": False,
            "reason": f"'{label}' has already been sent and cannot be resent.",
            "state": state,
        }

    # ---- accept ----
    ns = copy.deepcopy(state)
    ns["sent"][label] = True

    # Side‑effects for versioned FundEscrow / FundsSecured cycle
    if label == FUND_ESCROW:
        ns["fund_escrow_count"] += 1
    if label == FUNDS_SECURED:
        ns["funds_secured_count"] += 1

    return {"accepted": True, "reason": "Accepted.", "state": ns}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """Complete when SettlementComplete has been sent."""
    if state["sent"].get(SETTLEMENT_COMPLETE, False):
        return {"complete": True, "outcome": "settlement_completed"}
    return {"complete": False, "outcome": ""}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Tell `role` exactly which label(s) and receiver(s) it should use,
    and what business content the payload must describe.
    """
    allowed = _allowed_labels(state, role)

    if not allowed:
        return (
            "You have no permitted actions at this moment. "
            "Wait until the required evidence arrives."
        )

    # Provide a concrete, actionable instruction for each possible label.
    # The instructions mirror the skill wording so the role LLM knows
    # exactly what to write in the payload.
    instructions: List[str] = []

    for lbl in allowed:
        rcvr = LABEL_RECEIVER[lbl]
        if role == "Buyer":
            if lbl == FUND_ESCROW:
                instructions.append(
                    f"Send `{FUND_ESCROW}` to {rcvr} specifying the agreed "
                    "purchase amount. Use the payload to state the exact amount."
                )
            elif lbl == CONFIRM_RECEIPT:
                instructions.append(
                    f"Send `{CONFIRM_RECEIPT}` to {rcvr} confirming that you "
                    "have received the goods. Describe the delivery evidence "
                    "Carrier provided."
                )
        elif role == "Seller":
            if lbl == SHIP_GOODS:
                instructions.append(
                    f"Send `{SHIP_GOODS}` to {rcvr} instructing them to "
                    "collect and transport the goods. Describe the goods "
                    "and pickup location."
                )
            elif lbl == PAYMENT_RECEIVED:
                instructions.append(
                    f"Send `{PAYMENT_RECEIVED}` to {rcvr} confirming that "
                    "you have received the payment. Mention the amount received."
                )
        elif role == "Escrow":
            if lbl == FUNDS_SECURED:
                instructions.append(
                    f"Send `{FUNDS_SECURED}` to {rcvr} confirming that the "
                    "Buyer's funds are secured. Reference the deposit amount."
                )
            elif lbl == RELEASE_PAYMENT:
                instructions.append(
                    f"Send `{RELEASE_PAYMENT}` to {rcvr} releasing the funds. "
                    "Confirm that Buyer acknowledged receipt of goods."
                )
            elif lbl == SETTLEMENT_COMPLETE:
                instructions.append(
                    f"Send `{SETTLEMENT_COMPLETE}` to {rcvr} closing the "
                    "settlement. Confirm that Seller acknowledged payment."
                )
        elif role == "Carrier":
            if lbl == DELIVER_GOODS:
                instructions.append(
                    f"Send `{DELIVER_GOODS}` to {rcvr} providing verifiable "
                    "custody or delivery evidence. Describe the goods, "
                    "tracking number, and delivery status."
                )

    if not instructions:
        # Should never happen because allowed is non-empty, but safe fallback
        return f"You may send one of: {allowed}. Follow your skill rules."

    return "\n".join(instructions)
