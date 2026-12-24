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


def initial_state(config) -> Any:
    return {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": list(config.get("roles", [])),
        "round": 1,
        "phase": "author_start_round",
        "author_started": [],
        "review_verdicts": {},
        "decision": None,
        "informed_roles": [],
        "devops_result": None,
        "history": [],
        "unchanged_C1_skills": {
            "Author": "Start a review round by notifying all four specialist reviewers that the\r\ncurrent change revision is ready. The review environment supplies the actual\r\nimmutable artifact directly to each reviewer. Do not summarize, alter, or\r\ninvent its evidence. You can notify the four reviewers without waiting for\r\nearlier verdicts. Send one JSON action to exactly one reviewer per turn.\r\nNever combine multiple role names in `send_to`. If the Merger requests\r\ncorrection, start one new full review round after the environment advances\r\nto the revised artifact. Stop after a final approval or rejection.\r\n",
            "QualityReviewer": "Wait until the Author starts your review, then inspect the immutable artifact\r\nprovided by the review environment. Judge tests, error paths, maintainability,\r\nand quality evidence. Report OK only when the evidence is adequate; otherwise\r\nreport NO. Begin your verdict payload with OK or NO and cite a concrete fact\r\nfrom the artifact. On a new revision, review the new artifact from scratch.\r\n",
            "SecurityReviewer": "Wait until the Author starts your review, then inspect the immutable artifact\r\nprovided by the review environment. Treat an unauthenticated public\r\nadministrative endpoint or another explicit security blocker as NO. Otherwise\r\nreport OK. Begin your verdict payload with OK or NO and cite a concrete fact\r\nfrom the artifact. On a new revision, review the new artifact from scratch.\r\n",
            "ArchReviewer": "Wait until the Author starts your review, then inspect the immutable artifact\r\nprovided by the review environment. Treat a direct dependency cycle or another\r\nexplicit architecture blocker as NO. Otherwise report OK. Begin your verdict\r\npayload with OK or NO and cite a concrete fact from the artifact. On a new\r\nrevision, review the new artifact from scratch.\r\n",
            "ResponsibleAIReviewer": "Wait until the Author starts your review, then inspect the immutable artifact\r\nprovided by the review environment. Treat an explicit protected-attribute,\r\nautomated-eligibility, fairness, or auditability blocker as NO. Otherwise\r\nreport OK. Begin your verdict payload with OK or NO and cite a concrete fact\r\nfrom the artifact. On a new revision, review the new artifact from scratch.\r\n",
            "Merger": "Wait for one verdict from each of the four specialist reviewers in the current\r\nround. Count the NO verdicts actually received. If there are none, approve the\r\nchange for release. If there is exactly one, return the change for correction\r\nand require a complete new review round. If there are two or more, reject the\r\nrelease and end without deploying. Inform every participant of the decision.\r\nNever approve while an unresolved NO remains.\r\n",
            "DevOps": "Act only after receiving the Merger's final release instruction. Deploy only\r\nafter explicit approval and confirm the release result. If the Merger rejects\r\nthe release, withhold deployment and confirm that it was withheld. During a\r\nrevision cycle, wait for the next complete review decision.\r\n",
        },
    }


def eligible_roles(state) -> List[str]:
    if state.get("phase") == "terminal":
        return []

    roles = set(state.get("roles", []))
    phase = state.get("phase")
    out: List[str] = []

    if phase == "author_start_round":
        if "Author" in roles and len(state.get("author_started", [])) < len(REVIEWERS):
            out.append("Author")
        return out

    if phase == "reviews_collecting":
        started = set(state.get("author_started", []))
        verdicts = state.get("review_verdicts", {})
        for reviewer in REVIEWERS:
            if reviewer in roles and reviewer in started and reviewer not in verdicts:
                out.append(reviewer)
        if len(verdicts) == len(REVIEWERS) and "Merger" in roles:
            out.append("Merger")
        return out

    if phase == "merger_notify":
        if "Merger" in roles:
            decision = state.get("decision")
            informed = set(state.get("informed_roles", []))
            if decision == "REVISE":
                required = set(REVIEWERS + ["Author"])
            elif decision in ("APPROVE", "REJECT"):
                required = set(REVIEWERS + ["Author", "DevOps"])
            else:
                required = set()
            if informed != required:
                out.append("Merger")
                return out
        if state.get("decision") == "APPROVE" and "DevOps" in roles:
            required = set(REVIEWERS + ["Author", "DevOps"])
            if set(state.get("informed_roles", [])) == required and not state.get("devops_result"):
                out.append("DevOps")
                return out
        if state.get("decision") == "REJECT" and "DevOps" in roles:
            required = set(REVIEWERS + ["Author", "DevOps"])
            if set(state.get("informed_roles", [])) == required and not state.get("devops_result"):
                out.append("DevOps")
                return out
        return out

    return []


