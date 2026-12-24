# SUBMIT
import copy
import enum
import json
from typing import Any, Dict, List, Set

# ---------- phases ----------
class Phase(str, enum.Enum):
    AUTHOR_NOTIFY = "author_notify"
    REVIEWS = "reviews"
    MERGE_DECISION = "merge_decision"
    DEVOPS_ACT = "devops_act"
    REVISION_TRIGGERED = "revision_triggered"
    TERMINAL_APPROVED = "terminal_approved"
    TERMINAL_REJECTED = "terminal_rejected"

# ---------- recognised labels ----------
LABEL_NOTIFY = "NotifyReview"
LABEL_VERDICT = "ReviewVerdict"
LABEL_DECISION = "MergerDecision"
LABEL_CONFIRM = "DeployConfirm"

ALL_REVIEWERS = sorted(["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"])

# ---------- helpers ----------
def _to_serializable(obj: Any) -> Any:
    """Recursively convert sets and enums to JSON-serializable types."""
    if isinstance(obj, set):
        return sorted(list(obj))
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, dict):
        return {k: _to_serializable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_serializable(v) for v in obj]
    return obj

def _make_state_serializable(state: Dict[str, Any]) -> Dict[str, Any]:
    return _to_serializable(state)

def _deserialize_state(state: Dict[str, Any]) -> Dict[str, Any]:
    """Convert lists back to sets where expected and strings to enums."""
    s = copy.deepcopy(state)
    if "author_notified" in s and isinstance(s["author_notified"], list):
        s["author_notified"] = set(s["author_notified"])
    if "merger_informed" in s and isinstance(s["merger_informed"], list):
        s["merger_informed"] = set(s["merger_informed"])
    if "phase" in s and isinstance(s["phase"], str):
        s["phase"] = Phase(s["phase"])
    return s

# ---------- initial state ----------
def initial_state(config):
    state = {
        "phase": Phase.AUTHOR_NOTIFY,
        "round": 0,
        "author_notified": set(),
        "verdicts": {},
        "merger_decision": None,
        "merger_informed": set(),
        "devops_done": False,
        "terminal_outcome": None,
    }
    return _make_state_serializable(state)

# ---------- eligibility ----------
def eligible_roles(state: Dict[str, Any]) -> List[str]:
    s = _deserialize_state(state)
    phase = s["phase"]

    if phase in (Phase.TERMINAL_APPROVED, Phase.TERMINAL_REJECTED):
        return []

    if phase == Phase.AUTHOR_NOTIFY:
        if s["author_notified"] != set(ALL_REVIEWERS):
            return ["Author"]
        return []

    if phase == Phase.REVIEWS:
        pending = [r for r in ALL_REVIEWERS if r not in s["verdicts"]]
        return sorted(pending)

    if phase == Phase.MERGE_DECISION:
        if s["merger_decision"] is None:
            return ["Merger"]
        # Merger might still need to inform remaining parties
        if s["merger_informed"] != {"Author", "DevOps"}:
            return ["Merger"]
        return []

    if phase == Phase.REVISION_TRIGGERED:
        return ["Author"]

    if phase == Phase.DEVOPS_ACT:
        if not s["devops_done"]:
            return ["DevOps"]
        return []

    return []

