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

DECISION_RECIPIENTS = [
    "Author",
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
    "DevOps",
]


def _empty_round(round_no: int) -> Dict[str, Any]:
    return {
        "round": round_no,
        "author_started": [],
        "verdicts": {},  # reviewer -> {"label": str, "payload": str, "kind": "OK"/"NO"}
        "decision": None,  # {"kind": "approve"/"revise"/"reject", "no_count": int, "label": str}
        "decision_notified": [],
        "devops_done": False,
    }


def _current_round(state: Dict[str, Any]) -> Dict[str, Any]:
    return state["rounds"][-1]


def _parse_verdict(payload: str) -> str | None:
    if not isinstance(payload, str):
        return None
    m = re.match(r"^\s*(OK|NO)\b", payload, flags=re.IGNORECASE)
    if not m:
        return None
    return m.group(1).upper()


def _all_reviewers_started(round_state: Dict[str, Any]) -> bool:
    return all(r in round_state["author_started"] for r in REVIEWERS)


def _all_verdicts_in(round_state: Dict[str, Any]) -> bool:
    return all(r in round_state["verdicts"] for r in REVIEWERS)


def _required_decision_kind(round_state: Dict[str, Any]) -> str | None:
    if not _all_verdicts_in(round_state):
        return None
    no_count = sum(1 for r in REVIEWERS if round_state["verdicts"][r]["kind"] == "NO")
    if no_count == 0:
        return "approve"
    if no_count == 1:
        return "revise"
    return "reject"


def _required_no_count(round_state: Dict[str, Any]) -> int | None:
    if not _all_verdicts_in(round_state):
        return None
    return sum(1 for r in REVIEWERS if round_state["verdicts"][r]["kind"] == "NO")


def _decision_complete(round_state: Dict[str, Any]) -> bool:
    decision = round_state.get("decision")
    if not decision:
        return False
    if set(round_state.get("decision_notified", [])) != set(DECISION_RECIPIENTS):
        return False
    if decision["kind"] in ("approve", "reject"):
        return bool(round_state.get("devops_done"))
    if decision["kind"] == "revise":
        return True
    return False


def _decision_labels(kind: str) -> set:
    if kind == "approve":
        return {"approve", "approval", "release_approval", "final_approval"}
    if kind == "revise":
        return {"revise", "request_revision", "correction_required", "return_for_correction"}
    if kind == "reject":
        return {"reject", "rejection", "release_rejected", "final_rejection"}
    return set()


def _devops_labels(kind: str) -> set:
    if kind == "approve":
        return {"deploy_result", "deployed", "release_result", "deployment_confirmation"}
    if kind == "reject":
        return {"withheld", "withhold_confirmation", "release_withheld", "deployment_withheld"}
    return set()


def initial_state(config) -> Any:
    return {
        "case_id": config.get("case_id"),
        "roles": list(config.get("roles", [])),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "rounds": [_empty_round(1)],
        "final_outcome": None,
    }


def eligible_roles(state) -> List[str]:
    s = copy.deepcopy(state)
    roles = set(s.get("roles", []))
    if s.get("final_outcome") is not None:
        return []

    round_state = _current_round(s)
    decision = round_state.get("decision")
    out: List[str] = []

    if decision is None:
        if "Author" in roles and len(round_state["author_started"]) < len(REVIEWERS):
            out.append("Author")

        for reviewer in REVIEWERS:
            if (
                reviewer in roles
                and reviewer in round_state["author_started"]
                and reviewer not in round_state["verdicts"]
            ):
                out.append(reviewer)

        if "Merger" in roles and _all_verdicts_in(round_state):
            out.append("Merger")
        return list(dict.fromkeys(out))

    if "Merger" in roles and set(round_state.get("decision_notified", [])) != set(DECISION_RECIPIENTS):
        out.append("Merger")

    if (
        decision["kind"] in ("approve", "reject")
        and "DevOps" in roles
        and "DevOps" in round_state.get("decision_notified", [])
        and not round_state.get("devops_done", False)
    ):
        out.append("DevOps")

    if decision["kind"] == "revise" and _decision_complete(round_state) and "Author" in roles:
        if len(round_state["author_started"]) == len(REVIEWERS):
            out.append("Author")

    return list(dict.fromkeys(out))


