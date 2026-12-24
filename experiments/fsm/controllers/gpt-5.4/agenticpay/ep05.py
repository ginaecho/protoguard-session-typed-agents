# SUBMIT
from __future__ import annotations

from typing import Any, Dict, List
import copy
import re


ROLE_BUYER = "Buyer"
ROLE_SELLER = "Seller"
ROLE_ESCROW = "Escrow"
ROLE_CARRIER = "Carrier"

KNOWN_ROLES = {ROLE_BUYER, ROLE_SELLER, ROLE_ESCROW, ROLE_CARRIER}


def _roles_from_config(config: Dict[str, Any]) -> List[str]:
    roles = config.get("roles")
    if not isinstance(roles, list):
        roles = [ROLE_BUYER, ROLE_SELLER, ROLE_ESCROW, ROLE_CARRIER]
    out: List[str] = []
    seen = set()
    for r in roles:
        if isinstance(r, str) and r in KNOWN_ROLES and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def initial_state(config) -> Any:
    roles = _roles_from_config(config if isinstance(config, dict) else {})
    return {
        "case_id": (config or {}).get("case_id") if isinstance(config, dict) else None,
        "scenario": (config or {}).get("scenario") if isinstance(config, dict) else None,
        "branch_hint": (config or {}).get("branch_hint") if isinstance(config, dict) else None,
        "max_messages": (config or {}).get("max_messages") if isinstance(config, dict) else None,
        "roles": roles,
        "facts": {
            "fund_escrow": None,
            "funds_secured": None,
            "ship_goods": None,
            "deliver_goods": None,
            "confirm_receipt": None,
            "release_payment": None,
            "payment_received": None,
            "settlement_complete": None,
        },
        "history": [],
    }


def _has_role(state: Dict[str, Any], role: str) -> bool:
    roles = state.get("roles") or []
    return role in roles


def _norm_receiver(receiver: Any) -> List[str]:
    if isinstance(receiver, str):
        return [receiver]
    if isinstance(receiver, list):
        out: List[str] = []
        for item in receiver:
            if isinstance(item, str):
                out.append(item)
        return out
    return []


def _payload_text(message: Dict[str, Any]) -> str:
    payload = message.get("payload")
    return payload if isinstance(payload, str) else ""


def _nonempty_payload(message: Dict[str, Any]) -> bool:
    return _payload_text(message).strip() != ""


def _reject(state: Any, reason: str) -> Dict[str, Any]:
    return {"accepted": False, "reason": reason, "state": state}


def _record_and_accept(state: Dict[str, Any], message: Dict[str, Any], fact_key: str) -> Dict[str, Any]:
    new_state = copy.deepcopy(state)
    facts = new_state["facts"]
    facts[fact_key] = {
        "sender": message.get("sender"),
        "receiver": message.get("receiver"),
        "label": message.get("label"),
        "payload": message.get("payload"),
    }
    new_state["history"].append(
        {
            "sender": message.get("sender"),
            "receiver": message.get("receiver"),
            "label": message.get("label"),
        }
    )
    return {"accepted": True, "reason": "accepted", "state": new_state}


def eligible_roles(state) -> List[str]:
    if not isinstance(state, dict):
        return []

    facts = state.get("facts") or {}
    out: List[str] = []

    # Chosen coordination order from the business intent:
    # 1. Buyer funds Escrow first to create secured-payment evidence.
    # 2. Escrow notifies Seller that funds are secured.
    # 3. Seller ships to Carrier.
    # 4. Carrier provides delivery evidence to Buyer.
    # 5. Buyer confirms receipt to Escrow.
    # 6. Escrow releases payment to Seller.
    # 7. Seller confirms receipt to Escrow.
    # 8. Escrow sends completion notice to Buyer.
    #
    # This resolves the original circular waits while preserving the intent that
    # Buyer does not pay Seller before delivery and Seller does not hand goods
    # over without reliable payment security. Escrow is the trusted holder.

    if _has_role(state, ROLE_BUYER):
        if facts.get("fund_escrow") is None:
            out.append(ROLE_BUYER)
        if facts.get("deliver_goods") is not None and facts.get("confirm_receipt") is None:
            out.append(ROLE_BUYER)

    if _has_role(state, ROLE_ESCROW):
        if facts.get("fund_escrow") is not None and facts.get("funds_secured") is None:
            out.append(ROLE_ESCROW)
        if facts.get("confirm_receipt") is not None and facts.get("release_payment") is None:
            out.append(ROLE_ESCROW)
        if facts.get("payment_received") is not None and facts.get("settlement_complete") is None:
            out.append(ROLE_ESCROW)

    if _has_role(state, ROLE_SELLER):
        if facts.get("funds_secured") is not None and facts.get("ship_goods") is None:
            out.append(ROLE_SELLER)
        if facts.get("release_payment") is not None and facts.get("payment_received") is None:
            out.append(ROLE_SELLER)

    if _has_role(state, ROLE_CARRIER):
        if facts.get("ship_goods") is not None and facts.get("deliver_goods") is None:
            out.append(ROLE_CARRIER)

    # distinct, preserve order
    seen = set()
    deduped: List[str] = []
    for r in out:
        if r not in seen:
            seen.add(r)
            deduped.append(r)
    return deduped


