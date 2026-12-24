# SUBMIT

import copy
from typing import Any, Dict, List, Optional

# ── Phase constants ──
PHASE_INIT             = "INIT"               # Buyer must deposit funds
PHASE_FUNDS_DEPOSITED  = "FUNDS_DEPOSITED"    # Escrow must confirm to Seller
PHASE_FUNDS_SECURED    = "FUNDS_SECURED"      # Seller must ship goods
PHASE_GOODS_SHIPPED    = "GOODS_SHIPPED"      # Carrier must deliver
PHASE_GOODS_DELIVERED  = "GOODS_DELIVERED"    # Buyer must confirm receipt
PHASE_RECEIPT_CONFIRMED= "RECEIPT_CONFIRMED"  # Escrow must release payment
PHASE_PAYMENT_RELEASED = "PAYMENT_RELEASED"   # Seller must confirm payment received
PHASE_PAYMENT_RECEIVED = "PAYMENT_RECEIVED"   # Escrow must send SettlementComplete
PHASE_COMPLETE         = "COMPLETE"           # All done

# ── Initial state ──
def initial_state(config: dict) -> dict:
    return {
        "phase": PHASE_INIT,
        "max_messages": config.get("max_messages", 40),
        "case_id": config.get("case_id"),
        "roles": config.get("roles", []),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "msg_count": 0,
        # evidence flags – all start false
        "funds_deposited": False,
        "funds_secured_sent": False,
        "goods_shipped": False,
        "goods_delivered": False,
        "confirm_receipt_sent": False,
        "release_payment_sent": False,
        "payment_received_sent": False,
        "settlement_complete_sent": False,
    }

# ── Eligibility ──
def eligible_roles(state: dict) -> List[str]:
    """
    Return roles that can legally propose a message now.
    Order is deterministic and respects the business-intent sequence.
    """
    phase = state.get("phase", PHASE_INIT)

    # Phase-gated eligibility – only one legal action per phase
    if phase == PHASE_INIT:
        if not state["funds_deposited"]:
            return ["Buyer"]
        # Once deposited, phase advances in evaluate; fallback:
        return ["Escrow"]

    elif phase == PHASE_FUNDS_DEPOSITED:
        if not state["funds_secured_sent"]:
            return ["Escrow"]
        return ["Seller"]

    elif phase == PHASE_FUNDS_SECURED:
        if not state["goods_shipped"]:
            return ["Seller"]
        return ["Carrier"]

    elif phase == PHASE_GOODS_SHIPPED:
        if not state["goods_delivered"]:
            return ["Carrier"]
        return ["Buyer"]

    elif phase == PHASE_GOODS_DELIVERED:
        if not state["confirm_receipt_sent"]:
            return ["Buyer"]
        return ["Escrow"]

    elif phase == PHASE_RECEIPT_CONFIRMED:
        if not state["release_payment_sent"]:
            return ["Escrow"]
        return ["Seller"]

    elif phase == PHASE_PAYMENT_RELEASED:
        if not state["payment_received_sent"]:
            return ["Seller"]
        return ["Escrow"]

    elif phase == PHASE_PAYMENT_RECEIVED:
        if not state["settlement_complete_sent"]:
            return ["Escrow"]
        return []

    elif phase == PHASE_COMPLETE:
        return []

    # Should never reach here
    return []