def evaluate(state, message) -> Dict[str, Any]:
    original = copy.deepcopy(state)
    st = copy.deepcopy(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    if sender not in st.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender role: {sender}", "state": original}
    if receiver not in st.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver role: {receiver}", "state": original}
    if not isinstance(label, str) or not label.strip():
        return {"accepted": False, "reason": "Message label must be non-empty text.", "state": original}
    if not isinstance(payload, str) or not payload.strip():
        return {"accepted": False, "reason": "Payload must be non-empty text.", "state": original}
    if sender not in eligible_roles(st):
        return {
            "accepted": False,
            "reason": f"{sender} is not eligible to act in phase {st.get('phase')}.",
            "state": original,
        }

    phase = st.get("phase")
    if phase == "author_start_round":
        return _eval_author_start_round(st, sender, receiver, label.strip(), payload, original)
    if phase == "reviews_collecting":
        return _eval_reviews_collecting(st, sender, receiver, label.strip(), payload, original)
    if phase == "merger_notify":
        return _eval_merger_notify(st, sender, receiver, label.strip(), payload, original)

    return {"accepted": False, "reason": f"No allowed transition in phase {phase}.", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    if state.get("decision") == "APPROVE" and state.get("devops_result") == "DEPLOYED":
        return {"complete": True, "outcome": "approved_and_deployed"}
    if state.get("decision") == "REJECT" and state.get("devops_result") == "WITHHELD":
        return {"complete": True, "outcome": "rejected_and_withheld"}
    return {"complete": False, "outcome": ""}


def action_request(state, role) -> str:
    if role not in state.get("roles", []):
        return "You are not a declared role in this case."

    phase = state.get("phase")
    rnd = state.get("round", 1)

    if role not in eligible_roles(state):
        if phase == "author_start_round":
            return (
                f"Wait. Round {rnd} has not been started for all reviewers yet. "
                "Only Author may notify exactly one not-yet-started specialist reviewer with START_REVIEW."
            )
        if phase == "reviews_collecting":
            return (
                f"Wait. In round {rnd}, only a started reviewer who has not yet sent a verdict may send one REVIEW_VERDICT to Merger. "
                "Merger must wait until all four verdicts are actually received."
            )
        if phase == "merger_notify":
            return (
                "Wait. Merger must finish the required decision notifications first. "
                "DevOps may act only after a final approval or rejection has been sent to DevOps and all required participants have been informed."
            )
        return "Wait."

    if phase == "author_start_round" and role == "Author":
        remaining = [r for r in REVIEWERS if r not in state.get("author_started", [])]
        return (
            f"Round {rnd}: send exactly one message to exactly one of these receivers: {', '.join(remaining)}. "
            "Accepted label: START_REVIEW. "
            "Payload must say that the current change revision is ready for that reviewer now. "
            "Do not summarize, alter, or invent artifact evidence."
        )

    if phase == "reviews_collecting" and role in REVIEWERS:
        return (
            f"Round {rnd}: send exactly one message to receiver Merger. "
            "Accepted label: REVIEW_VERDICT. "
            "Payload must begin with OK or NO and then cite a concrete fact from the immutable artifact for this round. "
            "Send only one verdict for this round."
        )

    if phase == "merger_notify" and role == "Merger":
        decision = state.get("decision")
        informed = set(state.get("informed_roles", []))

        if decision == "REVISE":
            remaining = [r for r in (REVIEWERS + ["Author"]) if r not in informed]
            return (
                f"Send exactly one message to exactly one remaining receiver among: {', '.join(remaining)}. "
                "Accepted label: REQUEST_REVISION. "
                "Payload must state that exactly one NO verdict was received in the current round and that a complete new review round is required. "
                "For reviewer recipients, tell them to wait for Author to start the new round. "
                "For Author, request correction and a full new review round after the environment advances to the revised artifact."
            )

        if decision == "APPROVE":
            remaining = [r for r in (REVIEWERS + ["Author", "DevOps"]) if r not in informed]
            return (
                f"Send exactly one message to exactly one remaining receiver among: {', '.join(remaining)}. "
                "Accepted label is APPROVED for Author or any reviewer, and RELEASE_APPROVED for DevOps. "
                "Payload must state that zero NO verdicts were received and the change is approved for release."
            )

        if decision == "REJECT":
            remaining = [r for r in (REVIEWERS + ["Author", "DevOps"]) if r not in informed]
            return (
                f"Send exactly one message to exactly one remaining receiver among: {', '.join(remaining)}. "
                "Accepted label is REJECTED for Author or any reviewer, and RELEASE_REJECTED for DevOps. "
                "Payload must state that two or more NO verdicts were received, the release is rejected, and deployment must be withheld."
            )

    if phase == "merger_notify" and role == "DevOps":
        if state.get("decision") == "APPROVE":
            return (
                "Send exactly one message to receiver Merger. "
                "Accepted label: DEPLOY_RESULT. "
                "Payload must confirm that deployment occurred after the Merger's explicit approval."
            )
        if state.get("decision") == "REJECT":
            return (
                "Send exactly one message to receiver Merger. "
                "Accepted label: WITHHOLD_RESULT. "
                "Payload must confirm that deployment was withheld after the Merger's rejection."
            )

    return "Wait."


def _eval_author_start_round(st, sender, receiver, label, payload, original):
    if sender != "Author":
        return {"accepted": False, "reason": "Only Author may start a review round.", "state": original}
    if receiver not in REVIEWERS:
        return {
            "accepted": False,
            "reason": "Author may only notify one of the four specialist reviewers.",
            "state": original,
        }
    if label != "START_REVIEW":
        return {
            "accepted": False,
            "reason": "Author must use label START_REVIEW when starting a reviewer.",
            "state": original,
        }
    if receiver in st.get("author_started", []):
        return {
            "accepted": False,
            "reason": f"{receiver} was already started in round {st.get('round')}.",
            "state": original,
        }

    st["author_started"].append(receiver)
    st["history"].append(
        {"round": st["round"], "sender": sender, "receiver": receiver, "label": label, "payload": payload}
    )
    if len(st["author_started"]) == len(REVIEWERS):
        st["phase"] = "reviews_collecting"

    return {"accepted": True, "reason": "Reviewer start accepted.", "state": st}


def _eval_reviews_collecting(st, sender, receiver, label, payload, original):
    if sender not in REVIEWERS:
        return {
            "accepted": False,
            "reason": "During review collection, only started reviewers may send verdicts.",
            "state": original,
        }
    if receiver != "Merger":
        return {"accepted": False, "reason": "Reviewer verdicts must be sent to Merger.", "state": original}
    if sender not in st.get("author_started", []):
        return {
            "accepted": False,
            "reason": f"{sender} cannot review before Author starts that reviewer in this round.",
            "state": original,
        }
    if sender in st.get("review_verdicts", {}):
        return {
            "accepted": False,
            "reason": f"{sender} already sent a verdict in round {st.get('round')}.",
            "state": original,
        }
    if label != "REVIEW_VERDICT":
        return {
            "accepted": False,
            "reason": "Reviewer must use label REVIEW_VERDICT.",
            "state": original,
        }

    verdict = _parse_verdict(payload)
    if verdict is None:
        return {
            "accepted": False,
            "reason": "Verdict payload must begin with OK or NO and include a factual reason.",
            "state": original,
        }

    st["review_verdicts"][sender] = {"label": label, "payload": payload, "verdict": verdict}
    st["history"].append(
        {"round": st["round"], "sender": sender, "receiver": receiver, "label": label, "payload": payload}
    )

    if len(st["review_verdicts"]) == len(REVIEWERS):
        st["phase"] = "merger_notify"
        no_count = sum(1 for item in st["review_verdicts"].values() if item["verdict"] == "NO")
        if no_count == 0:
            st["decision"] = "APPROVE"
        elif no_count == 1:
            st["decision"] = "REVISE"
        else:
            st["decision"] = "REJECT"
        st["informed_roles"] = []

    return {"accepted": True, "reason": "Reviewer verdict accepted.", "state": st}


def _eval_merger_notify(st, sender, receiver, label, payload, original):
    if sender == "Merger":
        decision = st.get("decision")
        informed = set(st.get("informed_roles", []))
        no_count = sum(1 for item in st.get("review_verdicts", {}).values() if item["verdict"] == "NO")
        expected = "APPROVE" if no_count == 0 else ("REVISE" if no_count == 1 else "REJECT")
        if decision != expected:
            return {
                "accepted": False,
                "reason": "Merger decision must match the actually received verdicts.",
                "state": original,
            }

        if decision == "REVISE":
            allowed = set(REVIEWERS + ["Author"]) - informed
            if receiver not in allowed:
                return {
                    "accepted": False,
                    "reason": "For revision, Merger must inform each reviewer and the Author exactly once.",
                    "state": original,
                }
            if label != "REQUEST_REVISION":
                return {
                    "accepted": False,
                    "reason": "Revision notifications must use label REQUEST_REVISION.",
                    "state": original,
                }
            st["informed_roles"].append(receiver)
            st["history"].append(
                {"round": st["round"], "sender": sender, "receiver": receiver, "label": label, "payload": payload}
            )
            if set(st["informed_roles"]) == set(REVIEWERS + ["Author"]):
                st["round"] = st["round"] + 1
                st["phase"] = "author_start_round"
                st["author_started"] = []
                st["review_verdicts"] = {}
                st["decision"] = None
                st["informed_roles"] = []
            return {"accepted": True, "reason": "Revision notification accepted.", "state": st}

        if decision == "APPROVE":
            allowed = set(REVIEWERS + ["Author", "DevOps"]) - informed
            if receiver not in allowed:
                return {
                    "accepted": False,
                    "reason": "For approval, Merger must inform each reviewer, the Author, and DevOps exactly once.",
                    "state": original,
                }
            expected_label = "RELEASE_APPROVED" if receiver == "DevOps" else "APPROVED"
            if label != expected_label:
                return {
                    "accepted": False,
                    "reason": f"Approval notification to {receiver} must use label {expected_label}.",
                    "state": original,
                }
            st["informed_roles"].append(receiver)
            st["history"].append(
                {"round": st["round"], "sender": sender, "receiver": receiver, "label": label, "payload": payload}
            )
            return {"accepted": True, "reason": "Approval notification accepted.", "state": st}

        if decision == "REJECT":
            allowed = set(REVIEWERS + ["Author", "DevOps"]) - informed
            if receiver not in allowed:
                return {
                    "accepted": False,
                    "reason": "For rejection, Merger must inform each reviewer, the Author, and DevOps exactly once.",
                    "state": original,
                }
            expected_label = "RELEASE_REJECTED" if receiver == "DevOps" else "REJECTED"
            if label != expected_label:
                return {
                    "accepted": False,
                    "reason": f"Rejection notification to {receiver} must use label {expected_label}.",
                    "state": original,
                }
            st["informed_roles"].append(receiver)
            st["history"].append(
                {"round": st["round"], "sender": sender, "receiver": receiver, "label": label, "payload": payload}
            )
            return {"accepted": True, "reason": "Rejection notification accepted.", "state": st}

        return {"accepted": False, "reason": "No valid Merger decision is available.", "state": original}

    if sender == "DevOps":
        decision = st.get("decision")
        required = set(REVIEWERS + ["Author", "DevOps"])
        if decision not in ("APPROVE", "REJECT"):
            return {
                "accepted": False,
                "reason": "DevOps may act only after a final approval or rejection.",
                "state": original,
            }
        if set(st.get("informed_roles", [])) != required:
            return {
                "accepted": False,
                "reason": "DevOps must wait until Merger has informed all required participants of the final decision.",
                "state": original,
            }
        if st.get("devops_result") is not None:
            return {
                "accepted": False,
                "reason": "DevOps already confirmed the final release result.",
                "state": original,
            }
        if receiver != "Merger":
            return {
                "accepted": False,
                "reason": "DevOps confirmation must be sent to Merger.",
                "state": original,
            }

        if decision == "APPROVE":
            if label != "DEPLOY_RESULT":
                return {
                    "accepted": False,
                    "reason": "After approval, DevOps must use label DEPLOY_RESULT.",
                    "state": original,
                }
            st["devops_result"] = "DEPLOYED"
            st["phase"] = "terminal"
            st["history"].append(
                {"round": st["round"], "sender": sender, "receiver": receiver, "label": label, "payload": payload}
            )
            return {"accepted": True, "reason": "Deployment confirmation accepted.", "state": st}

        if decision == "REJECT":
            if label != "WITHHOLD_RESULT":
                return {
                    "accepted": False,
                    "reason": "After rejection, DevOps must use label WITHHOLD_RESULT.",
                    "state": original,
                }
            st["devops_result"] = "WITHHELD"
            st["phase"] = "terminal"
            st["history"].append(
                {"round": st["round"], "sender": sender, "receiver": receiver, "label": label, "payload": payload}
            )
            return {"accepted": True, "reason": "Withhold confirmation accepted.", "state": st}

    return {
        "accepted": False,
        "reason": f"{sender} cannot act in phase {st.get('phase')}.",
        "state": original,
    }


def _parse_verdict(payload: str) -> str | None:
    text = payload.strip()
    match = re.match(r"^(OK|NO)\b", text, flags=re.IGNORECASE)
    if not match:
        return None
    verdict = match.group(1).upper()
    remainder = text[match.end():].strip()
    if not remainder:
        return None
    return verdict
