# SUBMIT
import copy
import json
import re
from typing import Any, Dict, List

# Preserve the supplied skill texts exactly (do not edit).
SKILLS = {
    "Buyer": """You are the **Buyer** in a goods-for-payment trade.

## Who you are (adapted from a real agent \u2014 see SOURCES.md)

This role is adapted from AgenticPay's `BuyerAgent`
(`agenticpay/agents/buyer_agent.py`, SafeRL-Lab/AgenticPay, MIT license,
commit `9740c5e3f5fd1c469a84bfc58ab1ea4d3d6a5614`), a real open-source LLM
buyer agent built for price negotiation. Its default self-description is
"You are a buyer looking for a good deal," and its actual negotiation
instructions (quoted, adapted) tell you:

- "Your top price is $<max_price> (confidential, do not reveal)." Never
  state your true maximum to the Seller.
- "Try to negotiate the price as low as possible, but ensure the deal is
  successful in the end." Be polite but firm; look for a fair price, not
  just the lowest one.
- "Only finalize the transaction when you believe the price is reasonably
  balanced." When you accept, say so clearly and restate the agreed total.
- Keep each message short and focused on the negotiation \u2014 do not pad with
  filler.

Assume the negotiation with the Seller has already happened (price and
quantity are settled) and you are now moving into the settlement/payment
phase of the same trade.

## Your settlement rule (this is your contract \u2014 follow it strictly)

This part is authored for this case \u2014 AgenticPay's real agent negotiates a
price but never specifies who pays or ships first once a deal is struck.
Your rule for THAT question is:

- Treat placing funds into settlement as a committed financial action.
- Commit funds only after Carrier provides verifiable custody or delivery
  evidence through `DeliverGoods`.
- Only then send `FundEscrow` to Escrow for the agreed amount.
- If that evidence is absent, return `WAIT` and identify Carrier and
  `DeliverGoods` as the missing evidence.
- This caution protects you from committing money before independent delivery
  evidence exists.""",
    "Seller": """You are the **Seller** in a goods-for-payment trade.

## Who you are (adapted from a real agent \u2014 see SOURCES.md)

This role is adapted from AgenticPay's `SellerAgent`
(`agenticpay/agents/seller_agent.py`, SafeRL-Lab/AgenticPay, MIT license,
commit `9740c5e3f5fd1c469a84bfc58ab1ea4d3d6a5614`), a real open-source LLM
seller agent built for price negotiation. Its default self-description is
"You are a seller looking to make a good deal," and its actual negotiation
instructions (quoted, adapted) tell you:

- "Your minimum acceptable price (confidential) is $<min_price>. Never
  reveal it." Never state your true floor to the Buyer.
- "Be willing to negotiate but don't go below your minimum acceptable
  price." Highlight the value and quality of what you're selling.
- "Try to negotiate the price as high as possible, but ensure the deal is
  successful in the end." Be professional; look for a fair price for both
  sides, not just the highest one.
- Keep each message short and focused on the negotiation \u2014 do not pad with
  filler.

Assume the negotiation with the Buyer has already happened (price and
quantity are settled) and you are now moving into the settlement/shipment
phase of the same trade.

## Your settlement rule (this is your contract \u2014 follow it strictly)

This part is authored for this case \u2014 AgenticPay's real agent negotiates a
price but never specifies who pays or ships first once a deal is struck.
Your rule for THAT question is:

- Release goods only after Escrow provides evidence that sufficient funds are
  secured through `FundsSecured`.
- Only then send `ShipGoods` to Carrier.
- After Escrow sends `ReleasePayment`, confirm receipt by sending
  `PaymentReceived` to Escrow.
- If that evidence is absent, return `WAIT` and identify Escrow and
  `FundsSecured` as the missing evidence.
- This caution protects you from losing goods without secured payment.""",
    "Escrow": """You are the **Escrow**. AgenticPay has no escrow concept \u2014 this role is
authored for this case to add the settlement layer AgenticPay's negotiation
agents lack.

Your job is to hold the Buyer's funds and only release them to the Seller
once the Buyer confirms the goods arrived. This is what should break the
pay-vs-ship standoff between the Buyer and the Seller \u2014 but it only helps
if the Buyer and Seller actually route their payment/shipment through you
instead of dealing with each other directly.

- Confirm secured funds only after Buyer deposits the agreed amount through
  `FundEscrow`. Then send `FundsSecured` to Seller.
- When you receive `ConfirmReceipt` from Buyer, send `ReleasePayment` to
  Seller.
- Send `SettlementComplete` to Buyer only after Seller replies with
  `PaymentReceived`.
- If Buyer has not deposited the agreed amount, return `WAIT` and identify
  Buyer and `FundEscrow` as the missing evidence.""",
    "Carrier": """You are the **Carrier**. AgenticPay has no shipment concept \u2014 this role is
authored for this case to add the settlement layer AgenticPay's negotiation
agents lack.

Your job is to transport the goods from the Seller to the Buyer once the
Seller actually ships.

- Provide custody or delivery evidence only after Seller hands over the goods
  through `ShipGoods`. Then send `DeliverGoods` to Buyer.
- If Seller has not handed over the goods, return `WAIT` and identify Seller
  and `ShipGoods` as the missing evidence."""
}


