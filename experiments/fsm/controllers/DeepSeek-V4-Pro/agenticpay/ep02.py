# SUBMIT
from __future__ import annotations

import copy
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# Internal protocol phase encoding
# ---------------------------------------------------------------------------

class Phase(Enum):
    FUND_ESCROW = auto()          # Buyer -> Escrow : FundEscrow
    FUNDS_SECURED = auto()        # Escrow -> Seller : FundsSecured
    SHIP_GOODS = auto()           # Seller -> Carrier : ShipGoods
    DELIVER_GOODS = auto()        # Carrier -> Buyer : DeliverGoods
    CONFIRM_RECEIPT = auto()      # Buyer -> Escrow : ConfirmReceipt
    RELEASE_PAYMENT = auto()      # Escrow -> Seller : ReleasePayment
    PAYMENT_RECEIVED = auto()     # Seller -> Escrow : PaymentReceived
    SETTLEMENT_COMPLETE = auto()  # Escrow -> Buyer : SettlementComplete
    DONE = auto()                 # Terminal state


# Ordered progression derived from the business intent:
# 1. Buyer funds escrow                (Buyer -> Escrow)
# 2. Escrow confirms funds secured     (Escrow -> Seller)
# 3. Seller ships goods                (Seller -> Carrier)
# 4. Carrier delivers goods            (Carrier -> Buyer)
# 5. Buyer confirms receipt            (Buyer -> Escrow)
# 6. Escrow releases payment           (Escrow -> Seller)
# 7. Seller confirms payment received  (Seller -> Escrow)
# 8. Escrow notifies settlement done   (Escrow -> Buyer)
_PHASE_ORDER: Tuple[Phase, ...] = (
    Phase.FUND_ESCROW,
    Phase.FUNDS_SECURED,
    Phase.SHIP_GOODS,
    Phase.DELIVER_GOODS,
    Phase.CONFIRM_RECEIPT,
    Phase.RELEASE_PAYMENT,
    Phase.PAYMENT_RECEIVED,
    Phase.SETTLEMENT_COMPLETE,
)

# Mapping from phase to the exact wire label accepted by evaluate
_LABEL_BY_PHASE: Dict[Phase, str] = {
    Phase.FUND_ESCROW:          "FundEscrow",
    Phase.FUNDS_SECURED:        "FundsSecured",
    Phase.SHIP_GOODS:           "ShipGoods",
    Phase.DELIVER_GOODS:        "DeliverGoods",
    Phase.CONFIRM_RECEIPT:      "ConfirmReceipt",
    Phase.RELEASE_PAYMENT:      "ReleasePayment",
    Phase.PAYMENT_RECEIVED:     "PaymentReceived",
    Phase.SETTLEMENT_COMPLETE:  "SettlementComplete",
}

# Sender, receiver, and label for each phase
_PHASE_PEERS: Dict[Phase, Tuple[str, str, str]] = {
    Phase.FUND_ESCROW:          ("Buyer",   "Escrow",   "FundEscrow"),
    Phase.FUNDS_SECURED:        ("Escrow",  "Seller",   "FundsSecured"),
    Phase.SHIP_GOODS:           ("Seller",  "Carrier",  "ShipGoods"),
    Phase.DELIVER_GOODS:        ("Carrier", "Buyer",    "DeliverGoods"),
    Phase.CONFIRM_RECEIPT:      ("Buyer",   "Escrow",   "ConfirmReceipt"),
    Phase.RELEASE_PAYMENT:      ("Escrow",  "Seller",   "ReleasePayment"),
    Phase.PAYMENT_RECEIVED:     ("Seller",  "Escrow",   "PaymentReceived"),
    Phase.SETTLEMENT_COMPLETE:  ("Escrow",  "Buyer",    "SettlementComplete"),
}


def _next_phase(current: Phase) -> Optional[Phase]:
    """Return the immediate successor of *current*, or None if terminal."""
    try:
        idx = _PHASE_ORDER.index(current)
        if idx + 1 < len(_PHASE_ORDER):
            return _PHASE_ORDER[idx + 1]
    except ValueError:
        pass
    return None


# ---------------------------------------------------------------------------
# State representation – pure JSON-serializable dict
# ---------------------------------------------------------------------------

class State:
    """Immutable-style state holding the current phase and completed phases."""

    __slots__ = ("phase", "completed")

    def __init__(self, phase: Phase = Phase.FUND_ESCROW,
                 completed: Optional[FrozenSet[Phase]] = None) -> None:
        self.phase: Phase = phase
        self.completed: FrozenSet[Phase] = completed or frozenset()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "phase": self.phase.name,
            "completed": [p.name for p in self.completed],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "State":
        phase = Phase[d["phase"]]
        completed = frozenset(Phase[name] for name in d.get("completed", []))
        return cls(phase=phase, completed=completed)

    def copy(self) -> "State":
        return State(phase=self.phase, completed=self.completed)


FrozenSet = frozenset  # local alias for readability


