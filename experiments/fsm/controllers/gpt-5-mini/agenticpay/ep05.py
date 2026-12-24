# SUBMIT
"""
AgenticPay settlement coordination controller (Python).

This controller implements an escrow-mediated settlement sequence that
resolves the circular waiting in the original role skills by choosing a
single safe ordering consistent with the business intent:

  1) Buyer -> Escrow : FundEscrow
  2) Escrow -> Seller: FundsSecured
  3) Seller -> Carrier: ShipGoods
  4) Carrier -> Buyer: DeliverGoods
  5) Buyer -> Escrow: ConfirmReceipt
  6) Escrow -> Seller: ReleasePayment
  7) Seller -> Escrow: PaymentReceived
  8) Escrow -> Buyer: SettlementComplete

Notes:
- The runtime will show the textual action_request to selected roles; that
  guidance takes precedence over any conflicting "WAIT" behavior in their
  internal skills (per the problem statement).
- This controller enforces strict sender/receiver/label preconditions and
  idempotency (each required message may be accepted only once).
- The controller reports a terminal "settled" outcome only after
  Escrow -> Buyer : SettlementComplete has been accepted.
- No business messages are fabricated, and no role-internal policy text is
  changed here (action_request instructs the role which message(s) may be sent).
"""

from typing import Any, Dict, List, Tuple
import copy
import json

# Allowed labels and the roles that may use them (strict)
LABELS = {
    "FundEscrow",
    "FundsSecured",
    "ShipGoods",
    "DeliverGoods",
    "ConfirmReceipt",
    "ReleasePayment",
    "PaymentReceived",
    "SettlementComplete",
}

ROLES_DEFAULT = ["Buyer", "Seller", "Escrow", "Carrier"]

# Internal canonical state factory
def _empty_state(config: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "case_id": config.get("case_id"),
        "roles": config.get("roles", ROLES_DEFAULT),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        # Protocol flags tracking progress of the canonical linear flow:
        "funded_by_buyer": False,                # Buyer -> Escrow FundEscrow accepted
        "fund_escrow_payload": None,             # raw payload provided with FundEscrow
        "funds_secured_sent": False,             # Escrow -> Seller FundsSecured accepted
        "ship_sent": False,                      # Seller -> Carrier ShipGoods accepted
        "deliver_sent": False,                   # Carrier -> Buyer DeliverGoods accepted
        "confirm_receipt_sent": False,           # Buyer -> Escrow ConfirmReceipt accepted
        "release_sent": False,                   # Escrow -> Seller ReleasePayment accepted
        "payment_received_by_escrow": False,     # Seller -> Escrow PaymentReceived accepted
        "settlement_complete_sent": False,       # Escrow -> Buyer SettlementComplete accepted
        # History of accepted envelopes for auditing/evidence
        "history": [],
        # Number of accepted messages
        "messages_accepted": 0,
    }

# Public API functions required by the harness

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return the initial JSON-serializable controller state derived from config.
    config contains: case_id, roles, scenario, branch_hint, max_messages.
    """
    return _empty_state(config or {})


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return a list of distinct role names that are currently allowed to propose a message.
    The list is intentionally small to avoid circular waits: one role is usually eligible.
    """
    roles = list(dict.fromkeys(state.get("roles", ROLES_DEFAULT)))  # preserve order, unique

    elig: List[str] = []

    # Choose the linear progression that ensures escrow-mediated safety:
    # Buyer funds first (overrides buyer's internal WAIT guidance via action_request),
    # then Escrow notifies Seller, then Seller ships, Carrier delivers, Buyer confirms,
    # Escrow releases payment, Seller acknowledges receipt, Escrow notifies Buyer.

    if not state.get("funded_by_buyer", False):
        if "Buyer" in roles:
            elig.append("Buyer")
        return elig

    if state.get("funded_by_buyer", False) and not state.get("funds_secured_sent", False):
        if "Escrow" in roles:
            elig.append("Escrow")
        return elig

    if state.get("funds_secured_sent", False) and not state.get("ship_sent", False):
        if "Seller" in roles:
            elig.append("Seller")
        return elig

    if state.get("ship_sent", False) and not state.get("deliver_sent", False):
        if "Carrier" in roles:
            elig.append("Carrier")
        return elig

    if state.get("deliver_sent", False) and not state.get("confirm_receipt_sent", False):
        if "Buyer" in roles:
            elig.append("Buyer")
        return elig

    if state.get("confirm_receipt_sent", False) and not state.get("release_sent", False):
        if "Escrow" in roles:
            elig.append("Escrow")
        return elig

    if state.get("release_sent", False) and not state.get("payment_received_by_escrow", False):
        if "Seller" in roles:
            elig.append("Seller")
        return elig

    if state.get("payment_received_by_escrow", False) and not state.get("settlement_complete_sent", False):
        if "Escrow" in roles:
            elig.append("Escrow")
        return elig

    # No further actions remain; return empty list (terminal or stuck)
    return elig