# ---------- evaluation ----------
def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    s = _deserialize_state(state)
    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message.get("payload", "").strip()

    # --- helpers to return with serialized state ---
    def accept() -> Dict[str, Any]:
        return {"accepted": True, "reason": "ok", "state": _make_state_serializable(s)}

    def reject(reason: str) -> Dict[str, Any]:
        return {"accepted": False, "reason": reason, "state": state}

    # Basic role existence
    ALL_ROLES = set(ALL_REVIEWERS) | {"Author", "Merger", "DevOps"}
    if sender not in ALL_ROLES:
        return reject(f"Unknown sender: {sender}")
    if receiver not in ALL_ROLES:
        return reject(f"Unknown receiver: {receiver}")

    phase = s["phase"]

    # ===== AUTHOR_NOTIFY =====
    if phase == Phase.AUTHOR_NOTIFY:
        if sender != "Author":
            return reject(f"Only Author can act in {phase}, got {sender}")
        if label != LABEL_NOTIFY:
            return reject(f"Expected label {LABEL_NOTIFY}, got {label}")
        if receiver not in ALL_REVIEWERS:
            return reject(f"Notify receiver must be a reviewer, not {receiver}")
        if receiver in s["author_notified"]:
            return reject(f"Already notified {receiver} this round")
        s["author_notified"].add(receiver)
        if s["author_notified"] == set(ALL_REVIEWERS):
            s["phase"] = Phase.REVIEWS
        return accept()

    # ===== REVIEWS =====
    if phase == Phase.REVIEWS:
        if sender not in ALL_REVIEWERS:
            return reject(f"Only reviewers can send verdicts now, got {sender}")
        if label != LABEL_VERDICT:
            return reject(f"Expected label {LABEL_VERDICT}, got {label}")
        if receiver != "Merger":
            return reject(f"Reviewers must send verdict to Merger, not {receiver}")
        if sender in s["verdicts"]:
            return reject(f"Reviewer {sender} already sent verdict this round")
        pl_upper = payload.upper().split()
        if not pl_upper or pl_upper[0] not in ("OK", "NO"):
            return reject("Verdict payload must start with OK or NO and a factual reason")
        s["verdicts"][sender] = {"verdict": pl_upper[0], "reason": payload}
        if len(s["verdicts"]) == 4:
            s["phase"] = Phase.MERGE_DECISION
        return accept()

    # ===== MERGE_DECISION =====
    if phase == Phase.MERGE_DECISION:
        if sender != "Merger":
            return reject(f"Only Merger can act in {phase}, got {sender}")
        if label != LABEL_DECISION:
            return reject(f"Expected label {LABEL_DECISION}, got {label}")
        if receiver not in ("Author", "DevOps"):
            return reject(f"Merger must inform Author or DevOps, not {receiver}")

        # Compute required decision from verdicts if not yet set
        if s["merger_decision"] is None:
            if len(s["verdicts"]) != 4:
                return reject("Not all four verdicts collected yet")
            no_count = sum(1 for v in s["verdicts"].values() if v["verdict"] == "NO")
            if no_count == 0:
                expected_decision = "approved"
                expected_word = "approve"
            elif no_count == 1:
                expected_decision = "revision"
                expected_word = "revision"
            else:
                expected_decision = "rejected"
                expected_word = "reject"
            # Check that payload matches the expected decision
            if expected_word not in payload.lower():
                return reject(f"Merger payload must reflect the verdict outcome. Expected '{expected_word}' given {no_count} NO(s)")
            s["merger_decision"] = expected_decision
        else:
            # Merger is informing second party; payload should be consistent but we are flexible
            pass

        s["merger_informed"].add(receiver)

        # If both informed, transition to appropriate phase
        if s["merger_informed"] == {"Author", "DevOps"}:
            decision = s["merger_decision"]
            if decision == "approved":
                s["phase"] = Phase.DEVOPS_ACT
            elif decision == "rejected":
                s["phase"] = Phase.DEVOPS_ACT
            elif decision == "revision":
                s["phase"] = Phase.REVISION_TRIGGERED
        return accept()

    # ===== REVISION_TRIGGERED =====
    if phase == Phase.REVISION_TRIGGERED:
        if sender != "Author":
            return reject(f"Only Author can start new round after revision, got {sender}")
        if label != LABEL_NOTIFY:
            return reject(f"Expected label {LABEL_NOTIFY} to start new review round, got {label}")
        if receiver not in ALL_REVIEWERS:
            return reject(f"Must notify a reviewer, not {receiver}")
        # Start new round
        s["phase"] = Phase.AUTHOR_NOTIFY
        s["round"] += 1
        s["author_notified"] = {receiver}
        s["verdicts"] = {}
        s["merger_decision"] = None
        s["merger_informed"] = set()
        return accept()

    # ===== DEVOPS_ACT =====
    if phase == Phase.DEVOPS_ACT:
        if sender != "DevOps":
            return reject(f"Only DevOps can act in {phase}, got {sender}")
        if label != LABEL_CONFIRM:
            return reject(f"Expected label {LABEL_CONFIRM}, got {label}")
        if receiver not in ("Merger", "Author"):
            return reject(f"DevOps confirmation receiver must be Merger or Author, not {receiver}")

        decision = s.get("merger_decision")
        if decision == "approved":
            if "deploy" not in payload.lower():
                return reject("Approved release requires deploy confirmation in payload")
        elif decision == "rejected":
            if "withhold" not in payload.lower() and "withheld" not in payload.lower():
                return reject("Rejected release requires withhold confirmation in payload")
        else:
            return reject("DevOps cannot act without final approved/rejected decision")

        s["devops_done"] = True
        if decision == "approved":
            s["phase"] = Phase.TERMINAL_APPROVED
            s["terminal_outcome"] = "approved"
        else:
            s["phase"] = Phase.TERMINAL_REJECTED
            s["terminal_outcome"] = "rejected"
        return accept()

    # Unknown phase or terminal
    return reject("No actions allowed in current phase")