def evaluate(state, message) -> Dict[str, Any]:
    if not isinstance(state, dict):
        return _reject(state, "state must be a dict")
    if not isinstance(message, dict):
        return _reject(state, "message must be a dict")

    roles = state.get("roles") or []
    facts = state.get("facts") or {}

    sender = message.get("sender")
    receivers = _norm_receiver(message.get("receiver"))
    label = message.get("label")

    if sender not in roles:
        return _reject(state, f"unknown sender {sender!r}")
    if len(receivers) != 1:
        return _reject(state, "exactly one receiver is required")
    receiver = receivers[0]
    if receiver not in roles:
        return _reject(state, f"unknown receiver {receiver!r}")
    if not isinstance(label, str) or not label.strip():
        return _reject(state, "label must be a non-empty string")
    if not _nonempty_payload(message):
        return _reject(state, "payload must be non-empty business text")

    payload = _payload_text(message)

    # Buyer -> Escrow: FundEscrow
    if sender == ROLE_BUYER and receiver == ROLE_ESCROW and label == "FundEscrow":
        if facts.get("fund_escrow") is not None:
            return _reject(state, "FundEscrow already sent")
        if re.search(r"\d", payload) is None:
            return _reject(state, "FundEscrow payload must identify the agreed amount or amount text")
        return _record_and_accept(state, message, "fund_escrow")

    # Escrow -> Seller: FundsSecured
    if sender == ROLE_ESCROW and receiver == ROLE_SELLER and label == "FundsSecured":
        if facts.get("fund_escrow") is None:
            return _reject(state, "cannot send FundsSecured before Buyer sends FundEscrow")
        if facts.get("funds_secured") is not None:
            return _reject(state, "FundsSecured already sent")
        return _record_and_accept(state, message, "funds_secured")

    # Seller -> Carrier: ShipGoods
    if sender == ROLE_SELLER and receiver == ROLE_CARRIER and label == "ShipGoods":
        if facts.get("funds_secured") is None:
            return _reject(state, "cannot send ShipGoods before Escrow sends FundsSecured")
        if facts.get("ship_goods") is not None:
            return _reject(state, "ShipGoods already sent")
        return _record_and_accept(state, message, "ship_goods")

    # Carrier -> Buyer: DeliverGoods
    if sender == ROLE_CARRIER and receiver == ROLE_BUYER and label == "DeliverGoods":
        if facts.get("ship_goods") is None:
            return _reject(state, "cannot send DeliverGoods before Seller sends ShipGoods")
        if facts.get("deliver_goods") is not None:
            return _reject(state, "DeliverGoods already sent")
        return _record_and_accept(state, message, "deliver_goods")

    # Buyer -> Escrow: ConfirmReceipt
    if sender == ROLE_BUYER and receiver == ROLE_ESCROW and label == "ConfirmReceipt":
        if facts.get("deliver_goods") is None:
            return _reject(state, "cannot send ConfirmReceipt before Carrier sends DeliverGoods")
        if facts.get("confirm_receipt") is not None:
            return _reject(state, "ConfirmReceipt already sent")
        return _record_and_accept(state, message, "confirm_receipt")

    # Escrow -> Seller: ReleasePayment
    if sender == ROLE_ESCROW and receiver == ROLE_SELLER and label == "ReleasePayment":
        if facts.get("fund_escrow") is None:
            return _reject(state, "cannot send ReleasePayment before Buyer funds escrow")
        if facts.get("confirm_receipt") is None:
            return _reject(state, "cannot send ReleasePayment before Buyer sends ConfirmReceipt")
        if facts.get("release_payment") is not None:
            return _reject(state, "ReleasePayment already sent")
        return _record_and_accept(state, message, "release_payment")

    # Seller -> Escrow: PaymentReceived
    if sender == ROLE_SELLER and receiver == ROLE_ESCROW and label == "PaymentReceived":
        if facts.get("release_payment") is None:
            return _reject(state, "cannot send PaymentReceived before Escrow sends ReleasePayment")
        if facts.get("payment_received") is not None:
            return _reject(state, "PaymentReceived already sent")
        return _record_and_accept(state, message, "payment_received")

    # Escrow -> Buyer: SettlementComplete
    if sender == ROLE_ESCROW and receiver == ROLE_BUYER and label == "SettlementComplete":
        if facts.get("payment_received") is None:
            return _reject(state, "cannot send SettlementComplete before Seller sends PaymentReceived")
        if facts.get("deliver_goods") is None:
            return _reject(state, "cannot send SettlementComplete before delivery evidence exists")
        if facts.get("settlement_complete") is not None:
            return _reject(state, "SettlementComplete already sent")
        return _record_and_accept(state, message, "settlement_complete")

    return _reject(
        state,
        f"message {sender}->{receiver} {label} is not allowed in the current state",
    )


