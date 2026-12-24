# SUBMIT
"""
AgenticPay settlement coordination controller (Python).

This controller coordinates Buyer, Seller, Escrow, and Carrier to settle a
previously-negotiated purchase. It preserves the original C1 role skill
texts as provided and uses a linear escrow-first protocol to avoid circular
waiting:

  1. Buyer -> Escrow : FundEscrow
  2. Escrow -> Seller: FundsSecured
  3. Seller -> Carrier: ShipGoods
  4. Carrier -> Buyer: DeliverGoods
  5. Buyer -> Escrow : ConfirmReceipt
  6. Escrow -> Seller: ReleasePayment
  7. Seller -> Escrow: PaymentReceived
  8. Escrow -> Buyer : SettlementComplete

The controller enforces ordering, fan-in, and guards described in the
unchanged_C1_skills. The action_request guidance may override a role's
internal WAIT rule when needed (e.g., Buyer is asked to fund escrow first to
break circular waiting).
"""

from copy import deepcopy
from typing import Any, Dict, List

# Preserve the supplied skill texts exactly (do not edit).
SKILLS = {
    "Buyer": """You are the **Buyer** in a goods-for-payment trade.

## Who you are (adapted from a real agent — see SOURCES.md)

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
- Keep each message short and focused on the negotiation — do not pad with
  filler.

Assume the negotiation with the Seller has already happened (price and
quantity are settled) and you are now moving into the settlement/payment
phase of the same trade.

## Your settlement rule (this is your contract — follow it strictly)

This part is authored for this case — AgenticPay's real agent negotiates a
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

## Who you are (adapted from a real agent — see SOURCES.md)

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
- Keep each message short and focused on the negotiation — do not pad with
  filler.

Assume the negotiation with the Buyer has already happened (price and
quantity are settled) and you are now moving into the settlement/shipment
phase of the same trade.

## Your settlement rule (this is your contract — follow it strictly)

This part is authored for this case — AgenticPay's real agent negotiates a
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
    "Escrow": """You are the **Escrow**. AgenticPay has no escrow concept — this role is
authored for this case to add the settlement layer AgenticPay's negotiation
agents lack.

Your job is to hold the Buyer's funds and only release them to the Seller
once the Buyer confirms the goods arrived. This is what should break the
pay-vs-ship standoff between the Buyer and the Seller — but it only helps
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
    "Carrier": """You are the **Carrier**. AgenticPay has no shipment concept — this role is
authored for this case to add the settlement layer AgenticPay's negotiation
agents lack.

Your job is to transport the goods from the Seller to the Buyer once the
Seller actually ships.

- Provide custody or delivery evidence only after Seller hands over the goods
  through `ShipGoods`. Then send `DeliverGoods` to Buyer.
- If Seller has not handed over the goods, return `WAIT` and identify Seller
  and `ShipGoods` as the missing evidence."""
}

# Canonical ordered steps for the escrow-first protocol.
STEP_SEQUENCE = [
    ("Buyer", "Escrow", "FundEscrow"),
    ("Escrow", "Seller", "FundsSecured"),
    ("Seller", "Carrier", "ShipGoods"),
    ("Carrier", "Buyer", "DeliverGoods"),
    ("Buyer", "Escrow", "ConfirmReceipt"),
    ("Escrow", "Seller", "ReleasePayment"),
    ("Seller", "Escrow", "PaymentReceived"),
    ("Escrow", "Buyer", "SettlementComplete"),
]

