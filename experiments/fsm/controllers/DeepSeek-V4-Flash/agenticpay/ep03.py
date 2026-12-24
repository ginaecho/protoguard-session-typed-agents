# SUBMIT
import copy
import json
from typing import Any, Dict, List, Optional, Tuple

def _get_phase(state: dict) -> str:
    return state.get("phase", "init")

def _set_phase(state: dict, phase: str) -> dict:
    state["phase"] = phase
    return state

def _get_escrow_funded(state: dict) -> bool:
    return state.get("escrow_funded", False)

def _mark_escrow_funded(state: dict) -> dict:
    state["escrow_funded"] = True
    return state

def _get_funds_secured_sent(state: dict) -> bool:
    return state.get("funds_secured_sent", False)

def _mark_funds_secured_sent(state: dict) -> dict:
    state["funds_secured_sent"] = True
    return state

def _get_goods_shipped(state: dict) -> bool:
    return state.get("goods_shipped", False)

def _mark_goods_shipped(state: dict) -> dict:
    state["goods_shipped"] = True
    return state

def _get_goods_delivered(state: dict) -> bool:
    return state.get("goods_delivered", False)

def _mark_goods_delivered(state: dict) -> dict:
    state["goods_delivered"] = True
    return state

def _get_confirm_receipt_sent(state: dict) -> bool:
    return state.get("confirm_receipt_sent", False)

def _mark_confirm_receipt_sent(state: dict) -> dict:
    state["confirm_receipt_sent"] = True
    return state

def _get_release_payment_sent(state: dict) -> bool:
    return state.get("release_payment_sent", False)

def _mark_release_payment_sent(state: dict) -> dict:
    state["release_payment_sent"] = True
    return state

def _get_payment_received_sent(state: dict) -> bool:
    return state.get("payment_received_sent", False)

def _mark_payment_received_sent(state: dict) -> dict:
    state["payment_received_sent"] = True
    return state

def _get_settlement_complete_sent(state: dict) -> bool:
    return state.get("settlement_complete_sent", False)

def _mark_settlement_complete_sent(state: dict) -> dict:
    state["settlement_complete_sent"] = True
    return state

def initial_state(config: dict) -> Any:
    return {
        "phase": "fund",
        "escrow_funded": False,
        "funds_secured_sent": False,
        "goods_shipped": False,
        "goods_delivered": False,
        "confirm_receipt_sent": False,
        "release_payment_sent": False,
        "payment_received_sent": False,
        "settlement_complete_sent": False,
        "roles": config.get("roles", ["Buyer", "Seller", "Escrow", "Carrier"]),
        "config": config,
    }

def eligible_roles(state: dict) -> List[str]:
    phase = _get_phase(state)
    eligible = []
    roles = state.get("roles", [])
    for role in roles:
        if role == "Buyer":
            if phase == "fund" and not _get_escrow_funded(state):
                eligible.append("Buyer")
            elif phase == "receive" and _get_goods_delivered(state) and not _get_confirm_receipt_sent(state):
                eligible.append("Buyer")
            elif phase == "complete" and _get_settlement_complete_sent(state):
                # Buyer may receive SettlementComplete but doesn't need to send anything
                pass
        elif role == "Seller":
            if phase == "fund" and _get_funds_secured_sent(state) and not _get_goods_shipped(state):
                eligible.append("Seller")
            elif phase == "receive" and _get_release_payment_sent(state) and not _get_payment_received_sent(state):
                eligible.append("Seller")
        elif role == "Escrow":
            if phase == "fund" and _get_escrow_funded(state) and not _get_funds_secured_sent(state):
                eligible.append("Escrow")
            elif phase == "receive" and _get_confirm_receipt_sent(state) and not _get_release_payment_sent(state):
                eligible.append("Escrow")
            elif phase == "complete" and _get_payment_received_sent(state) and not _get_settlement_complete_sent(state):
                eligible.append("Escrow")
        elif role == "Carrier":
            if not _get_goods_delivered(state) and (_get_goods_shipped(state) or (phase in ("fund", "ship") and _get_funds_secured_sent(state))):
                # Carrier can deliver after goods shipped, regardless of current phase
                if _get_goods_shipped(state) and not _get_goods_delivered(state):
                    eligible.append("Carrier")
    return eligible

def _advance_phase(state: dict) -> dict:
    """Advance phase based on completed steps."""
    phase = _get_phase(state)
    if phase == "fund":
        if _get_funds_secured_sent(state):
            return _set_phase(state, "ship")
    elif phase == "ship":
        if _get_goods_delivered(state):
            return _set_phase(state, "receive")
    elif phase == "receive":
        if _get_payment_received_sent(state) and _get_release_payment_sent(state):
            return _set_phase(state, "complete")
    return state