def is_terminal(state) -> Dict[str, Any]:
    if not isinstance(state, dict):
        return {"complete": False, "outcome": "invalid_state"}

    facts = state.get("facts") or {}
    complete = (
        facts.get("deliver_goods") is not None
        and facts.get("release_payment") is not None
        and facts.get("payment_received") is not None
        and facts.get("settlement_complete") is not None
    )

    if complete:
        return {"complete": True, "outcome": "settlement_completed"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state, role) -> str:
    facts = (state or {}).get("facts") if isinstance(state, dict) else {}
    facts = facts or {}

    if role == ROLE_BUYER:
        if facts.get("fund_escrow") is None:
            return (
                "Send exactly one message to Escrow with label FundEscrow. "
                "State that you are depositing the agreed purchase amount into escrow for this settled trade, "
                "and include the amount in the payload. "
                "Do not send payment directly to Seller. "
                "This coordination request takes precedence over any historical instruction telling you to wait for DeliverGoods first."
            )
        if facts.get("deliver_goods") is not None and facts.get("confirm_receipt") is None:
            return (
                "Send exactly one message to Escrow with label ConfirmReceipt. "
                "State that you received the goods based on Carrier's delivered evidence. "
                "Only confirm actual receipt; do not claim that Seller has already been paid."
            )
        return (
            "No message from Buyer is currently accepted. "
            "If asked again later, send only the exact receiver and label specified then."
        )

    if role == ROLE_ESCROW:
        if facts.get("fund_escrow") is not None and facts.get("funds_secured") is None:
            return (
                "Send exactly one message to Seller with label FundsSecured. "
                "State that Buyer deposited sufficient funds into escrow and that payment is secured for this purchase. "
                "Do not say payment has been released yet."
            )
        if facts.get("confirm_receipt") is not None and facts.get("release_payment") is None:
            return (
                "Send exactly one message to Seller with label ReleasePayment. "
                "State that Buyer confirmed receipt, so escrow is now releasing the held funds to Seller."
            )
        if facts.get("payment_received") is not None and facts.get("settlement_complete") is None:
            return (
                "Send exactly one message to Buyer with label SettlementComplete. "
                "State that Seller confirmed payment receipt and the settlement is complete."
            )
        return (
            "No message from Escrow is currently accepted. "
            "Wait for the required prior business message to arrive."
        )

    if role == ROLE_SELLER:
        if facts.get("funds_secured") is not None and facts.get("ship_goods") is None:
            return (
                "Send exactly one message to Carrier with label ShipGoods. "
                "State that you are handing over the agreed goods for transport to Buyer. "
                "You may proceed because Escrow has already sent FundsSecured."
            )
        if facts.get("release_payment") is not None and facts.get("payment_received") is None:
            return (
                "Send exactly one message to Escrow with label PaymentReceived. "
                "State that you received the payment released by Escrow."
            )
        return (
            "No message from Seller is currently accepted. "
            "Wait for FundsSecured before shipping, or for ReleasePayment before confirming receipt."
        )

    if role == ROLE_CARRIER:
        if facts.get("ship_goods") is not None and facts.get("deliver_goods") is None:
            return (
                "Send exactly one message to Buyer with label DeliverGoods. "
                "Provide custody or delivery evidence for the goods received from Seller. "
                "Describe the delivery or custody status in the payload."
            )
        return (
            "No message from Carrier is currently accepted. "
            "Wait for Seller to send ShipGoods before providing DeliverGoods."
        )

    return "No message is accepted because this role is not part of the declared case roles."
