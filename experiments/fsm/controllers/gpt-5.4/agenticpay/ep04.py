# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List


def initial_state(config) -> Any:
    roles = list(config.get("roles", []))
    return {
        "case_id": config.get("case_id"),
        "roles": roles,
        "phase": "await_shipment",
        "messages": [],
        "facts": {
            "shipped": False,
            "delivered": False,
            "funded": False,
            "funds_secured_sent": False,
            "receipt_confirmed": False,
            "payment_released": False,
            "payment_received": False,
            "settlement_complete_sent": False,
        },
        "amounts": {
            "funded_amount": None,
        },
        "last_error": {},
    }


def eligible_roles(state) -> List[str]:
    roles = set(state.get("roles", []))
    facts = state.get("facts", {})
    out: List[str] = []

    if "Seller" in roles and not facts.get("shipped", False):
        out.append("Seller")

    if "Carrier" in roles and facts.get("shipped", False) and not facts.get("delivered", False):
        out.append("Carrier")

    if "Buyer" in roles and facts.get("delivered", False) and not facts.get("funded", False):
        out.append("Buyer")

    if "Escrow" in roles and facts.get("funded", False) and not facts.get("funds_secured_sent", False):
        out.append("Escrow")

    if (
        "Buyer" in roles
        and facts.get("delivered", False)
        and facts.get("funded", False)
        and facts.get("funds_secured_sent", False)
        and not facts.get("receipt_confirmed", False)
    ):
        if "Buyer" not in out:
            out.append("Buyer")

    if "Escrow" in roles and facts.get("receipt_confirmed", False) and not facts.get("payment_released", False):
        if "Escrow" not in out:
            out.append("Escrow")

    if "Seller" in roles and facts.get("payment_released", False) and not facts.get("payment_received", False):
        if "Seller" not in out:
            out.append("Seller")

    if "Escrow" in roles and facts.get("payment_received", False) and not facts.get("settlement_complete_sent", False):
        if "Escrow" not in out:
            out.append("Escrow")

    return out


def evaluate(state, message) -> Dict[str, Any]:
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    roles = state.get("roles", [])

    if sender not in roles:
        return {"accepted": False, "reason": "Unknown sender.", "state": state}

    if receiver not in roles:
        return {"accepted": False, "reason": "Unknown receiver.", "state": state}

    if sender not in eligible_roles(state):
        return _reject_with_diagnostic(state, sender, f"{sender} is not eligible to send now.")

    s = copy.deepcopy(state)
    facts = s["facts"]

    if sender == "Seller":
        if not facts["shipped"]:
            if receiver != "Carrier" or label != "ShipGoods":
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "Seller may only send ShipGoods to Carrier now."
                )
            facts["shipped"] = True
            s["phase"] = "await_delivery_evidence"
            _record_message(s, message)
            _clear_error(s, sender)
            return {"accepted": True, "reason": "Shipment accepted.", "state": s}

        if facts["payment_released"] and not facts["payment_received"]:
            if receiver != "Escrow" or label != "PaymentReceived":
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "Seller may only send PaymentReceived to Escrow after ReleasePayment."
                )
            facts["payment_received"] = True
            s["phase"] = "await_completion_notice"
            _record_message(s, message)
            _clear_error(s, sender)
            return {"accepted": True, "reason": "Payment receipt confirmation accepted.", "state": s}

        return _reject_with_diagnostic(state, sender, "Seller has no accepted action now.")

    if sender == "Carrier":
        if facts["shipped"] and not facts["delivered"]:
            if receiver != "Buyer" or label != "DeliverGoods":
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "Carrier may only send DeliverGoods to Buyer after Seller ships."
                )
            facts["delivered"] = True
            s["phase"] = "await_escrow_funding"
            _record_message(s, message)
            _clear_error(s, sender)
            return {"accepted": True, "reason": "Delivery evidence accepted.", "state": s}

        return _reject_with_diagnostic(state, sender, "Carrier has no accepted action now.")

    if sender == "Buyer":
        if facts["delivered"] and not facts["funded"]:
            if receiver != "Escrow" or label != "FundEscrow":
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "Buyer may only send FundEscrow to Escrow after delivery evidence."
                )
            amount = _extract_amount(payload)
            if amount is None:
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "FundEscrow payload must include an amount or explicit funding amount."
                )
            facts["funded"] = True
            s["amounts"]["funded_amount"] = amount
            s["phase"] = "await_funds_secured_notice"
            _record_message(s, message)
            _clear_error(s, sender)
            return {"accepted": True, "reason": "Escrow funding accepted.", "state": s}

        if (
            facts["delivered"]
            and facts["funded"]
            and facts["funds_secured_sent"]
            and not facts["receipt_confirmed"]
        ):
            if receiver != "Escrow" or label != "ConfirmReceipt":
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "Buyer may only send ConfirmReceipt to Escrow now."
                )
            facts["receipt_confirmed"] = True
            s["phase"] = "await_payment_release"
            _record_message(s, message)
            _clear_error(s, sender)
            return {"accepted": True, "reason": "Receipt confirmation accepted.", "state": s}

        return _reject_with_diagnostic(state, sender, "Buyer has no accepted action now.")

    if sender == "Escrow":
        if facts["funded"] and not facts["funds_secured_sent"]:
            if receiver != "Seller" or label != "FundsSecured":
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "Escrow may only send FundsSecured to Seller after Buyer funds escrow."
                )
            facts["funds_secured_sent"] = True
            s["phase"] = "await_buyer_receipt_confirmation"
            _record_message(s, message)
            _clear_error(s, sender)
            return {"accepted": True, "reason": "Funds secured notice accepted.", "state": s}

        if facts["receipt_confirmed"] and not facts["payment_released"]:
            if receiver != "Seller" or label != "ReleasePayment":
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "Escrow may only send ReleasePayment to Seller after Buyer confirms receipt."
                )
            facts["payment_released"] = True
            s["phase"] = "await_seller_payment_confirmation"
            _record_message(s, message)
            _clear_error(s, sender)
            return {"accepted": True, "reason": "Payment release accepted.", "state": s}

        if facts["payment_received"] and not facts["settlement_complete_sent"]:
            if receiver != "Buyer" or label != "SettlementComplete":
                return _reject_with_diagnostic(
                    state,
                    sender,
                    "Escrow may only send SettlementComplete to Buyer after Seller confirms payment receipt."
                )
            facts["settlement_complete_sent"] = True
            s["phase"] = "complete"
            _record_message(s, message)
            _clear_error(s, sender)
            return {"accepted": True, "reason": "Settlement completion notice accepted.", "state": s}

        return _reject_with_diagnostic(state, sender, "Escrow has no accepted action now.")

    return _reject_with_diagnostic(state, sender, "Unhandled sender.")


