# SUBMIT
import json
from typing import Any, Dict, List, Optional

def _deep_copy_state(state: dict) -> dict:
    """Return a deep copy of the state dict to avoid mutation of caller's state."""
    return json.loads(json.dumps(state))

def initial_state(config: dict) -> Any:
    """Create initial orchestrator state for AgenticPay settlement.

    Phases:
      await_ship   - waiting for Seller to ShipGoods to Carrier
      await_deliver - waiting for Carrier to DeliverGoods to Buyer
      await_fund   - waiting for Buyer to FundEscrow
      await_funds_secured - waiting for Escrow to send FundsSecured to Seller
      await_receipt - waiting for Buyer to send ConfirmReceipt to Escrow
      await_release - waiting for Escrow to ReleasePayment to Seller
      await_payment_received - waiting for Seller to send PaymentReceived to Escrow
      await_complete - waiting for Escrow to send SettlementComplete to Buyer
      complete     - terminal
    """
    return {
        "phase": "await_ship",
        # Evidence tracking
        "goods_shipped": False,      # Seller -> Carrier: ShipGoods
        "goods_delivered": False,    # Carrier -> Buyer: DeliverGoods
        "funds_escrowed": False,     # Buyer -> Escrow: FundEscrow
        "funds_secured_sent": False, # Escrow -> Seller: FundsSecured
        "confirm_receipt_sent": False, # Buyer -> Escrow: ConfirmReceipt
        "payment_released": False,   # Escrow -> Seller: ReleasePayment
        "payment_received": False,   # Seller -> Escrow: PaymentReceived
        "settlement_complete_sent": False, # Escrow -> Buyer: SettlementComplete
        # Branch flag set when escrow sends settlement complete
        "completed": False,
        "outcome": "in_progress"
    }

def eligible_roles(state: dict) -> List[str]:
    """Return which roles may propose a message in the current phase."""
    _state = _deep_copy_state(state)
    phase = _state["phase"]
    if phase == "await_ship":
        return ["Seller"]
    elif phase == "await_deliver":
        return ["Carrier"]
    elif phase == "await_fund":
        return ["Buyer"]
    elif phase == "await_funds_secured":
        return ["Escrow"]
    elif phase == "await_receipt":
        return ["Buyer"]
    elif phase == "await_release":
        return ["Escrow"]
    elif phase == "await_payment_received":
        return ["Seller"]
    elif phase == "await_complete":
        return ["Escrow"]
    elif phase == "complete":
        return []
    else:
        return []

