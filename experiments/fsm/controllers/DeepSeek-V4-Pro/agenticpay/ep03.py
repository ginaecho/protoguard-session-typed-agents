# SUBMIT
"""
Settlement controller for AgenticPay goods-for-payment case.

Coordinates Buyer, Seller, Escrow, and Carrier through a strict multi-phase
protocol that breaks the circular wait described in the skills without
requiring a trusted global sequencer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Set
import re

# ---------------------------------------------------------------------------
# Protocol phases
# ---------------------------------------------------------------------------

class Phase(Enum):
    """Phases move strictly forward; each phase has exactly one required message."""
    INIT                = auto()   # No message sent yet — Buyer must fund Escrow
    FUNDS_SECURED       = auto()   # Escrow told Seller funds are secured
    GOODS_SHIPPED       = auto()   # Seller shipped goods to Carrier
    GOODS_DELIVERED     = auto()   # Carrier delivered goods to Buyer
    RELEASE_REQUESTED   = auto()   # Buyer confirmed receipt → Escrow must release payment
    PAYMENT_RECEIVED    = auto()   # Seller confirmed payment to Escrow
    SETTLEMENT_COMPLETE = auto()   # Escrow sent SettlementComplete to Buyer

# ---------------------------------------------------------------------------
# Controller state
# ---------------------------------------------------------------------------

@dataclass
class State:
    phase: Phase = Phase.INIT

    # Messages accepted in the *current* phase (cleared on phase advance)
    accepted: Set[str] = field(default_factory=set)
    # Format: "sender:receiver:label"

    # Acquired business facts
    agreed_amount: Optional[str] = None   # e.g. "$450"

    # ---- helpers ----
    def accepted_send(self, sender: str, receiver: str, label: str) -> bool:
        return f"{sender}:{receiver}:{label}" in self.accepted

    def mark_accepted(self, sender: str, receiver: str, label: str) -> None:
        self.accepted.add(f"{sender}:{receiver}:{label}")

    def advance_phase(self, next_phase: Phase) -> None:
        """Move to next_phase and clear per-phase evidence."""
        self.phase = next_phase
        self.accepted.clear()

# ---------------------------------------------------------------------------
# Public API required by the harness
# ---------------------------------------------------------------------------

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """Create a fresh coordinator state."""
    return _serialize(State())


def eligible_roles(state_dict: Dict[str, Any]) -> List[str]:
    """
    Return distinct role names that may legally send a message *right now*,
    considering the current phase and which prior messages have been accepted.
    The list preserves a stable order for deterministic rotation.
    """
    st = _deserialize(state_dict)
    roles: List[str] = []

    # Buyer
    if st.phase == Phase.INIT:
        roles.append("Buyer")                      # FundEscrow
    elif st.phase == Phase.GOODS_DELIVERED:
        roles.append("Buyer")                      # ConfirmReceipt

    # Seller
    if st.phase == Phase.FUNDS_SECURED:
        roles.append("Seller")                     # ShipGoods
    elif st.phase == Phase.RELEASE_REQUESTED:
        roles.append("Seller")                     # PaymentReceived

    # Escrow
    if (st.phase == Phase.INIT
            and st.accepted_send("Buyer", "Escrow", "FundEscrow")):
        roles.append("Escrow")                     # FundsSecured (fan‑in: Buyer first)
    elif (st.phase == Phase.GOODS_DELIVERED
            and st.accepted_send("Buyer", "Escrow", "ConfirmReceipt")):
        roles.append("Escrow")                     # ReleasePayment (fan‑in: Buyer first)
    elif (st.phase == Phase.PAYMENT_RECEIVED
            and st.accepted_send("Seller", "Escrow", "PaymentReceived")):
        roles.append("Escrow")                     # SettlementComplete (fan‑in: Seller first)

    # Carrier
    if st.phase == Phase.GOODS_SHIPPED:
        roles.append("Carrier")                    # DeliverGoods

    return _deduplicate_preserve_order(roles)


def evaluate(state_dict: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate a proposed message against business rules, phase order,
    and fan‑in constraints.  Return updated state on acceptance.
    """
    st = _deserialize(state_dict)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    # Basic sanity
    valid_roles = {"Buyer", "Seller", "Escrow", "Carrier"}
    if sender not in valid_roles:
        return _reject(st, f"Unknown sender '{sender}'")
    if receiver not in valid_roles:
        return _reject(st, f"Unknown receiver '{receiver}'")
    if sender == receiver:
        return _reject(st, "Sender and receiver must differ")

    # ------------------------------------------------------------------
    # 1. Buyer → Escrow : FundEscrow   (phase INIT)
    # ------------------------------------------------------------------
    if sender == "Buyer" and receiver == "Escrow" and label == "FundEscrow":
        if st.phase != Phase.INIT:
            return _reject(st, "FundEscrow only allowed in INIT phase")
        amount = _extract_amount(payload)
        if amount is None:
            return _reject(st,
                           "Payload must mention an agreed amount (e.g., '$450')")
        # Set amount once; enforce consistency thereafter
        if st.agreed_amount is None:
            st.agreed_amount = amount
        elif st.agreed_amount != amount:
            return _reject(st,
                           f"Amount mismatch: expected '{st.agreed_amount}', got '{amount}'")
        st.mark_accepted(sender, receiver, label)
        # Phase remains INIT until Escrow sends FundsSecured
        return _accept(st)

    # ------------------------------------------------------------------
    # 2. Escrow → Seller : FundsSecured   (phase INIT, fan‑in satisfied)
    # ------------------------------------------------------------------
    if sender == "Escrow" and receiver == "Seller" and label == "FundsSecured":
        if st.phase != Phase.INIT:
            return _reject(st, "FundsSecured only allowed when awaiting Escrow response")
        if not st.accepted_send("Buyer", "Escrow", "FundEscrow"):
            return _reject(st, "Buyer must send FundEscrow before FundsSecured")
        # Escrow must confirm the same amount
        if _extract_amount(payload) != st.agreed_amount:
            return _reject(st,
                           "Escrow must confirm the agreed amount in FundsSecured")
        st.advance_phase(Phase.FUNDS_SECURED)
        st.mark_accepted(sender, receiver, label)
        return _accept(st)

    # ------------------------------------------------------------------
    # 3. Seller → Carrier : ShipGoods   (phase FUNDS_SECURED)
    # ------------------------------------------------------------------
    if sender == "Seller" and receiver == "Carrier" and label == "ShipGoods":
        if st.phase != Phase.FUNDS_SECURED:
            return _reject(st, "ShipGoods only allowed after FundsSecured")
        st.advance_phase(Phase.GOODS_SHIPPED)
        st.mark_accepted(sender, receiver, label)
        return _accept(st)

    # ------------------------------------------------------------------
    # 4. Carrier → Buyer : DeliverGoods   (phase GOODS_SHIPPED)
    # ------------------------------------------------------------------
    if sender == "Carrier" and receiver == "Buyer" and label == "DeliverGoods":
        if st.phase != Phase.GOODS_SHIPPED:
            return _reject(st, "DeliverGoods only allowed after ShipGoods")
        # Payload should reference delivery or custody
        if not _contains_delivery_evidence(payload):
            return _reject(st, "Carrier must reference delivery/custody evidence")
        st.advance_phase(Phase.GOODS_DELIVERED)
        st.mark_accepted(sender, receiver, label)
        return _accept(st)

    # ------------------------------------------------------------------
    # 5. Buyer → Escrow : ConfirmReceipt   (phase GOODS_DELIVERED)
    # ------------------------------------------------------------------
    if sender == "Buyer" and receiver == "Escrow" and label == "ConfirmReceipt":
        if st.phase != Phase.GOODS_DELIVERED:
            return _reject(st, "ConfirmReceipt only allowed after goods delivered")
        # Buyer must confirm receipt referencing delivery
        if not _contains_delivery_evidence(payload):
            return _reject(st, "Buyer must reference the delivery evidence")
        st.mark_accepted(sender, receiver, label)
        # Phase stays GOODS_DELIVERED until Escrow sends ReleasePayment
        return _accept(st)

    # ------------------------------------------------------------------
    # 6. Escrow → Seller : ReleasePayment   (phase GOODS_DELIVERED, fan‑in)
    # ------------------------------------------------------------------
    if sender == "Escrow" and receiver == "Seller" and label == "ReleasePayment":
        if st.phase != Phase.GOODS_DELIVERED:
            return _reject(st, "ReleasePayment only allowed after ConfirmReceipt")
        if not st.accepted_send("Buyer", "Escrow", "ConfirmReceipt"):
            return _reject(st, "Buyer must send ConfirmReceipt before ReleasePayment")
        st.advance_phase(Phase.RELEASE_REQUESTED)
        st.mark_accepted(sender, receiver, label)
        return _accept(st)

    # ------------------------------------------------------------------
    # 7. Seller → Escrow : PaymentReceived   (phase RELEASE_REQUESTED)
    # ------------------------------------------------------------------
    if sender == "Seller" and receiver == "Escrow" and label == "PaymentReceived":
        if st.phase != Phase.RELEASE_REQUESTED:
            return _reject(st, "PaymentReceived only allowed after ReleasePayment")
        st.mark_accepted(sender, receiver, label)
        # Phase stays RELEASE_REQUESTED until Escrow sends SettlementComplete.
        # (We actually transition to PAYMENT_RECEIVED only when Escrow acts,
        #  but for symmetry kept RELEASE_REQUESTED as the gate for Seller.
        #  The phase advances when SettlementComplete is accepted.)
        # Advance to PAYMENT_RECEIVED once Seller has confirmed
        st.phase = Phase.PAYMENT_RECEIVED
        st.accepted.clear()               # reset fan‑in for next stage
        st.mark_accepted(sender, receiver, label)
        return _accept(st)

    # ------------------------------------------------------------------
    # 8. Escrow → Buyer : SettlementComplete   (phase PAYMENT_RECEIVED, fan‑in)
    # ------------------------------------------------------------------
    if sender == "Escrow" and receiver == "Buyer" and label == "SettlementComplete":
        if st.phase != Phase.PAYMENT_RECEIVED:
            return _reject(st, "SettlementComplete only allowed after PaymentReceived")
        if not st.accepted_send("Seller", "Escrow", "PaymentReceived"):
            return _reject(st,
                           "Seller must send PaymentReceived before SettlementComplete")
        st.advance_phase(Phase.SETTLEMENT_COMPLETE)
        st.mark_accepted(sender, receiver, label)
        return _accept(st)

    # Unknown combination
    return _reject(st,
                   f"Invalid or out‑of‑order message '{label}' from {sender} to {receiver}")


