# SUBMIT
"""
AgenticPay settlement coordination controller.

This controller implements a safe sequence to settle a purchase between:
  - Buyer
  - Seller
  - Escrow
  - Carrier

Design decision to avoid circular waiting (one valid ordering):
  1. Buyer sends FundEscrow to Escrow (deposit funds).
  2. Escrow sends FundsSecured to Seller (confirms funds held).
  3. Seller sends ShipGoods to Carrier (hands goods to Carrier).
  4. Carrier sends DeliverGoods to Buyer (custody/delivery evidence).
  5. Buyer sends ConfirmReceipt to Escrow (confirms receipt so Escrow may release).
  6. Escrow sends ReleasePayment to Seller (instructs payout).
  7. Seller sends PaymentReceived to Escrow (confirms funds received).
  8. Escrow sends SettlementComplete to Buyer (final confirmation).

Rationale:
  - The original skills contain a circular wait (Buyer wanted delivery proof
    before funding; Seller wanted funds secured before shipping). The controller
    must pick an ordering to complete the trade while respecting the intent:
    "Neither party should trust an unsupported promise." The controller uses
    Escrow as the reliable holder of funds and sequences actions so that
    funds are actually placed into Escrow before Seller ships, and Seller only
    releases goods after Escrow secures funds. The Buyer is asked (via
    action_request guidance) to deposit first; that guidance takes precedence
    over the role's internal WAIT rule per the controller's instructions.
    This avoids deadlock while ensuring both delivery and payment are
    evidenced and acknowledged.

Exports (five functions):
  - initial_state(config)
  - eligible_roles(state)
  - evaluate(state, message)
  - is_terminal(state)
  - action_request(state, role)
"""

from __future__ import annotations
from typing import Any, Dict, List, Tuple, Optional
import copy
import json

# Message labels, expected sender/receiver, and prerequisites
_LABELS = {
    # label: (sender, receiver, [prereqs])
    "FundEscrow": ("Buyer", "Escrow", []),
    "FundsSecured": ("Escrow", "Seller", ["FundEscrow"]),
    "ShipGoods": ("Seller", "Carrier", ["FundsSecured"]),
    "DeliverGoods": ("Carrier", "Buyer", ["ShipGoods"]),
    "ConfirmReceipt": ("Buyer", "Escrow", ["DeliverGoods", "FundEscrow"]),
    "ReleasePayment": ("Escrow", "Seller", ["ConfirmReceipt"]),
    "PaymentReceived": ("Seller", "Escrow", ["ReleasePayment"]),
    "SettlementComplete": ("Escrow", "Buyer", ["PaymentReceived"]),
}

# Linear ordered list for readability and deterministic guidance
_LABEL_ORDER = [
    "FundEscrow",
    "FundsSecured",
    "ShipGoods",
    "DeliverGoods",
    "ConfirmReceipt",
    "ReleasePayment",
    "PaymentReceived",
    "SettlementComplete",
]


