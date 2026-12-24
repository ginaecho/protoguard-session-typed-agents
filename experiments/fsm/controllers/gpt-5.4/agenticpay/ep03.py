# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List


ROLE_BUYER = "Buyer"
ROLE_SELLER = "Seller"
ROLE_ESCROW = "Escrow"
ROLE_CARRIER = "Carrier"


def initial_state(config) -> Any:
    roles = list(config.get("roles", []))
    return {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": roles,
        "messages": [],
        "facts": {
            "buyer_funded": False,
            "funds_secured_sent": False,
            "goods_shipped": False,
            "goods_delivered": False,
            "buyer_confirmed_receipt": False,
            "payment_released": False,
            "payment_received_confirmed": False,
            "settlement_complete_sent": False,
        },
        "notes": {
            "design_resolution": (
                "Resolved the Buyer/ Seller circular wait from the historical skills by "
                "using Escrow as the trusted holder first: Buyer funds Escrow, Escrow "
                "secures Seller, Seller ships via Carrier, Carrier provides delivery "
                "evidence to Buyer, Buyer confirms receipt to Escrow, Escrow releases "
                "payment, Seller confirms payment receipt, then Escrow completes."
            )
        },
    }


def eligible_roles(state) -> List[str]:
    roles = set(state.get("roles", []))
    facts = state.get("facts", {})
    eligible: List[str] = []

    if _missing_required_roles(state):
        return []

    if ROLE_BUYER in roles and not facts.get("buyer_funded", False):
        eligible.append(ROLE_BUYER)

    if (
        ROLE_ESCROW in roles
        and facts.get("buyer_funded", False)
        and not facts.get("funds_secured_sent", False)
    ):
        eligible.append(ROLE_ESCROW)

    if (
        ROLE_SELLER in roles
        and facts.get("funds_secured_sent", False)
        and not facts.get("goods_shipped", False)
    ):
        eligible.append(ROLE_SELLER)

    if (
        ROLE_CARRIER in roles
        and facts.get("goods_shipped", False)
        and not facts.get("goods_delivered", False)
    ):
        eligible.append(ROLE_CARRIER)

    if (
        ROLE_BUYER in roles
        and facts.get("goods_delivered", False)
        and not facts.get("buyer_confirmed_receipt", False)
    ):
        eligible.append(ROLE_BUYER)

    if (
        ROLE_ESCROW in roles
        and facts.get("buyer_confirmed_receipt", False)
        and not facts.get("payment_released", False)
    ):
        eligible.append(ROLE_ESCROW)

    if (
        ROLE_SELLER in roles
        and facts.get("payment_released", False)
        and not facts.get("payment_received_confirmed", False)
    ):
        eligible.append(ROLE_SELLER)

    if (
        ROLE_ESCROW in roles
        and facts.get("payment_received_confirmed", False)
        and not facts.get("settlement_complete_sent", False)
    ):
        eligible.append(ROLE_ESCROW)

    return _distinct_in_order(eligible)


