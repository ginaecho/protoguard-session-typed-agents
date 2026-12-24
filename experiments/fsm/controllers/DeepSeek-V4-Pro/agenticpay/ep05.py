# SUBMIT
import re
import json
import copy
from typing import Any, Dict, List, Optional
from enum import Enum, auto


# ---------------------------------------------------------------------------
# Recognised message labels (derived from the C1 skill texts).
# ---------------------------------------------------------------------------
class MsgLabel:
    FUND_ESCROW = "FundEscrow"
    FUNDS_SECURED = "FundsSecured"
    SHIP_GOODS = "ShipGoods"
    DELIVER_GOODS = "DeliverGoods"
    CONFIRM_RECEIPT = "ConfirmReceipt"
    RELEASE_PAYMENT = "ReleasePayment"
    PAYMENT_RECEIVED = "PaymentReceived"
    SETTLEMENT_COMPLETE = "SettlementComplete"


# ---------------------------------------------------------------------------
# Controller state – pure JSON-serialisable dict.
# Sets are replaced with sorted lists for JSON compliance.
# ---------------------------------------------------------------------------
def initial_state(config: dict) -> dict:
    return {
        "msg_count": 0,
        "roles": config["roles"],
        # Map: role -> list of message labels that have been accepted
        "received": {r: [] for r in config["roles"]},
        "buyer_intent_received": False,
        "agreed_amount": None,
        "funds_secured_sent": False,
        "shipped": False,
        "delivered": False,
        "funded": False,
        "confirmed": False,
        "released": False,
        "settlement": {
            "payment_received": False,
            "complete_sent": False,
        },
        "phase": 0,
    }


# ---------------------------------------------------------------------------
# Helpers: extract dollar amount from text
# ---------------------------------------------------------------------------
_AMOUNT_RE = re.compile(r"\$\s?([\d,]+(?:\.\d{1,2})?)")


def _extract_amount(text: str) -> Optional[float]:
    m = _AMOUNT_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _add_received(state: dict, role: str, label: str) -> None:
    """Record a received label. Uses sorted list for JSON serialisation."""
    if label not in state["received"][role]:
        state["received"][role] = sorted(state["received"][role] + [label])


def _has_received(state: dict, role: str, label: str) -> bool:
    return label in state["received"][role]


# ---------------------------------------------------------------------------
# eligible_roles – return roles that can legally propose a message now.
# ---------------------------------------------------------------------------
def eligible_roles(state: dict) -> List[str]:
    eligible = set()
    for r in state["roles"]:
        if _can_role_send(state, r):
            eligible.add(r)
    return sorted(eligible)


def _can_role_send(state: dict, role: str) -> bool:
    # Buyer
    if role == "Buyer":
        if not state["buyer_intent_received"] and state["phase"] == 0:
            return True
        if state["delivered"] and not state["funded"] and state["phase"] >= 1:
            return True
        if state["funded"] and state["delivered"] and not state["confirmed"]:
            return True
        return False

    # Escrow
    if role == "Escrow":
        if state["buyer_intent_received"] and not state["funds_secured_sent"]:
            return True
        if state["confirmed"] and not state["released"]:
            return True
        if state["settlement"]["payment_received"] and not state["settlement"]["complete_sent"]:
            return True
        return False

    # Seller
    if role == "Seller":
        if state["funds_secured_sent"] and not state["shipped"]:
            return True
        if state["released"] and not state["settlement"]["payment_received"]:
            return True
        return False

    # Carrier
    if role == "Carrier":
        if state["shipped"] and not state["delivered"]:
            return True
        return False

    return False