# ── Evaluate ──
def evaluate(state: dict, message: dict) -> dict:
    """
    Validate a proposed message. Only accept if the sender, receiver, label,
    and preconditions match the current phase and business rules.
    Returns {"accepted": bool, "reason": str, "state": next_state}.
    """
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")

    # Defensive copy for mutation on accept
    ns = copy.deepcopy(state)
    ns["msg_count"] = ns.get("msg_count", 0) + 1

    def reject(reason: str) -> dict:
        return {"accepted": False, "reason": reason, "state": state}

    # ── Authorised message definitions ──
    # Each entry maps a (sender, label) to its required receiver, preconditions,
    # and the flag it sets on success.
    allowed_messages = {
        ("Buyer", "FundEscrow"): {
            "receiver": "Escrow",
            "pre_flags": {},
            "not_pre_flags": ["funds_deposited"],
            "set_flag": "funds_deposited",
            "next_phase": PHASE_FUNDS_DEPOSITED,
        },
        ("Escrow", "FundsSecured"): {
            "receiver": "Seller",
            "pre_flags": ["funds_deposited"],
            "not_pre_flags": ["funds_secured_sent"],
            "set_flag": "funds_secured_sent",
            "next_phase": PHASE_FUNDS_SECURED,
        },
        ("Seller", "ShipGoods"): {
            "receiver": "Carrier",
            "pre_flags": ["funds_secured_sent"],
            "not_pre_flags": ["goods_shipped"],
            "set_flag": "goods_shipped",
            "next_phase": PHASE_GOODS_SHIPPED,
        },
        ("Carrier", "DeliverGoods"): {
            "receiver": "Buyer",
            "pre_flags": ["goods_shipped"],
            "not_pre_flags": ["goods_delivered"],
            "set_flag": "goods_delivered",
            "next_phase": PHASE_GOODS_DELIVERED,
        },
        ("Buyer", "ConfirmReceipt"): {
            "receiver": "Escrow",
            "pre_flags": ["goods_delivered"],
            "not_pre_flags": ["confirm_receipt_sent"],
            "set_flag": "confirm_receipt_sent",
            "next_phase": PHASE_RECEIPT_CONFIRMED,
        },
        ("Escrow", "ReleasePayment"): {
            "receiver": "Seller",
            "pre_flags": ["confirm_receipt_sent"],
            "not_pre_flags": ["release_payment_sent"],
            "set_flag": "release_payment_sent",
            "next_phase": PHASE_PAYMENT_RELEASED,
        },
        ("Seller", "PaymentReceived"): {
            "receiver": "Escrow",
            "pre_flags": ["release_payment_sent"],
            "not_pre_flags": ["payment_received_sent"],
            "set_flag": "payment_received_sent",
            "next_phase": PHASE_PAYMENT_RECEIVED,
        },
        ("Escrow", "SettlementComplete"): {
            "receiver": "Buyer",
            "pre_flags": ["payment_received_sent"],
            "not_pre_flags": ["settlement_complete_sent"],
            "set_flag": "settlement_complete_sent",
            "next_phase": PHASE_COMPLETE,
        },
    }

    key = (sender, label)
    if key not in allowed_messages:
        return reject(f"Unknown or unauthorised message: '{label}' from '{sender}'")

    rule = allowed_messages[key]

    # Check receiver
    if receiver != rule["receiver"]:
        return reject(
            f"'{label}' must be sent to '{rule['receiver']}', but received target '{receiver}'"
        )

    # Check positive preconditions
    for flag in rule["pre_flags"]:
        if not ns.get(flag, False):
            return reject(f"Precondition '{flag}' not satisfied for '{label}'")

    # Check negative preconditions (not already done)
    for flag in rule["not_pre_flags"]:
        if ns.get(flag, False):
            return reject(f"'{label}' already sent; '{flag}' is already true")

    # Accept – apply effect
    ns[rule["set_flag"]] = True
    ns["phase"] = rule["next_phase"]

    return {"accepted": True, "reason": "ok", "state": ns}

# ── Terminal detection ──
def is_terminal(state: dict) -> dict:
    complete = state.get("phase") == PHASE_COMPLETE
    outcome = (
        "Settlement complete: goods delivered and payment settled."
        if complete
        else "Settlement in progress"
    )
    return {"complete": complete, "outcome": outcome}

# ── Action request (coordination guidance) ──
def action_request(state: dict, role: str) -> str:
    """
    Tell the given role exactly which label and receiver the runtime will accept
    from them in the current state.  This text is shown verbatim to the role.
    """
    phase = state.get("phase", PHASE_INIT)

    # Map each phase to the single legal action
    phase_actions = {
        PHASE_INIT:              ("Buyer",   "FundEscrow",        "Escrow"),
        PHASE_FUNDS_DEPOSITED:   ("Escrow",  "FundsSecured",      "Seller"),
        PHASE_FUNDS_SECURED:     ("Seller",  "ShipGoods",         "Carrier"),
        PHASE_GOODS_SHIPPED:     ("Carrier", "DeliverGoods",      "Buyer"),
        PHASE_GOODS_DELIVERED:   ("Buyer",   "ConfirmReceipt",    "Escrow"),
        PHASE_RECEIPT_CONFIRMED: ("Escrow",  "ReleasePayment",    "Seller"),
        PHASE_PAYMENT_RELEASED:  ("Seller",  "PaymentReceived",   "Escrow"),
        PHASE_PAYMENT_RECEIVED:  ("Escrow",  "SettlementComplete", "Buyer"),
    }

    if phase in phase_actions:
        expected_sender, label, receiver = phase_actions[phase]
        if role == expected_sender:
            return (
                f"Your turn: send '{label}' to '{receiver}' with the appropriate business payload. "
                f"Do not introduce unrelated messages."
            )
        else:
            return (
                f"WAIT – it is not your turn. The next expected action is '{label}' from "
                f"'{expected_sender}'. You cannot send any message that would be accepted right now."
            )

    # PHASE_COMPLETE or unknown phase
    return "WAIT – the settlement process is complete. No further messages are accepted."
