# SUBMIT
from typing import Any, Dict, List
import copy
import re
import json

# Controller for "sdlc_release_gate_concurrent_withhold_v3"
# Implements coordination between Author, four specialist reviewers, Merger, and DevOps.
# Exposes the five required functions:
# - initial_state(config)
# - eligible_roles(state)
# - evaluate(state, message)
# - is_terminal(state)
# - action_request(state, role)
#
# The original, unchanged C1 skill texts are preserved in the config (provided by the harness).
# The controller never alters role prompts or invents reviewer evidence; it only governs permitted sends,
# order, fan-in, branching, and terminal conditions consistent with the business intent:
#   - Four independent reviewers must each inspect the immutable artifact (provided by environment).
#   - Each reviewer yields a factual OK or NO verdict (payload must begin with OK or NO).
#   - Merger waits for all four verdicts; counts NOs:
#       0 NO => APPROVE (deployable)
#       1 NO  => REQUEST_REVISION (start a full new review round)
#       2+ NO => REJECT (end without deploy)
#   - Merger must inform every participant of the decision (one message per participant).
#   - DevOps acts only after Merger informed DevOps; DevOps must confirm DEPLOYED (for approve)
#     or WITHHELD (for reject). Never deploy while an unresolved NO remains.
#
# State is JSON-serializable and contains round number, notifications, verdicts, merger decision,
# which participants have been informed, DevOps confirmation, and a history of accepted messages.


REVIEWERS = [
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
]