def _empty_state(config: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "case_id": config.get("case_id"),
        "roles": config.get("roles", []),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "messages": [],        # accepted envelopes in arrival order
        "accepted": {},        # label -> envelope (first accepted)
        "consecutive_rejections": 0,
    }


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize controller state. config may include case_id, roles, scenario,
    branch_hint, max_messages. Return a JSON-serializable dict.
    """
    return _empty_state(config)


def _prereqs_satisfied(state: Dict[str, Any], label: str) -> Tuple[bool, Optional[str]]:
    """
    Return (True, None) if all prerequisites for label are already accepted,
    else (False, reason).
    """
    if label not in _LABELS:
        return False, f"Unknown label '{label}'."
    _, _, prereqs = _LABELS[label]
    missing = [p for p in prereqs if p not in state.get("accepted", {})]
    if missing:
        return False, f"Missing prerequisites: {', '.join(missing)}"
    return True, None


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct role names that are allowed to propose a message now.
    A role is eligible if there exists at least one label:
      - whose sender is the role,
      - that is not yet accepted,
      - and whose prerequisites are satisfied.
    The returned list preserves a deterministic ordering based on _LABEL_ORDER.
    """
    roles = []
    accepted = state.get("accepted", {})
    seen = set()
    for label in _LABEL_ORDER:
        if label in accepted:
            continue
        if label not in _LABELS:
            continue
        sender, _, _ = _LABELS[label]
        ok, _ = _prereqs_satisfied(state, label)
        if ok and sender not in seen:
            roles.append(sender)
            seen.add(sender)
    return roles


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate a proposed message envelope and accept or reject it.
    Envelope must be a dict with keys: sender, receiver, label, payload.
    On acceptance, returns {"accepted": True, "reason": "...", "state": next_state}.
    On rejection, returns {"accepted": False, "reason": "...", "state": original_state}.
    """
    # Work on a deep copy to avoid mutating caller's object on reject
    state_copy = copy.deepcopy(state)

    # Basic envelope shape check
    if not isinstance(message, dict):
        return {"accepted": False, "reason": "Message must be a dict/envelope.", "state": state_copy}
    for k in ("sender", "receiver", "label", "payload"):
        if k not in message:
            return {"accepted": False, "reason": f"Missing envelope key '{k}'.", "state": state_copy}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]

    # Role existence
    roles = state_copy.get("roles", [])
    if sender not in roles:
        return {"accepted": False, "reason": f"Unknown sender role '{sender}'.", "state": state_copy}
    if receiver not in roles:
        return {"accepted": False, "reason": f"Unknown receiver role '{receiver}'.", "state": state_copy}

    # Known label and sender/receiver check
    if label not in _LABELS:
        return {"accepted": False, "reason": f"Unknown label '{label}'.", "state": state_copy}
    expected_sender, expected_receiver, _ = _LABELS[label]
    if sender != expected_sender or receiver != expected_receiver:
        return {
            "accepted": False,
            "reason": f"Label '{label}' must be sent from {expected_sender} to {expected_receiver} (got {sender}->{receiver}).",
            "state": state_copy,
        }

    # Idempotency: accept only first occurrence of a label
    if label in state_copy.get("accepted", {}):
        return {"accepted": False, "reason": f"Label '{label}' already accepted.", "state": state_copy}

    # Prerequisite check
    ok, reason = _prereqs_satisfied(state_copy, label)
    if not ok:
        return {"accepted": False, "reason": f"Prerequisites not met for '{label}': {reason}", "state": state_copy}

    # Payload sanity: must be non-empty string containing business content.
    if not isinstance(payload, str) or not payload.strip():
        return {"accepted": False, "reason": "Payload must be a non-empty string describing the business action.", "state": state_copy}

    # Accept the message
    envelope = {
        "sender": sender,
        "receiver": receiver,
        "label": label,
        "payload": payload,
    }
    state_copy["messages"].append(envelope)
    state_copy["accepted"][label] = envelope
    # reset consecutive rejection counter on acceptance
    state_copy["consecutive_rejections"] = 0

    return {"accepted": True, "reason": "Accepted", "state": state_copy}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Case is terminal only when all labels in _LABEL_ORDER have been accepted.
    Returns {"complete": bool, "outcome": str}.
    """
    accepted = state.get("accepted", {})
    missing = [lbl for lbl in _LABEL_ORDER if lbl not in accepted]
    if not missing:
        return {"complete": True, "outcome": "settlement_complete"}
    return {"complete": False, "outcome": f"missing: {', '.join(missing)}"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Guidance shown to the selected role. Must name exact receiver(s) and label(s)
    that evaluate() will accept now from this role and describe required payload
    content. This is the coordination instruction the role must follow.
    """
    if role not in state.get("roles", []):
        return f"ERROR: role '{role}' is not part of this case."

    # Find all labels this role is allowed to send now
    allowed = []
    for label in _LABEL_ORDER:
        if label not in _LABELS:
            continue
        sender, receiver, _ = _LABELS[label]
        if sender != role:
            continue
        if label in state.get("accepted", {}):
            continue
        ok, _ = _prereqs_satisfied(state, label)
        if ok:
            allowed.append((label, receiver))

    if not allowed:
        # No permitted actions now. Provide a helpful WAIT hint describing what blocks this role.
        hints = []
        for label in _LABEL_ORDER:
            if label in state.get("accepted", {}):
                continue
            if label not in _LABELS:
                continue
            sender, receiver, prereqs = _LABELS[label]
            if sender != role:
                continue
            unsat = [p for p in prereqs if p not in state.get("accepted", {})]
            if unsat:
                hints.append(f"To send '{label}' wait for: {', '.join(unsat)}.")
            else:
                hints.append(f"'{label}' is available but was already accepted or blocked.")
        if hints:
            return "WAIT: " + " ".join(hints)
        return "WAIT: No permitted actions for your role at this time."

    # Build guidance text(s)
    texts = []
    for label, receiver in allowed:
        if label == "FundEscrow":
            t = (
                "Send FundEscrow to Escrow. Payload must state that Buyer deposits the agreed amount into Escrow "
                "for this case. Include the agreed price/quantity as negotiated (do NOT invent a different amount), "
                "and a payment reference or method. Example: "
                f"'FundEscrow: depositing agreed total <AMOUNT> into Escrow for case {state.get('case_id')}. Ref: <REF>.'"
            )
        elif label == "FundsSecured":
            t = (
                "Send FundsSecured to Seller. Payload must confirm Escrow has recorded a deposit from Buyer sufficient "
                "to cover the agreed transaction and include a deposit reference. Example: "
                "'FundsSecured: Escrow holds deposit ref <REF> covering the agreed amount.'"
            )
        elif label == "ShipGoods":
            t = (
                "Send ShipGoods to Carrier. Payload must state that Seller hands the goods to Carrier, including a "
                "description of the goods and pickup details. Example: "
                "'ShipGoods: handing over item(s) <desc>, pickup at <time/location>.'"
            )
        elif label == "DeliverGoods":
            t = (
                "Send DeliverGoods to Buyer. Payload must provide verifiable custody or delivery evidence "
                "(tracking number, timestamp, or handover confirmation). Example: "
                "'DeliverGoods: tracking <TRACKER>, custody confirmed at <timestamp>.'"
            )
        elif label == "ConfirmReceipt":
            t = (
                "Send ConfirmReceipt to Escrow. Payload must confirm that Buyer received goods as evidenced by Carrier "
                "and authorizes Escrow to release funds. Include tracking or delivery evidence. Example: "
                "'ConfirmReceipt: I confirm receipt of goods (tracking <TRACKER>), items OK.'"
            )
        elif label == "ReleasePayment":
            t = (
                "Send ReleasePayment to Seller. Payload must instruct Seller that Escrow releases payment following Buyer's confirmation. "
                "Include payment/reference details. Example: "
                f"'ReleasePayment: Escrow releases funds ref <REF> to Seller for case {state.get('case_id')}.'"
            )
        elif label == "PaymentReceived":
            t = (
                "Send PaymentReceived to Escrow. Payload must confirm Seller received the released funds and include a receipt/reference. "
                "Example: 'PaymentReceived: Seller confirms funds received ref <REF>.'"
            )
        elif label == "SettlementComplete":
            t = (
                "Send SettlementComplete to Buyer. Payload must confirm settlement finished: funds were released and Seller acknowledged receipt. "
                "Example: 'SettlementComplete: Escrow confirms payment complete and trade settled.'"
            )
        else:
            t = f"Send {label} to {receiver}. Provide business payload describing the action."

        texts.append(t)

    # If multiple choices, present them and ask to pick one label to send now.
    if len(texts) == 1:
        return texts[0]
    else:
        combined = "You may send one of the following now. Choose a single label and send it with the described payload:\n"
        for item in texts:
            combined += "- " + item + "\n"
        combined += "Do not send labels other than the ones described here."
        return combined.strip()
