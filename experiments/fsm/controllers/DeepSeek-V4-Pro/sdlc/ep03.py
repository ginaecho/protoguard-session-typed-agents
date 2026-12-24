# SUBMIT
import json
import re
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from enum import Enum, auto

# ---------------------------------------------------------------------------
# Domain constants from the skills and intent
# ---------------------------------------------------------------------------
REVIEWERS = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]

VERDICT_OK = "OK"
VERDICT_NO = "NO"

# ---------------------------------------------------------------------------
# State machine phases
# ---------------------------------------------------------------------------
class Phase(Enum):
    AUTHOR_NOTIFYING = auto()       # Author is notifying reviewers one-by-one this round
    REVIEW_IN_PROGRESS = auto()     # All four notified; waiting for verdicts
    AWAIT_MERGER_DECISION = auto()  # All four verdicts received; Merger must decide
    CORRECTION_REQUESTED = auto()   # Exactly one NO; Author must start new round
    APPROVED = auto()               # Zero NO verdicts; DevOps may deploy
    REJECTED = auto()               # Two or more NO verdicts; DevOps must withhold
    DEPLOYED = auto()               # DevOps confirmed deployment
    WITHHELD = auto()               # DevOps confirmed withholding

# ---------------------------------------------------------------------------
# Controller state
# ---------------------------------------------------------------------------
@dataclass
class State:
    phase: Phase
    round_number: int = 1

    # Verdicts collected in the current round: reviewer -> "OK"/"NO"
    current_verdicts: Dict[str, str] = field(default_factory=dict)

    # Reviewers already notified by the Author this round (ordered set simulation)
    notified_reviewers: List[str] = field(default_factory=list)

    # Merger has issued its decision for the current round
    merger_decision_sent: bool = False

    # DevOps has confirmed deployment or withholding
    devops_confirmed: bool = False

    # For the CORRECTION_REQUESTED phase: track that the Author has started the new round
    new_round_started: bool = False

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def initial_state(config: dict) -> dict:
    """Return JSON-serializable state for a fresh run."""
    st = State(phase=Phase.AUTHOR_NOTIFYING, round_number=1)
    return _serialize(st)

def eligible_roles(state: dict) -> List[str]:
    """Return distinct role names that may legally propose a message now."""
    st = _deserialize(state)
    roles: List[str] = []

    if st.phase == Phase.AUTHOR_NOTIFYING:
        roles.append("Author")

    elif st.phase == Phase.REVIEW_IN_PROGRESS:
        # Any reviewer who hasn't submitted a verdict this round
        for r in REVIEWERS:
            if r not in st.current_verdicts:
                roles.append(r)

    elif st.phase == Phase.AWAIT_MERGER_DECISION:
        if not st.merger_decision_sent:
            roles.append("Merger")

    elif st.phase == Phase.CORRECTION_REQUESTED:
        if not st.new_round_started:
            roles.append("Author")

    elif st.phase == Phase.APPROVED:
        if not st.devops_confirmed:
            roles.append("DevOps")

    elif st.phase == Phase.REJECTED:
        if not st.devops_confirmed:
            roles.append("DevOps")

    # DEPLOYED / WITHHELD — no further actions
    return roles