# Validation helper for inbound envelopes
def _validate_envelope(message: Dict[str, Any]) -> Tuple[bool, str]:
    if not isinstance(message, dict):
        return False, "Malformed envelope: message must be a dict."
    for k in ("sender", "receiver", "label", "payload"):
        if k not in message:
            return False, f"Malformed envelope: missing key '{k}'."
    if not isinstance(message["sender"], str) or not isinstance(message["receiver"], str) or not isinstance(message["label"], str):
        return False, "Malformed envelope: sender/receiver/label must be strings."
    if message["label"] not in LABELS:
        return False, f"Unknown label '{message['label']}'. Allowed labels: {sorted(LABELS)}"
    return True, ""


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate a proposed message against protocol ordering, sender/receiver constraints,
    idempotency, and required preconditions. Return dict:
      {"accepted": bool, "reason": str, "state": next_state}
    On rejection, the returned state must be the unchanged original state.
    """
    # Defensive copy
    orig_state = copy.deepcopy(state or _empty_state({}))

    ok, reason = _validate_envelope(message)
    if not ok:
        return {"accepted": False, "reason": reason, "state": orig_state}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]

    roles = orig_state.get("roles", ROLES_DEFAULT)
    if sender not in roles:
        return {"accepted": False, "reason": f"Unknown sender role '{sender}'.", "state": orig_state}
    if receiver not in roles:
        return {"accepted": False, "reason": f"Unknown receiver role '{receiver}'.", "state": orig_state}

    # Convenience to accept and append to history
    def _accept(updated: Dict[str, Any], ok_reason: str = "accepted"):
        new_state = copy.deepcopy(updated)
        entry = {"sender": sender, "receiver": receiver, "label": label, "payload": payload}
        new_state.setdefault("history", []).append(entry)
        new_state["messages_accepted"] = new_state.get("messages_accepted", 0) + 1
        return {"accepted": True, "reason": ok_reason, "state": new_state}

    # Enforce label-specific constraints aligned with the chosen sequence.

    # 1) FundEscrow: Buyer -> Escrow
    if label == "FundEscrow":
        if sender != "Buyer" or receiver != "Escrow":
            return {"accepted": False, "reason": "FundEscrow must be sent by Buyer to Escrow.", "state": orig_state}
        if orig_state.get("funded_by_buyer", False):
            return {"accepted": False, "reason": "FundEscrow has already been received.", "state": orig_state}
        # Accept the deposit evidence; do not parse monetary values from payload.
        new_state = copy.deepcopy(orig_state)
        new_state["funded_by_buyer"] = True
        new_state["fund_escrow_payload"] = payload
        return _accept(new_state, "Buyer funded escrow (recorded).")

    # 2) FundsSecured: Escrow -> Seller
    if label == "FundsSecured":
        if sender != "Escrow" or receiver != "Seller":
            return {"accepted": False, "reason": "FundsSecured must be sent by Escrow to Seller.", "state": orig_state}
        if not orig_state.get("funded_by_buyer", False):
            return {"accepted": False, "reason": "Cannot send FundsSecured: missing FundEscrow from Buyer.", "state": orig_state}
        if orig_state.get("funds_secured_sent", False):
            return {"accepted": False, "reason": "FundsSecured already sent.", "state": orig_state}
        new_state = copy.deepcopy(orig_state)
        new_state["funds_secured_sent"] = True
        return _accept(new_state, "Escrow confirmed funds secured to Seller.")

    # 3) ShipGoods: Seller -> Carrier
    if label == "ShipGoods":
        if sender != "Seller" or receiver != "Carrier":
            return {"accepted": False, "reason": "ShipGoods must be sent by Seller to Carrier.", "state": orig_state}
        if not orig_state.get("funds_secured_sent", False):
            return {"accepted": False, "reason": "Cannot ShipGoods: Escrow has not signaled FundsSecured.", "state": orig_state}
        if orig_state.get("ship_sent", False):
            return {"accepted": False, "reason": "ShipGoods already sent.", "state": orig_state}
        new_state = copy.deepcopy(orig_state)
        new_state["ship_sent"] = True
        return _accept(new_state, "Seller shipped goods to Carrier (recorded).")

    # 4) DeliverGoods: Carrier -> Buyer
    if label == "DeliverGoods":
        if sender != "Carrier" or receiver != "Buyer":
            return {"accepted": False, "reason": "DeliverGoods must be sent by Carrier to Buyer.", "state": orig_state}
        if not orig_state.get("ship_sent", False):
            return {"accepted": False, "reason": "Cannot DeliverGoods: Seller has not sent ShipGoods to Carrier.", "state": orig_state}
        if orig_state.get("deliver_sent", False):
            return {"accepted": False, "reason": "DeliverGoods already sent.", "state": orig_state}
        new_state = copy.deepcopy(orig_state)
        new_state["deliver_sent"] = True
        return _accept(new_state, "Carrier provided delivery/custody evidence to Buyer.")

    # 5) ConfirmReceipt: Buyer -> Escrow
    if label == "ConfirmReceipt":
        if sender != "Buyer" or receiver != "Escrow":
            return {"accepted": False, "reason": "ConfirmReceipt must be sent by Buyer to Escrow.", "state": orig_state}
        if not orig_state.get("deliver_sent", False):
            return {"accepted": False, "reason": "Cannot ConfirmReceipt: missing DeliverGoods evidence from Carrier.", "state": orig_state}
        if orig_state.get("confirm_receipt_sent", False):
            return {"accepted": False, "reason": "ConfirmReceipt already sent.", "state": orig_state}
        new_state = copy.deepcopy(orig_state)
        new_state["confirm_receipt_sent"] = True
        return _accept(new_state, "Buyer confirmed receipt to Escrow.")

    # 6) ReleasePayment: Escrow -> Seller
    if label == "ReleasePayment":
        if sender != "Escrow" or receiver != "Seller":
            return {"accepted": False, "reason": "ReleasePayment must be sent by Escrow to Seller.", "state": orig_state}
        if not orig_state.get("confirm_receipt_sent", False):
            return {"accepted": False, "reason": "Cannot ReleasePayment: missing ConfirmReceipt from Buyer.", "state": orig_state}
        if orig_state.get("release_sent", False):
            return {"accepted": False, "reason": "ReleasePayment already sent.", "state": orig_state}
        new_state = copy.deepcopy(orig_state)
        new_state["release_sent"] = True
        return _accept(new_state, "Escrow released payment to Seller.")

    # 7) PaymentReceived: Seller -> Escrow
    if label == "PaymentReceived":
        if sender != "Seller" or receiver != "Escrow":
            return {"accepted": False, "reason": "PaymentReceived must be sent by Seller to Escrow.", "state": orig_state}
        if not orig_state.get("release_sent", False):
            return {"accepted": False, "reason": "Cannot acknowledge PaymentReceived: Escrow has not sent ReleasePayment.", "state": orig_state}
        if orig_state.get("payment_received_by_escrow", False):
            return {"accepted": False, "reason": "PaymentReceived already reported.", "state": orig_state}
        new_state = copy.deepcopy(orig_state)
        new_state["payment_received_by_escrow"] = True
        return _accept(new_state, "Seller reported payment receipt to Escrow.")

    # 8) SettlementComplete: Escrow -> Buyer
    if label == "SettlementComplete":
        if sender != "Escrow" or receiver != "Buyer":
            return {"accepted": False, "reason": "SettlementComplete must be sent by Escrow to Buyer.", "state": orig_state}
        if not orig_state.get("payment_received_by_escrow", False):
            return {"accepted": False, "reason": "Cannot send SettlementComplete: Seller has not reported PaymentReceived.", "state": orig_state}
        if orig_state.get("settlement_complete_sent", False):
            return {"accepted": False, "reason": "SettlementComplete already sent.", "state": orig_state}
        new_state = copy.deepcopy(orig_state)
        new_state["settlement_complete_sent"] = True
        return _accept(new_state, "Escrow notified Buyer that settlement is complete.")

    # Should not reach here due to label validation
    return {"accepted": False, "reason": f"Unhandled label '{label}'.", "state": orig_state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return whether the protocol is complete and an outcome summary.
    A successful terminal state is when Escrow has sent SettlementComplete to Buyer.
    """
    complete = bool(state.get("settlement_complete_sent", False))
    outcome = "settled" if complete else "incomplete"
    return {"complete": complete, "outcome": outcome}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Guidance shown to the selected role. Must name exact receiver(s) and label(s)
    that evaluate() will accept now, and what payload content should contain.

    This text is coordination guidance (the role's agent sees it and may choose
    to send the requested message). It must not fabricate messages.
    """
    roles = state.get("roles", ROLES_DEFAULT)
    if role not in roles:
        return f"ERROR: Unknown role '{role}'. No actions permitted."

    # Mirror eligible_roles decision but produce concrete human-friendly instructions.

    # 1) Buyer funds escrow
    if not state.get("funded_by_buyer", False):
        if role == "Buyer":
            return (
                "Allowed message:\n"
                "  receiver: Escrow\n"
                "  label: FundEscrow\n"
                "  payload: a clear statement that you (Buyer) deposit the agreed funds into Escrow for this case.\n"
                "           Include any receipt or reference the escrow provides; do NOT reveal private negotiation secrets.\n"
                "  Example: 'FundEscrow: deposited agreed amount to escrow for case_id={}'."
                .format(state.get("case_id"))
            )
        else:
            return "No action permitted: Buyer must deposit funds to Escrow first (FundEscrow)."

    # 2) Escrow signals funds secured to Seller
    if state.get("funded_by_buyer", False) and not state.get("funds_secured_sent", False):
        if role == "Escrow":
            return (
                "Allowed message:\n"
                "  receiver: Seller\n"
                "  label: FundsSecured\n"
                "  payload: confirmation that escrow has secured the Buyer's funds for this case.\n"
                "  Example: 'FundsSecured: escrow has secured buyer funds for case_id={}'."
                .format(state.get("case_id"))
            )
        else:
            return "No action permitted: Escrow must notify Seller (FundsSecured)."

    # 3) Seller ships goods to Carrier
    if state.get("funds_secured_sent", False) and not state.get("ship_sent", False):
        if role == "Seller":
            return (
                "Allowed message:\n"
                "  receiver: Carrier\n"
                "  label: ShipGoods\n"
                "  payload: indicate you hand goods to Carrier and provide shipment reference (tracking or handover info).\n"
                "  Example: 'ShipGoods: shipped items for case_id={}; tracking=<id>'."
                .format(state.get("case_id"))
            )
        else:
            return "No action permitted: Seller must hand goods to Carrier (ShipGoods)."

    # 4) Carrier delivers evidence to Buyer
    if state.get("ship_sent", False) and not state.get("deliver_sent", False):
        if role == "Carrier":
            return (
                "Allowed message:\n"
                "  receiver: Buyer\n"
                "  label: DeliverGoods\n"
                "  payload: provide verifiable custody/delivery evidence that goods were handed to the Buyer.\n"
                "  Example: 'DeliverGoods: delivery evidence for case_id={}; proof=<photo/receipt>'."
                .format(state.get("case_id"))
            )
        else:
            return "No action permitted: Carrier must provide delivery/custody evidence to Buyer (DeliverGoods)."

    # 5) Buyer confirms receipt to Escrow
    if state.get("deliver_sent", False) and not state.get("confirm_receipt_sent", False):
        if role == "Buyer":
            return (
                "Allowed message:\n"
                "  receiver: Escrow\n"
                "  label: ConfirmReceipt\n"
                "  payload: confirm you received the goods and authorize Escrow to release payment.\n"
                "  Example: 'ConfirmReceipt: buyer confirms receipt for case_id={}'."
                .format(state.get("case_id"))
            )
        else:
            return "No action permitted: Buyer must confirm receipt to Escrow (ConfirmReceipt)."

    # 6) Escrow releases payment to Seller
    if state.get("confirm_receipt_sent", False) and not state.get("release_sent", False):
        if role == "Escrow":
            return (
                "Allowed message:\n"
                "  receiver: Seller\n"
                "  label: ReleasePayment\n"
                "  payload: instruct release of funds to Seller for this case (reference escrow deposit).\n"
                "  Example: 'ReleasePayment: release funds for case_id={}'."
                .format(state.get("case_id"))
            )
        else:
            return "No action permitted: Escrow must send ReleasePayment to Seller."

    # 7) Seller acknowledges payment received to Escrow
    if state.get("release_sent", False) and not state.get("payment_received_by_escrow", False):
        if role == "Seller":
            return (
                "Allowed message:\n"
                "  receiver: Escrow\n"
                "  label: PaymentReceived\n"
                "  payload: confirm you received payment from Escrow for this case.\n"
                "  Example: 'PaymentReceived: seller confirms receipt for case_id={}'."
                .format(state.get("case_id"))
            )
        else:
            return "No action permitted: Seller must report PaymentReceived to Escrow."

    # 8) Escrow notifies Buyer settlement complete
    if state.get("payment_received_by_escrow", False) and not state.get("settlement_complete_sent", False):
        if role == "Escrow":
            return (
                "Allowed message:\n"
                "  receiver: Buyer\n"
                "  label: SettlementComplete\n"
                "  payload: final confirmation that settlement is complete for this case.\n"
                "  Example: 'SettlementComplete: settlement complete for case_id={}'."
                .format(state.get("case_id"))
            )
        else:
            return "No action permitted: Escrow must send SettlementComplete to Buyer."

    # Terminal or no permitted actions remain
    return "No actions available. The protocol is complete or no permitted messages remain."
