# SUBMIT
import json
from typing import Any, Dict, List

def initial_state(config: dict) -> dict:
    """Initialize the settlement state machine for AgenticPay trade."""
    return {
        "phase": "init",
        "escrow_funded": False,
        "funds_secured_sent": False,
        "goods_shipped": False,
        "goods_delivered": False,
        "confirm_receipt_sent": False,
        "release_payment_sent": False,
        "payment_received_sent": False,
        "settlement_complete_sent": False,
        "complete": False,
        "outcome": "in_progress",
        "max_messages": config.get("max_messages", 100),
        "msg_count": 0
    }

def eligible_roles(state: dict) -> List[str]:
    """Return roles that can legally propose a message now."""
    roles = []
    
    if state["phase"] == "init":
        # Only Buyer can start by funding escrow
        if not state["escrow_funded"]:
            roles.append("Buyer")
    
    elif state["phase"] == "awaiting_funds":
        if state["escrow_funded"] and not state["funds_secured_sent"]:
            roles.append("Escrow")
    
    elif state["phase"] == "awaiting_shipment":
        if state["funds_secured_sent"] and not state["goods_shipped"]:
            roles.append("Seller")
    
    elif state["phase"] == "awaiting_delivery":
        if state["goods_shipped"] and not state["goods_delivered"]:
            roles.append("Carrier")
    
    elif state["phase"] == "awaiting_receipt":
        if state["goods_delivered"] and not state["confirm_receipt_sent"]:
            roles.append("Buyer")
    
    elif state["phase"] == "awaiting_payment":
        if state["confirm_receipt_sent"] and not state["release_payment_sent"]:
            roles.append("Escrow")
    
    elif state["phase"] == "awaiting_confirmation":
        if state["release_payment_sent"] and not state["payment_received_sent"]:
            roles.append("Seller")
    
    elif state["phase"] == "awaiting_completion":
        if state["payment_received_sent"] and not state["settlement_complete_sent"]:
            roles.append("Escrow")
    
    return roles