def evaluate(state: dict, message: dict) -> dict:
    """Validate proposed message and return {accepted, reason, state}."""
    st = _deserialize(state)
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    # -----------------------------------------------------------------------
    # Author: notify one reviewer
    # -----------------------------------------------------------------------
    if sender == "Author":
        if st.phase == Phase.CORRECTION_REQUESTED:
            # Transition to a new round; reset all round-specific state
            st.round_number += 1
            st.current_verdicts = {}
            st.notified_reviewers = []
            st.merger_decision_sent = False
            st.devops_confirmed = False
            st.new_round_started = True
            st.phase = Phase.AUTHOR_NOTIFYING

        if st.phase != Phase.AUTHOR_NOTIFYING:
            return _reject(state, "Author may only notify reviewers during the notification phase.")

        if receiver not in REVIEWERS:
            return _reject(state, f"Author must notify one of {REVIEWERS}, got '{receiver}'.")

        if label != "review_request":
            return _reject(state, f"Author must use label 'review_request', got '{label}'.")

        if not payload.strip():
            return _reject(state, "Author must provide a non‑empty review request payload.")

        if receiver in st.notified_reviewers:
            return _reject(state, f"Reviewer '{receiver}' already notified this round.")

        st.notified_reviewers.append(receiver)

        # After notifying all four, transition to review phase
        if len(st.notified_reviewers) == len(REVIEWERS):
            st.phase = Phase.REVIEW_IN_PROGRESS

        return _accept(state, st)

    # -----------------------------------------------------------------------
    # Reviewer: submit verdict
    # -----------------------------------------------------------------------
    if sender in REVIEWERS:
        if st.phase != Phase.REVIEW_IN_PROGRESS:
            return _reject(state, "Reviewer may only submit verdict during review phase.")

        if receiver != "Merger":
            return _reject(state, "Reviewer must send verdict to 'Merger'.")

        if label != "verdict":
            return _reject(state, "Reviewer must use label 'verdict'.")

        verdict = _extract_verdict(payload)
        if verdict is None:
            return _reject(state, "Reviewer payload must start with 'OK' or 'NO' and cite a concrete fact.")

        if sender in st.current_verdicts:
            return _reject(state, f"{sender} already submitted a verdict this round.")

        st.current_verdicts[sender] = verdict

        # If all four reviewers have reported, move to merger decision phase
        if len(st.current_verdicts) == len(REVIEWERS):
            st.phase = Phase.AWAIT_MERGER_DECISION

        return _accept(state, st)

    # -----------------------------------------------------------------------
    # Merger: announce decision
    # -----------------------------------------------------------------------
    if sender == "Merger":
        if st.phase != Phase.AWAIT_MERGER_DECISION:
            return _reject(state, "Merger may decide only after all four verdicts are received.")

        if st.merger_decision_sent:
            return _reject(state, "Merger already decided this round.")

        if receiver != "DevOps":
            return _reject(state, "Merger must send decision to 'DevOps'.")

        if label != "decision":
            return _reject(state, "Merger must use label 'decision'.")

        no_count = sum(1 for v in st.current_verdicts.values() if v == VERDICT_NO)
        payload_lower = payload.lower()

        if no_count == 0:
            if "approv" not in payload_lower:
                return _reject(state, "Merger must announce approval when zero NO verdicts exist.")
            st.phase = Phase.APPROVED
        elif no_count == 1:
            if "correct" not in payload_lower and "revise" not in payload_lower:
                return _reject(state, "Merger must request correction for exactly one NO.")
            st.phase = Phase.CORRECTION_REQUESTED
        else:  # no_count >= 2
            if "reject" not in payload_lower:
                return _reject(state, "Merger must reject when two or more NO verdicts exist.")
            st.phase = Phase.REJECTED

        st.merger_decision_sent = True
        return _accept(state, st)

    # -----------------------------------------------------------------------
    # DevOps: confirm deployment or withholding
    # -----------------------------------------------------------------------
    if sender == "DevOps":
        if st.phase == Phase.APPROVED:
            if receiver != "Merger":
                return _reject(state, "DevOps must confirm deployment to 'Merger'.")
            if label != "deploy_confirmation":
                return _reject(state, "DevOps must use label 'deploy_confirmation' upon approval.")
            if "deploy" not in payload.lower():
                return _reject(state, "DevOps must confirm deployment explicitly.")
            st.devops_confirmed = True
            st.phase = Phase.DEPLOYED
            return _accept(state, st)

        if st.phase == Phase.REJECTED:
            if receiver != "Merger":
                return _reject(state, "DevOps must confirm withholding to 'Merger'.")
            if label != "withhold_confirmation":
                return _reject(state, "DevOps must use label 'withhold_confirmation' upon rejection.")
            if "withhold" not in payload.lower() and "withheld" not in payload.lower():
                return _reject(state, "DevOps must confirm withholding explicitly.")
            st.devops_confirmed = True
            st.phase = Phase.WITHHELD
            return _accept(state, st)

        return _reject(state, "DevOps may only act after Merger approval or rejection.")

    return _reject(state, f"Unknown role or invalid action: sender='{sender}', receiver='{receiver}', label='{label}'.")

def is_terminal(state: dict) -> dict:
    """Return {complete, outcome}."""
    st = _deserialize(state)
    if st.phase == Phase.DEPLOYED:
        return {"complete": True, "outcome": "deployed"}
    if st.phase == Phase.WITHHELD:
        return {"complete": True, "outcome": "withheld"}
    return {"complete": False, "outcome": "in_progress"}

