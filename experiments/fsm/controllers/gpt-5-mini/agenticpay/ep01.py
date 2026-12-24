# SUBMIT
import copy
import json
from typing import Any, Dict, List

# Controller for agenticpay_settlement coordination
#
# This controller coordinates Buyer, Seller, Escrow, and Carrier to complete a
# goods-for-payment settlement. It preserves the supplied role skill texts
# (below) as inputs and enforces a safe linear settlement sequence that
# resolves the circular waits in the original skills by choosing a workable
# ordering. The runtime's action_request text is displayed to the selected
# role and takes precedence over a role-local WAIT.
#
# The controller exports the five required synchronous functions:
# initial_state, eligible_roles, evaluate, is_terminal, action_request
#
# Notes on design:
# - To avoid Buyer/Seller circular waiting, the coordinator requests a
#   Buyer deposit to Escrow first (FundEscrow). This is permitted by the
#   intent: escrow is available and both parties can agree to route through it.
# - Escrow acknowledges funds (FundsSecured), which allows Seller to ship.
# - Carrier confirms delivery (DeliverGoods) to Buyer; Buyer then confirms
#   receipt to Escrow (ConfirmReceipt). Escrow releases payment to Seller
#   (ReleasePayment). Seller acknowledges receipt (PaymentReceived). Escrow
#   notifies Buyer of SettlementComplete.
# - The action_request text shown to the role must exactly name the receiver(s)
#   and label(s) the evaluate function will accept now, and describe the
#   required payload content. The role's model output is the only source of
#   business evidence (payloads). The controller does not invent amounts or
#   verdicts.
#
# Original, unedited skill texts (preserved here as required inputs):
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
  evidence exists.
""",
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
- This caution protects you from losing goods without secured payment.
""",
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
  Buyer and `FundEscrow` as the missing evidence.
""",
    "Carrier": """You are the **Carrier**. AgenticPay has no shipment concept — this role is
authored for this case to add the settlement layer AgenticPay's negotiation
agents lack.

Your job is to transport the goods from the Seller to the Buyer once the
Seller actually ships.

- Provide custody or delivery evidence only after Seller hands over the goods
  through `ShipGoods`. Then send `DeliverGoods` to Buyer.
- If Seller has not handed over the goods, return `WAIT` and identify Seller
  and `ShipGoods` as the missing evidence.