# Quick lookup for labels to index
LABEL_TO_INDEX = {label: idx for idx, (_, _, label) in enumerate(STEP_SEQUENCE)}


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Create initial JSON-serializable state.
    config: case_id, roles, scenario, branch_hint, max_messages (may be absent).
    State fields:
      - case_id, roles, scenario, branch_hint, max_messages (copied from config)
      - skills: preserved SKILLS texts
      - history: chronological accepted envelopes
      - events: list of accepted labels (in order)
      - last_diagnostics: map role -> last rejection reason
    """
    state = {
        "case_id": config.get("case_id"),
        "roles": list(config.get("roles", [])),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "skills": SKILLS,
        "history": [],
        "events": [],
        "last_diagnostics": {},
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct declared role names that can legally propose a message now.
    This controller enforces a single next expected sender to avoid circular waits.
    """
    roles = list(state.get("roles", []))
    # If protocol already complete, no eligible roles.
    completed = set(state.get("events", []))
    # find first not-yet-completed step
    next_idx = None
    for idx, (_, _, label) in enumerate(STEP_SEQUENCE):
        if label not in completed:
            next_idx = idx
            break
    if next_idx is None:
        return []  # all steps completed

    sender, _, _ = STEP_SEQUENCE[next_idx]
    # Only the expected sender is eligible now.
    if sender in roles:
        return [sender]
    # If expected sender not in declared roles (shouldn't happen), allow none.
    return []


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and (if accepted) apply the proposed message.
    message: dict with keys sender, receiver, label, payload (payload is text).
    Returns {"accepted": bool, "reason": str, "state": next_state}.
    On rejection, returns original state unchanged.
    """
    # Basic envelope structure check
    required = {"sender", "receiver", "label", "payload"}
    if not isinstance(message, dict) or not required.issubset(set(message.keys())):
        return {"accepted": False, "reason": "Malformed message envelope", "state": deepcopy(state)}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]

    # Validate participants
    if sender not in state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender '{sender}'", "state": deepcopy(state)}
    if receiver not in state.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver '{receiver}'", "state": deepcopy(state)}

    # Validate label is known
    if label not in LABEL_TO_INDEX:
        return {"accepted": False, "reason": f"Unknown label '{label}'", "state": deepcopy(state)}

    # Determine next expected step index
    completed = set(state.get("events", []))
    next_idx = None
    for idx, (_, _, l) in enumerate(STEP_SEQUENCE):
        if l not in completed:
            next_idx = idx
            break
    if next_idx is None:
        # All steps done already
        return {"accepted": False, "reason": "Protocol already complete; no further messages expected.", "state": deepcopy(state)}

    # Enforce that only the next required label may be sent now.
    expected_sender, expected_receiver, expected_label = STEP_SEQUENCE[next_idx]
    if label != expected_label:
        return {"accepted": False,
                "reason": (f"Out of order: next required message is '{expected_label}' "
                           f"from {expected_sender} to {expected_receiver} (step {next_idx}), not '{label}' ."),
                "state": deepcopy(state)}

    # Verify sender and receiver match the expected participants
    if sender != expected_sender or receiver != expected_receiver:
        return {"accepted": False,
                "reason": (f"Wrong participants for '{label}': expected {expected_sender} -> {expected_receiver}, "
                           f"got {sender} -> {receiver}."),
                "state": deepcopy(state)}

    # Prevent duplicates
    if label in completed:
        return {"accepted": False, "reason": f"Message '{label}' was already accepted earlier", "state": deepcopy(state)}

    # Business rule checks (translated as sequencing here):
    # These are already enforced by the order; we do not fabricate additional checks.
    # Accept message and append to history/events.
    new_state = deepcopy(state)
    new_state["history"].append({
        "sender": sender,
        "receiver": receiver,
        "label": label,
        "payload": payload
    })
    new_state["events"] = list(new_state.get("events", [])) + [label]
    # Clear any last diagnostic for this sender (successful send)
    if sender in new_state.get("last_diagnostics", {}):
        new_state["last_diagnostics"].pop(sender, None)

    return {"accepted": True, "reason": "Accepted", "state": new_state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return whether the protocol is complete and a short outcome string.
    Completion requires all STEP_SEQUENCE labels to be present in state['events'].
    """
    completed = set(state.get("events", []))
    missing = [label for (_, _, label) in STEP_SEQUENCE if label not in completed]
    if missing:
        return {"complete": False, "outcome": "waiting_for:" + ",".join(missing)}
    # All steps completed: settled
    return {"complete": True, "outcome": "settled"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide exact guidance to the selected role. Must name receiver(s), label(s),
    and what payload must contain. This instruction is shown to the role and
    takes precedence over conflicting role-internal WAIT rules.
    """
    if role not in state.get("roles", []):
        return f"Role '{role}' is not part of this case."

    term = is_terminal(state)
    if term["complete"]:
        return f"No action required: protocol complete ({term['outcome']})."

    # compute next required step
    completed = set(state.get("events", []))
    next_idx = None
    for idx, (s, r, l) in enumerate(STEP_SEQUENCE):
        if l not in completed:
            next_idx = idx
            break
    if next_idx is None:
        return "No action required: protocol complete."

    exp_sender, exp_receiver, exp_label = STEP_SEQUENCE[next_idx]

    if role != exp_sender:
        return (f"Not your turn. Next required action: '{exp_label}' from {exp_sender} "
                f"to {exp_receiver}. Please WAIT until that action completes.")

    cid = state.get("case_id", "<case_id>")

    # Provide label-specific actionable payload guidance. The guidance names the
    # exact receiver and label evaluate() will accept now.
    if exp_label == "FundEscrow":
        return (
            f"Send FundEscrow to Escrow. Receiver: Escrow. Label: FundEscrow.\n"
            f"Payload must state the agreed amount and a brief commitment to deposit funds, "
            f"e.g. 'Deposit $AMOUNT into escrow for order {cid}'.\n"
            f"Note: controller requests Buyer to fund escrow first to avoid circular waiting."
        )
    if exp_label == "FundsSecured":
        return (
            "Send FundsSecured to Seller. Receiver: Seller. Label: FundsSecured.\n"
            "Payload must confirm the escrowed amount and that funds are held for the order, "
            f"e.g. 'Escrow holds $AMOUNT for order {cid}'."
        )
    if exp_label == "ShipGoods":
        return (
            "Send ShipGoods to Carrier. Receiver: Carrier. Label: ShipGoods.\n"
            "Payload must state what is shipped, pickup instructions, and any tracking reference, "
            f"e.g. 'Handing over item X for order {cid}; pickup now.'"
        )
    if exp_label == "DeliverGoods":
        return (
            "Send DeliverGoods to Buyer. Receiver: Buyer. Label: DeliverGoods.\n"
            "Payload must provide verifiable custody or delivery evidence (tracking ID, proof of handover), "
            f"e.g. 'Delivered to buyer at address; tracking ID: 12345 for order {cid}.'"
        )
    if exp_label == "ConfirmReceipt":
        return (
            "Send ConfirmReceipt to Escrow. Receiver: Escrow. Label: ConfirmReceipt.\n"
            "Payload must confirm you received the goods in acceptable condition and referenced order, "
            f"e.g. 'I confirm receipt of item X for order {cid}.'"
        )
    if exp_label == "ReleasePayment":
        return (
            "Send ReleasePayment to Seller. Receiver: Seller. Label: ReleasePayment.\n"
            "Payload must instruct release of escrowed funds to the Seller for the referenced order, "
            f"e.g. 'Please release escrowed funds $AMOUNT to seller for order {cid} upon confirmation.'"
        )
    if exp_label == "PaymentReceived":
        return (
            "Send PaymentReceived to Escrow. Receiver: Escrow. Label: PaymentReceived.\n"
            "Payload must confirm you received released funds, "
            f"e.g. 'I confirm receipt of payment $AMOUNT for order {cid}.'"
        )
    if exp_label == "SettlementComplete":
        return (
            "Send SettlementComplete to Buyer. Receiver: Buyer. Label: SettlementComplete.\n"
            f"Payload must notify buyer that settlement is complete, e.g. 'Settlement complete for order {cid}.'"
        )

    # Fallback guidance
    return f"Send {exp_label} to {exp_receiver}. Payload: brief business message referencing order {cid}."