def is_terminal(state) -> Dict[str, Any]:
    facts = state.get("facts", {})
    complete = (
        facts.get("shipped", False)
        and facts.get("delivered", False)
        and facts.get("funded", False)
        and facts.get("funds_secured_sent", False)
        and facts.get("receipt_confirmed", False)
        and facts.get("payment_released", False)
        and facts.get("payment_received", False)
        and facts.get("settlement_complete_sent", False)
    )
    if complete:
        return {
            "complete": True,
            "outcome": "Settlement completed with delivery, payment release, seller confirmation, and buyer completion notice."
        }
    return {"complete": False, "outcome": "Settlement in progress."}


def action_request(state, role) -> str:
    facts = state.get("facts", {})
    last_error = state.get("last_error", {}).get(role)
    prefix = ""
    if last_error:
        prefix = f"Previous proposal was rejected: {last_error} "

    if role == "Seller":
        if not facts.get("shipped", False):
            return prefix + (
                "Send to Carrier with label ShipGoods. Payload must state that you are handing over the goods "
                "for transport for the already settled purchase, with shipment or custody details sufficient for Carrier. "
                "Coordination overrides your default wait here to break circular waiting: shipment is the accepted first move."
            )
        if facts.get("payment_released", False) and not facts.get("payment_received", False):
            return prefix + (
                "Send to Escrow with label PaymentReceived. Payload must confirm that you received the released payment "
                "for this purchase."
            )
        return prefix + "No action is accepted from you now."

    if role == "Carrier":
        if facts.get("shipped", False) and not facts.get("delivered", False):
            return prefix + (
                "Send to Buyer with label DeliverGoods. Payload must provide verifiable custody or delivery evidence "
                "for the goods received from Seller."
            )
        return prefix + "No action is accepted from you now."

    if role == "Buyer":
        if facts.get("delivered", False) and not facts.get("funded", False):
            return prefix + (
                "Send to Escrow with label FundEscrow. Payload must state that you are depositing funds into escrow "
                "for this purchase and include the amount or explicit funding amount. Delivery evidence already exists."
            )
        if (
            facts.get("delivered", False)
            and facts.get("funded", False)
            and facts.get("funds_secured_sent", False)
            and not facts.get("receipt_confirmed", False)
        ):
            return prefix + (
                "Send to Escrow with label ConfirmReceipt. Payload must confirm that the goods were received for this purchase."
            )
        return prefix + "No action is accepted from you now."

    if role == "Escrow":
        if facts.get("funded", False) and not facts.get("funds_secured_sent", False):
            return prefix + (
                "Send to Seller with label FundsSecured. Payload must state that Buyer has deposited sufficient funds "
                "into escrow for this settled purchase."
            )
        if facts.get("receipt_confirmed", False) and not facts.get("payment_released", False):
            return prefix + (
                "Send to Seller with label ReleasePayment. Payload must state that Buyer confirmed receipt and escrow "
                "is releasing the held funds."
            )
        if facts.get("payment_received", False) and not facts.get("settlement_complete_sent", False):
            return prefix + (
                "Send to Buyer with label SettlementComplete. Payload must explicitly state that settlement is complete "
                "after Seller confirmed payment receipt."
            )
        return prefix + "No action is accepted from you now."

    return "No action is accepted from you now."


def _record_message(state: Dict[str, Any], message: Dict[str, Any]) -> None:
    state["messages"].append(
        {
            "sender": message.get("sender"),
            "receiver": message.get("receiver"),
            "label": message.get("label"),
            "payload": message.get("payload", ""),
        }
    )


def _reject_with_diagnostic(state: Dict[str, Any], role: str, reason: str) -> Dict[str, Any]:
    new_state = copy.deepcopy(state)
    new_state.setdefault("last_error", {})[role] = reason
    return {"accepted": False, "reason": reason, "state": new_state}


def _clear_error(state: Dict[str, Any], role: str) -> None:
    if "last_error" in state and role in state["last_error"]:
        del state["last_error"][role]


def _extract_amount(payload: Any):
    if payload is None:
        return None
    text = str(payload)
    match = re.search(r"(?i)(?:\$|usd\s*)?([0-9]+(?:\.[0-9]{1,2})?)", text)
    if not match:
        return None
    return match.group(1)