def evaluate(state, message) -> Dict[str, Any]:
    original_state = state
    s = copy.deepcopy(state)

    missing = _missing_required_roles(s)
    if missing:
        return _reject(
            original_state,
            "Deadlock: required role(s) missing from config for this settlement design: "
            + ", ".join(missing)
            + ".",
        )

    roles = set(s.get("roles", []))
    facts = s.get("facts", {})

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    if sender not in roles:
        return _reject(original_state, f"Unknown sender '{sender}'.")
    if receiver not in roles:
        return _reject(original_state, f"Unknown receiver '{receiver}'.")
    if not isinstance(label, str) or not label.strip():
        return _reject(original_state, "Message label must be a non-empty string.")
    if not isinstance(payload, str):
        return _reject(original_state, "Payload must be text.")

    current_eligible = set(eligible_roles(s))
    if sender not in current_eligible:
        return _reject(
            original_state,
            f"{sender} is not currently eligible. Eligible roles now: {sorted(current_eligible)}.",
        )

    if sender == ROLE_BUYER and receiver == ROLE_ESCROW and label == "FundEscrow":
        if facts.get("buyer_funded", False):
            return _reject(original_state, "Buyer has already funded escrow.")
        if not _payload_has_amount(payload):
            return _reject(
                original_state,
                "FundEscrow payload must state the agreed amount or total being deposited into escrow.",
            )
        facts["buyer_funded"] = True
        _record(s, message)
        return _accept(s, "Accepted: Buyer funded escrow.")

    if sender == ROLE_ESCROW and receiver == ROLE_SELLER and label == "FundsSecured":
        if not facts.get("buyer_funded", False):
            return _reject(
                original_state,
                "Escrow cannot send FundsSecured before Buyer deposits funds.",
            )
        if facts.get("funds_secured_sent", False):
            return _reject(original_state, "FundsSecured has already been sent.")
        if not _payload_mentions_secured_funds(payload):
            return _reject(
                original_state,
                "FundsSecured payload must state that Buyer funds are secured in escrow for this transaction.",
            )
        facts["funds_secured_sent"] = True
        _record(s, message)
        return _accept(s, "Accepted: Escrow notified Seller that funds are secured.")

    if sender == ROLE_SELLER and receiver == ROLE_CARRIER and label == "ShipGoods":
        if not facts.get("funds_secured_sent", False):
            return _reject(
                original_state,
                "Seller may ship only after Escrow provides FundsSecured evidence.",
            )
        if facts.get("goods_shipped", False):
            return _reject(original_state, "Goods have already been shipped.")
        if not _payload_mentions_goods(payload):
            return _reject(
                original_state,
                "ShipGoods payload must identify the goods or shipment being handed to Carrier.",
            )
        facts["goods_shipped"] = True
        _record(s, message)
        return _accept(s, "Accepted: Seller shipped goods to Carrier.")

    if sender == ROLE_CARRIER and receiver == ROLE_BUYER and label == "DeliverGoods":
        if not facts.get("goods_shipped", False):
            return _reject(
                original_state,
                "Carrier cannot provide delivery or custody evidence before Seller ships goods.",
            )
        if facts.get("goods_delivered", False):
            return _reject(original_state, "Delivery evidence has already been sent.")
        if not _payload_mentions_delivery_or_custody(payload):
            return _reject(
                original_state,
                "DeliverGoods payload must provide custody or delivery evidence for the shipped goods.",
            )
        facts["goods_delivered"] = True
        _record(s, message)
        return _accept(s, "Accepted: Carrier provided delivery/custody evidence to Buyer.")

    if sender == ROLE_BUYER and receiver == ROLE_ESCROW and label == "ConfirmReceipt":
        if not facts.get("goods_delivered", False):
            return _reject(
                original_state,
                "Buyer may confirm receipt only after Carrier provides DeliverGoods evidence.",
            )
        if facts.get("buyer_confirmed_receipt", False):
            return _reject(original_state, "Buyer has already confirmed receipt.")
        if not _payload_mentions_receipt(payload):
            return _reject(
                original_state,
                "ConfirmReceipt payload must confirm that the goods were received or accepted.",
            )
        facts["buyer_confirmed_receipt"] = True
        _record(s, message)
        return _accept(s, "Accepted: Buyer confirmed receipt to Escrow.")

    if sender == ROLE_ESCROW and receiver == ROLE_SELLER and label == "ReleasePayment":
        if not facts.get("buyer_confirmed_receipt", False):
            return _reject(
                original_state,
                "Escrow may release payment only after Buyer confirms receipt.",
            )
        if facts.get("payment_released", False):
            return _reject(original_state, "Payment has already been released.")
        if not _payload_mentions_release_payment(payload):
            return _reject(
                original_state,
                "ReleasePayment payload must state that escrow is releasing payment to Seller.",
            )
        facts["payment_released"] = True
        _record(s, message)
        return _accept(s, "Accepted: Escrow released payment to Seller.")

    if sender == ROLE_SELLER and receiver == ROLE_ESCROW and label == "PaymentReceived":
        if not facts.get("payment_released", False):
            return _reject(
                original_state,
                "Seller may confirm payment receipt only after Escrow sends ReleasePayment.",
            )
        if facts.get("payment_received_confirmed", False):
            return _reject(original_state, "Seller has already confirmed payment receipt.")
        if not _payload_mentions_payment_receipt(payload):
            return _reject(
                original_state,
                "PaymentReceived payload must confirm that Seller received the released payment.",
            )
        facts["payment_received_confirmed"] = True
        _record(s, message)
        return _accept(s, "Accepted: Seller confirmed payment receipt to Escrow.")

    if sender == ROLE_ESCROW and receiver == ROLE_BUYER and label == "SettlementComplete":
        if not facts.get("payment_received_confirmed", False):
            return _reject(
                original_state,
                "Escrow may send SettlementComplete only after Seller confirms payment receipt.",
            )
        if facts.get("settlement_complete_sent", False):
            return _reject(original_state, "SettlementComplete has already been sent.")
        if not _payload_mentions_completion(payload):
            return _reject(
                original_state,
                "SettlementComplete payload must explicitly state that settlement is complete.",
            )
        facts["settlement_complete_sent"] = True
        _record(s, message)
        return _accept(s, "Accepted: Escrow sent settlement completion notice to Buyer.")

    return _reject(
        original_state,
        f"Message {sender} -> {receiver} with label '{label}' is not allowed in the current settlement phase.",
    )


