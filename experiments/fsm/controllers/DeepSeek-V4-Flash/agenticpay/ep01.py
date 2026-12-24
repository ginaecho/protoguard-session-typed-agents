# SUBMIT
import json
import copy
from typing import Any, Dict, List, Optional

def initial_state(config: dict) -> dict:
    """Initialize the settlement state."""
    return {
        "phase": "await_evidence",
        "funds_deposited": False,
        "funds_secured_sent": False,
        "goods_shipped": False,
        "goods_delivered": False,
        "receipt_confirmed": False,
        "payment_released": False,
        "payment_received_ack": False,
        "settlement_complete_sent": False,
        "terminated": False,
        "outcome": "in_progress",
        "consecutive_rejections": 0,
        "total_messages": 0,
        "max_messages": config.get("max_messages", 100),
        "roles": config.get("roles", ["Buyer", "Seller", "Escrow", "Carrier"]),
        "case_id": config.get("case_id", "agenticpay_settlement"),
    }

def eligible_roles(state: dict) -> list:
    """Determine which roles can legally propose a message now."""
    if state.get("terminated", False):
        return []
    if state.get("total_messages", 0) >= state.get("max_messages", 100):
        return []
    
    eligible = []
    for role in state["roles"]:
        # Check if this role has any valid action in current state
        if _has_valid_action(state, role):
            eligible.append(role)
    
    # If no role has a valid action, allow all non-blocked roles to try
    if not eligible:
        for role in state["roles"]:
            if not _is_role_blocked(state, role):
                eligible.append(role)
    
    return eligible

def _has_valid_action(state: dict, role: str) -> bool:
    """Check if role has a valid action based on current state."""
    phase = state.get("phase", "await_evidence")
    
    if role == "Buyer":
        # Can send FundEscrow after goods delivered
        if state.get("goods_delivered", False) and not state.get("funds_deposited", False):
            return True
        # Can send ConfirmReceipt after goods delivered and funds deposited
        if state.get("funds_deposited", False) and not state.get("receipt_confirmed", False):
            return True
        # Can fund escrow early if in initial phase
        if phase == "await_evidence" and not state.get("funds_deposited", False):
            return True
        return False
    
    elif role == "Seller":
        # Can ship after funds secured
        if state.get("funds_secured_sent", False) and not state.get("goods_shipped", False):
            return True
        # Can acknowledge payment after payment released
        if state.get("payment_released", False) and not state.get("payment_received_ack", False):
            return True
        return False
    
    elif role == "Escrow":
        # Can send FundsSecured after funds deposited
        if state.get("funds_deposited", False) and not state.get("funds_secured_sent", False):
            return True
        # Can release payment after receipt confirmed
        if state.get("receipt_confirmed", False) and not state.get("payment_released", False):
            return True
        # Can send settlement complete after payment received
        if state.get("payment_received_ack", False) and not state.get("settlement_complete_sent", False):
            return True
        return False
    
    elif role == "Carrier":
        # Can deliver after goods shipped
        if state.get("goods_shipped", False) and not state.get("goods_delivered", False):
            return True
        return False
    
    return False

def _is_role_blocked(state: dict, role: str) -> bool:
    """Check if role is blocked due to missing preconditions."""
    # Roles are never permanently blocked, they can always send WAIT
    return False

def evaluate(state: dict, message: dict) -> dict:
    """Evaluate a proposed message and update state if accepted."""
    result = {
        "accepted": False,
        "reason": "Invalid message format",
        "state": copy.deepcopy(state)
    }
    
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")
    
    # Validate basic message structure
    if not sender or not receiver or not label:
        result["reason"] = "Missing sender, receiver, or label"
        return result
    
    if sender not in state.get("roles", []):
        result["reason"] = f"Unknown sender: {sender}"
        return result
    
    if receiver not in state.get("roles", []):
        result["reason"] = f"Unknown receiver: {receiver}"
        return result
    
    new_state = copy.deepcopy(state)
    new_state["total_messages"] = new_state.get("total_messages", 0) + 1
    
    # Handle Buyer actions
    if sender == "Buyer" and receiver == "Escrow" and label == "FundEscrow":
        if not state.get("funds_deposited", False):
            new_state["funds_deposited"] = True
            new_state["phase"] = "funds_deposited"
            new_state["consecutive_rejections"] = 0
            result["accepted"] = True
            result["reason"] = "Funds deposited into escrow"
    
    elif sender == "Buyer" and receiver == "Escrow" and label == "ConfirmReceipt":
        if state.get("funds_deposited", False) and not state.get("receipt_confirmed", False):
            if state.get("goods_delivered", False):
                new_state["receipt_confirmed"] = True
                new_state["phase"] = "receipt_confirmed"
                new_state["consecutive_rejections"] = 0
                result["accepted"] = True
                result["reason"] = "Receipt confirmed"
    
    # Handle Escrow actions
    elif sender == "Escrow" and receiver == "Seller" and label == "FundsSecured":
        if state.get("funds_deposited", False) and not state.get("funds_secured_sent", False):
            new_state["funds_secured_sent"] = True
            new_state["phase"] = "funds_secured"
            new_state["consecutive_rejections"] = 0
            result["accepted"] = True
            result["reason"] = "Funds secured notification sent"
    
    elif sender == "Escrow" and receiver == "Seller" and label == "ReleasePayment":
        if state.get("receipt_confirmed", False) and not state.get("payment_released", False):
            new_state["payment_released"] = True
            new_state["phase"] = "payment_released"
            new_state["consecutive_rejections"] = 0
            result["accepted"] = True
            result["reason"] = "Payment released to Seller"
    
    elif sender == "Escrow" and receiver == "Buyer" and label == "SettlementComplete":
        if state.get("payment_received_ack", False) and not state.get("settlement_complete_sent", False):
            new_state["settlement_complete_sent"] = True
            new_state["phase"] = "complete"
            new_state["terminated"] = True
            new_state["outcome"] = "success"
            new_state["consecutive_rejections"] = 0
            result["accepted"] = True
            result["reason"] = "Settlement complete"
    
    # Handle Seller actions
    elif sender == "Seller" and receiver == "Carrier" and label == "ShipGoods":
        if state.get("funds_secured_sent", False) and not state.get("goods_shipped", False):
            new_state["goods_shipped"] = True
            new_state["phase"] = "goods_shipped"
            new_state["consecutive_rejections"] = 0
            result["accepted"] = True
            result["reason"] = "Goods shipped via Carrier"
    
    elif sender == "Seller" and receiver == "Escrow" and label == "PaymentReceived":
        if state.get("payment_released", False) and not state.get("payment_received_ack", False):
            new_state["payment_received_ack"] = True
            new_state["phase"] = "payment_received_ack"
            new_state["consecutive_rejections"] = 0
            result["accepted"] = True
            result["reason"] = "Seller confirmed payment received"
    
    # Handle Carrier actions
    elif sender == "Carrier" and receiver == "Buyer" and label == "DeliverGoods":
        if state.get("goods_shipped", False) and not state.get("goods_delivered", False):
            new_state["goods_delivered"] = True
            new_state["phase"] = "goods_delivered"
            new_state["consecutive_rejections"] = 0
            result["accepted"] = True
            result["reason"] = "Goods delivered to Buyer"
    
    # Reject invalid messages
    if not result["accepted"]:
        new_state["consecutive_rejections"] = state.get("consecutive_rejections", 0) + 1
        result["state"] = new_state  # Return updated state with rejection count
        result["reason"] = f"Cannot accept {label} from {sender} to {receiver} in current phase '{state.get('phase', 'unknown')}'. Check preconditions."
        return result
    
    return result

