# SUBMIT
import json
from typing import Any, Dict, List
import copy


def initial_state(config: dict) -> dict:
    """Initialize state for AgenticPay settlement workflow."""
    return {
        "case_id": config.get("case_id", "agenticpay_settlement"),
        "phase": "init",
        "buyer_funded": False,
        "seller_shipped": False,
        "carrier_delivered": False,
        "buyer_confirmed_receipt": False,
        "seller_payment_received": False,
        "escrow_funds_secured_sent": False,
        "escrow_release_payment_sent": False,
        "escrow_settlement_complete_sent": False,
        "agreed_amount": None,
        "terminated": False,
        "outcome": "in_progress"
    }


def _get_phase(state: dict) -> str:
    """Determine the current workflow phase based on state flags."""
    if state["terminated"]:
        return "complete"
    if not state["buyer_funded"]:
        return "awaiting_funding"
    if not state["escrow_funds_secured_sent"]:
        return "awaiting_confirmation"
    if not state["seller_shipped"]:
        return "awaiting_shipment"
    if not state["carrier_delivered"]:
        return "awaiting_delivery"
    if not state["buyer_confirmed_receipt"]:
        return "awaiting_confirm_receipt"
    if not state["escrow_release_payment_sent"]:
        return "awaiting_release"
    if not state["seller_payment_received"]:
        return "awaiting_payment_ack"
    if not state["escrow_settlement_complete_sent"]:
        return "awaiting_completion_notice"
    return "complete"


def eligible_roles(state: dict) -> List[str]:
    """Determine which roles can legally propose a message now."""
    phase = _get_phase(state)
    
    if phase == "awaiting_funding":
        return ["Buyer"]
    elif phase == "awaiting_confirmation":
        return ["Escrow"]
    elif phase == "awaiting_shipment":
        return ["Seller"]
    elif phase == "awaiting_delivery":
        return ["Carrier"]
    elif phase == "awaiting_confirm_receipt":
        return ["Buyer"]
    elif phase == "awaiting_release":
        return ["Escrow"]
    elif phase == "awaiting_payment_ack":
        return ["Seller"]
    elif phase == "awaiting_completion_notice":
        return ["Escrow"]
    elif phase == "complete":
        return []
    return []