# ---------------------------------------------------------------------------
# evaluate – gate-keeper. Accepts or rejects proposed messages.
# ---------------------------------------------------------------------------
def evaluate(state: dict, message: dict) -> dict:
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    if sender not in state["roles"] or receiver not in state["roles"]:
        return _reject("Unknown role", state)
    if sender == receiver:
        return _reject("Cannot message self", state)

    new_state = copy.deepcopy(state)

    # ---- Buyer -----------------------------------------------------------
    if sender == "Buyer":
        if label == MsgLabel.FUND_ESCROW:
            # Phase 0: intent to fund
            if state["phase"] == 0 and not state["buyer_intent_received"]:
                amt = _extract_amount(payload)
                if amt is None:
                    return _reject(
                        "FundEscrow payload must contain an amount like $123.45",
                        state,
                    )
                new_state["buyer_intent_received"] = True
                new_state["agreed_amount"] = amt
                new_state["phase"] = 1
                new_state["msg_count"] += 1
                _add_received(new_state, sender, label)
                return _accept(new_state, f"Intent to fund registered for {amt:.2f}")

            # Phase ≥1: actual deposit
            if state["delivered"] and not state["funded"]:
                amt = _extract_amount(payload)
                if amt is None:
                    return _reject(
                        "FundEscrow payload must contain an amount", state
                    )
                new_state["funded"] = True
                new_state["msg_count"] += 1
                _add_received(new_state, sender, label)
                return _accept(new_state, "Funds deposited into escrow")

            return _reject(
                f"Cannot send FundEscrow now (phase={state['phase']}, "
                f"intent={state['buyer_intent_received']}, "
                f"delivered={state['delivered']}, funded={state['funded']})",
                state,
            )

        if label == MsgLabel.CONFIRM_RECEIPT:
            if not state["funded"]:
                return _reject("Cannot confirm receipt before payment deposited", state)
            if not state["delivered"]:
                return _reject("No delivery evidence yet", state)
            if state["confirmed"]:
                return _reject("Receipt already confirmed", state)
            new_state["confirmed"] = True
            new_state["msg_count"] += 1
            _add_received(new_state, sender, label)
            return _accept(new_state, "Receipt confirmed")

        return _reject(f"Unknown Buyer label: {label}", state)

    # ---- Escrow ----------------------------------------------------------
    if sender == "Escrow":
        if label == MsgLabel.FUNDS_SECURED:
            if not state["buyer_intent_received"]:
                return _reject("No intent to fund from Buyer yet", state)
            if state["funds_secured_sent"]:
                return _reject("FundsSecured already sent", state)
            new_state["funds_secured_sent"] = True
            new_state["msg_count"] += 1
            _add_received(new_state, sender, label)
            return _accept(new_state, "Funds secured notification sent to Seller")

        if label == MsgLabel.RELEASE_PAYMENT:
            if not state["confirmed"]:
                return _reject("No receipt confirmation from Buyer", state)
            if state["released"]:
                return _reject("Payment already released", state)
            new_state["released"] = True
            new_state["msg_count"] += 1
            _add_received(new_state, sender, label)
            return _accept(new_state, "Payment released to Seller")

        if label == MsgLabel.SETTLEMENT_COMPLETE:
            if not state["settlement"]["payment_received"]:
                return _reject("Seller has not confirmed payment receipt", state)
            if state["settlement"]["complete_sent"]:
                return _reject("SettlementComplete already sent", state)
            new_state["settlement"]["complete_sent"] = True
            new_state["msg_count"] += 1
            _add_received(new_state, sender, label)
            return _accept(new_state, "Settlement complete notice sent to Buyer")

        return _reject(f"Unknown Escrow label: {label}", state)

    # ---- Seller ----------------------------------------------------------
    if sender == "Seller":
        if label == MsgLabel.SHIP_GOODS:
            if not state["funds_secured_sent"]:
                return _reject("No FundsSecured from Escrow yet", state)
            if state["shipped"]:
                return _reject("Goods already shipped", state)
            new_state["shipped"] = True
            new_state["msg_count"] += 1
            _add_received(new_state, sender, label)
            return _accept(new_state, "Goods shipped to Carrier")

        if label == MsgLabel.PAYMENT_RECEIVED:
            if not state["released"]:
                return _reject("Payment has not been released yet", state)
            if state["settlement"]["payment_received"]:
                return _reject("Payment receipt already notified", state)
            new_state["settlement"]["payment_received"] = True
            new_state["msg_count"] += 1
            _add_received(new_state, sender, label)
            return _accept(new_state, "Payment receipt confirmed to Escrow")

        return _reject(f"Unknown Seller label: {label}", state)

    # ---- Carrier ---------------------------------------------------------
    if sender == "Carrier":
        if label == MsgLabel.DELIVER_GOODS:
            if not state["shipped"]:
                return _reject("Seller has not shipped yet", state)
            if state["delivered"]:
                return _reject("Delivery already recorded", state)
            new_state["delivered"] = True
            new_state["msg_count"] += 1
            _add_received(new_state, sender, label)
            return _accept(new_state, "Delivery evidence provided")

        return _reject(f"Unknown Carrier label: {label}", state)

    return _reject(f"Unknown role: {sender}", state)


