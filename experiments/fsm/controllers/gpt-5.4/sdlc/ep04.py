# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List


REVIEWERS = [
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
]


def _declared_roles(config_or_state: Dict[str, Any]) -> List[str]:
    roles = config_or_state.get("roles") or []
    return [r for r in roles if isinstance(r, str)]


def _initial_round_record() -> Dict[str, Any]:
    return {
        "started": [],
        "verdicts": {},
        "decision": None,
        "decision_sent_to": [],
        "closed": False,
        "devops_confirmed": False,
    }


def _current_round(state: Dict[str, Any]) -> Dict[str, Any]:
    return state["rounds"][-1]


def _parse_verdict(payload: Any) -> str | None:
    if not isinstance(payload, str):
        return None
    text = payload.strip()
    if re.match(r"^OK\b", text, flags=re.IGNORECASE):
        return "OK"
    if re.match(r"^NO\b", text, flags=re.IGNORECASE):
        return "NO"
    return None


def _all_verdicts_in(round_state: Dict[str, Any], roles_present: List[str]) -> bool:
    needed = {r for r in REVIEWERS if r in roles_present}
    got = set(round_state.get("verdicts", {}).keys())
    return got == needed


def _count_no(round_state: Dict[str, Any], roles_present: List[str]) -> int:
    verdicts = round_state.get("verdicts", {})
    return sum(1 for r in REVIEWERS if r in roles_present and verdicts.get(r) == "NO")


def _required_reviewers(state: Dict[str, Any]) -> List[str]:
    roles = set(_declared_roles(state))
    return [r for r in REVIEWERS if r in roles]


def _required_decision_recipients(state: Dict[str, Any]) -> set:
    roles = set(_declared_roles(state))
    outcome = state.get("final_outcome")
    base = {"Author", "QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer", "DevOps", "Merger"}
    if outcome == "approved":
        wanted = base
    elif outcome == "rejected":
        wanted = base
    elif outcome == "correction_requested":
        wanted = {"Author", "QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer", "Merger"}
    else:
        wanted = set()
    return wanted & roles


def _compute_decision_if_ready(state: Dict[str, Any]) -> Dict[str, Any]:
    next_state = copy.deepcopy(state)
    if next_state.get("phase") != "review_round":
        return next_state
    round_state = _current_round(next_state)
    if round_state.get("decision") is not None:
        return next_state

    roles_present = _declared_roles(next_state)
    needed_reviewers = _required_reviewers(next_state)
    if not needed_reviewers:
        return next_state
    if not _all_verdicts_in(round_state, roles_present):
        return next_state

    no_count = _count_no(round_state, roles_present)
    if no_count == 0:
        decision = "approved"
    elif no_count == 1:
        decision = "correction_requested"
    else:
        decision = "rejected"

    round_state["decision"] = decision
    next_state["final_outcome"] = decision
    next_state["phase"] = "decision_announce"
    return next_state


def initial_state(config) -> Any:
    return {
        "case_id": config.get("case_id"),
        "roles": list(config.get("roles", [])),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "phase": "review_round",
        "round_index": 1,
        "rounds": [_initial_round_record()],
        "final_outcome": None,
    }


def eligible_roles(state) -> List[str]:
    state = _compute_decision_if_ready(state)
    roles = set(_declared_roles(state))
    out: List[str] = []
    phase = state.get("phase")
    round_state = _current_round(state)
    required_reviewers = _required_reviewers(state)

    if phase == "done":
        return []

    if phase == "review_round":
        if "Author" in roles and not round_state.get("closed", False):
            remaining = [r for r in required_reviewers if r not in round_state.get("started", [])]
            if remaining:
                out.append("Author")

        for reviewer in required_reviewers:
            if reviewer in round_state.get("started", []) and reviewer not in round_state.get("verdicts", {}):
                out.append(reviewer)

    elif phase == "decision_announce":
        if "Merger" in roles:
            required = _required_decision_recipients(state)
            sent = set(round_state.get("decision_sent_to", []))
            if required - sent:
                out.append("Merger")

    elif phase == "await_devops":
        if "DevOps" in roles and not round_state.get("devops_confirmed", False):
            out.append("DevOps")

    return out