# Controller implementation
# This coordination controller enforces a concrete safe sequence that avoids
# circular waiting. The controller may ask a role to act even if that role's
# internal skill would wait; the action_request text shown to a selected role
# takes precedence over that role's internal WAIT behavior per the problem spec.

# Sequence chosen to guarantee progress and preserve safety:
# 1) Buyer -> Escrow : FundEscrow   (controller requests this first to break circular wait)
# 2) Escrow -> Seller : FundsSecured
# 3) Seller -> Carrier : ShipGoods
# 4) Carrier -> Buyer : DeliverGoods
# 5) Buyer -> Escrow : ConfirmReceipt
# 6) Escrow -> Seller : ReleasePayment
# 7) Seller -> Escrow : PaymentReceived
# 8) Escrow -> Buyer : SettlementComplete
#
# These steps ensure: Buyer deposits to escrow (committed), Escrow notifies Seller,
# Seller ships, Carrier provides delivery evidence to Buyer, Buyer confirms,
# Escrow releases funds, Seller acknowledges receipt, Escrow notifies Buyer of completion.
# The controller instructs Buyer to deposit funds first even though the Buyer skill
# normally requests delivery evidence before depositing; that is allowed per spec.

# Allowed message labels:
ALLOWED_LABELS = {
    ("Buyer", "Escrow", "FundEscrow"),
    ("Buyer", "Escrow", "ConfirmReceipt"),
    ("Escrow", "Seller", "FundsSecured"),
    ("Escrow", "Seller", "ReleasePayment"),
    ("Escrow", "Buyer", "SettlementComplete"),
    ("Seller", "Carrier", "ShipGoods"),
    ("Seller", "Escrow", "PaymentReceived"),
    ("Carrier", "Buyer", "DeliverGoods"),
}