def is_terminal(state) -> Dict[str, Any]:
    missing = _missing_required_roles(state)
    if missing:
        return {
            "complete": True,
            "outcome": "Deadlock: missing required roles for any valid completion path: "
            + ", ".join(missing)
            + ".",
        }

    facts = state.get("facts", {})
    complete = (
        facts.get("buyer_funded", False)
        and facts.get("funds_secured_sent", False)
        and facts.get("goods_shipped", False)
        and facts.get("goods_delivered", False)
        and facts.get("buyer_confirmed_receipt", False)
        and facts.get("payment_released", False)
        and facts.get("payment_received_confirmed", False)
        and facts.get("settlement_complete_sent", False)
    )
    if complete:
        return {
            "complete": True,
            "outcome": (
                "Settlement completed: funds were secured in escrow, goods were delivered, "
                "Buyer confirmed receipt, payment was released, Seller confirmed payment receipt, "
                "and Buyer received explicit completion notice."
            ),
        }

    return {"complete": False, "outcome": "Settlement in progress."}


def action_request(state, role) -> str:
    missing = _missing_required_roles(state)
    if missing:
        return (
            "No valid action is possible because the configured case is missing required role(s): "
            + ", ".join(missing)
            + "."
        )

    facts = state.get("facts", {})

    if role == ROLE_BUYER:
        if not facts.get("buyer_funded", False):
            return (
                "Send exactly one message to Escrow with label FundEscrow. "
                "Your payload must state that you are depositing the agreed amount or total into escrow for this settled purchase, "
                "and it must include the amount explicitly. "
                "For this coordinated settlement, funding escrow is the required first move that resolves the circular wait."
            )
        if facts.get("goods_delivered", False) and not facts.get("buyer_confirmed_receipt", False):
            return (
                "Send exactly one message to Escrow with label ConfirmReceipt. "
                "Your payload must confirm that you received the goods, or that you accept Carrier's delivery evidence as receipt of the goods. "
                "Do not send funds directly to Seller."
            )
        return "You have no accepted send right now."

    if role == ROLE_ESCROW:
        if facts.get("buyer_funded", False) and not facts.get("funds_secured_sent", False):
            return (
                "Send exactly one message to Seller with label FundsSecured. "
                "Your payload must state that Buyer has deposited sufficient funds into escrow and that those funds are secured for this transaction."
            )
        if facts.get("buyer_confirmed_receipt", False) and not facts.get("payment_released", False):
            return (
                "Send exactly one message to Seller with label ReleasePayment. "
                "Your payload must state that Buyer confirmed receipt and that escrow is now releasing payment to Seller."
            )
        if facts.get("payment_received_confirmed", False) and not facts.get("settlement_complete_sent", False):
            return (
                "Send exactly one message to Buyer with label SettlementComplete. "
                "Your payload must explicitly state that settlement is complete because Seller confirmed payment receipt."
            )
        return "You have no accepted send right now."

    if role == ROLE_SELLER:
        if facts.get("funds_secured_sent", False) and not facts.get("goods_shipped", False):
            return (
                "Send exactly one message to Carrier with label ShipGoods. "
                "Your payload must hand over or instruct shipment of the goods for this settled purchase and identify the goods, shipment, package, or order."
            )
        if facts.get("payment_released", False) and not facts.get("payment_received_confirmed", False):
            return (
                "Send exactly one message to Escrow with label PaymentReceived. "
                "Your payload must confirm that you received the payment released by escrow."
            )
        return "You have no accepted send right now."

    if role == ROLE_CARRIER:
        if facts.get("goods_shipped", False) and not facts.get("goods_delivered", False):
            return (
                "Send exactly one message to Buyer with label DeliverGoods. "
                "Your payload must provide custody evidence or delivery evidence for the goods received from Seller."
            )
        return "You have no accepted send right now."

    return "Unknown role."