def evaluate(state: dict, message: dict) -> dict:
    """Evaluate a proposed message and return accepted + reason + next state."""
    _state = _deep_copy_state(state)
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    phase = _state["phase"]

    # Basic validation
    if not sender or not receiver or not label:
        return {"accepted": False, "reason": "sender, receiver, and label are required", "state": state}
    if sender not in ["Buyer", "Seller", "Escrow", "Carrier"]:
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}

    # === Phase: await_ship ===
    if phase == "await_ship":
        if sender == "Seller" and receiver == "Carrier" and label == "ShipGoods":
            if _state["goods_shipped"]:
                return {"accepted": False, "reason": "Goods already shipped", "state": state}
            new_state = _deep_copy_state(_state)
            new_state["goods_shipped"] = True
            new_state["phase"] = "await_deliver"
            return {"accepted": True, "reason": "Goods shipped to Carrier", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Seller -> Carrier ShipGoods, got {sender}->{receiver} {label}", "state": state}

    # === Phase: await_deliver ===
    elif phase == "await_deliver":
        if sender == "Carrier" and receiver == "Buyer" and label == "DeliverGoods":
            if not _state["goods_shipped"]:
                return {"accepted": False, "reason": "Goods not shipped yet", "state": state}
            if _state["goods_delivered"]:
                return {"accepted": False, "reason": "DeliverGoods already sent", "state": state}
            new_state = _deep_copy_state(_state)
            new_state["goods_delivered"] = True
            new_state["phase"] = "await_fund"
            return {"accepted": True, "reason": "Delivery evidence sent to Buyer", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Carrier -> Buyer DeliverGoods, got {sender}->{receiver} {label}", "state": state}

    # === Phase: await_fund ===
    elif phase == "await_fund":
        if sender == "Buyer" and receiver == "Escrow" and label == "FundEscrow":
            if not _state["goods_delivered"]:
                return {"accepted": False, "reason": "Goods not delivered yet", "state": state}
            if _state["funds_escrowed"]:
                return {"accepted": False, "reason": "Funds already escrowed", "state": state}
            new_state = _deep_copy_state(_state)
            new_state["funds_escrowed"] = True
            new_state["phase"] = "await_funds_secured"
            return {"accepted": True, "reason": "Buyer funded escrow", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Buyer -> Escrow FundEscrow, got {sender}->{receiver} {label}", "state": state}

    # === Phase: await_funds_secured ===
    elif phase == "await_funds_secured":
        if sender == "Escrow" and receiver == "Seller" and label == "FundsSecured":
            if not _state["funds_escrowed"]:
                return {"accepted": False, "reason": "Funds not escrowed yet", "state": state}
            if _state["funds_secured_sent"]:
                return {"accepted": False, "reason": "FundsSecured already sent", "state": state}
            new_state = _deep_copy_state(_state)
            new_state["funds_secured_sent"] = True
            new_state["phase"] = "await_receipt"
            return {"accepted": True, "reason": "Funds secured notice sent to Seller", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow -> Seller FundsSecured, got {sender}->{receiver} {label}", "state": state}

    # === Phase: await_receipt ===
    elif phase == "await_receipt":
        if sender == "Buyer" and receiver == "Escrow" and label == "ConfirmReceipt":
            if not _state["funds_secured_sent"]:
                return {"accepted": False, "reason": "FundsSecured not sent yet; wait for Seller to receive it", "state": state}
            if _state["confirm_receipt_sent"]:
                return {"accepted": False, "reason": "ConfirmReceipt already sent", "state": state}
            new_state = _deep_copy_state(_state)
            new_state["confirm_receipt_sent"] = True
            new_state["phase"] = "await_release"
            return {"accepted": True, "reason": "Buyer confirmed receipt to Escrow", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Buyer -> Escrow ConfirmReceipt, got {sender}->{receiver} {label}", "state": state}

    # === Phase: await_release ===
    elif phase == "await_release":
        if sender == "Escrow" and receiver == "Seller" and label == "ReleasePayment":
            if not _state["confirm_receipt_sent"]:
                return {"accepted": False, "reason": "Buyer has not confirmed receipt yet", "state": state}
            if _state["payment_released"]:
                return {"accepted": False, "reason": "Payment already released", "state": state}
            new_state = _deep_copy_state(_state)
            new_state["payment_released"] = True
            new_state["phase"] = "await_payment_received"
            return {"accepted": True, "reason": "Escrow released payment to Seller", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow -> Seller ReleasePayment, got {sender}->{receiver} {label}", "state": state}

    # === Phase: await_payment_received ===
    elif phase == "await_payment_received":
        if sender == "Seller" and receiver == "Escrow" and label == "PaymentReceived":
            if not _state["payment_released"]:
                return {"accepted": False, "reason": "Payment not released yet", "state": state}
            if _state["payment_received"]:
                return {"accepted": False, "reason": "PaymentReceived already sent", "state": state}
            new_state = _deep_copy_state(_state)
            new_state["payment_received"] = True
            new_state["phase"] = "await_complete"
            return {"accepted": True, "reason": "Seller confirmed payment received", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Seller -> Escrow PaymentReceived, got {sender}->{receiver} {label}", "state": state}

    # === Phase: await_complete ===
    elif phase == "await_complete":
        if sender == "Escrow" and receiver == "Buyer" and label == "SettlementComplete":
            if not _state["payment_received"]:
                return {"accepted": False, "reason": "PaymentReceived not yet sent by Seller", "state": state}
            if _state["settlement_complete_sent"]:
                return {"accepted": False, "reason": "SettlementComplete already sent", "state": state}
            new_state = _deep_copy_state(_state)
            new_state["settlement_complete_sent"] = True
            new_state["completed"] = True
            new_state["phase"] = "complete"
            new_state["outcome"] = "success"
            return {"accepted": True, "reason": "Settlement complete", "state": new_state}
        else:
            return {"accepted": False, "reason": f"Expected Escrow -> Buyer SettlementComplete, got {sender}->{receiver} {label}", "state": state}

    # === Phase: complete ===
    elif phase == "complete":
        return {"accepted": False, "reason": "Settlement already complete", "state": state}

    else:
        return {"accepted": False, "reason": f"Unknown phase: {phase}", "state": state}

def is_terminal(state: dict) -> dict:
    """Check if the settlement has completed successfully."""
    _state = _deep_copy_state(state)
    if _state["completed"]:
        return {"complete": True, "outcome": "success"}
    if _state["phase"] == "complete":
        return {"complete": True, "outcome": "success"}
    return {"complete": False, "outcome": "in_progress"}

def action_request(state: dict, role: str) -> str:
    """Return guidance text telling the role what message is expected now.

    The guidance names the exact receiver(s) and label(s) that evaluate will
    accept from this role now, and the business content the payload must carry.
    This is coordination guidance, not a prefilled payload or invented evidence.
    """
    _state = _deep_copy_state(state)
    phase = _state["phase"]

    if role == "Seller":
        if phase == "await_ship":
            return "Send ShipGoods to Carrier with the goods information (description, quantity, tracking details)."
        elif phase == "await_payment_received":
            return "Send PaymentReceived to Escrow confirming you have received the released payment from escrow."
        else:
            return "Wait for your turn. Currently waiting for: " + _waiting_for_desc(_state, role)

    elif role == "Carrier":
        if phase == "await_deliver":
            return "Send DeliverGoods to Buyer with delivery evidence (confirmation of goods transport or delivery proof)."
        else:
            return "Wait for your turn. Currently waiting for: " + _waiting_for_desc(_state, role)

    elif role == "Buyer":
        if phase == "await_fund":
            return "Send FundEscrow to Escrow with the agreed payment amount (the total negotiated price)."
        elif phase == "await_receipt":
            return "Send ConfirmReceipt to Escrow confirming you received the goods from Carrier."
        else:
            return "Wait for your turn. Currently waiting for: " + _waiting_for_desc(_state, role)

    elif role == "Escrow":
        if phase == "await_funds_secured":
            return "Send FundsSecured to Seller confirming that Buyer has deposited the agreed amount into escrow."
        elif phase == "await_release":
            return "Send ReleasePayment to Seller now that Buyer has confirmed receipt of goods."
        elif phase == "await_complete":
            return "Send SettlementComplete to Buyer now that Seller has confirmed payment received via PaymentReceived."
        else:
            return "Wait for your turn. Currently waiting for: " + _waiting_for_desc(_state, role)

    else:
        return "Unknown role."

def _waiting_for_desc(state: dict, role: str) -> str:
    """Generate a description of what the settlement is waiting for."""
    phase = state["phase"]
    desc = {
        "await_ship": "Seller to ship goods (ShipGoods -> Carrier)",
        "await_deliver": "Carrier to deliver goods (DeliverGoods -> Buyer)",
        "await_fund": "Buyer to fund escrow (FundEscrow -> Escrow)",
        "await_funds_secured": "Escrow to confirm funds secured (FundsSecured -> Seller)",
        "await_receipt": "Buyer to confirm receipt (ConfirmReceipt -> Escrow)",
        "await_release": "Escrow to release payment (ReleasePayment -> Seller)",
        "await_payment_received": "Seller to confirm payment received (PaymentReceived -> Escrow)",
        "await_complete": "Escrow to send settlement complete (SettlementComplete -> Buyer)",
        "complete": "Settlement is complete."
    }
    return desc.get(phase, "unknown phase")