def evaluate(state, message) -> Dict[str, Any]:
    original = copy.deepcopy(state)
    next_state = _compute_decision_if_ready(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    declared = _declared_roles(next_state)
    if sender not in declared:
        return {"accepted": False, "reason": f"Unknown sender role: {sender}", "state": original}
    if receiver not in declared:
        return {"accepted": False, "reason": f"Unknown receiver role: {receiver}", "state": original}
    if sender == receiver:
        return {"accepted": False, "reason": "Sender and receiver must differ.", "state": original}
    if sender not in eligible_roles(next_state):
        return {"accepted": False, "reason": f"{sender} is not eligible to send now.", "state": original}

    phase = next_state.get("phase")
    round_state = _current_round(next_state)
    required_reviewers = _required_reviewers(next_state)

    if phase == "review_round":
        if sender == "Author":
            if receiver not in required_reviewers:
                return {"accepted": False, "reason": "Author may start review only with a declared specialist reviewer.", "state": original}
            if receiver in round_state.get("started", []):
                return {"accepted": False, "reason": f"{receiver} was already started in this review round.", "state": original}
            if label not in ("start_review", "review_ready", "request_review"):
                return {"accepted": False, "reason": "Author must use a review-start label such as start_review.", "state": original}
            round_state["started"].append(receiver)
            return {"accepted": True, "reason": "Accepted review start.", "state": next_state}

        if sender in required_reviewers:
            if receiver != "Merger":
                return {"accepted": False, "reason": f"{sender} may send verdicts only to Merger.", "state": original}
            if sender not in round_state.get("started", []):
                return {"accepted": False, "reason": f"{sender} cannot send a verdict before Author starts that review.", "state": original}
            if sender in round_state.get("verdicts", {}):
                return {"accepted": False, "reason": f"{sender} already submitted a verdict this round.", "state": original}
            if label not in ("verdict", "review_verdict"):
                return {"accepted": False, "reason": "Reviewer must use label verdict or review_verdict.", "state": original}
            verdict = _parse_verdict(payload)
            if verdict is None:
                return {"accepted": False, "reason": "Verdict payload must begin with OK or NO and include a factual reason.", "state": original}
            round_state["verdicts"][sender] = verdict
            next_state = _compute_decision_if_ready(next_state)
            return {"accepted": True, "reason": "Accepted reviewer verdict.", "state": next_state}

        return {"accepted": False, "reason": f"No send is allowed from {sender} during review_round.", "state": original}

    if phase == "decision_announce":
        if sender != "Merger":
            return {"accepted": False, "reason": "Only Merger may announce the decision now.", "state": original}

        required = _required_decision_recipients(next_state)
        sent = set(round_state.get("decision_sent_to", []))
        if receiver not in required:
            return {"accepted": False, "reason": f"Merger may notify only required participants now: {sorted(required - sent)}", "state": original}
        if receiver in sent:
            return {"accepted": False, "reason": f"Merger already notified {receiver} of this decision.", "state": original}

        outcome = next_state.get("final_outcome")
        allowed_labels = {
            "approved": {"approve", "approval", "release_approved"},
            "rejected": {"reject", "rejection", "release_rejected"},
            "correction_requested": {"request_correction", "correction_required", "revise"},
        }.get(outcome, set())

        if label not in allowed_labels:
            return {"accepted": False, "reason": f"Label {label!r} does not match current decision outcome {outcome}.", "state": original}

        round_state["decision_sent_to"].append(receiver)

        if set(round_state.get("decision_sent_to", [])) >= required:
            if outcome == "approved":
                round_state["closed"] = True
                next_state["phase"] = "await_devops"
            elif outcome == "rejected":
                round_state["closed"] = True
                if "DevOps" in declared:
                    next_state["phase"] = "await_devops"
                else:
                    next_state["phase"] = "done"
            elif outcome == "correction_requested":
                round_state["closed"] = True
                next_state["round_index"] += 1
                next_state["rounds"].append(_initial_round_record())
                next_state["phase"] = "review_round"
                next_state["final_outcome"] = None

        return {"accepted": True, "reason": "Accepted decision announcement.", "state": next_state}

    if phase == "await_devops":
        if sender != "DevOps":
            return {"accepted": False, "reason": "Only DevOps may act after Merger's final release instruction.", "state": original}
        if receiver != "Merger":
            return {"accepted": False, "reason": "DevOps must confirm the outcome to Merger.", "state": original}

        outcome = next_state.get("final_outcome")
        if outcome == "approved":
            if label not in ("deploy_result", "deployment_result", "deployed"):
                return {"accepted": False, "reason": "After approval, DevOps must send a deployment confirmation label.", "state": original}
            round_state["devops_confirmed"] = True
            next_state["phase"] = "done"
            return {"accepted": True, "reason": "Accepted deployment confirmation.", "state": next_state}

        if outcome == "rejected":
            if label not in ("withheld", "withhold_confirmed", "deployment_withheld"):
                return {"accepted": False, "reason": "After rejection, DevOps must confirm deployment was withheld.", "state": original}
            round_state["devops_confirmed"] = True
            next_state["phase"] = "done"
            return {"accepted": True, "reason": "Accepted deployment-withheld confirmation.", "state": next_state}

        return {"accepted": False, "reason": "DevOps cannot act without a final approval or rejection outcome.", "state": original}

    return {"accepted": False, "reason": f"Unknown controller phase: {phase}", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    state = _compute_decision_if_ready(state)
    if state.get("phase") != "done":
        return {"complete": False, "outcome": ""}

    outcome = state.get("final_outcome")
    if outcome == "approved":
        return {"complete": True, "outcome": "approved_and_deployed"}
    if outcome == "rejected":
        return {"complete": True, "outcome": "rejected_with_release_withheld"}
    return {"complete": True, "outcome": outcome or "completed"}


def action_request(state, role) -> str:
    state = _compute_decision_if_ready(state)
    if role not in _declared_roles(state):
        return "You are not a declared role in this case."
    if role not in eligible_roles(state):
        return "No send is accepted from you right now."

    phase = state.get("phase")
    round_state = _current_round(state)
    round_no = state.get("round_index", 1)
    required_reviewers = _required_reviewers(state)

    if phase == "review_round":
        if role == "Author":
            remaining = [r for r in required_reviewers if r not in round_state.get("started", [])]
            return (
                f"Start review round {round_no}. Send exactly one message to exactly one not-yet-started reviewer: "
                f"{', '.join(remaining)}. Receiver must be one reviewer only. "
                f"Accepted labels: start_review, review_ready, or request_review. "
                f"Payload should say the current change revision is ready for that reviewer to inspect in the review environment. "
                f"Do not summarize, alter, or invent artifact evidence."
            )

        if role in required_reviewers:
            return (
                f"Send your verdict for round {round_no} to Merger. "
                f"Receiver must be Merger. Accepted labels: verdict or review_verdict. "
                f"Payload must begin with OK or NO, then cite a concrete fact from the immutable artifact as your reason. "
                f"Review this revision from scratch and report only your own evidence."
            )

    if phase == "decision_announce" and role == "Merger":
        outcome = state.get("final_outcome")
        sent = set(round_state.get("decision_sent_to", []))
        remaining = sorted(_required_decision_recipients(state) - sent)

        if outcome == "approved":
            return (
                f"Announce final approval to exactly one remaining recipient now: {remaining}. "
                f"Use label approve, approval, or release_approved. "
                f"Payload should state that all required reviewer verdicts for this round were received, zero NO verdicts were counted, "
                f"the change is approved for release, and DevOps may deploy only after this explicit approval if you are notifying DevOps."
            )
        if outcome == "rejected":
            return (
                f"Announce final rejection to exactly one remaining recipient now: {remaining}. "
                f"Use label reject, rejection, or release_rejected. "
                f"Payload should state that all required reviewer verdicts for this round were received, two or more NO verdicts were counted, "
                f"the release is rejected, and deployment must be withheld."
            )
        if outcome == "correction_requested":
            return (
                f"Announce correction required to exactly one remaining recipient now: {remaining}. "
                f"Use label request_correction, correction_required, or revise. "
                f"Payload should state that all required reviewer verdicts for this round were received, exactly one NO verdict was counted, "
                f"and a complete new review round is required after revision."
            )

    if phase == "await_devops" and role == "DevOps":
        outcome = state.get("final_outcome")
        if outcome == "approved":
            return (
                "Act only because Merger has already sent the final approval instruction. "
                "Send to Merger with label deploy_result, deployment_result, or deployed. "
                "Payload must confirm the release result after explicit approval."
            )
        if outcome == "rejected":
            return (
                "Act only because Merger has already sent the final rejection instruction. "
                "Send to Merger with label withheld, withhold_confirmed, or deployment_withheld. "
                "Payload must confirm that deployment was withheld."
            )

    return "No send is accepted from you right now."