# ---------- terminal check ----------
def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    s = _deserialize_state(state)
    phase = s["phase"]
    if phase == Phase.TERMINAL_APPROVED:
        return {"complete": True, "outcome": "approved"}
    if phase == Phase.TERMINAL_REJECTED:
        return {"complete": True, "outcome": "rejected"}
    return {"complete": False, "outcome": "in-progress"}

# ---------- action_request guidance ----------
def action_request(state: Dict[str, Any], role: str) -> str:
    s = _deserialize_state(state)
    phase = s["phase"]

    if phase == Phase.AUTHOR_NOTIFY and role == "Author":
        missing = set(ALL_REVIEWERS) - s["author_notified"]
        if missing:
            next_rev = sorted(missing)[0]
            return f"Send label '{LABEL_NOTIFY}' to '{next_rev}' informing them the current revision is ready for review."
        return "All reviewers have been notified."

    if phase == Phase.REVIEWS and role in ALL_REVIEWERS:
        if role not in s["verdicts"]:
            return f"Send label '{LABEL_VERDICT}' to 'Merger' with payload starting with OK or NO and a factual reason from your review of the immutable artifact."
        return "You have already submitted your verdict for this round."

    if phase == Phase.MERGE_DECISION and role == "Merger":
        if s["merger_decision"] is None:
            no_count = sum(1 for v in s["verdicts"].values() if v["verdict"] == "NO")
            if no_count == 0:
                hint = "Approve the release – zero NOs."
            elif no_count == 1:
                hint = "Request a full revision round – exactly one NO."
            else:
                hint = f"Reject the release – {no_count} NOs."
            targets = {"Author", "DevOps"} - s["merger_informed"]
            t = sorted(targets)[0] if targets else "Author"
            return f"{hint} Send label '{LABEL_DECISION}' to '{t}' and then to the other party."
        else:
            remaining = {"Author", "DevOps"} - s["merger_informed"]
            if remaining:
                t = sorted(remaining)[0]
                return f"Inform the remaining party '{t}' of the decision. Send label '{LABEL_DECISION}' to '{t}'."
            return "You have informed everyone."

    if phase == Phase.REVISION_TRIGGERED and role == "Author":
        return f"Revision required. Start a new round by sending '{LABEL_NOTIFY}' to one of {ALL_REVIEWERS}."

    if phase == Phase.DEVOPS_ACT and role == "DevOps":
        decision = s.get("merger_decision", "")
        if decision == "approved":
            return f"Approval received. Send label '{LABEL_CONFIRM}' to 'Merger' or 'Author' confirming deployment."
        if decision == "rejected":
            return f"Rejection received. Send label '{LABEL_CONFIRM}' to 'Merger' or 'Author' confirming release withheld."
        return "Wait for final decision."

    return "No action expected from you at this moment."
