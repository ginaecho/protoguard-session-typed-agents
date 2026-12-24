# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List


def initial_state(config) -> Any:
    declared_roles = list(config.get("roles", []))
    return {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": declared_roles,
        "messages": [],
        "phase": "await_buyer_fund",
        "closed": False,
        "fund_escrow": None,
        "funds_secured": None,
        "ship_goods": None,
        "deliver_goods": None,
        "confirm_receipt": None,
        "release_payment": None,
        "payment_received": None,
        "settlement_complete": None,
    }


def eligible_roles(state) -> List[str]:
    roles = state.get("roles", [])
    if state.get("closed"):
        return []

    needed = {"Buyer", "Seller", "Escrow", "Carrier"}
    if not needed.issubset(set(roles)):
        return []

    out: List[str] = []

    if state.get("fund_escrow") is None:
        out.append("Buyer")
    elif state.get("funds_secured") is None:
        out.append("Escrow")
    elif state.get("ship_goods") is None:
        out.append("Seller")
    elif state.get("deliver_goods") is None:
        out.append("Carrier")
    elif state.get("confirm_receipt") is None:
        out.append("Buyer")
    elif state.get("release_payment") is None:
        out.append("Escrow")
    elif state.get("payment_received") is None:
        out.append("Seller")
    elif state.get("settlement_complete") is None:
        out.append("Escrow")

    seen = set()
    distinct: List[str] = []
    for r in out:
        if r in roles and r not in seen:
            seen.add(r)
            distinct.append(r)
    return distinct


def _copy_state(state: Any) -> Any:
    return copy.deepcopy(state)


def _nonempty_text(x: Any) -> bool:
    return isinstance(x, str) and x.strip() != ""


def _norm_label(x: Any) -> str:
    return str(x or "").strip()


def _mentions_amount(text: str) -> bool:
    t = text.strip()
    return bool(
        re.search(r"\$\s*\d", t)
        or re.search(r"\b\d+(?:[.,]\d+)?\b", t)
        or re.search(r"\bagreed amount\b", t, re.I)
        or re.search(r"\bagreed total\b", t, re.I)
        or re.search(r"\btotal\b", t, re.I)
        or re.search(r"\bamount\b", t, re.I)
        or re.search(r"\bprice\b", t, re.I)
    )


def _mentions_secured_funds(text: str) -> bool:
    t = text.strip()
    return bool(
        re.search(r"\bsecured\b", t, re.I)
        or re.search(r"\bfunds\b", t, re.I)
        or re.search(r"\bescrow\b", t, re.I)
        or re.search(r"\bdeposit(?:ed)?\b", t, re.I)
    )


def _mentions_goods_or_shipment(text: str) -> bool:
    t = text.strip()
    return bool(
        re.search(r"\bgoods\b", t, re.I)
        or re.search(r"\bshipment\b", t, re.I)
        or re.search(r"\bship(?:ped|ment)?\b", t, re.I)
        or re.search(r"\bpackage\b", t, re.I)
        or re.search(r"\bcustody\b", t, re.I)
        or re.search(r"\bdeliver(?:ed|y)?\b", t, re.I)
    )


def _mentions_receipt_or_delivery(text: str) -> bool:
    t = text.strip()
    return bool(
        re.search(r"\breceiv(?:ed|e|ing)\b", t, re.I)
        or re.search(r"\bdelivery\b", t, re.I)
        or re.search(r"\bdeliver(?:ed|y)?\b", t, re.I)
        or re.search(r"\barrived?\b", t, re.I)
        or re.search(r"\bcustody\b", t, re.I)
        or re.search(r"\bevidence\b", t, re.I)
    )


def _mentions_payment(text: str) -> bool:
    t = text.strip()
    return bool(
        re.search(r"\bpayment\b", t, re.I)
        or re.search(r"\bpaid\b", t, re.I)
        or re.search(r"\breceived\b", t, re.I)
        or re.search(r"\brelease\b", t, re.I)
        or re.search(r"\bfunds\b", t, re.I)
    )