def action_request(state: dict, role: str) -> str:
    """Return human‑readable guidance for the given role."""
    st = _deserialize(state)

    if role == "Author":
        if st.phase == Phase.AUTHOR_NOTIFYING:
            remaining = [r for r in REVIEWERS if r not in st.notified_reviewers]
            if not remaining:
                return "All reviewers have been notified. No action needed."
            next_r = remaining[0]
            return (
                f"Notify the next specialist reviewer that revision {st.round_number} is ready. "
                f"Send to '{next_r}' with label 'review_request'. "
                "Include a brief note that the review environment provides the artifact."
            )
        if st.phase == Phase.CORRECTION_REQUESTED and not st.new_round_started:
            return (
                f"The Merger requested correction (exactly one NO in round {st.round_number}). "
                f"Start a new full review round {st.round_number + 1}. "
                f"Notify the first reviewer: send to '{REVIEWERS[0]}' with label 'review_request'."
            )
        return "No action: Author does not act in the current phase."

    if role in REVIEWERS:
        if st.phase == Phase.REVIEW_IN_PROGRESS and role not in st.current_verdicts:
            return (
                "Inspect the immutable artifact provided by the review environment. "
                "Send your verdict to 'Merger' with label 'verdict'. "
                "Start your payload with OK or NO and cite a concrete fact from the artifact."
            )
        return "No action: your verdict has been recorded or review phase is not active."

    if role == "Merger":
        if st.phase == Phase.AWAIT_MERGER_DECISION and not st.merger_decision_sent:
            verdicts = st.current_verdicts
            nos = [r for r, v in verdicts.items() if v == VERDICT_NO]
            no_count = len(nos)
            if no_count == 0:
                guidance = "All four reviewers approved. Announce approval for release."
            elif no_count == 1:
                guidance = f"Exactly one NO from {nos[0]}. Request correction and a new full review round."
            else:
                guidance = f"Two or more NO verdicts ({', '.join(nos)}). Reject the release."
            return (
                f"{guidance} Send to 'DevOps' with label 'decision'. "
                "State your decision clearly (approve / correct / reject) in the payload."
            )
        return "No action: Merger does not act in this phase or already decided."

    if role == "DevOps":
        if st.phase == Phase.APPROVED and not st.devops_confirmed:
            return (
                "The Merger approved the release. Deploy the change and confirm. "
                "Send to 'Merger' with label 'deploy_confirmation'. Mention deployment in the payload."
            )
        if st.phase == Phase.REJECTED and not st.devops_confirmed:
            return (
                "The Merger rejected the release. Withhold deployment and confirm. "
                "Send to 'Merger' with label 'withhold_confirmation'. State that deployment was withheld."
            )
        return "No action: DevOps does not act in this phase."

    return f"No action: role '{role}' unknown or cannot act now."

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------
def _serialize(st: State) -> dict:
    return {
        "phase": st.phase.name,
        "round_number": st.round_number,
        "current_verdicts": st.current_verdicts,
        "notified_reviewers": st.notified_reviewers,
        "merger_decision_sent": st.merger_decision_sent,
        "devops_confirmed": st.devops_confirmed,
        "new_round_started": st.new_round_started,
    }

def _deserialize(d: dict) -> State:
    st = State(phase=Phase[d["phase"]])
    st.round_number = d.get("round_number", 1)
    st.current_verdicts = d.get("current_verdicts", {})
    st.notified_reviewers = d.get("notified_reviewers", [])
    st.merger_decision_sent = d.get("merger_decision_sent", False)
    st.devops_confirmed = d.get("devops_confirmed", False)
    st.new_round_started = d.get("new_round_started", False)
    return st

def _accept(original_state: dict, new_state: State) -> dict:
    return {"accepted": True, "reason": "", "state": _serialize(new_state)}

def _reject(original_state: dict, reason: str) -> dict:
    return {"accepted": False, "reason": reason, "state": original_state}

def _extract_verdict(payload: str) -> Optional[str]:
    """Return 'OK', 'NO', or None if the payload doesn't start with a valid verdict."""
    m = re.match(r"\s*(OK|NO)\b", payload, re.IGNORECASE)
    if not m:
        return None
    return m.group(1).upper()