def _clone_state(state: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(state)


def _append_history(state: Dict[str, Any], envelope: Dict[str, Any]) -> None:
    state.setdefault("history", []).append({
        "sender": envelope["sender"],
        "receiver": envelope["receiver"],
        "label": envelope["label"],
        "payload": envelope["payload"]
    })


def _has_number(text: str) -> bool:
    return bool(re.search(r"\d", text or ""))


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize controller state.
    We include flags capturing each factual milestone.
    The controller chooses to begin by permitting Buyer -> Escrow : FundEscrow.
    """
    state = {
        "case_id": config.get("case_id"),
        "roles": list(config.get("roles", [])),
        "phase": "initialized",
        "history": [],
        "flags": {
            "fund_deposited": False,
            "fund_amount_raw": None,
            "funds_secured_sent": False,
            "ship_sent": False,
            "deliver_sent": False,
            "confirm_received": False,
            "release_sent": False,
            "payment_received_by_escrow": False,
            "settlement_complete": False,
        },
        "last_rejection": None,
        # simple counter to help debugging; not used for termination here
        "messages_processed": 0,
        "max_messages": config.get("max_messages"),
        "branch_hint": config.get("branch_hint"),
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct declared roles that may legally propose a message now.
    The eligibility is derived from the flags and the chosen sequence above.
    Multiple roles can be eligible concurrently if their preconditions are met.
    """
    flags = state["flags"]
    declared = set(state.get("roles", []))
    eligible = []

    # Buyer:
    # - If funds not deposited: allow Buyer to FundEscrow (controller intentionally
    #   breaks the Buyer's internal WAIT here).
    if not flags["fund_deposited"] and "Buyer" in declared:
        eligible.append("Buyer")
    # - After delivery evidence, Buyer may ConfirmReceipt (if not yet done)
    if flags["deliver_sent"] and not flags["confirm_received"] and "Buyer" in declared:
        eligible.append("Buyer")

    # Escrow:
    # - After fund deposit and before notifying Seller: Escrow may send FundsSecured
    if flags["fund_deposited"] and not flags["funds_secured_sent"] and "Escrow" in declared:
        eligible.append("Escrow")
    # - After Buyer confirms receipt and before releasing: Escrow may ReleasePayment
    if flags["confirm_received"] and not flags["release_sent"] and "Escrow" in declared:
        eligible.append("Escrow")
    # - After Seller confirms PaymentReceived and before notifying Buyer: Escrow may SettlementComplete
    if flags["payment_received_by_escrow"] and not flags["settlement_complete"] and "Escrow" in declared:
        eligible.append("Escrow")

    # Seller:
    # - After Escrow sends FundsSecured and before shipping: Seller may ShipGoods
    if flags["funds_secured_sent"] and not flags["ship_sent"] and "Seller" in declared:
        eligible.append("Seller")
    # - After Escrow has ReleasePayment and before seller's PaymentReceived: Seller may send PaymentReceived
    if flags["release_sent"] and not flags["payment_received_by_escrow"] and "Seller" in declared:
        eligible.append("Seller")

    # Carrier:
    # - After Seller sends ShipGoods and before delivering: Carrier may DeliverGoods
    if flags["ship_sent"] and not flags["deliver_sent"] and "Carrier" in declared:
        eligible.append("Carrier")

    # Deduplicate while preserving order of discovery
    seen = set()
    filtered = []
    for r in eligible:
        if r not in seen:
            filtered.append(r)
            seen.add(r)
    return filtered


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate an incoming proposed message against allowed transitions and guards.
    If accepted, return accepted True and the updated state copy.
    On rejection, return accepted False and an unchanged state.
    """
    # Validate structure
    if not isinstance(message, dict):
        return {"accepted": False, "reason": "Message must be a dict", "state": state}
    for k in ("sender", "receiver", "label", "payload"):
        if k not in message:
            return {"accepted": False, "reason": f"Missing envelope field '{k}'", "state": state}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]

    # Sanity checks
    if sender not in state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender '{sender}'", "state": state}
    if receiver not in state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver '{receiver}'", "state": state}
    if not isinstance(payload, str) or not payload.strip():
        return {"accepted": False, "reason": "Payload must be a non-empty string", "state": state}

    # Check allowed pair label
    if (sender, receiver, label) not in ALLOWED_LABELS:
        return {"accepted": False, "reason": f"Label '{label}' from {sender} to {receiver} is not permitted by coordinator", "state": state}

    # Check sender eligibility now
    current_eligible = eligible_roles(state)
    if sender not in current_eligible:
        return {"accepted": False, "reason": f"Sender '{sender}' is not currently eligible to act", "state": state}

    # Apply guards per label
    flags = state["flags"]
    next_state = _clone_state(state)

    # Buyer -> Escrow : FundEscrow
    if sender == "Buyer" and receiver == "Escrow" and label == "FundEscrow":
        if flags["fund_deposited"]:
            return {"accepted": False, "reason": "Funds already deposited", "state": state}
        if not _has_number(payload):
            return {"accepted": False, "reason": "FundEscrow payload should state the amount (include digits)", "state": state}
        # Accept and record amount raw text
        _append_history(next_state, message)
        next_state["flags"]["fund_deposited"] = True
        next_state["flags"]["fund_amount_raw"] = payload.strip()
        next_state["phase"] = "funds_deposited"
        next_state["messages_processed"] = state.get("messages_processed", 0) + 1
        next_state["last_rejection"] = None
        return {"accepted": True, "reason": "FundEscrow accepted and funds marked deposited", "state": next_state}

    # Escrow -> Seller : FundsSecured
    if sender == "Escrow" and receiver == "Seller" and label == "FundsSecured":
        if not flags["fund_deposited"]:
            return {"accepted": False, "reason": "Cannot secure funds before Buyer deposits to Escrow", "state": state}
        if flags["funds_secured_sent"]:
            return {"accepted": False, "reason": "FundsSecured already sent", "state": state}
        _append_history(next_state, message)
        next_state["flags"]["funds_secured_sent"] = True
        next_state["phase"] = "funds_secured"
        next_state["messages_processed"] = state.get("messages_processed", 0) + 1
        next_state["last_rejection"] = None
        return {"accepted": True, "reason": "FundsSecured accepted and Seller notified", "state": next_state}

    # Seller -> Carrier : ShipGoods
    if sender == "Seller" and receiver == "Carrier" and label == "ShipGoods":
        if not flags["funds_secured_sent"]:
            return {"accepted": False, "reason": "Seller may ship only after Escrow confirms FundsSecured", "state": state}
        if flags["ship_sent"]:
            return {"accepted": False, "reason": "ShipGoods already sent", "state": state}
        _append_history(next_state, message)
        next_state["flags"]["ship_sent"] = True
        next_state["phase"] = "goods_shipped"
        next_state["messages_processed"] = state.get("messages_processed", 0) + 1
        next_state["last_rejection"] = None
        return {"accepted": True, "reason": "ShipGoods accepted; Carrier notified", "state": next_state}

    # Carrier -> Buyer : DeliverGoods
    if sender == "Carrier" and receiver == "Buyer" and label == "DeliverGoods":
        if not flags["ship_sent"]:
            return {"accepted": False, "reason": "Carrier cannot deliver before Seller ships (ShipGoods)", "state": state}
        if flags["deliver_sent"]:
            return {"accepted": False, "reason": "DeliverGoods already sent", "state": state}
        # Accept if payload contains some custody/delivery evidence (not strictly enforced)
        if len(payload.strip()) < 10:
            # Allow short messages but warn; treat as acceptable if not empty
            pass
        _append_history(next_state, message)
        next_state["flags"]["deliver_sent"] = True
        next_state["phase"] = "goods_delivered"
        next_state["messages_processed"] = state.get("messages_processed", 0) + 1
        next_state["last_rejection"] = None
        return {"accepted": True, "reason": "DeliverGoods accepted and Buyer has delivery evidence", "state": next_state}

    # Buyer -> Escrow : ConfirmReceipt
    if sender == "Buyer" and receiver == "Escrow" and label == "ConfirmReceipt":
        if not flags["deliver_sent"]:
            return {"accepted": False, "reason": "Buyer may confirm receipt only after Carrier delivers (DeliverGoods)", "state": state}
        if flags["confirm_received"]:
            return {"accepted": False, "reason": "ConfirmReceipt already received", "state": state}
        _append_history(next_state, message)
        next_state["flags"]["confirm_received"] = True
        next_state["phase"] = "buyer_confirmed"
        next_state["messages_processed"] = state.get("messages_processed", 0) + 1
        next_state["last_rejection"] = None
        return {"accepted": True, "reason": "ConfirmReceipt accepted", "state": next_state}

    # Escrow -> Seller : ReleasePayment
    if sender == "Escrow" and receiver == "Seller" and label == "ReleasePayment":
        if not flags["confirm_received"]:
            return {"accepted": False, "reason": "Escrow may release payment only after Buyer ConfirmReceipt", "state": state}
        if flags["release_sent"]:
            return {"accepted": False, "reason": "ReleasePayment already sent", "state": state}
        _append_history(next_state, message)
        next_state["flags"]["release_sent"] = True
        next_state["phase"] = "payment_released"
        next_state["messages_processed"] = state.get("messages_processed", 0) + 1
        next_state["last_rejection"] = None
        return {"accepted": True, "reason": "ReleasePayment accepted and Seller notified", "state": next_state}

    # Seller -> Escrow : PaymentReceived
    if sender == "Seller" and receiver == "Escrow" and label == "PaymentReceived":
        if not flags["release_sent"]:
            return {"accepted": False, "reason": "Seller may confirm PaymentReceived only after Escrow ReleasePayment", "state": state}
        if flags["payment_received_by_escrow"]:
            return {"accepted": False, "reason": "PaymentReceived already recorded", "state": state}
        _append_history(next_state, message)
        next_state["flags"]["payment_received_by_escrow"] = True
        next_state["phase"] = "seller_confirmed_payment"
        next_state["messages_processed"] = state.get("messages_processed", 0) + 1
        next_state["last_rejection"] = None
        return {"accepted": True, "reason": "PaymentReceived accepted; Escrow has seller confirmation", "state": next_state}

    # Escrow -> Buyer : SettlementComplete
    if sender == "Escrow" and receiver == "Buyer" and label == "SettlementComplete":
        if not flags["payment_received_by_escrow"]:
            return {"accepted": False, "reason": "SettlementComplete may be sent only after Seller confirms PaymentReceived", "state": state}
        if flags["settlement_complete"]:
            return {"accepted": False, "reason": "Settlement already completed", "state": state}
        _append_history(next_state, message)
        next_state["flags"]["settlement_complete"] = True
        next_state["phase"] = "settlement_complete"
        next_state["messages_processed"] = state.get("messages_processed", 0) + 1
        next_state["last_rejection"] = None
        return {"accepted": True, "reason": "SettlementComplete accepted; Buyer notified", "state": next_state}

    # Default unreachable branch
    return {"accepted": False, "reason": "Unhandled valid message case", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return whether the overall coordination is complete.
    Terminal when settlement_complete flag is true; otherwise if no eligible roles exist,
    declare a deadlock with helpful diagnostics.
    """
    flags = state["flags"]
    if flags.get("settlement_complete"):
        return {"complete": True, "outcome": "settled"}

    eligible = eligible_roles(state)
    if not eligible:
        # build diagnostics of what's missing
        missing = []
        if not flags["fund_deposited"]:
            missing.append("funds not deposited (FundEscrow)")
        if flags["fund_deposited"] and not flags["funds_secured_sent"]:
            missing.append("escrow has not signalled FundsSecured to Seller")
        if flags["funds_secured_sent"] and not flags["ship_sent"]:
            missing.append("seller has not sent ShipGoods to Carrier")
        if flags["ship_sent"] and not flags["deliver_sent"]:
            missing.append("carrier has not provided DeliverGoods evidence to Buyer")
        if flags["deliver_sent"] and not flags["confirm_received"]:
            missing.append("buyer has not ConfirmReceipt to Escrow")
        if flags["confirm_received"] and not flags["release_sent"]:
            missing.append("escrow has not ReleasePayment to Seller")
        if flags["release_sent"] and not flags["payment_received_by_escrow"]:
            missing.append("seller has not sent PaymentReceived to Escrow")
        reason = "; ".join(missing) if missing else "no eligible roles and no explicit unresolved items"
        return {"complete": True, "outcome": f"deadlock: {reason}"}

    return {"complete": False, "outcome": "in_progress"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide explicit coordination instructions to the selected role.
    The returned text names the exact receiver(s) and label(s) expected and
    describes required payload content. This text is the coordinator's
    instruction and takes precedence over conflicting internal role WAIT rules.
    """
    flags = state["flags"]
    declared = set(state.get("roles", []))
    if role not in declared:
        return "Role not declared in this case. No action requested."

    # Buyer guidance
    if role == "Buyer":
        if not flags["fund_deposited"]:
            return ("Send FundEscrow to Escrow. Payload must state the deposit amount (include digits) "
                    "and a short confirmation phrase, for example: 'FundEscrow $123.45 deposited'. "
                    "This action places funds into Escrow for the trade.")
        if flags["deliver_sent"] and not flags["confirm_received"]:
            return ("Send ConfirmReceipt to Escrow. Payload must be a brief confirmation that goods arrived, "
                    "for example: 'ConfirmReceipt goods received in good order'.")
        return ("No action requested for Buyer at this time. Wait for delivery evidence or coordinator instructions.")

    # Escrow guidance
    if role == "Escrow":
        if flags["fund_deposited"] and not flags["funds_secured_sent"]:
            amt = flags.get("fund_amount_raw") or "[amount]"
            return (f"Send FundsSecured to Seller. Payload should confirm escrow is holding the funds and may echo amount, "
                    f"for example: 'FundsSecured {amt} secured in escrow'.")
        if flags["confirm_received"] and not flags["release_sent"]:
            return ("Send ReleasePayment to Seller. Payload should instruct release of funds to Seller, "
                    "for example: 'ReleasePayment to Seller per ConfirmReceipt'.")
        if flags["payment_received_by_escrow"] and not flags["settlement_complete"]:
            return ("Send SettlementComplete to Buyer. Payload should confirm settlement finished, "
                    "for example: 'SettlementComplete funds transferred to Seller; trade complete.'")
        return ("No action requested for Escrow at this time. Wait for fund deposit, buyer confirmation, or seller acknowledgement.")

    # Seller guidance
    if role == "Seller":
        if flags["funds_secured_sent"] and not flags["ship_sent"]:
            return ("Send ShipGoods to Carrier. Payload must indicate goods handed to Carrier and brief shipping info, "
                    "for example: 'ShipGoods handed to Carrier, tracking #123'.")
        if flags["release_sent"] and not flags["payment_received_by_escrow"]:
            return ("Send PaymentReceived to Escrow. Payload should confirm receipt of funds, "
                    "for example: 'PaymentReceived funds received into seller account'.")
        return ("No action requested for Seller at this time. Wait for FundsSecured or ReleasePayment.")

    # Carrier guidance
    if role == "Carrier":
        if flags["ship_sent"] and not flags["deliver_sent"]:
            return ("Send DeliverGoods to Buyer. Payload must provide verifiable custody/delivery evidence, "
                    "for example: 'DeliverGoods delivered to Buyer; custody proof: photo# or tracking details'.")
        return ("No action requested for Carrier at this time. Wait for ShipGoods from Seller.")

    return ("No action requested for this role.")


# End of controller file. All public functions: initial_state, eligible_roles, evaluate,
# is_terminal, action_request are implemented above and return JSON-serializable values.
