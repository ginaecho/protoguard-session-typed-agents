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


def _copy(x: Any) -> Any:
    return copy.deepcopy(x)


def _roles_from_config(config: Dict[str, Any]) -> List[str]:
    roles = config.get("roles", [])
    out: List[str] = []
    seen = set()
    for r in roles:
        if isinstance(r, str) and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _has_required_roles(roles: List[str]) -> bool:
    needed = set(REVIEWERS + ["Author", "Merger", "DevOps"])
    return needed.issubset(set(roles))


def _current_round(state: Dict[str, Any]) -> Dict[str, Any]:
    rev = int(state.get("revision", 1))
    rounds = state.setdefault("rounds", {})
    key = str(rev)
    if key not in rounds:
        rounds[key] = {
            "author_started": [],
            "verdicts": {},
            "decision": None,
            "decision_sent_to": [],
            "release_instruction_sent": False,
        }
    return rounds[key]


def _next_round(state: Dict[str, Any]) -> Dict[str, Any]:
    rev = int(state.get("revision", 1)) + 1
    rounds = state.setdefault("rounds", {})
    key = str(rev)
    if key not in rounds:
        rounds[key] = {
            "author_started": [],
            "verdicts": {},
            "decision": None,
            "decision_sent_to": [],
            "release_instruction_sent": False,
        }
    return rounds[key]


def _parse_verdict(payload: Any) -> str | None:
    if not isinstance(payload, str):
        return None
    m = re.match(r"^\s*(OK|NO)\b", payload, flags=re.IGNORECASE)
    if not m:
        return None
    return m.group(1).upper()