def is_terminal(state_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Check whether all settlement obligations have been fulfilled."""
    st = _deserialize(state_dict)
    if st.phase == Phase.SETTLEMENT_COMPLETE:
        return {"complete": True, "outcome": "Settlement completed successfully"}
    return {"complete": False, "outcome": "In progress"}


def action_request(state_dict: Dict[str, Any], role: str) -> str:
    """
    Return a concise coordination request telling `role` exactly what to do
    next so that `evaluate` will accept the message.
    """
    st = _deserialize(state_dict)

    if role == "Buyer":
        if st.phase == Phase.INIT and not st.accepted_send("Buyer", "Escrow", "FundEscrow"):
            return (
                "Send FundEscrow to Escrow with the exact agreed amount "
                "(e.g., '$450'). This places funds in escrow to start the settlement."
            )
        if st.phase == Phase.GOODS_DELIVERED:
            return (
                "Send ConfirmReceipt to Escrow confirming you received the goods "
                "based on Carrier's DeliverGoods evidence."
            )
        return "No action required from Buyer at this moment."

    if role == "Seller":
        if st.phase == Phase.FUNDS_SECURED:
            return (
                "Send ShipGoods to Carrier to hand over the goods for delivery."
            )
        if st.phase == Phase.RELEASE_REQUESTED:
            return (
                "Send PaymentReceived to Escrow confirming you have received "
                "the payment."
            )
        return "No action required from Seller at this moment."

    if role == "Escrow":
        if (st.phase == Phase.INIT
                and st.accepted_send("Buyer", "Escrow", "FundEscrow")
                and not st.accepted_send("Escrow", "Seller", "FundsSecured")):
            return (
                "Send FundsSecured to Seller confirming the agreed amount is secured."
            )
        if (st.phase == Phase.GOODS_DELIVERED
                and st.accepted_send("Buyer", "Escrow", "ConfirmReceipt")
                and not st.accepted_send("Escrow", "Seller", "ReleasePayment")):
            return (
                "Send ReleasePayment to Seller releasing the funds."
            )
        if (st.phase == Phase.PAYMENT_RECEIVED
                and st.accepted_send("Seller", "Escrow", "PaymentReceived")
                and not st.accepted_send("Escrow", "Buyer", "SettlementComplete")):
            return (
                "Send SettlementComplete to Buyer to close the settlement."
            )
        return "Wait – the required prior message has not arrived yet."

    if role == "Carrier":
        if st.phase == Phase.GOODS_SHIPPED:
            return (
                "Send DeliverGoods to Buyer providing custody/delivery evidence."
            )
        return "Wait – Seller has not shipped the goods yet."

    return "No action required."


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _serialize(st: State) -> Dict[str, Any]:
    return {
        "phase": st.phase.name,
        "accepted": sorted(st.accepted),        # deterministic serialisation
        "agreed_amount": st.agreed_amount,
    }


def _deserialize(d: Dict[str, Any]) -> State:
    st = State()
    st.phase = Phase[d["phase"]]
    st.accepted = set(d.get("accepted", []))
    st.agreed_amount = d.get("agreed_amount")
    return st


def _accept(st: State) -> Dict[str, Any]:
    return {"accepted": True, "reason": "", "state": _serialize(st)}


def _reject(st: State, reason: str) -> Dict[str, Any]:
    return {"accepted": False, "reason": reason, "state": _serialize(st)}


def _extract_amount(payload: str) -> Optional[str]:
    """Naively pull the first dollar amount from the payload text."""
    match = re.search(r'\$[\d,]+(?:\.\d+)?', payload)
    return match.group(0) if match else None


def _contains_delivery_evidence(payload: str) -> bool:
    """Check that payload references delivery or custody."""
    lowered = payload.lower()
    return "deliver" in lowered or "custody" in lowered or "ship" in lowered


def _deduplicate_preserve_order(items: List[str]) -> List[str]:
    """Return list with duplicates removed, preserving first occurrence order."""
    seen: Set[str] = set()
    result: List[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result