# ---------------------------------------------------------------------------
# Accept / Reject helpers
# ---------------------------------------------------------------------------
def _accept(state: dict, reason: str) -> dict:
    return {"accepted": True, "reason": reason, "state": state}


def _reject(reason: str, state: dict) -> dict:
    return {"accepted": False, "reason": reason, "state": state}


# ---------------------------------------------------------------------------
# is_terminal – check whether the protocol has reached a final state.
# ---------------------------------------------------------------------------
def is_terminal(state: dict) -> dict:
    if state["settlement"]["complete_sent"]:
        return {
            "complete": True,
            "outcome": "Settlement completed – delivery and payment finalised.",
        }
    return {"complete": False, "outcome": "Settlement in progress."}


# ---------------------------------------------------------------------------
# action_request – precise guidance for the given role's next allowed action.
# ---------------------------------------------------------------------------
def action_request(state: dict, role: str) -> str:
    if role == "Buyer":
        if not state["buyer_intent_received"] and state["phase"] == 0:
            return (
                "Send `FundEscrow` to Escrow. "
                "Include in the payload a clear statement of the agreed price, "
                'e.g. "I agree to pay $99.95" — the exact amount must be in the payload. '
                "This is your binding intention to place funds into escrow."
            )
        if state["delivered"] and not state["funded"]:
            return (
                "Send `FundEscrow` to Escrow. "
                "Specify the exact amount you agree to deposit, "
                'e.g. "I am depositing $99.95". '
                "This is the actual transfer of funds."
            )
        if state["funded"] and state["delivered"] and not state["confirmed"]:
            return (
                "Send `ConfirmReceipt` to Escrow. "
                "Confirm that you have received the goods and are satisfied. "
                'Example: "Goods received as described — please release payment."'
            )
        return "Nothing to do now. Wait."

    if role == "Escrow":
        if state["buyer_intent_received"] and not state["funds_secured_sent"]:
            return (
                "Send `FundsSecured` to Seller. "
                "Notify the Seller that the Buyer has provided a binding intent to fund "
                "the agreed amount. Do NOT claim the funds have been deposited yet."
            )
        if state["confirmed"] and not state["released"]:
            return (
                "Send `ReleasePayment` to Seller. "
                "Instruct the Seller that payment is now being released."
            )
        if state["settlement"]["payment_received"] and not state["settlement"]["complete_sent"]:
            return (
                "Send `SettlementComplete` to Buyer. "
                "Notify the Buyer that the whole settlement is finished."
            )
        return "Nothing to do now. Wait."

    if role == "Seller":
        if state["funds_secured_sent"] and not state["shipped"]:
            return (
                "Send `ShipGoods` to Carrier. "
                "Authorise the Carrier to transport the goods to the Buyer."
            )
        if state["released"] and not state["settlement"]["payment_received"]:
            return (
                "Send `PaymentReceived` to Escrow. "
                "Confirm that you have received the payment."
            )
        return "Nothing to do now. Wait."

    if role == "Carrier":
        if state["shipped"] and not state["delivered"]:
            return (
                "Send `DeliverGoods` to Buyer. "
                "Provide the evidence that the goods are in your custody and on their way, "
                "or have been delivered. Example: \"The items have been dispatched.\""
            )
        return "Nothing to do now. Wait."

    return "Nothing to do now. Wait."