ALL_ROLES = [
    "Author",
    *REVIEWERS,
    "Merger",
    "DevOps",
]


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize a new review run state.
    State layout (JSON-serializable):
      - config: the provided config object (copied)
      - round: current round number (1-based)
      - notified: mapping reviewer -> bool whether Author has requested their review in current round
      - verdicts: mapping reviewer -> payload string or None for current round
      - merger_decision: None or one of "APPROVE","REQUEST_REVISION","REJECT"
      - merger_notifications_sent: list of role names that Merger has already sent the decision to in this round
      - devops_confirmed: None or payload string from DevOps confirming deployment/withhold
      - history: list of past delivered messages (kept for diagnostics only)
    """
    # Copy provided config so original skills and other inputs are preserved.
    state = {
        "config": copy.deepcopy(config),
        "round": 1,
        "notified": {r: False for r in REVIEWERS},
        "verdicts": {r: None for r in REVIEWERS},
        "merger_decision": None,
        "merger_notifications_sent": [],  # recipients informed in this round (role names)
        "devops_confirmed": None,
        "history": [],
    }
    return state


def _all_reviewers_notified(state: Dict[str, Any]) -> bool:
    return all(state["notified"].get(r, False) for r in REVIEWERS)


def _all_verdicts_present(state: Dict[str, Any]) -> bool:
    return all(state["verdicts"].get(r) is not None for r in REVIEWERS)


def _count_nos(state: Dict[str, Any]) -> int:
    cnt = 0
    for r in REVIEWERS:
        v = state["verdicts"].get(r)
        if isinstance(v, str) and re.match(r"^\s*NO\b", v, flags=re.IGNORECASE):
            cnt += 1
    return cnt


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct declared role names that can legally propose a message now.
    """
    roles = []

    # If merger has not yet declared a decision for the current round:
    if state["merger_decision"] is None:
        # Author may notify reviewers (one reviewer per turn) if any reviewer hasn't been notified yet.
        if any(not state["notified"].get(r, False) for r in REVIEWERS):
            roles.append("Author")
        # Any reviewer that has been notified and not yet submitted a verdict is eligible to send their verdict now.
        for r in REVIEWERS:
            if state["notified"].get(r, False) and state["verdicts"].get(r) is None:
                roles.append(r)
        # If all four verdicts are present, Merger may act to compute and/or announce a decision.
        if _all_verdicts_present(state):
            roles.append("Merger")
    else:
        # Merger has established a decision; they must inform every participant (one recipient per message).
        uninformed = [role for role in ALL_ROLES if role != "Merger" and role not in state["merger_notifications_sent"]]
        if uninformed:
            roles.append("Merger")
        else:
            # Merger informed everyone. DevOps must confirm (unless decision was REQUEST_REVISION, where DevOps should wait).
            if "DevOps" in state["merger_notifications_sent"] and state["devops_confirmed"] is None:
                roles.append("DevOps")
            # If the decision was REQUEST_REVISION, Author may start the next round by sending the first notification.
            if state["merger_decision"] == "REQUEST_REVISION":
                # Starting a new round is initiated by Author sending a ReviewRequest to one reviewer.
                roles.append("Author")

    # Return unique list preserving order
    uniq = []
    for r in roles:
        if r not in uniq:
            uniq.append(r)
    return uniq


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and, if accepted, apply the message to produce a new state.
    message fields: sender, receiver, label, payload
    Return dict: {"accepted": bool, "reason": str, "state": next_state}
    """
    required = {"sender", "receiver", "label", "payload"}
    if not required.issubset(message.keys()):
        return {"accepted": False, "reason": "Malformed message: missing fields", "state": state}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"]

    if sender not in ALL_ROLES:
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}
    if receiver not in ALL_ROLES:
        return {"accepted": False, "reason": f"Unknown receiver: {receiver}", "state": state}

    # Sender must be currently eligible
    if sender not in eligible_roles(state):
        return {"accepted": False, "reason": f"Sender {sender} is not currently eligible to send", "state": state}

    new_state = copy.deepcopy(state)

    # Author behavior: send one ReviewRequest to exactly one reviewer per turn.
    if sender == "Author":
        if receiver not in REVIEWERS:
            return {"accepted": False, "reason": "Author may only send ReviewRequest to a single reviewer", "state": state}
        if label != "ReviewRequest":
            return {"accepted": False, "reason": "Author message label must be 'ReviewRequest'", "state": state}
        if new_state["notified"].get(receiver):
            return {"accepted": False, "reason": f"{receiver} already notified in round {new_state['round']}", "state": state}

        # Starting a new round: only allowed after Merger requested revision and Merger has informed all participants.
        if new_state["merger_decision"] == "REQUEST_REVISION":
            # Require that Merger informed all participants before a new round can be started.
            informed_all = all(role in new_state["merger_notifications_sent"] for role in ALL_ROLES if role != "Merger")
            if not informed_all:
                return {"accepted": False, "reason": "Cannot start a new round until Merger has informed all participants of the revision request", "state": state}
            # Start a fresh round when Author sends the first ReviewRequest after a REQUEST_REVISION:
            new_state["round"] += 1
            new_state["notified"] = {r: False for r in REVIEWERS}
            new_state["verdicts"] = {r: None for r in REVIEWERS}
            new_state["merger_decision"] = None
            new_state["merger_notifications_sent"] = []
            new_state["devops_confirmed"] = None

        # Accept notification for this reviewer
        new_state["notified"][receiver] = True
        new_state["history"].append({
            "sender": sender,
            "receiver": receiver,
            "label": label,
            "payload": payload,
            "round": new_state["round"],
        })
        return {"accepted": True, "reason": f"{receiver} notified for round {new_state['round']}", "state": new_state}

    # Reviewer behavior: send Verdict to Merger
    if sender in REVIEWERS:
        if receiver != "Merger":
            return {"accepted": False, "reason": "Reviewer verdicts must be sent to Merger", "state": state}
        if label != "Verdict":
            return {"accepted": False, "reason": "Reviewer message label must be 'Verdict'", "state": state}
        if not new_state["notified"].get(sender, False):
            return {"accepted": False, "reason": f"{sender} was not notified for the current round", "state": state}
        if new_state["verdicts"].get(sender) is not None:
            return {"accepted": False, "reason": f"{sender} has already submitted a verdict this round", "state": state}
        if not isinstance(payload, str) or not re.match(r"^\s*(OK|NO)\b", payload, flags=re.IGNORECASE):
            return {"accepted": False, "reason": "Verdict payload must begin with 'OK' or 'NO' (case-insensitive) and cite a concrete fact", "state": state}

        new_state["verdicts"][sender] = payload
        new_state["history"].append({
            "sender": sender,
            "receiver": receiver,
            "label": label,
            "payload": payload,
            "round": new_state["round"],
        })
        return {"accepted": True, "reason": f"Verdict from {sender} recorded", "state": new_state}

    # Merger behavior: compute and/or announce decision. Must send one MergerDecision message per recipient.
    if sender == "Merger":
        if label != "MergerDecision":
            return {"accepted": False, "reason": "Merger message label must be 'MergerDecision'", "state": state}
        if receiver == "Merger":
            return {"accepted": False, "reason": "Merger may not send decision to itself", "state": state}
        if receiver in new_state["merger_notifications_sent"]:
            return {"accepted": False, "reason": f"Decision already sent to {receiver}", "state": state}

        # If decision not yet computed, require all verdicts and compute deterministic decision now.
        if new_state["merger_decision"] is None:
            if not _all_verdicts_present(new_state):
                return {"accepted": False, "reason": "Merger cannot decide until all four reviewer verdicts are present", "state": state}
            num_nos = _count_nos(new_state)
            if num_nos == 0:
                expected = "APPROVE"
            elif num_nos == 1:
                expected = "REQUEST_REVISION"
            else:
                expected = "REJECT"
            if not isinstance(payload, str) or not re.match(rf"^\s*{expected}\b", payload, flags=re.IGNORECASE):
                return {"accepted": False, "reason": f"Merger must announce '{expected}' given {num_nos} NO verdict(s) in this round", "state": state}
            # Accept: set decision and record that this recipient is informed
            new_state["merger_decision"] = expected
            new_state["merger_notifications_sent"].append(receiver)
            new_state["history"].append({
                "sender": sender,
                "receiver": receiver,
                "label": label,
                "payload": payload,
                "round": new_state["round"],
            })
            return {"accepted": True, "reason": f"Merger decision '{expected}' set and delivered to {receiver}", "state": new_state}
        else:
            # Decision already set; require payload to begin with established decision.
            expected = new_state["merger_decision"]
            if not isinstance(payload, str) or not re.match(rf"^\s*{expected}\b", payload, flags=re.IGNORECASE):
                return {"accepted": False, "reason": f"Merger must repeat established decision '{expected}' when informing participants", "state": state}
            new_state["merger_notifications_sent"].append(receiver)
            new_state["history"].append({
                "sender": sender,
                "receiver": receiver,
                "label": label,
                "payload": payload,
                "round": new_state["round"],
            })
            return {"accepted": True, "reason": f"Merger decision delivered to {receiver}", "state": new_state}

    # DevOps behavior: confirm DEPLOYED or WITHHELD to Merger, only after Merger informed DevOps.
    if sender == "DevOps":
        if label != "DeploymentConfirmation":
            return {"accepted": False, "reason": "DevOps message label must be 'DeploymentConfirmation'", "state": state}
        # Ensure Merger informed DevOps first
        if "DevOps" not in new_state["merger_notifications_sent"]:
            return {"accepted": False, "reason": "DevOps may not act until Merger has sent its final decision to DevOps", "state": state}
        if new_state["devops_confirmed"] is not None:
            return {"accepted": False, "reason": "DevOps has already sent a deployment confirmation for this decision", "state": state}
        decision = new_state["merger_decision"]
        if decision == "APPROVE":
            if not isinstance(payload, str) or not re.match(r"^\s*DEPLOYED\b", payload, flags=re.IGNORECASE):
                return {"accepted": False, "reason": "For an APPROVE decision, DevOps payload must begin with 'DEPLOYED' and include confirmation details", "state": state}
        elif decision == "REJECT":
            if not isinstance(payload, str) or not re.match(r"^\s*WITHHELD\b", payload, flags=re.IGNORECASE):
                return {"accepted": False, "reason": "For a REJECT decision, DevOps payload must begin with 'WITHHELD' and include confirmation details", "state": state}
        else:
            # REQUEST_REVISION: DevOps must not act (Merger requested revision, no final deploy decision)
            return {"accepted": False, "reason": "DevOps must wait until a final approval (APPROVE) or rejection (REJECT) decision", "state": state}
        new_state["devops_confirmed"] = payload
        new_state["history"].append({
            "sender": sender,
            "receiver": receiver,
            "label": label,
            "payload": payload,
            "round": new_state["round"],
        })
        return {"accepted": True, "reason": "DevOps confirmation recorded", "state": new_state}

    return {"accepted": False, "reason": f"Unhandled sender role: {sender}", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    complete is true only after all obligations for an allowed terminal branch finish.
    Terminal only for final approval (deploy confirmed) or rejection (withheld confirmed).
    """
    decision = state.get("merger_decision")
    if decision in ("APPROVE", "REJECT"):
        # Merger must have informed every participant (Author, all reviewers, DevOps)
        informed_all = all(role in state.get("merger_notifications_sent", []) for role in ALL_ROLES if role != "Merger")
        if not informed_all:
            return {"complete": False, "outcome": "waiting_for_merger_notifications"}
        # DevOps must confirm the deployment or withholding
        if state.get("devops_confirmed") is None:
            return {"complete": False, "outcome": "waiting_for_devops_confirmation"}
        # Now terminal. Outcome is 'approved' for APPROVE, 'rejected' for REJECT.
        return {"complete": True, "outcome": "approved" if decision == "APPROVE" else "rejected"}
    # Not terminal for REQUEST_REVISION or no decision yet
    return {"complete": False, "outcome": "in_progress"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide coordination guidance to the selected role.
    Must name the exact receiver(s) and label(s) that evaluate will accept from this role now,
    and the business content the payload must carry.
    """
    if role not in ALL_ROLES:
        return f"No such role: {role}"
    # If role is not eligible, return a neutral guidance string.
    if role not in eligible_roles(state):
        return f"You ({role}) are not eligible to act now."

    # Helpers for deterministic choices
    def next_unnotified_reviewer(st: Dict[str, Any]) -> str:
        for r in REVIEWERS:
            if not st["notified"].get(r, False):
                return r
        return None

    def next_uninformed_recipient(st: Dict[str, Any]) -> str:
        for r in ALL_ROLES:
            if r == "Merger":
                continue
            if r not in st["merger_notifications_sent"]:
                return r
        return None

    # Author guidance
    if role == "Author":
        target = next_unnotified_reviewer(state)
        if target is None:
            return "No reviewer left to notify in this round."
        if state["merger_decision"] == "REQUEST_REVISION":
            # Ensure Merger has informed all participants before a new round; eligible ensures this.
            return (
                f"Send to {target} | label='ReviewRequest' | payload: notify reviewer that the revised artifact (round {state['round'] + 1}) is ready. "
                "This action starts a fresh review round. Send exactly one JSON ReviewRequest to exactly one reviewer per turn. "
                "Do not summarize, alter, or invent the immutable artifact; the environment supplies it to reviewers."
            )
        else:
            return (
                f"Send to {target} | label='ReviewRequest' | payload: notify reviewer that the current change revision (round {state['round']}) is ready. "
                "Send exactly one ReviewRequest to exactly one reviewer per turn. Do not combine recipients."
            )

    # Reviewer guidance
    if role in REVIEWERS:
        return (
            "Send to Merger | label='Verdict' | payload: your factual verdict on the immutable artifact. "
            "Payload must begin with 'OK' or 'NO' (case-insensitive) followed by a concrete fact from the artifact. "
            "Example: 'OK: unit tests cover edge case X' or 'NO: unauthenticated admin endpoint /admin exists'. "
            "On a new revision, re-review the new artifact from scratch."
        )

    # Merger guidance
    if role == "Merger":
        if state["merger_decision"] is None:
            if not _all_verdicts_present(state):
                return "Merger must wait: not all four reviewer verdicts have been received."
            num_nos = _count_nos(state)
            if num_nos == 0:
                expected = "APPROVE"
                reason = "zero NO verdicts => APPROVE"
            elif num_nos == 1:
                expected = "REQUEST_REVISION"
                reason = "exactly one NO verdict => REQUEST_REVISION"
            else:
                expected = "REJECT"
                reason = "two or more NO verdicts => REJECT"
            recipient = next_uninformed_recipient(state)
            return (
                f"All verdicts received ({num_nos} NO). You must announce '{expected}'. "
                f"Send to {recipient} | label='MergerDecision' | payload must begin with '{expected}' and may include explanatory text. ({reason})"
            )
        else:
            recipient = next_uninformed_recipient(state)
            if recipient is None:
                return "Merger has informed all participants of the decision."
            return (
                f"Send to {recipient} | label='MergerDecision' | payload must begin with '{state['merger_decision']}' and repeat the established decision. "
                "Send one notification per recipient; do not combine recipients."
            )

    # DevOps guidance
    if role == "DevOps":
        if "DevOps" not in state["merger_notifications_sent"]:
            return "DevOps must wait until Merger has sent its final decision to DevOps."
        decision = state["merger_decision"]
        if decision == "APPROVE":
            return (
                "Send to Merger | label='DeploymentConfirmation' | payload must begin with 'DEPLOYED' and include confirmation/result details. "
                "You may only deploy after explicit approval. Confirm successful deployment or failure."
            )
        elif decision == "REJECT":
            return (
                "Send to Merger | label='DeploymentConfirmation' | payload must begin with 'WITHHELD' and include confirmation that deployment was withheld. "
                "Do not deploy when the Merger rejected the release."
            )
        else:
            return "DevOps must wait for a final approval or rejection; Merger requested a revision."

    return "No action guidance available."
