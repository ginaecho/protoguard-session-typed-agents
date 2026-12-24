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

ALL_ROLES = [
    "Author",
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
    "Merger",
    "DevOps",
]


def _declared_roles(config_roles):
    if isinstance(config_roles, list) and config_roles:
        return [r for r in config_roles if isinstance(r, str)]
    return ALL_ROLES[:]


def _reviewers_in_roles(roles):
    return [r for r in REVIEWERS if r in roles]


def _init_round(roles):
    return {
        "started_for": {r: False for r in _reviewers_in_roles(roles)},
        "verdicts": {},
        "closed": False,
    }


def _distinct(seq):
    out = []
    for x in seq:
        if x not in out:
            out.append(x)
    return out


def _parse_verdict(payload):
    if not isinstance(payload, str):
        return None
    m = re.match(r"^\s*(OK|NO)\b", payload, re.IGNORECASE)
    if not m:
        return None
    return m.group(1).upper()


def _needs_factual_tail(payload, verdict):
    text = str(payload).strip()
    if len(text) <= len(verdict):
        return False
    rest = text[len(verdict):].strip(" :-.;\n\r\t")
    return bool(rest)


def _all_verdicts_in(state):
    roles = state.get("roles", [])
    needed = _reviewers_in_roles(roles)
    verdicts = state.get("current_round", {}).get("verdicts", {})
    return all(r in verdicts for r in needed)


def _no_count(state):
    verdicts = state.get("current_round", {}).get("verdicts", {})
    count = 0
    for r, info in verdicts.items():
        if isinstance(info, dict) and info.get("verdict") == "NO":
            count += 1
    return count


def _participant_targets(roles):
    return [r for r in ALL_ROLES if r in roles]


def initial_state(config) -> Any:
    roles = _declared_roles(config.get("roles"))
    return {
        "case_id": config.get("case_id"),
        "roles": roles,
        "intent": config.get("scenario", ""),
        "phase": "review_round",
        "round_index": 1,
        "current_round": _init_round(roles),
        "history": [],
        "final_decision": None,          # APPROVE or REJECT
        "final_announced_to": [],        # participants informed after final decision
        "devops_done": False,
    }


def eligible_roles(state) -> List[str]:
    roles = state.get("roles", [])
    phase = state.get("phase")
    current = state.get("current_round", {})
    eligible = []

    if phase == "review_round":
        pending_starts = [
            r for r in _reviewers_in_roles(roles)
            if not current.get("started_for", {}).get(r, False)
        ]
        if "Author" in roles and pending_starts:
            eligible.append("Author")

        for reviewer in _reviewers_in_roles(roles):
            if current.get("started_for", {}).get(reviewer, False) and reviewer not in current.get("verdicts", {}):
                eligible.append(reviewer)

        if "Merger" in roles and _all_verdicts_in(state) and not current.get("closed", False):
            eligible.append("Merger")

    elif phase == "await_revision":
        pending_starts = [
            r for r in _reviewers_in_roles(roles)
            if not current.get("started_for", {}).get(r, False)
        ]
        if "Author" in roles and pending_starts:
            eligible.append("Author")

        for reviewer in _reviewers_in_roles(roles):
            if current.get("started_for", {}).get(reviewer, False) and reviewer not in current.get("verdicts", {}):
                eligible.append(reviewer)

        if "Merger" in roles and _all_verdicts_in(state) and not current.get("closed", False):
            eligible.append("Merger")

    elif phase == "final_announce":
        if "Merger" in roles:
            targets = _participant_targets(roles)
            remaining = [r for r in targets if r not in state.get("final_announced_to", [])]
            if remaining:
                eligible.append("Merger")
            elif "DevOps" in roles and not state.get("devops_done", False):
                eligible.append("DevOps")
        elif "DevOps" in roles and not state.get("devops_done", False):
            # Fallback if Merger is absent, though normal cases include Merger.
            eligible.append("DevOps")

    elif phase == "terminal":
        pass

    return _distinct(eligible)