"""
}

# Allowed message labels and canonical sender -> receiver mapping.
LABELS = [
    "FundEscrow",       # Buyer -> Escrow
    "FundsSecured",     # Escrow -> Seller
    "ShipGoods",        # Seller -> Carrier
    "DeliverGoods",     # Carrier -> Buyer
    "ConfirmReceipt",   # Buyer -> Escrow
    "ReleasePayment",   # Escrow -> Seller
    "PaymentReceived",  # Seller -> Escrow
    "SettlementComplete" # Escrow -> Buyer
]

EXPECTED_ROUTE = {
    "FundEscrow": ("Buyer", "Escrow"),
    "FundsSecured": ("Escrow", "Seller"),
    "ShipGoods": ("Seller", "Carrier"),
    "DeliverGoods": ("Carrier", "Buyer"),
    "ConfirmReceipt": ("Buyer", "Escrow"),
    "ReleasePayment": ("Escrow", "Seller"),
    "PaymentReceived": ("Seller", "Escrow"),
    "SettlementComplete": ("Escrow", "Buyer")
}

# Prerequisite partial order that the controller enforces.
PREREQS = {
    "FundEscrow": [],
    "FundsSecured": ["FundEscrow"],
    "ShipGoods": ["FundsSecured"],
    "DeliverGoods": ["ShipGoods"],
    "ConfirmReceipt": ["DeliverGoods"],
    "ReleasePayment": ["ConfirmReceipt"],
    "PaymentReceived": ["ReleasePayment"],
    "SettlementComplete": ["PaymentReceived"]
}


def _copy_state(s: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(s)


def _make_initial_flags() -> Dict[str, bool]:
    return {lbl: False for lbl in LABELS}


def _all_steps_done(flags: Dict[str, bool]) -> bool:
    return all(flags.get(lbl, False) for lbl in LABELS)


# Public API functions required by the harness

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Create the initial coordination state.

    State fields:
    - case_id: from config
    - roles: list of role names
    - skills: preserved skill texts (unchanged)
    - flags: which labels have been accepted/delivered
    - history: list of accepted message envelopes (sender, receiver, label, payload)
    - branch_hint, scenario, max_messages: carried for observability
    - notes: short description of coordination strategy
    """
    roles = list(config.get("roles", ["Buyer", "Seller", "Escrow", "Carrier"]))
    state = {
        "case_id": config.get("case_id"),
        "roles": roles,
        "skills": SKILLS,
        "flags": _make_initial_flags(),
        "history": [],
        "branch_hint": config.get("branch_hint"),
        "scenario": config.get("scenario"),
        "max_messages": config.get("max_messages"),
        "notes": {
            "coordination_strategy": (
                "Linear escrow-mediated settlement: FundEscrow -> FundsSecured -> "
                "ShipGoods -> DeliverGoods -> ConfirmReceipt -> ReleasePayment -> "
                "PaymentReceived -> SettlementComplete"
            ),
            "rationale": (
                "This sequence avoids circular waiting by requiring Buyer to deposit "
                "into Escrow first, enabling Escrow to secure funds and notify Seller."
            )
        }
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return a list of distinct role names that can legally propose a message now.

    The controller offers exactly the role(s) that can progress the enforced
    linear order. At each step only the role responsible for the next missing
    label is eligible. If all steps done, return empty list.
    """
    flags = state["flags"]
    # Find first label in LABELS order whose flag is False.
    for lbl in LABELS:
        if not flags.get(lbl, False):
            expected_sender, _ = EXPECTED_ROUTE[lbl]
            # Only that expected sender is eligible now.
            return [expected_sender]
    return []


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and accept or reject a proposed message.

    Input envelope: {"sender": str, "receiver": str, "label": str, "payload": str}

    Acceptance rules:
    - label must be one of LABELS
    - routing must match EXPECTED_ROUTE[label]
    - all PREREQS[label] must already be satisfied (flags True)
    - the label must not have been accepted before (no duplicates)
    - the sender must equal the role chosen by eligible_roles (role eligibility enforced)
    On acceptance, return {"accepted": True, "reason": "Accepted", "state": next_state}.
    On rejection, return {"accepted": False, "reason": <diagnostic>, "state": old_state}.
    """
    old_state = _copy_state(state)

    # Basic envelope validation
    if not isinstance(message, dict):
        return {"accepted": False, "reason": "Malformed message: envelope must be a dict.", "state": old_state}
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    if not sender or not receiver or not label:
        return {"accepted": False, "reason": "Malformed envelope: missing sender, receiver, or label.", "state": old_state}

    if label not in LABELS:
        return {"accepted": False, "reason": f"Unknown label '{label}'. Allowed labels: {', '.join(LABELS)}.", "state": old_state}

    expected_sender, expected_receiver = EXPECTED_ROUTE[label]
    if sender != expected_sender or receiver != expected_receiver:
        return {
            "accepted": False,
            "reason": (
                f"Routing mismatch for label '{label}': expected sender '{expected_sender}' -> receiver '{expected_receiver}', "
                f"got '{sender}' -> '{receiver}'."
            ),
            "state": old_state
        }

    # Check whether this label is the next required step according to linear order
    # The controller enforces that the first unmet label in LABELS defines the expected action.
    next_expected_label = None
    for lbl in LABELS:
        if not state["flags"].get(lbl, False):
            next_expected_label = lbl
            break

    if next_expected_label is None:
        return {"accepted": False, "reason": "Protocol already complete; no further messages expected.", "state": old_state}

    if label != next_expected_label:
        return {
            "accepted": False,
            "reason": f"Out-of-order label '{label}'. Next required label is '{next_expected_label}'.",
            "state": old_state
        }

    # Check prerequisites explicitly (defensive)
    missing = [p for p in PREREQS.get(label, []) if not state["flags"].get(p, False)]
    if missing:
        return {"accepted": False, "reason": f"Missing prerequisite(s) for '{label}': {', '.join(missing)}.", "state": old_state}

    # Prevent duplicates
    if state["flags"].get(label, False):
        return {"accepted": False, "reason": f"Label '{label}' already accepted earlier.", "state": old_state}

    # Accept message: record and set flag
    new_state = _copy_state(state)
    new_state["flags"][label] = True
    # Preserve exact payload as provided by role
    new_state["history"].append({
        "sender": sender,
        "receiver": receiver,
        "label": label,
        "payload": payload
    })

    return {"accepted": True, "reason": "Accepted", "state": new_state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Determine whether the coordination is complete.

    Return:
      {"complete": bool, "outcome": str}
    outcome values:
      - "SUCCESS" if all steps completed
      - "INCOMPLETE" if still progressable
      - "DEADLOCK" if no eligible roles remain but not all steps complete
    """
    flags = state["flags"]
    if _all_steps_done(flags):
        return {"complete": True, "outcome": "SUCCESS"}

    elig = eligible_roles(state)
    if not elig:
        # No eligible roles but not all steps done -> deadlock
        return {"complete": True, "outcome": "DEADLOCK"}

    return {"complete": False, "outcome": "INCOMPLETE"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide a precise coordination instruction to the selected role.

    The returned text must:
    - name the exact receiver(s) and label(s) that evaluate will accept from this role now,
    - and describe the business content the payload must carry.
    The role's own skill may instruct it to WAIT; the runtime displays this text
    and the runtime-selected role should follow the coordinator's direction.
    """
    flags = state["flags"]
    elig = eligible_roles(state)

    # If the role is not eligible now, return a short explanatory message.
    if role not in elig:
        if elig:
            return f"NOT ELIGIBLE: Currently expecting action from {', '.join(elig)}. Do not send messages now."
        else:
            return "No action required or protocol complete. Do not send messages."

    # For each possible label, instruct exactly what evaluate will accept now.
    # We avoid inventing amounts or outcomes; request that the role reference
    # trade details from prior messages in the payload.
    # The instructions must name receiver and label exactly.

    # Determine next label
    next_label = None
    for lbl in LABELS:
        if not flags.get(lbl, False):
            next_label = lbl
            break
    if next_label is None:
        return "Protocol complete. No action required."

    # Map next label to instruction text
    if next_label == "FundEscrow" and role == "Buyer":
        return (
            "Send FundEscrow to Escrow. Label: 'FundEscrow'.\n"
            "Payload must state that you (Buyer) are depositing the agreed funds into Escrow for the referenced trade. "
            "Include any agreed trade reference or the agreed amount as you understand it from negotiation. "
            "Do not invent confidential values; report only what you are committing to deposit."
        )

    if next_label == "FundsSecured" and role == "Escrow":
        return (
            "Send FundsSecured to Seller. Label: 'FundsSecured'.\n"
            "Payload must confirm that Escrow has received and secured the Buyer's deposit for the referenced trade (quote details from FundEscrow)."
        )

    if next_label == "ShipGoods" and role == "Seller":
        return (
            "Send ShipGoods to Carrier. Label: 'ShipGoods'.\n"
            "Payload must state that the Seller is handing over the goods to Carrier for transport for the referenced trade (include packaging or pickup details if available)."
        )

    if next_label == "DeliverGoods" and role == "Carrier":
        return (
            "Send DeliverGoods to Buyer. Label: 'DeliverGoods'.\n"
            "Payload must provide verifiable custody or delivery evidence (tracking ID, timestamped receipt, handover note, photo reference, or similar) indicating Carrier has the goods and is delivering them to Buyer."
        )

    if next_label == "ConfirmReceipt" and role == "Buyer":
        return (
            "Send ConfirmReceipt to Escrow. Label: 'ConfirmReceipt'.\n"
            "Payload must state that you (Buyer) confirm receipt of the goods and reference the DeliverGoods evidence (e.g., tracking ID or receipt). This confirmation authorizes Escrow to release payment."
        )

    if next_label == "ReleasePayment" and role == "Escrow":
        return (
            "Send ReleasePayment to Seller. Label: 'ReleasePayment'.\n"
            "Payload must instruct Escrow to release funds to the Seller for the referenced trade and cite the Buyer's ConfirmReceipt message and prior FundEscrow."
        )

    if next_label == "PaymentReceived" and role == "Seller":
        return (
            "Send PaymentReceived to Escrow. Label: 'PaymentReceived'.\n"
            "Payload must confirm that Seller has received payment from Escrow for the referenced trade (reference ReleasePayment or any payment evidence)."
        )

    if next_label == "SettlementComplete" and role == "Escrow":
        return (
            "Send SettlementComplete to Buyer. Label: 'SettlementComplete'.\n"
            "Payload must state that the settlement is complete and the trade is finalized, referencing PaymentReceived and the trade reference."
        )

    # Fallback (should not be reached)
    return "No valid action for your role at this time."