def evaluate(state: dict, message: dict) -> dict:
    """Evaluate whether a proposed message is accepted."""
    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    
    # Check sender is a valid role
    valid_roles = ["Buyer", "Seller", "Escrow", "Carrier"]
    if sender not in valid_roles:
        return {"accepted": False, "reason": f"Unknown sender role: {sender}", "state": state}
    if receiver not in valid_roles:
        return {"accepted": False, "reason": f"Unknown receiver role: {receiver}", "state": state}
    
    # Check if sender is eligible
    eligible = eligible_roles(state)
    if sender not in eligible:
        return {"accepted": False, "reason": f"Role {sender} is not eligible to send now. Eligible roles: {eligible}", "state": state}
    
    new_state = dict(state)
    new_state["msg_count"] = state["msg_count"] + 1
    
    # Phase: init - Buyer must proactively fund escrow (coordination overrides Buyer's wait rule)
    if state["phase"] == "init":
        if sender == "Buyer" and receiver == "Escrow" and label == "FundEscrow":
            new_state["escrow_funded"] = True
            new_state["phase"] = "awaiting_funds"
            return {"accepted": True, "reason": "Buyer funded escrow", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Buyer -> Escrow FundEscrow, got {sender} -> {receiver} {label}", "state": state}
    
    # Phase: awaiting_funds - Escrow confirms funds secured to Seller
    elif state["phase"] == "awaiting_funds":
        if sender == "Escrow" and receiver == "Seller" and label == "FundsSecured":
            new_state["funds_secured_sent"] = True
            new_state["phase"] = "awaiting_shipment"
            return {"accepted": True, "reason": "Escrow confirmed funds secured", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow -> Seller FundsSecured, got {sender} -> {receiver} {label}", "state": state}
    
    # Phase: awaiting_shipment - Seller ships goods to Carrier
    elif state["phase"] == "awaiting_shipment":
        if sender == "Seller" and receiver == "Carrier" and label == "ShipGoods":
            new_state["goods_shipped"] = True
            new_state["phase"] = "awaiting_delivery"
            return {"accepted": True, "reason": "Seller shipped goods", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Seller -> Carrier ShipGoods, got {sender} -> {receiver} {label}", "state": state}
    
    # Phase: awaiting_delivery - Carrier delivers goods to Buyer
    elif state["phase"] == "awaiting_delivery":
        if sender == "Carrier" and receiver == "Buyer" and label == "DeliverGoods":
            new_state["goods_delivered"] = True
            new_state["phase"] = "awaiting_receipt"
            return {"accepted": True, "reason": "Carrier delivered goods", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Carrier -> Buyer DeliverGoods, got {sender} -> {receiver} {label}", "state": state}
    
    # Phase: awaiting_receipt - Buyer confirms receipt to Escrow
    elif state["phase"] == "awaiting_receipt":
        if sender == "Buyer" and receiver == "Escrow" and label == "ConfirmReceipt":
            new_state["confirm_receipt_sent"] = True
            new_state["phase"] = "awaiting_payment"
            return {"accepted": True, "reason": "Buyer confirmed receipt", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Buyer -> Escrow ConfirmReceipt, got {sender} -> {receiver} {label}", "state": state}
    
    # Phase: awaiting_payment - Escrow releases payment to Seller
    elif state["phase"] == "awaiting_payment":
        if sender == "Escrow" and receiver == "Seller" and label == "ReleasePayment":
            new_state["release_payment_sent"] = True
            new_state["phase"] = "awaiting_confirmation"
            return {"accepted": True, "reason": "Escrow released payment", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow -> Seller ReleasePayment, got {sender} -> {receiver} {label}", "state": state}
    
    # Phase: awaiting_confirmation - Seller confirms payment received to Escrow
    elif state["phase"] == "awaiting_confirmation":
        if sender == "Seller" and receiver == "Escrow" and label == "PaymentReceived":
            new_state["payment_received_sent"] = True
            new_state["phase"] = "awaiting_completion"
            return {"accepted": True, "reason": "Seller confirmed payment received", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Seller -> Escrow PaymentReceived, got {sender} -> {receiver} {label}", "state": state}
    
    # Phase: awaiting_completion - Escrow sends SettlementComplete to Buyer
    elif state["phase"] == "awaiting_completion":
        if sender == "Escrow" and receiver == "Buyer" and label == "SettlementComplete":
            new_state["settlement_complete_sent"] = True
            new_state["complete"] = True
            new_state["outcome"] = "settled"
            return {"accepted": True, "reason": "Settlement complete", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow -> Buyer SettlementComplete, got {sender} -> {receiver} {label}", "state": state}
    
    return {"accepted": False, "reason": f"Unknown phase {state['phase']}", "state": state}

def is_terminal(state: dict) -> dict:
    """Check if the settlement is complete."""
    if state["complete"]:
        return {"complete": True, "outcome": state["outcome"]}
    
    if state["msg_count"] >= state["max_messages"]:
        return {"complete": True, "outcome": "max_messages_exceeded"}
    
    return {"complete": False, "outcome": "in_progress"}

def action_request(state: dict, role: str) -> str:
    """Tell the role what they should do now."""
    if state["phase"] == "init" and role == "Buyer":
        return (
            "Send 'FundEscrow' to Escrow with the agreed payment amount. "
            "This is safe because Escrow holds your funds until you confirm goods received. "
            "You must fund escrow proactively to start the settlement process. "
            "The Escrow will not release payment to Seller until you confirm delivery."
        )
    
    elif state["phase"] == "awaiting_funds" and role == "Escrow":
        return (
            "Send 'FundsSecured' to Seller confirming the Buyer has deposited funds. "
            "This authorizes the Seller to ship the goods."
        )
    
    elif state["phase"] == "awaiting_shipment" and role == "Seller":
        return (
            "Send 'ShipGoods' to Carrier. Escrow has confirmed funds are secured, "
            "so it is safe to release the goods for transport."
        )
    
    elif state["phase"] == "awaiting_delivery" and role == "Carrier":
        return (
            "Send 'DeliverGoods' to Buyer confirming delivery of the goods."
        )
    
    elif state["phase"] == "awaiting_receipt" and role == "Buyer":
        return (
            "Send 'ConfirmReceipt' to Escrow since Carrier has delivered the goods. "
            "This authorizes Escrow to release payment to Seller."
        )
    
    elif state["phase"] == "awaiting_payment" and role == "Escrow":
        return (
            "Send 'ReleasePayment' to Seller. Buyer has confirmed receipt of goods."
        )
    
    elif state["phase"] == "awaiting_confirmation" and role == "Seller":
        return (
            "Send 'PaymentReceived' to Escrow to confirm receipt of the released payment. "
            "This allows Escrow to send the completion notice to Buyer."
        )
    
    elif state["phase"] == "awaiting_completion" and role == "Escrow":
        return (
            "Send 'SettlementComplete' to Buyer to notify that settlement is fully complete "
            "and Seller has received payment."
        )
    
    return "WAIT"