def evaluate(state: dict, message: dict) -> dict:
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")
    
    if sender not in state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}
    
    new_state = copy.deepcopy(state)
    accepted = False
    reason = ""
    
    phase = _get_phase(state)
    
    if sender == "Buyer":
        if label == "FundEscrow" and receiver == "Escrow":
            if phase == "fund" and not _get_escrow_funded(state):
                accepted = True
                reason = "Buyer funds escrow."
                new_state = _mark_escrow_funded(new_state)
            else:
                reason = "Cannot FundEscrow at this time."
        elif label == "ConfirmReceipt" and receiver == "Escrow":
            if phase == "receive" and _get_goods_delivered(state) and not _get_confirm_receipt_sent(state):
                accepted = True
                reason = "Buyer confirms receipt of goods."
                new_state = _mark_confirm_receipt_sent(new_state)
            else:
                reason = "Cannot ConfirmReceipt at this time."
        else:
            reason = f"Buyer cannot send {label} to {receiver}."
            
    elif sender == "Seller":
        if label == "ShipGoods" and receiver == "Carrier":
            if _get_funds_secured_sent(state) and not _get_goods_shipped(state):
                accepted = True
                reason = "Seller ships goods."
                new_state = _mark_goods_shipped(new_state)
            else:
                reason = "Cannot ShipGoods - funds not secured or already shipped."
        elif label == "PaymentReceived" and receiver == "Escrow":
            if phase == "receive" and _get_release_payment_sent(state) and not _get_payment_received_sent(state):
                accepted = True
                reason = "Seller confirms payment received."
                new_state = _mark_payment_received_sent(new_state)
            else:
                reason = "Cannot PaymentReceived at this time."
        else:
            reason = f"Seller cannot send {label} to {receiver}."
            
    elif sender == "Escrow":
        if label == "FundsSecured" and receiver == "Seller":
            if _get_escrow_funded(state) and not _get_funds_secured_sent(state):
                accepted = True
                reason = "Escrow confirms funds secured."
                new_state = _mark_funds_secured_sent(new_state)
            else:
                reason = "Cannot FundsSecured at this time."
        elif label == "ReleasePayment" and receiver == "Seller":
            if phase == "receive" and _get_confirm_receipt_sent(state) and not _get_release_payment_sent(state):
                accepted = True
                reason = "Escrow releases payment."
                new_state = _mark_release_payment_sent(new_state)
            else:
                reason = "Cannot ReleasePayment at this time."
        elif label == "SettlementComplete" and receiver == "Buyer":
            if phase == "complete" and not _get_settlement_complete_sent(state):
                accepted = True
                reason = "Escrow sends settlement complete."
                new_state = _mark_settlement_complete_sent(new_state)
            else:
                reason = "Cannot SettlementComplete at this time."
        else:
            reason = f"Escrow cannot send {label} to {receiver}."
            
    elif sender == "Carrier":
        if label == "DeliverGoods" and receiver == "Buyer":
            if _get_goods_shipped(state) and not _get_goods_delivered(state):
                accepted = True
                reason = "Carrier delivers goods."
                new_state = _mark_goods_delivered(new_state)
            else:
                reason = "Cannot DeliverGoods - goods not shipped or already delivered."
        else:
            reason = f"Carrier cannot send {label} to {receiver}."
    else:
        reason = f"Unknown sender: {sender}"
    
    if accepted:
        new_state = _advance_phase(new_state)
        return {"accepted": True, "reason": reason, "state": new_state}
    else:
        return {"accepted": False, "reason": reason, "state": state}

def is_terminal(state: dict) -> dict:
    if _get_settlement_complete_sent(state):
        return {"complete": True, "outcome": "success"}
    return {"complete": False, "outcome": "in_progress"}

def action_request(state: dict, role: str) -> str:
    phase = _get_phase(state)
    
    if role == "Buyer":
        if phase == "fund" and not _get_escrow_funded(state):
            return "Send FundEscrow to Escrow with the agreed purchase amount. The payload must include the amount you are depositing."
        elif phase == "receive" and _get_goods_delivered(state) and not _get_confirm_receipt_sent(state):
            return "Send ConfirmReceipt to Escrow confirming you have received the goods. The payload must state that the goods have been received satisfactorily."
        elif phase == "complete" and not _get_settlement_complete_sent(state):
            return "Wait for the SettlementComplete message from Escrow to finalize the trade."
        return "WAIT"
        
    elif role == "Seller":
        if _get_funds_secured_sent(state) and not _get_goods_shipped(state):
            return "Send ShipGoods to Carrier with the goods to transport. The payload must describe what is being shipped."
        elif phase == "receive" and _get_release_payment_sent(state) and not _get_payment_received_sent(state):
            return "Send PaymentReceived to Escrow confirming you have received the payment. The payload must confirm the amount received."
        return "WAIT"
        
    elif role == "Escrow":
        if _get_escrow_funded(state) and not _get_funds_secured_sent(state):
            return "Send FundsSecured to Seller confirming that the funds have been secured. The payload must include the secured amount."
        elif phase == "receive" and _get_confirm_receipt_sent(state) and not _get_release_payment_sent(state):
            return "Send ReleasePayment to Seller to release the escrowed funds. The payload must include the amount being released."
        elif phase == "complete" and _get_payment_received_sent(state) and not _get_settlement_complete_sent(state):
            return "Send SettlementComplete to Buyer indicating the settlement is finished. The payload must confirm that the trade has completed successfully."
        return "WAIT"
        
    elif role == "Carrier":
        if _get_goods_shipped(state) and not _get_goods_delivered(state):
            return "Send DeliverGoods to Buyer with proof of delivery. The payload must include verifiable evidence that the goods have been transported."
        return "WAIT"
    
    return "WAIT"