def evaluate(state, message) -> Dict[str, Any]:
    original = copy.deepcopy(state)
    s = copy.deepcopy(state)

    if not isinstance(message, dict):
        return {"accepted": False, "reason": "Message must be a dict.", "state": original}

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    if sender not in s.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender role: {sender}", "state": original}
    if receiver not in s.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver role: {receiver}", "state": original}
    if not isinstance(label, str) or not label.strip():
        return {"accepted": False, "reason": "Label must be a non-empty string.", "state": original}
    if not isinstance(payload, str):
        return {"accepted": False, "reason": "Payload must be text.", "state": original}
    if sender not in eligible_roles(s):
        return {"accepted": False, "reason": f"{sender} is not eligible to send now.", "state": original}
    if s.get("final_outcome") is not None:
        return {"accepted": False, "reason": "Process is already terminal.", "state": original}

    round_state = _current_round(s)
    decision = round_state.get("decision")

    if decision is None:
        if sender == "Author":
            if receiver not in REVIEWERS:
                return {
                    "accepted": False,
                    "reason": "Author may only start review with one specialist reviewer at a time.",
                    "state": original,
                }
            if receiver in round_state["author_started"]:
                return {
                    "accepted": False,
                    "reason": f"{receiver} has already been started in this round.",
                    "state": original,
                }
            round_state["author_started"].append(receiver)
            return {"accepted": True, "reason": "Accepted review start.", "state": s}

        if sender in REVIEWERS:
            if receiver != "Merger":
                return {
                    "accepted": False,
                    "reason": f"{sender} may only send its verdict to Merger.",
                    "state": original,
                }
            if sender not in round_state["author_started"]:
                return {
                    "accepted": False,
                    "reason": f"{sender} must wait until Author starts this review round.",
                    "state": original,
                }
            if sender in round_state["verdicts"]:
                return {
                    "accepted": False,
                    "reason": f"{sender} has already submitted a verdict in this round.",
                    "state": original,
                }
            verdict_kind = _parse_verdict(payload)
            if verdict_kind is None:
                return {
                    "accepted": False,
                    "reason": "Reviewer payload must begin with OK or NO and then factual reasoning.",
                    "state": original,
                }
            round_state["verdicts"][sender] = {
                "label": label,
                "payload": payload,
                "kind": verdict_kind,
            }
            return {"accepted": True, "reason": "Accepted reviewer verdict.", "state": s}

        if sender == "Merger":
            if not _all_verdicts_in(round_state):
                return {
                    "accepted": False,
                    "reason": "Merger must wait for one verdict from each specialist reviewer in the current round.",
                    "state": original,
                }
            if receiver not in DECISION_RECIPIENTS:
                return {
                    "accepted": False,
                    "reason": "Merger may notify only Author, the reviewers, or DevOps.",
                    "state": original,
                }

            expected_kind = _required_decision_kind(round_state)
            no_count = _required_no_count(round_state)
            lower_label = label.strip().lower()

            if lower_label not in _decision_labels(expected_kind):
                return {
                    "accepted": False,
                    "reason": f"Given the received verdicts, Merger must send a {expected_kind} decision label.",
                    "state": original,
                }

            if round_state["decision"] is None:
                round_state["decision"] = {
                    "kind": expected_kind,
                    "no_count": no_count,
                    "label": label,
                }

            if receiver in round_state["decision_notified"]:
                return {
                    "accepted": False,
                    "reason": f"Merger has already informed {receiver} of this round decision.",
                    "state": original,
                }

            round_state["decision_notified"].append(receiver)
            return {"accepted": True, "reason": "Accepted merger decision notice.", "state": s}

        return {"accepted": False, "reason": "No allowed send from this role in the current phase.", "state": original}

    if sender == "Merger":
        if receiver not in DECISION_RECIPIENTS:
            return {
                "accepted": False,
                "reason": "Merger may notify only Author, the reviewers, or DevOps.",
                "state": original,
            }
        if receiver in round_state["decision_notified"]:
            return {
                "accepted": False,
                "reason": f"Merger has already informed {receiver} of this round decision.",
                "state": original,
            }
        lower_label = label.strip().lower()
        if lower_label not in _decision_labels(decision["kind"]):
            return {
                "accepted": False,
                "reason": f"Merger is in {decision['kind']} decision phase and must use a matching decision label.",
                "state": original,
            }
        round_state["decision_notified"].append(receiver)
        return {"accepted": True, "reason": "Accepted merger decision notice.", "state": s}

    if sender == "DevOps":
        if receiver != "Merger":
            return {
                "accepted": False,
                "reason": "DevOps may only confirm the final deployment or withholding result to Merger.",
                "state": original,
            }
        if decision["kind"] not in ("approve", "reject"):
            return {
                "accepted": False,
                "reason": "DevOps must wait during a revision cycle.",
                "state": original,
            }
        if "DevOps" not in round_state["decision_notified"]:
            return {
                "accepted": False,
                "reason": "DevOps must wait for Merger's explicit final release instruction.",
                "state": original,
            }
        if round_state.get("devops_done"):
            return {
                "accepted": False,
                "reason": "DevOps has already confirmed the final action for this round.",
                "state": original,
            }
        lower_label = label.strip().lower()
        if lower_label not in _devops_labels(decision["kind"]):
            return {
                "accepted": False,
                "reason": (
                    "DevOps must use a deployment confirmation label after approval "
                    "or a withholding confirmation label after rejection."
                ),
                "state": original,
            }
        round_state["devops_done"] = True
        s["final_outcome"] = "approved" if decision["kind"] == "approve" else "rejected"
        return {"accepted": True, "reason": "Accepted DevOps final confirmation.", "state": s}

    if sender == "Author":
        if decision["kind"] != "revise":
            return {
                "accepted": False,
                "reason": "Author cannot start another round after a final approval or rejection decision.",
                "state": original,
            }
        if not _decision_complete(round_state):
            return {
                "accepted": False,
                "reason": "Author must wait until Merger has informed all participants of the revision decision.",
                "state": original,
            }
        if receiver not in REVIEWERS:
            return {
                "accepted": False,
                "reason": "Author must start the new round by notifying exactly one specialist reviewer.",
                "state": original,
            }
        if len(round_state["author_started"]) < len(REVIEWERS):
            return {
                "accepted": False,
                "reason": "Author must finish notifying all four reviewers in the current round before any new round can begin.",
                "state": original,
            }
        new_round = _empty_round(len(s["rounds"]) + 1)
        new_round["author_started"].append(receiver)
        s["rounds"].append(new_round)
        return {"accepted": True, "reason": "Accepted start of a new full review round.", "state": s}

    return {"accepted": False, "reason": "No allowed send from this role in the current phase.", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    s = copy.deepcopy(state)
    if s.get("final_outcome") == "approved":
        return {"complete": True, "outcome": "approved_for_release_and_deployed"}
    if s.get("final_outcome") == "rejected":
        return {"complete": True, "outcome": "rejected_and_deployment_withheld"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state, role) -> str:
    s = copy.deepcopy(state)
    if role not in eligible_roles(s):
        return "No action is accepted from you right now."

    round_state = _current_round(s)
    decision = round_state.get("decision")

    if decision is None:
        if role == "Author":
            remaining = [r for r in REVIEWERS if r not in round_state["author_started"]]
            return (
                "Send one message now to exactly one of these reviewers: "
                + ", ".join(remaining)
                + ". Use any start-review label. Payload must say only that the current change revision is ready for review in this round. "
                "Do not summarize, alter, or invent artifact evidence."
            )

        if role in REVIEWERS:
            return (
                "Send one message now to Merger. Use any verdict label. "
                "Payload must begin with OK or NO and then cite a concrete fact from the immutable artifact supporting your judgment for this round."
            )

        if role == "Merger":
            recipients_left = [p for p in DECISION_RECIPIENTS if p not in round_state["decision_notified"]]
            expected = _required_decision_kind(round_state)
            if expected == "approve":
                return (
                    "All four reviewer verdicts are in and none is NO. "
                    "Send one message now to exactly one remaining recipient: "
                    + ", ".join(recipients_left)
                    + ". Use an approval label such as approve or release_approval. "
                    "Payload should state that all four current-round verdicts are OK and the change is approved for release."
                )
            if expected == "revise":
                return (
                    "All four reviewer verdicts are in and exactly one is NO. "
                    "Send one message now to exactly one remaining recipient: "
                    + ", ".join(recipients_left)
                    + ". Use a revision label such as revise or request_revision. "
                    "Payload should state that correction is required and a complete new review round must occur on the revised artifact."
                )
            return (
                "All four reviewer verdicts are in and two or more are NO. "
                "Send one message now to exactly one remaining recipient: "
                + ", ".join(recipients_left)
                + ". Use a rejection label such as reject or final_rejection. "
                "Payload should state that the release is rejected and deployment must not proceed."
            )

    if role == "Merger":
        recipients_left = [p for p in DECISION_RECIPIENTS if p not in round_state["decision_notified"]]
        if decision["kind"] == "approve":
            return (
                "Send one message now to exactly one remaining recipient: "
                + ", ".join(recipients_left)
                + ". Use an approval label such as approve or release_approval. "
                "Payload should state that the change is approved for release."
            )
        if decision["kind"] == "revise":
            return (
                "Send one message now to exactly one remaining recipient: "
                + ", ".join(recipients_left)
                + ". Use a revision label such as revise or request_revision. "
                "Payload should state that exactly one NO was received, correction is required, and a full new review round is required."
            )
        return (
            "Send one message now to exactly one remaining recipient: "
            + ", ".join(recipients_left)
            + ". Use a rejection label such as reject or final_rejection. "
            "Payload should state that two or more NO verdicts caused rejection and deployment must be withheld."
        )

    if role == "DevOps":
        if decision["kind"] == "approve":
            return (
                "Send one message now to Merger. Use a deployment confirmation label such as deployed, deploy_result, or deployment_confirmation. "
                "Payload must confirm that deployment was performed only after Merger's explicit approval."
            )
        return (
            "Send one message now to Merger. Use a withholding confirmation label such as withheld, release_withheld, or deployment_withheld. "
            "Payload must confirm that deployment was withheld after Merger's rejection."
        )

    if role == "Author" and decision["kind"] == "revise":
        remaining = [r for r in REVIEWERS]
        return (
            "Start the next full review round now by sending one message to exactly one specialist reviewer: "
            + ", ".join(remaining)
            + ". Use any start-review label. Payload must say only that the revised change is ready for review in the new round. "
            "Do not summarize, alter, or invent artifact evidence."
        )

    return "No action is accepted from you right now."