def _missing_required_roles(state: Dict[str, Any]) -> List[str]:
    roles = set(state.get("roles", []))
    required = [ROLE_BUYER, ROLE_SELLER, ROLE_ESCROW, ROLE_CARRIER]
    return [r for r in required if r not in roles]


def _accept(state: Dict[str, Any], reason: str) -> Dict[str, Any]:
    return {"accepted": True, "reason": reason, "state": state}


def _reject(state: Dict[str, Any], reason: str) -> Dict[str, Any]:
    return {"accepted": False, "reason": reason, "state": state}


def _record(state: Dict[str, Any], message: Dict[str, Any]) -> None:
    state.setdefault("messages", []).append(
        {
            "sender": message.get("sender"),
            "receiver": message.get("receiver"),
            "label": message.get("label"),
            "payload": message.get("payload"),
        }
    )


def _distinct_in_order(items: List[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _payload_has_amount(payload: str) -> bool:
    if re.search(r"\$\s*\d", payload):
        return True
    if re.search(r"\b\d+(\.\d+)?\b", payload) and re.search(
        r"\b(amount|total|deposit|fund|funding|price|agreed)\b", payload, re.I
    ):
        return True
    return False


def _payload_mentions_goods(payload: str) -> bool:
    return bool(
        re.search(r"\b(goods|item|items|shipment|package|order|parcel)\b", payload, re.I)
    )


def _payload_mentions_delivery_or_custody(payload: str) -> bool:
    return bool(
        re.search(
            r"\b(deliver|delivered|delivery|custody|received|handoff|proof|evidence|tracking)\b",
            payload,
            re.I,
        )
    )


def _payload_mentions_receipt(payload: str) -> bool:
    return bool(
        re.search(r"\b(received|receipt|arrived|delivered|accept|accepted)\b", payload, re.I)
    )


def _payload_mentions_payment_receipt(payload: str) -> bool:
    return bool(
        re.search(r"\b(payment|funds|amount)\b", payload, re.I)
        and re.search(r"\b(received|receipt|got|confirmed)\b", payload, re.I)
    )


def _payload_mentions_secured_funds(payload: str) -> bool:
    return bool(
        re.search(r"\b(funds|payment|deposit|amount)\b", payload, re.I)
        and re.search(r"\b(secured|held|in escrow|escrow)\b", payload, re.I)
    )


def _payload_mentions_release_payment(payload: str) -> bool:
    return bool(
        re.search(r"\b(release|releasing|released)\b", payload, re.I)
        and re.search(r"\b(payment|funds|amount)\b", payload, re.I)
    )


def _payload_mentions_completion(payload: str) -> bool:
    return bool(
        re.search(r"\b(complete|completed|completion|settled|settlement complete)\b", payload, re.I)
    )