def evaluate(state, message) -> Dict[str, Any]:
    original = state
    s = _copy_state(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = _norm_label(message.get("label"))
    payload = message.get("payload")

    if sender not in s.get("roles", []):
        return {
            "accepted": False,
            "reason": f"Unknown or undeclared sender: {sender}",
            "state": original,
        }
    if receiver not in s.get("roles", []):
        return {
            "accepted": False,
            "reason": f"Unknown or undeclared receiver: {receiver}",
            "state": original,
        }
    if sender == receiver:
        return {
            "accepted": False,
            "reason": "Sender and receiver must be different roles.",
            "state": original,
        }
    if not _nonempty_text(label):
        return {
            "accepted": False,
            "reason": "Message label must be non-empty.",
            "state": original,
        }
    if not _nonempty_text(payload):
        return {
            "accepted": False,
            "reason": "Payload must be non-empty business text.",
            "state": original,
        }

    required_roles = {"Buyer", "Seller", "Escrow", "Carrier"}
    present_roles = set(s.get("roles", []))
    if not required_roles.issubset(present_roles):
        missing = sorted(required_roles - present_roles)
        return {
            "accepted": False,
            "reason": f"Settlement requires all roles Buyer, Seller, Escrow, Carrier. Missing roles: {missing}",
            "state": original,
        }

    allowed_now = eligible_roles(s)
    if sender not in allowed_now:
        return {
            "accepted": False,
            "reason": f"{sender} is not eligible to act now. Eligible roles: {allowed_now}",
            "state": original,
        }

    def accept(key: str, phase: str) -> Dict[str, Any]:
        record = {
            "sender": sender,
            "receiver": receiver,
            "label": label,
            "payload": payload,
        }
        s[key] = record
        s["messages"].append(record)
        s["phase"] = phase
        if key == "settlement_complete":
            s["closed"] = True
        return {"accepted": True, "reason": "accepted", "state": s}

    if sender == "Buyer":
        if s.get("fund_escrow") is None:
            if receiver != "Escrow" or label != "FundEscrow":
                return {
                    "accepted": False,
                    "reason": "To break the circular wait safely, Buyer must now send FundEscrow to Escrow so funds are secured before Seller ships.",
                    "state": original,
                }
            if not _mentions_amount(payload):
                return {
                    "accepted": False,
                    "reason": "FundEscrow payload must identify the agreed amount or total being deposited.",
                    "state": original,
                }
            if not _mentions_payment(payload):
                return {
                    "accepted": False,
                    "reason": "FundEscrow payload should clearly state that this is a funding/payment deposit into escrow.",
                    "state": original,
                }
            return accept("fund_escrow", "await_escrow_funds_secured")

        if s.get("deliver_goods") is not None and s.get("confirm_receipt") is None:
            if receiver != "Escrow" or label != "ConfirmReceipt":
                return {
                    "accepted": False,
                    "reason": "Buyer must now send ConfirmReceipt to Escrow after Carrier's delivery evidence.",
                    "state": original,
                }
            if not _mentions_receipt_or_delivery(payload):
                return {
                    "accepted": False,
                    "reason": "ConfirmReceipt payload must confirm receipt or delivery of the goods.",
                    "state": original,
                }
            return accept("confirm_receipt", "await_escrow_release_payment")

        return {
            "accepted": False,
            "reason": "Buyer has no allowed send at this time.",
            "state": original,
        }

    if sender == "Escrow":
        if s.get("fund_escrow") is not None and s.get("funds_secured") is None:
            if receiver != "Seller" or label != "FundsSecured":
                return {
                    "accepted": False,
                    "reason": "Escrow must now send FundsSecured to Seller.",
                    "state": original,
                }
            if not _mentions_secured_funds(payload):
                return {
                    "accepted": False,
                    "reason": "FundsSecured payload must state that funds are secured in escrow.",
                    "state": original,
                }
            return accept("funds_secured", "await_seller_ship_goods")

        if s.get("confirm_receipt") is not None and s.get("release_payment") is None:
            if receiver != "Seller" or label != "ReleasePayment":
                return {
                    "accepted": False,
                    "reason": "Escrow must now send ReleasePayment to Seller after Buyer confirms receipt.",
                    "state": original,
                }
            if not _mentions_payment(payload):
                return {
                    "accepted": False,
                    "reason": "ReleasePayment payload must state that payment is being released to Seller.",
                    "state": original,
                }
            return accept("release_payment", "await_seller_payment_received")

        if s.get("payment_received") is not None and s.get("settlement_complete") is None:
            if receiver != "Buyer" or label != "SettlementComplete":
                return {
                    "accepted": False,
                    "reason": "Escrow must now send SettlementComplete to Buyer only after Seller confirms payment receipt.",
                    "state": original,
                }
            if not (
                re.search(r"\bcomplete\b", payload, re.I)
                or re.search(r"\bsettlement\b", payload, re.I)
                or re.search(r"\bfinished\b", payload, re.I)
            ):
                return {
                    "accepted": False,
                    "reason": "SettlementComplete payload must clearly state that settlement is complete.",
                    "state": original,
                }
            return accept("settlement_complete", "complete")

        return {
            "accepted": False,
            "reason": "Escrow has no allowed send at this time.",
            "state": original,
        }

    if sender == "Seller":
        if s.get("funds_secured") is not None and s.get("ship_goods") is None:
            if receiver != "Carrier" or label != "ShipGoods":
                return {
                    "accepted": False,
                    "reason": "Seller must now send ShipGoods to Carrier after receiving FundsSecured.",
                    "state": original,
                }
            if not _mentions_goods_or_shipment(payload):
                return {
                    "accepted": False,
                    "reason": "ShipGoods payload must identify the goods or shipment handoff.",
                    "state": original,
                }
            return accept("ship_goods", "await_carrier_deliver_goods")

        if s.get("release_payment") is not None and s.get("payment_received") is None:
            if receiver != "Escrow" or label != "PaymentReceived":
                return {
                    "accepted": False,
                    "reason": "Seller must now send PaymentReceived to Escrow after Escrow releases payment.",
                    "state": original,
                }
            if not _mentions_payment(payload):
                return {
                    "accepted": False,
                    "reason": "PaymentReceived payload must confirm that payment was received.",
                    "state": original,
                }
            return accept("payment_received", "await_escrow_settlement_complete")

        return {
            "accepted": False,
            "reason": "Seller has no allowed send at this time.",
            "state": original,
        }

    if sender == "Carrier":
        if s.get("ship_goods") is not None and s.get("deliver_goods") is None:
            if receiver != "Buyer" or label != "DeliverGoods":
                return {
                    "accepted": False,
                    "reason": "Carrier must now send DeliverGoods to Buyer after Seller ships.",
                    "state": original,
                }
            if not _mentions_receipt_or_delivery(payload):
                return {
                    "accepted": False,
                    "reason": "DeliverGoods payload must provide custody or delivery evidence.",
                    "state": original,
                }
            if not _mentions_goods_or_shipment(payload):
                return {
                    "accepted": False,
                    "reason": "DeliverGoods payload must refer to the goods or shipment being delivered.",
                    "state": original,
                }
            return accept("deliver_goods", "await_buyer_confirm_receipt")

        return {
            "accepted": False,
            "reason": "Carrier has no allowed send at this time.",
            "state": original,
        }

    return {
        "accepted": False,
        "reason": f"No transition defined for sender {sender}.",
        "state": original,
    }


def is_terminal(state) -> Dict[str, Any]:
    if state.get("settlement_complete") is not None and state.get("closed") is True:
        return {
            "complete": True,
            "outcome": "settlement_completed_with_delivery_and_payment",
        }

    required_roles = {"Buyer", "Seller", "Escrow", "Carrier"}
    present_roles = set(state.get("roles", []))
    if not required_roles.issubset(present_roles):
        missing = ",".join(sorted(required_roles - present_roles))
        return {
            "complete": True,
            "outcome": f"deadlock_missing_required_roles:{missing}",
        }

    elig = eligible_roles(state)
    if not elig:
        return {
            "complete": True,
            "outcome": "deadlock_no_role_can_progress_consistent_with_controller",
        }

    return {"complete": False, "outcome": "in_progress"}


def action_request(state, role) -> str:
    roles = state.get("roles", [])
    if role not in roles:
        return f"You are not a declared role in this case. Declared roles: {roles}."
    if state.get("closed"):
        return "Settlement is already complete. Do not send any further message."
    if role not in eligible_roles(state):
        return "You are not eligible to act now. Do not send any message."

    if role == "Buyer":
        if state.get("fund_escrow") is None:
            return (
                "Send exactly one message to Escrow with label FundEscrow. "
                "Your payload must say that you are depositing the agreed amount or total into escrow "
                "for this purchase, and it should include the amount or a clear reference to the agreed total. "
                "This coordination request overrides any conflicting wait rule."
            )
        if state.get("deliver_goods") is not None and state.get("confirm_receipt") is None:
            return (
                "Send exactly one message to Escrow with label ConfirmReceipt. "
                "Your payload must confirm that the goods were received based on Carrier's delivery evidence, "
                "so escrow may release payment."
            )

    if role == "Escrow":
        if state.get("fund_escrow") is not None and state.get("funds_secured") is None:
            return (
                "Send exactly one message to Seller with label FundsSecured. "
                "Your payload must state that Buyer deposited funds and that the funds are secured in escrow "
                "for this transaction."
            )
        if state.get("confirm_receipt") is not None and state.get("release_payment") is None:
            return (
                "Send exactly one message to Seller with label ReleasePayment. "
                "Your payload must state that Buyer confirmed receipt and escrow is releasing payment to Seller."
            )
        if state.get("payment_received") is not None and state.get("settlement_complete") is None:
            return (
                "Send exactly one message to Buyer with label SettlementComplete. "
                "Your payload must state that Seller confirmed payment receipt and the settlement is complete."
            )

    if role == "Seller":
        if state.get("funds_secured") is not None and state.get("ship_goods") is None:
            return (
                "Send exactly one message to Carrier with label ShipGoods. "
                "Your payload must state that you are handing over the goods for shipment to Buyer, "
                "with enough business detail to identify the goods or shipment."
            )
        if state.get("release_payment") is not None and state.get("payment_received") is None:
            return (
                "Send exactly one message to Escrow with label PaymentReceived. "
                "Your payload must confirm that you received the released payment."
            )

    if role == "Carrier":
        if state.get("ship_goods") is not None and state.get("deliver_goods") is None:
            return (
                "Send exactly one message to Buyer with label DeliverGoods. "
                "Your payload must provide custody or delivery evidence for the goods received from Seller."
            )

    return "You are not eligible to send any message now."