def evaluate(state, message) -> Dict[str, Any]:
    original = copy.deepcopy(state)
    s = copy.deepcopy(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    roles = s.get("roles", [])

    if sender not in roles:
        return {"accepted": False, "reason": f"Unknown sender role: {sender}", "state": original}
    if receiver not in roles:
        return {"accepted": False, "reason": f"Unknown receiver role: {receiver}", "state": original}
    if sender not in eligible_roles(s):
        return {"accepted": False, "reason": f"{sender} is not eligible to act now", "state": original}

    phase = s.get("phase")
    current = s.get("current_round", {})

    if phase in ("review_round", "await_revision"):
        if sender == "Author":
            if receiver not in _reviewers_in_roles(roles):
                return {"accepted": False, "reason": "Author may only notify one specialist reviewer per turn", "state": original}
            if current.get("started_for", {}).get(receiver, False):
                return {"accepted": False, "reason": f"{receiver} has already been started in this review round", "state": original}
            if label not in ("START_REVIEW", "REVIEW_READY", "START"):
                return {"accepted": False, "reason": "Author must start review with label START_REVIEW, REVIEW_READY, or START", "state": original}
            current["started_for"][receiver] = True
            s["phase"] = "review_round"
            s["current_round"] = current
            s["history"].append(message)
            return {"accepted": True, "reason": "Reviewer notified for this round", "state": s}

        if sender in _reviewers_in_roles(roles):
            if receiver != "Merger":
                return {"accepted": False, "reason": f"{sender} may only send a verdict to Merger", "state": original}
            if not current.get("started_for", {}).get(sender, False):
                return {"accepted": False, "reason": f"{sender} must wait until Author starts this review", "state": original}
            if sender in current.get("verdicts", {}):
                return {"accepted": False, "reason": f"{sender} already sent a verdict in this round", "state": original}
            if label not in ("VERDICT", "REVIEW_VERDICT", "RESULT"):
                return {"accepted": False, "reason": "Reviewer must use label VERDICT, REVIEW_VERDICT, or RESULT", "state": original}
            verdict = _parse_verdict(payload)
            if verdict is None:
                return {"accepted": False, "reason": "Verdict payload must begin with OK or NO", "state": original}
            if not _needs_factual_tail(payload, verdict):
                return {"accepted": False, "reason": "Verdict payload must include a concrete factual reason after OK or NO", "state": original}
            current["verdicts"][sender] = {
                "verdict": verdict,
                "payload": payload,
            }
            s["current_round"] = current
            s["history"].append(message)
            return {"accepted": True, "reason": "Verdict recorded", "state": s}

        if sender == "Merger":
            if not _all_verdicts_in(s):
                return {"accepted": False, "reason": "Merger must wait for one verdict from each specialist reviewer in the current round", "state": original}
            if current.get("closed", False):
                return {"accepted": False, "reason": "This review round has already been decided by Merger", "state": original}

            no_count = _no_count(s)

            if no_count == 0:
                if label not in ("APPROVE", "FINAL_APPROVAL", "RELEASE_APPROVED"):
                    return {"accepted": False, "reason": "With zero NO verdicts, Merger must send an approval label", "state": original}
                allowed_targets = _participant_targets(roles)
                if receiver not in allowed_targets:
                    return {"accepted": False, "reason": "Merger must inform a participant of the approval", "state": original}
                current["closed"] = True
                s["current_round"] = current
                s["final_decision"] = "APPROVE"
                s["phase"] = "final_announce"
                s["final_announced_to"] = [receiver]
                s["history"].append(message)
                return {"accepted": True, "reason": "Final approval recorded and announced", "state": s}

            if no_count == 1:
                if receiver != "Author":
                    return {"accepted": False, "reason": "With exactly one NO verdict, Merger must return the change to Author for correction", "state": original}
                if label not in ("REVISE", "REQUEST_CORRECTION", "RETURN_FOR_CORRECTION"):
                    return {"accepted": False, "reason": "With exactly one NO verdict, Merger must request correction", "state": original}
                current["closed"] = True
                s["current_round"] = current
                s["round_index"] = int(s.get("round_index", 1)) + 1
                s["current_round"] = _init_round(roles)
                s["phase"] = "await_revision"
                s["history"].append(message)
                return {"accepted": True, "reason": "Correction requested; new full review round opened", "state": s}

            if no_count >= 2:
                if label not in ("REJECT", "FINAL_REJECTION", "RELEASE_REJECTED"):
                    return {"accepted": False, "reason": "With two or more NO verdicts, Merger must reject", "state": original}
                allowed_targets = _participant_targets(roles)
                if receiver not in allowed_targets:
                    return {"accepted": False, "reason": "Merger must inform a participant of the rejection", "state": original}
                current["closed"] = True
                s["current_round"] = current
                s["final_decision"] = "REJECT"
                s["phase"] = "final_announce"
                s["final_announced_to"] = [receiver]
                s["history"].append(message)
                return {"accepted": True, "reason": "Final rejection recorded and announced", "state": s}

        return {"accepted": False, "reason": f"No allowed transition for {sender} in phase {phase}", "state": original}

    if phase == "final_announce":
        if sender == "Merger":
            remaining = [r for r in _participant_targets(roles) if r not in s.get("final_announced_to", [])]
            if not remaining:
                return {"accepted": False, "reason": "Merger has already informed every participant of the final decision", "state": original}
            if receiver not in remaining:
                return {"accepted": False, "reason": "Merger must inform a participant not yet notified of the final decision", "state": original}

            decision = s.get("final_decision")
            if decision == "APPROVE":
                if label not in ("APPROVE", "FINAL_APPROVAL", "RELEASE_APPROVED"):
                    return {"accepted": False, "reason": "Final approval announcements must use an approval label", "state": original}
            elif decision == "REJECT":
                if label not in ("REJECT", "FINAL_REJECTION", "RELEASE_REJECTED"):
                    return {"accepted": False, "reason": "Final rejection announcements must use a rejection label", "state": original}
            else:
                return {"accepted": False, "reason": "No final decision exists to announce", "state": original}

            s["final_announced_to"] = s.get("final_announced_to", []) + [receiver]
            s["history"].append(message)

            everyone_informed = all(r in s["final_announced_to"] for r in _participant_targets(roles))
            if everyone_informed and "DevOps" not in roles:
                s["phase"] = "terminal"
            return {"accepted": True, "reason": "Final decision announcement recorded", "state": s}

        if sender == "DevOps":
            everyone_informed = all(r in s.get("final_announced_to", []) for r in _participant_targets(roles))
            if not everyone_informed:
                return {"accepted": False, "reason": "DevOps must wait until Merger has informed every participant of the final decision", "state": original}
            if receiver != "Merger":
                return {"accepted": False, "reason": "DevOps must confirm the result back to Merger", "state": original}

            decision = s.get("final_decision")
            if decision == "APPROVE":
                if label not in ("DEPLOYED", "RELEASE_RESULT", "DEPLOY_CONFIRM"):
                    return {"accepted": False, "reason": "After approval, DevOps must confirm deployment", "state": original}
            elif decision == "REJECT":
                if label not in ("WITHHELD", "RELEASE_WITHHELD", "NO_DEPLOY_CONFIRM"):
                    return {"accepted": False, "reason": "After rejection, DevOps must confirm deployment was withheld", "state": original}
            else:
                return {"accepted": False, "reason": "DevOps has no final decision to act on", "state": original}

            s["devops_done"] = True
            s["phase"] = "terminal"
            s["history"].append(message)
            return {"accepted": True, "reason": "DevOps completion recorded", "state": s}

        return {"accepted": False, "reason": f"No allowed transition for {sender} in phase final_announce", "state": original}

    if phase == "terminal":
        return {"accepted": False, "reason": "Case is already terminal", "state": original}

    return {"accepted": False, "reason": f"Unknown phase: {phase}", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    if state.get("phase") != "terminal":
        return {"complete": False, "outcome": ""}

    decision = state.get("final_decision")
    if decision == "APPROVE":
        return {"complete": True, "outcome": "approved_and_deployed"}
    if decision == "REJECT":
        return {"complete": True, "outcome": "rejected_and_withheld"}
    return {"complete": True, "outcome": "finished"}


def action_request(state, role) -> str:
    if role not in eligible_roles(state):
        return "You are not eligible to act now."

    roles = state.get("roles", [])
    phase = state.get("phase")
    current = state.get("current_round", {})

    if phase in ("review_round", "await_revision"):
        if role == "Author":
            pending = [
                r for r in _reviewers_in_roles(roles)
                if not current.get("started_for", {}).get(r, False)
            ]
            return (
                f"Send exactly one message to exactly one reviewer from: {', '.join(pending)}. "
                f"Accepted labels: START_REVIEW, REVIEW_READY, or START. "
                f"Payload must say that the current revision is ready for that reviewer to inspect in this round. "
                f"Do not combine multiple reviewers in one message."
            )

        if role in _reviewers_in_roles(roles):
            return (
                "Send exactly one message to receiver Merger. "
                "Accepted labels: VERDICT, REVIEW_VERDICT, or RESULT. "
                "Payload must begin with OK or NO and then cite a concrete factual reason from the immutable artifact for this round."
            )

        if role == "Merger":
            no_count = _no_count(state)
            if no_count == 0:
                remaining = _participant_targets(roles)
                return (
                    f"All required reviewer verdicts are in with zero NO. "
                    f"Send one final approval message to exactly one participant: {', '.join(remaining)}. "
                    f"Accepted labels: APPROVE, FINAL_APPROVAL, or RELEASE_APPROVED. "
                    f"Payload must state that release is approved based on the received verdicts."
                )
            if no_count == 1:
                return (
                    "All required reviewer verdicts are in with exactly one NO. "
                    "Send one message to Author requesting correction and a complete new review round. "
                    "Accepted labels: REVISE, REQUEST_CORRECTION, or RETURN_FOR_CORRECTION. "
                    "Payload must state that one NO verdict was received and a full revised round is required."
                )
            remaining = _participant_targets(roles)
            return (
                f"All required reviewer verdicts are in with two or more NO verdicts. "
                f"Send one final rejection message to exactly one participant: {', '.join(remaining)}. "
                f"Accepted labels: REJECT, FINAL_REJECTION, or RELEASE_REJECTED. "
                f"Payload must state that release is rejected based on the received verdicts and will not be deployed."
            )

    if phase == "final_announce":
        if role == "Merger":
            remaining = [r for r in _participant_targets(roles) if r not in state.get("final_announced_to", [])]
            decision = state.get("final_decision")
            if decision == "APPROVE":
                return (
                    f"Inform exactly one remaining participant of the final approval: {', '.join(remaining)}. "
                    f"Accepted labels: APPROVE, FINAL_APPROVAL, or RELEASE_APPROVED. "
                    f"Payload must state that the change is finally approved for release."
                )
            return (
                f"Inform exactly one remaining participant of the final rejection: {', '.join(remaining)}. "
                f"Accepted labels: REJECT, FINAL_REJECTION, or RELEASE_REJECTED. "
                f"Payload must state that the release is finally rejected and deployment must be withheld."
            )

        if role == "DevOps":
            if state.get("final_decision") == "APPROVE":
                return (
                    "Send exactly one message to Merger. "
                    "Accepted labels: DEPLOYED, RELEASE_RESULT, or DEPLOY_CONFIRM. "
                    "Payload must confirm deployment after explicit final approval."
                )
            return (
                "Send exactly one message to Merger. "
                "Accepted labels: WITHHELD, RELEASE_WITHHELD, or NO_DEPLOY_CONFIRM. "
                "Payload must confirm that deployment was withheld after final rejection."
            )

    return "Send only a message that matches the current coordination state."