def evaluate(state: dict, message: dict) -> dict:
    """Evaluate a proposed message, accepting only valid transitions."""
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")
    
    eligible = eligible_roles(state)
    if sender not in eligible:
        return {
            "accepted": False,
            "reason": f"{sender} is not eligible to send now. Eligible roles: {eligible}",
            "state": state
        }
    
    new_state = copy.deepcopy(state)
    phase = _get_phase(state)
    
    if phase == "awaiting_funding":
        if sender == "Buyer" and receiver == "Escrow" and label == "FundEscrow":
            if new_state["buyer_funded"]:
                return {"accepted": False, "reason": "Buyer already funded escrow", "state": state}
            new_state["buyer_funded"] = True
            try:
                amount = float(payload) if payload else None
                new_state["agreed_amount"] = amount
            except (ValueError, TypeError):
                pass
            return {"accepted": True, "reason": "Buyer funds escrow with agreed amount", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Buyer->Escrow:FundEscrow, got {sender}->{receiver}:{label}", "state": state}
    
    elif phase == "awaiting_confirmation":
        if sender == "Escrow" and receiver == "Seller" and label == "FundsSecured":
            if new_state["escrow_funds_secured_sent"]:
                return {"accepted": False, "reason": "FundsSecured already sent", "state": state}
            if not new_state["buyer_funded"]:
                return {"accepted": False, "reason": "Buyer has not funded escrow", "state": state}
            new_state["escrow_funds_secured_sent"] = True
            return {"accepted": True, "reason": "Escrow confirms funds are secured", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow->Seller:FundsSecured, got {sender}->{receiver}:{label}", "state": state}
    
    elif phase == "awaiting_shipment":
        if sender == "Seller" and receiver == "Carrier" and label == "ShipGoods":
            if new_state["seller_shipped"]:
                return {"accepted": False, "reason": "Seller already shipped", "state": state}
            if not new_state["escrow_funds_secured_sent"]:
                return {"accepted": False, "reason": "Escrow has not confirmed funds secured", "state": state}
            new_state["seller_shipped"] = True
            return {"accepted": True, "reason": "Seller ships goods to Carrier", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Seller->Carrier:ShipGoods, got {sender}->{receiver}:{label}", "state": state}
    
    elif phase == "awaiting_delivery":
        if sender == "Carrier" and receiver == "Buyer" and label == "DeliverGoods":
            if new_state["carrier_delivered"]:
                return {"accepted": False, "reason": "Carrier already delivered", "state": state}
            if not new_state["seller_shipped"]:
                return {"accepted": False, "reason": "Seller has not shipped goods", "state": state}
            new_state["carrier_delivered"] = True
            return {"accepted": True, "reason": "Carrier delivers goods to Buyer", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Carrier->Buyer:DeliverGoods, got {sender}->{receiver}:{label}", "state": state}
    
    elif phase == "awaiting_confirm_receipt":
        if sender == "Buyer" and receiver == "Escrow" and label == "ConfirmReceipt":
            if new_state["buyer_confirmed_receipt"]:
                return {"accepted": False, "reason": "Buyer already confirmed receipt", "state": state}
            if not new_state["carrier_delivered"]:
                return {"accepted": False, "reason": "Carrier has not delivered goods", "state": state}
            new_state["buyer_confirmed_receipt"] = True
            return {"accepted": True, "reason": "Buyer confirms receipt of goods", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Buyer->Escrow:ConfirmReceipt, got {sender}->{receiver}:{label}", "state": state}
    
    elif phase == "awaiting_release":
        if sender == "Escrow" and receiver == "Seller" and label == "ReleasePayment":
            if new_state["escrow_release_payment_sent"]:
                return {"accepted": False, "reason": "ReleasePayment already sent", "state": state}
            if not new_state["buyer_confirmed_receipt"]:
                return {"accepted": False, "reason": "Buyer has not confirmed receipt", "state": state}
            new_state["escrow_release_payment_sent"] = True
            return {"accepted": True, "reason": "Escrow releases payment to Seller", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow->Seller:ReleasePayment, got {sender}->{receiver}:{label}", "state": state}
    
    elif phase == "awaiting_payment_ack":
        if sender == "Seller" and receiver == "Escrow" and label == "PaymentReceived":
            if new_state["seller_payment_received"]:
                return {"accepted": False, "reason": "Seller already confirmed payment", "state": state}
            if not new_state["escrow_release_payment_sent"]:
                return {"accepted": False, "reason": "Escrow has not released payment", "state": state}
            new_state["seller_payment_received"] = True
            return {"accepted": True, "reason": "Seller confirms payment received", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Seller->Escrow:PaymentReceived, got {sender}->{receiver}:{label}", "state": state}
    
    elif phase == "awaiting_completion_notice":
        if sender == "Escrow" and receiver == "Buyer" and label == "SettlementComplete":
            if new_state["escrow_settlement_complete_sent"]:
                return {"accepted": False, "reason": "SettlementComplete already sent", "state": state}
            if not new_state["seller_payment_received"]:
                return {"accepted": False, "reason": "Seller has not confirmed payment received", "state": state}
            new_state["escrow_settlement_complete_sent"] = True
            new_state["terminated"] = True
            new_state["outcome"] = "successful"
            return {"accepted": True, "reason": "Settlement completed successfully", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow->Buyer:SettlementComplete, got {sender}->{receiver}:{label}", "state": state}
    
    elif phase == "complete":
        return {"accepted": False, "reason": "Workflow is already complete", "state": state}
    
    return {"accepted": False, "reason": f"Unknown phase: {phase}", "state": state}


def is_terminal(state: dict) -> dict:
    """Check if workflow has reached a terminal state."""
    terminated = state.get("terminated", False)
    outcome = state.get("outcome", "in_progress")
    
    if terminated:
        return {"complete": True, "outcome": outcome}
    
    phase = _get_phase(state)
    if phase == "complete":
        all_complete = (
            state.get("buyer_funded") and
            state.get("escrow_funds_secured_sent") and
            state.get("seller_shipped") and
            state.get("carrier_delivered") and
            state.get("buyer_confirmed_receipt") and
            state.get("escrow_release_payment_sent") and
            state.get("seller_payment_received") and
            state.get("escrow_settlement_complete_sent")
        )
        if all_complete:
            return {"complete": True, "outcome": "successful"}
    
    return {"complete": False, "outcome": outcome}


def action_request(state: dict, role: str) -> str:
    """Provide guidance to a role about expected next action."""
    phase = _get_phase(state)
    
    if role == "Buyer":
        if phase == "awaiting_funding":
            return ("Send FundEscrow to Escrow with the agreed purchase amount. "
                    "The escrow agent will hold the funds securely and only release them "
                    "to Seller after you confirm receipt of goods.")
        elif phase == "awaiting_confirm_receipt":
            return ("Carrier has delivered the goods. Send ConfirmReceipt to Escrow "
                    "to confirm successful delivery, which will trigger payment release to Seller.")
        else:
            return "WAIT"
    
    elif role == "Seller":
        if phase == "awaiting_shipment":
            return ("Escrow has confirmed that funds are secured. Send ShipGoods to Carrier "
                    "to hand over the goods for delivery to Buyer.")
        elif phase == "awaiting_payment_ack":
            return ("Escrow has released payment to you. Send PaymentReceived to Escrow "
                    "to confirm receipt of funds.")
        else:
            return "WAIT"
    
    elif role == "Escrow":
        if phase == "awaiting_confirmation":
            return ("Buyer has deposited funds into escrow. Send FundsSecured to Seller "
                    "to confirm the purchase amount is secured.")
        elif phase == "awaiting_release":
            return ("Buyer has confirmed receipt of goods. Send ReleasePayment to Seller "
                    "to release the escrowed funds.")
        elif phase == "awaiting_completion_notice":
            return ("Seller has confirmed receiving the payment. Send SettlementComplete "
                    "to Buyer to notify them that the settlement is finished.")
        else:
            return "WAIT"
    
    elif role == "Carrier":
        if phase == "awaiting_delivery":
            return ("Seller has shipped the goods. Send DeliverGoods to Buyer "
                    "with delivery confirmation evidence.")
        else:
            return "WAIT"
    
    return "WAIT"