def _has_reason_text(payload: str) -> bool:
    text = payload.strip()
    m = re.match(r"^(OK|NO)\b(.*)$", text, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return False
    return bool(m.group(2).strip())


def _all_started(rnd: Dict[str, Any]) -> bool:
    started = set(rnd.get("author_started", []))
    return all(r in started for r in REVIEWERS)


def _all_verdicts(rnd: Dict[str, Any]) -> bool:
    verdicts = rnd.get("verdicts", {})
    return all(r in verdicts for r in REVIEWERS)


def _no_count(rnd: Dict[str, Any]) -> int:
    verdicts = rnd.get("verdicts", {})
    n = 0
    for r in REVIEWERS:
        if verdicts.get(r, {}).get("verdict") == "NO":
            n += 1
    return n


def _decision_from_verdicts(rnd: Dict[str, Any]) -> str | None:
    if not _all_verdicts(rnd):
        return None
    n = _no_count(rnd)
    if n == 0:
        return "approved"
    if n == 1:
        return "returned_for_correction"
    return "rejected"


def _decision_recipients(roles: List[str], decision: str) -> List[str]:
    if decision == "returned_for_correction":
        # Inform every participant of the decision. DevOps is explicitly told to wait/withhold deployment.
        return [r for r in roles if r != "Merger"]
    if decision == "approved":
        return [r for r in roles if r != "Merger"]
    if decision == "rejected":
        return [r for r in roles if r != "Merger"]
    return []


def initial_state(config) -> Any:
    roles = _roles_from_config(config)
    state = {
        "case_id": config.get("case_id"),
        "roles": roles,
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "invalid_setup": not _has_required_roles(roles),
        "revision": 1,
        "rounds": {
            "1": {
                "author_started": [],
                "verdicts": {},
                "decision": None,
                "decision_sent_to": [],
                "release_instruction_sent": False,
            }
        },
        "final_outcome": None,  # deployed_after_approval | withheld_after_rejection
        "devops_status": None,  # deploy_result | withhold_confirm
    }
    return state


def eligible_roles(state) -> list[str]:
    s = _copy(state)
    roles = s.get("roles", [])
    if not roles:
        return []
    if is_terminal(s).get("complete"):
        return []
    if s.get("invalid_setup"):
        return []

    rnd = _current_round(s)
    out: List[str] = []

    # Author can start missing reviewers in the current undecided round,
    # or after a return_for_correction can start the next full round.
    if "Author" in roles:
        if rnd.get("decision") is None:
            started = set(rnd.get("author_started", []))
            if any(r in roles and r not in started for r in REVIEWERS):
                out.append("Author")
        elif rnd.get("decision") == "returned_for_correction":
            nr = _next_round(s)
            started = set(nr.get("author_started", []))
            if any(r in roles and r not in started for r in REVIEWERS):
                out.append("Author")

    # Reviewers act independently once started in the active current round.
    if rnd.get("decision") is None:
        started = set(rnd.get("author_started", []))
        verdicts = rnd.get("verdicts", {})
        for reviewer in REVIEWERS:
            if reviewer in roles and reviewer in started and reviewer not in verdicts:
                out.append(reviewer)

    # Merger acts after full fan-in, then continues until everyone is informed,
    # and after approval can send explicit release instruction to DevOps.
    if "Merger" in roles:
        decision = rnd.get("decision")
        if decision is None:
            if _all_verdicts(rnd):
                out.append("Merger")
        else:
            recipients = _decision_recipients(roles, decision)
            sent = set(rnd.get("decision_sent_to", []))
            if any(r not in sent for r in recipients):
                out.append("Merger")
            elif decision == "approved" and not rnd.get("release_instruction_sent", False):
                if "DevOps" in roles:
                    out.append("Merger")

    # DevOps acts only after final release instruction or final rejection notice.
    if "DevOps" in roles:
        decision = rnd.get("decision")
        if decision == "approved" and rnd.get("release_instruction_sent", False) and s.get("devops_status") is None:
            out.append("DevOps")
        elif decision == "rejected" and "DevOps" in set(rnd.get("decision_sent_to", [])) and s.get("devops_status") is None:
            out.append("DevOps")

    # distinct preserve order
    seen = set()
    res = []
    for r in out:
        if r not in seen and r in roles:
            seen.add(r)
            res.append(r)
    return res


def evaluate(state, message) -> {"accepted": bool, "reason": str, "state": Any}:
    original = state
    s = _copy(state)

    if not isinstance(message, dict):
        return {"accepted": False, "reason": "Message must be a dict.", "state": original}
    if s.get("invalid_setup"):
        return {
            "accepted": False,
            "reason": "Controller setup is missing one or more required roles; no legal progress exists.",
            "state": original,
        }

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    roles = s.get("roles", [])
    if sender not in roles:
        return {"accepted": False, "reason": f"Unknown sender {sender}.", "state": original}
    if receiver not in roles:
        return {"accepted": False, "reason": f"Unknown receiver {receiver}.", "state": original}
    if not isinstance(label, str) or not label.strip():
        return {"accepted": False, "reason": "Label must be a non-empty string.", "state": original}
    if not isinstance(payload, str):
        return {"accepted": False, "reason": "Payload must be text.", "state": original}
    if sender not in eligible_roles(s):
        return {"accepted": False, "reason": f"{sender} is not eligible to act now.", "state": original}

    rnd = _current_round(s)

    # Author
    if sender == "Author":
        target_round = rnd
        target_revision = int(s.get("revision", 1))

        if rnd.get("decision") == "returned_for_correction":
            target_revision += 1
            s["revision"] = target_revision
            target_round = _current_round(s)
        elif rnd.get("decision") is not None:
            return {
                "accepted": False,
                "reason": "Author may only start a new full round after returned_for_correction, not after a final approval or rejection.",
                "state": original,
            }

        if receiver not in REVIEWERS:
            return {
                "accepted": False,
                "reason": "Author may only notify exactly one specialist reviewer per turn.",
                "state": original,
            }
        if label != "start_review":
            return {
                "accepted": False,
                "reason": "Author must use label start_review.",
                "state": original,
            }

        started = set(target_round.get("author_started", []))
        if receiver in started:
            return {
                "accepted": False,
                "reason": f"{receiver} has already been started in revision {target_revision}.",
                "state": original,
            }

        target_round["author_started"].append(receiver)
        return {
            "accepted": True,
            "reason": f"Author started {receiver} for revision {target_revision}.",
            "state": s,
        }

    # Reviewers
    if sender in REVIEWERS:
        if receiver != "Merger":
            return {
                "accepted": False,
                "reason": "A reviewer may only send a verdict to Merger.",
                "state": original,
            }
        if label != "verdict":
            return {
                "accepted": False,
                "reason": "Reviewer must use label verdict.",
                "state": original,
            }
        if rnd.get("decision") is not None:
            return {
                "accepted": False,
                "reason": "This review round is already decided.",
                "state": original,
            }
        started = set(rnd.get("author_started", []))
        if sender not in started:
            return {
                "accepted": False,
                "reason": "Reviewer must wait until Author starts this review round.",
                "state": original,
            }
        if sender in rnd.get("verdicts", {}):
            return {
                "accepted": False,
                "reason": "Reviewer already sent a verdict in this round.",
                "state": original,
            }

        verdict = _parse_verdict(payload)
        if verdict is None:
            return {
                "accepted": False,
                "reason": "Verdict payload must begin with OK or NO.",
                "state": original,
            }
        if not _has_reason_text(payload):
            return {
                "accepted": False,
                "reason": "Verdict payload must include a factual reason after OK or NO.",
                "state": original,
            }

        rnd["verdicts"][sender] = {"verdict": verdict, "payload": payload}
        return {
            "accepted": True,
            "reason": f"Recorded {sender} verdict {verdict}.",
            "state": s,
        }

    # Merger
    if sender == "Merger":
        decision = rnd.get("decision")

        if label in ("approved", "returned_for_correction", "rejected"):
            if receiver == "Merger":
                return {
                    "accepted": False,
                    "reason": "Merger cannot notify itself.",
                    "state": original,
                }
            if not payload.strip():
                return {
                    "accepted": False,
                    "reason": "Decision payload must be non-empty.",
                    "state": original,
                }

            if decision is None:
                expected = _decision_from_verdicts(rnd)
                if expected is None:
                    return {
                        "accepted": False,
                        "reason": "Merger must wait for one verdict from each of the four specialist reviewers.",
                        "state": original,
                    }
                if label != expected:
                    return {
                        "accepted": False,
                        "reason": f"Given the received verdicts, the only legal decision label is {expected}.",
                        "state": original,
                    }
                rnd["decision"] = expected
                decision = expected

            if label != decision:
                return {
                    "accepted": False,
                    "reason": f"This round decision is already fixed as {decision}.",
                    "state": original,
                }

            recipients = _decision_recipients(roles, decision)
            if receiver not in recipients:
                return {
                    "accepted": False,
                    "reason": f"{receiver} is not a legal recipient for decision {decision}.",
                    "state": original,
                }

            sent = set(rnd.get("decision_sent_to", []))
            if receiver in sent:
                return {
                    "accepted": False,
                    "reason": f"{receiver} has already been informed of {decision}.",
                    "state": original,
                }

            rnd["decision_sent_to"].append(receiver)
            return {
                "accepted": True,
                "reason": f"Merger informed {receiver} of {decision}.",
                "state": s,
            }

        if label == "release_instruction":
            if receiver != "DevOps":
                return {
                    "accepted": False,
                    "reason": "release_instruction may only be sent to DevOps.",
                    "state": original,
                }
            if rnd.get("decision") != "approved":
                return {
                    "accepted": False,
                    "reason": "Merger may send release_instruction only after approval.",
                    "state": original,
                }
            recipients = _decision_recipients(roles, "approved")
            sent = set(rnd.get("decision_sent_to", []))
            if any(r not in sent for r in recipients):
                return {
                    "accepted": False,
                    "reason": "Merger must first inform every participant of the approval decision.",
                    "state": original,
                }
            if rnd.get("release_instruction_sent", False):
                return {
                    "accepted": False,
                    "reason": "Release instruction was already sent.",
                    "state": original,
                }
            if not payload.strip():
                return {
                    "accepted": False,
                    "reason": "release_instruction payload must explicitly instruct deployment after approval.",
                    "state": original,
                }
            rnd["release_instruction_sent"] = True
            return {
                "accepted": True,
                "reason": "Merger sent explicit release instruction to DevOps.",
                "state": s,
            }

        return {
            "accepted": False,
            "reason": "Unsupported Merger action.",
            "state": original,
        }

    # DevOps
    if sender == "DevOps":
        if receiver != "Merger":
            return {
                "accepted": False,
                "reason": "DevOps may only report back to Merger.",
                "state": original,
            }

        decision = rnd.get("decision")
        if decision == "approved":
            if not rnd.get("release_instruction_sent", False):
                return {
                    "accepted": False,
                    "reason": "DevOps must wait for Merger's explicit release instruction.",
                    "state": original,
                }
            if label != "deploy_result":
                return {
                    "accepted": False,
                    "reason": "After approval and explicit instruction, DevOps must send label deploy_result.",
                    "state": original,
                }
            if s.get("devops_status") is not None:
                return {
                    "accepted": False,
                    "reason": "DevOps already reported the final release result.",
                    "state": original,
                }
            if not payload.strip():
                return {
                    "accepted": False,
                    "reason": "Deploy result payload must be non-empty.",
                    "state": original,
                }
            s["devops_status"] = "deploy_result"
            s["final_outcome"] = "deployed_after_approval"
            return {
                "accepted": True,
                "reason": "DevOps confirmed deployment after approval.",
                "state": s,
            }

        if decision == "rejected":
            if "DevOps" not in set(rnd.get("decision_sent_to", [])):
                return {
                    "accepted": False,
                    "reason": "DevOps must first receive the rejection decision.",
                    "state": original,
                }
            if label != "withhold_confirm":
                return {
                    "accepted": False,
                    "reason": "After rejection, DevOps must send label withhold_confirm.",
                    "state": original,
                }
            if s.get("devops_status") is not None:
                return {
                    "accepted": False,
                    "reason": "DevOps already reported the final withholding result.",
                    "state": original,
                }
            if not payload.strip():
                return {
                    "accepted": False,
                    "reason": "Withhold confirmation payload must be non-empty.",
                    "state": original,
                }
            s["devops_status"] = "withhold_confirm"
            s["final_outcome"] = "withheld_after_rejection"
            return {
                "accepted": True,
                "reason": "DevOps confirmed deployment was withheld after rejection.",
                "state": s,
            }

        return {
            "accepted": False,
            "reason": "DevOps may act only after Merger's final approval or rejection flow.",
            "state": original,
        }

    return {"accepted": False, "reason": "Unsupported sender role.", "state": original}


def is_terminal(state) -> {"complete": bool, "outcome": str}:
    if state.get("invalid_setup"):
        return {"complete": True, "outcome": "deadlock_missing_required_roles"}

    final_outcome = state.get("final_outcome")
    if final_outcome == "deployed_after_approval":
        return {"complete": True, "outcome": "deployed_after_approval"}
    if final_outcome == "withheld_after_rejection":
        return {"complete": True, "outcome": "deployment_withheld_after_rejection"}

    return {"complete": False, "outcome": ""}


def action_request(state, role) -> str:
    s = _copy(state)

    if s.get("invalid_setup"):
        return "No legal action now because the configured case is missing one or more required roles."

    if role not in s.get("roles", []):
        return "No legal action now."

    rnd = _current_round(s)

    if role == "Author":
        if rnd.get("decision") is None:
            started = set(rnd.get("author_started", []))
            for reviewer in REVIEWERS:
                if reviewer in s.get("roles", []) and reviewer not in started:
                    return (
                        f"Send to receiver={reviewer} with label=start_review. "
                        f"Say that the current change revision is ready for review and that they should inspect "
                        f"the immutable artifact supplied by the environment for this round. "
                        f"Do not summarize, alter, or invent artifact evidence."
                    )
        elif rnd.get("decision") == "returned_for_correction":
            nr = _next_round(s)
            next_rev = int(s.get('revision', 1)) + 1
            started = set(nr.get("author_started", []))
            for reviewer in REVIEWERS:
                if reviewer in s.get("roles", []) and reviewer not in started:
                    return (
                        f"Send to receiver={reviewer} with label=start_review. "
                        f"Say that revised change revision {next_rev} is ready and a complete new review round must begin. "
                        f"Direct the reviewer to inspect the immutable artifact supplied by the environment for the new round. "
                        f"Do not summarize, alter, or invent artifact evidence."
                    )
        return "No legal action now."

    if role in REVIEWERS:
        started = set(rnd.get("author_started", []))
        if rnd.get("decision") is None and role in started and role not in rnd.get("verdicts", {}):
            return (
                "Send to receiver=Merger with label=verdict. "
                "Payload must begin with OK or NO and then give a factual reason from the immutable artifact for this round. "
                "Use only your own review judgment and evidence."
            )
        return "No legal action now."

    if role == "Merger":
        decision = rnd.get("decision")
        if decision is None and _all_verdicts(rnd):
            expected = _decision_from_verdicts(rnd)
            recipients = _decision_recipients(s.get("roles", []), expected)
            sent = set(rnd.get("decision_sent_to", []))
            for target in recipients:
                if target not in sent:
                    if expected == "approved":
                        detail = "all four verdicts received for this round are OK, the change is approved, and release can proceed only through explicit approval flow"
                    elif expected == "returned_for_correction":
                        detail = "exactly one NO verdict was received, the change is returned for correction, and a complete new review round is required on the revised artifact"
                    else:
                        detail = "two or more NO verdicts were received, the release is rejected, and deployment must not occur"
                    return (
                        f"Send to receiver={target} with label={expected}. "
                        f"Payload must state that {detail}."
                    )

        if decision in ("approved", "returned_for_correction", "rejected"):
            recipients = _decision_recipients(s.get("roles", []), decision)
            sent = set(rnd.get("decision_sent_to", []))
            for target in recipients:
                if target not in sent:
                    return (
                        f"Send to receiver={target} with label={decision}. "
                        f"Payload must explain the current decision and its consequence for that participant."
                    )
            if decision == "approved" and not rnd.get("release_instruction_sent", False):
                return (
                    "Send to receiver=DevOps with label=release_instruction. "
                    "Payload must explicitly instruct deployment because the change was approved."
                )
        return "No legal action now."

    if role == "DevOps":
        decision = rnd.get("decision")
        if decision == "approved" and rnd.get("release_instruction_sent", False) and s.get("devops_status") is None:
            return (
                "Send to receiver=Merger with label=deploy_result. "
                "Payload must confirm the release result after the explicit approval instruction."
            )
        if decision == "rejected" and "DevOps" in set(rnd.get("decision_sent_to", [])) and s.get("devops_status") is None:
            return (
                "Send to receiver=Merger with label=withhold_confirm. "
                "Payload must confirm that deployment was withheld because the release was rejected."
            )
        return "No legal action now."

    return "No legal action now."