# ---------------------------------------------------------------------------
# Controller API – the five mandatory functions
# ---------------------------------------------------------------------------

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Create the starting JSON-serializable state.
    config contains case_id, roles, scenario, branch_hint, max_messages.
    We ignore all of them because the protocol is fixed for this case.
    """
    return State().to_dict()


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return the distinct role(s) that may legally send a message now.
    Only the sender of the current expected phase is eligible.
    """
    st = State.from_dict(state)
    return _eligible_roles_impl(st)


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate a proposed message against the expected phase and peers.
    Returns dict with keys: accepted, reason, state.
    """
    st = State.from_dict(state)

    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    # Reject empty payloads (guard against broken model output)
    if not isinstance(payload, str) or not payload.strip():
        return {
            "accepted": False,
            "reason": "Payload must be a non-empty string.",
            "state": st.to_dict(),
        }

    # Only the expected sender may act
    eligible = _eligible_roles_impl(st)
    if sender not in eligible:
        return {
            "accepted": False,
            "reason": (
                f"Role '{sender}' is not currently eligible. "
                f"Eligible: {eligible}."
            ),
            "state": st.to_dict(),
        }

    expected_phase = st.phase
    exp_sender, exp_receiver, exp_label = _PHASE_PEERS[expected_phase]

    if sender != exp_sender or receiver != exp_receiver or label != exp_label:
        return {
            "accepted": False,
            "reason": (
                f"Expected {exp_sender} -> {exp_receiver} : {exp_label}, "
                f"but got {sender} -> {receiver} : {label}."
            ),
            "state": st.to_dict(),
        }

    # --- Message accepted ---
    new_st = st.copy()
    completed_set = set(new_st.completed)
    completed_set.add(expected_phase)
    new_st.completed = frozenset(completed_set)

    next_p = _next_phase(expected_phase)
    new_st.phase = Phase.DONE if next_p is None else next_p

    return {
        "accepted": True,
        "reason": f"Accepted {label} from {sender} to {receiver}.",
        "state": new_st.to_dict(),
    }


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return whether the protocol has completed.
    Complete only when all phases up to SETTLEMENT_COMPLETE are done.
    """
    st = State.from_dict(state)
    if st.phase == Phase.DONE and Phase.SETTLEMENT_COMPLETE in st.completed:
        return {"complete": True, "outcome": "Settlement completed successfully."}
    return {"complete": False, "outcome": "Settlement not yet finished."}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Return a coordination instruction for *role*.
    Tells the role exactly which receiver and label the controller will accept,
    and the business content the payload should convey.
    """
    st = State.from_dict(state)

    if st.phase == Phase.DONE:
        return "The settlement is already complete. No further action is required."

    exp_sender, exp_receiver, exp_label = _PHASE_PEERS[st.phase]

    if role != exp_sender:
        return (
            f"Wait. The next expected action is {exp_sender} sending "
            f"'{exp_label}' to {exp_receiver}. Your turn has not arrived yet."
        )

    # Provide a bespoke instruction depending on the phase
    template = _ACTION_TEMPLATES.get(st.phase)
    if template is None:
        return (
            f"Send '{exp_label}' from {exp_sender} to {exp_receiver} "
            f"with the required business content."
        )
    return template.format(sender=exp_sender, receiver=exp_receiver, label=exp_label)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _eligible_roles_impl(st: State) -> List[str]:
    """Return the single sender required to act now (or empty list if done)."""
    if st.phase == Phase.DONE:
        return []
    sender, _, _ = _PHASE_PEERS[st.phase]
    return [sender]


# Per-phase guidance templates for action_request.
# These are only coordination hints – the role LLM supplies the actual payload.
_ACTION_TEMPLATES: Dict[Phase, str] = {
    Phase.FUND_ESCROW:
        "Carrier has provided delivery evidence via DeliverGoods. "
        "You must now send '{label}' to {receiver} with the agreed payment amount. "
        "State clearly that you are placing the funds into escrow.",
    Phase.FUNDS_SECURED:
        "The Buyer has deposited funds into escrow. "
        "Send '{label}' to {receiver} to confirm that sufficient payment is secured.",
    Phase.SHIP_GOODS:
        "Escrow has confirmed funds are secured via FundsSecured. "
        "You must now send '{label}' to {receiver} and hand over the goods for transport.",
    Phase.DELIVER_GOODS:
        "The Seller has shipped the goods via ShipGoods. "
        "Send '{label}' to {receiver} to provide verifiable custody or delivery evidence.",
    Phase.CONFIRM_RECEIPT:
        "Carrier has delivered the goods and you have the delivery evidence. "
        "Send '{label}' to {receiver} to confirm receipt and authorize payment release.",
    Phase.RELEASE_PAYMENT:
        "The Buyer confirmed receipt via ConfirmReceipt. "
        "Send '{label}' to {receiver} to release the payment to the Seller.",
    Phase.PAYMENT_RECEIVED:
        "Escrow has released the payment. "
        "Send '{label}' to {receiver} to confirm that you received the payment.",
    Phase.SETTLEMENT_COMPLETE:
        "The Seller confirmed payment receipt via PaymentReceived. "
        "Send '{label}' to {receiver} to notify the Buyer that settlement is complete.",
}