def is_terminal(state: dict) -> dict:
    """Check if the settlement is complete or deadlocked."""
    # Successful termination
    if state.get("terminated", False):
        return {"complete": True, "outcome": state.get("outcome", "success")}
    
    # Max messages exceeded
    if state.get("total_messages", 0) >= state.get("max_messages", 100):
        return {"complete": True, "outcome": "max_messages_exceeded"}
    
    # Detect deadlock: too many consecutive rejections
    if state.get("consecutive_rejections", 0) > 16:  # More than 2 * number_of_roles
        return {"complete": True, "outcome": "deadlock_consecutive_rejections"}
    
    # Check if all roles are WAITing in a cycle
    phase = state.get("phase", "await_evidence")
    
    # If stuck in early phase with no progress
    if phase == "await_evidence" and state.get("total_messages", 0) > 8:
        return {"complete": True, "outcome": "deadlock_stuck"}
    
    return {"complete": False, "outcome": "in_progress"}

def action_request(state: dict, role: str) -> str:
    """Provide coordination guidance for a specific role."""
    phase = state.get("phase", "await_evidence")
    
    if role == "Buyer":
        if not state.get("funds_deposited", False):
            if state.get("goods_delivered", False):
                return "Send 'FundEscrow' to Escrow with the agreed amount. Goods have been delivered - it's now safe to commit your funds."
            else:
                return "Send 'FundEscrow' to Escrow with the agreed amount to commit your funds. Currently waiting for Carrier 'DeliverGoods' evidence - you may fund now if you trust the established process."
        if state.get("funds_deposited", False) and state.get("goods_delivered", False) and not state.get("receipt_confirmed", False):
            return "Send 'ConfirmReceipt' to Escrow to confirm goods received, triggering payment release to Seller."
        return "Wait for Carrier 'DeliverGoods' before confirming receipt."
    
    elif role == "Seller":
        if state.get("funds_secured_sent", False) and not state.get("goods_shipped", False):
            return "Send 'ShipGoods' to Carrier to hand over the goods for delivery. Funds have been secured by Escrow."
        if state.get("payment_released", False) and not state.get("payment_received_ack", False):
            return "Send 'PaymentReceived' to Escrow to confirm you received the payment, so Escrow can send SettlementComplete to Buyer."
        return "Wait for Escrow 'FundsSecured' before shipping goods."
    
    elif role == "Escrow":
        if state.get("funds_deposited", False) and not state.get("funds_secured_sent", False):
            return "Send 'FundsSecured' to Seller to confirm Buyer's funds are deposited and secured."
        if state.get("receipt_confirmed", False) and not state.get("payment_released", False):
            return "Send 'ReleasePayment' to Seller to release the funds now that Buyer confirmed receipt."
        if state.get("payment_received_ack", False) and not state.get("settlement_complete_sent", False):
            return "Send 'SettlementComplete' to Buyer to finalize the settlement."
        if not state.get("funds_deposited", False):
            return "Wait for Buyer 'FundEscrow' before proceeding."
        if not state.get("receipt_confirmed", False):
            return "Wait for Buyer 'ConfirmReceipt' before releasing payment."
        return "Wait for Seller 'PaymentReceived' before sending SettlementComplete."
    
    elif role == "Carrier":
        if state.get("goods_shipped", False) and not state.get("goods_delivered", False):
            return "Send 'DeliverGoods' to Buyer with delivery evidence to prove goods were transported."
        return "Wait for Seller 'ShipGoods' before providing delivery evidence."
    
    return "Wait: No action available at this time."
