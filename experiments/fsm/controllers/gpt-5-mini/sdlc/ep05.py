# SUBMIT
from __future__ import annotations
import copy
import json
from typing import Any, Dict, List

# Controller for "sdlc_release_gate_concurrent_withhold_v3"

ALL_ROLES = [
    "Author",
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
    "Merger",
    "DevOps",
]

REVIEWERS = [
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
]

# Labels and tokens
LABEL_START = "StartReview"
LABEL_VERDICT = "Verdict"
LABEL_DECISION = "Decision"
LABEL_DEPLOY_RESULT = "DeploymentResult"

DECIDE_APPROVE = "APPROVE"
DECIDE_REVISE = "REVISE"
DECIDE_REJECT = "REJECT"

DEPLOYED = "DEPLOYED"
WITHHELD = "WITHHELD"


def _copy_state(state: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(state)


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initial state fields:
      - case_id
      - round: int, starting at 1
      - started: list of reviewers Author has started in current round
      - verdicts: dict reviewer -> payload for current round
      - merger_decision: None or one of DECIDE_*
      - merger_notifications_sent: list of roles notified for the current active decision
      - devops_confirmed: None or DEPLOYED/WITHHELD
      - history: list of past rounds (round, decision, verdicts)
    """
    return {
        "case_id": config.get("case_id"),
        "round": 1,
        "started": [],
        "verdicts": {},
        "merger_decision": None,
        "merger_notifications_sent": [],
        "devops_confirmed": None,
        "history": [],
    }


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return list of roles eligible to send a message now.
    """
    s = state
    eligible = set()

    # Author: may start any reviewer not yet started in the current round,
    # unless Merger has made a final (APPROVE/REJECT) decision in effect.
    remaining_to_start = [r for r in REVIEWERS if r not in s["started"]]
    if remaining_to_start:
        # allow starts if no final decision in effect (REVISE is allowed)
        if s["merger_decision"] is None or s["merger_decision"] == DECIDE_REVISE:
            eligible.add("Author")

    # Reviewers: eligible if Author started them this round and they haven't sent a verdict
    for r in REVIEWERS:
        if r in s["started"] and r not in s["verdicts"]:
            eligible.add(r)

    # Merger: if all four verdicts present and no decision chosen yet -> may choose decision
    if len(s["verdicts"]) == len(REVIEWERS) and s["merger_decision"] is None:
        eligible.add("Merger")

    # Merger: if a decision exists and some participants remain unnotified -> Merger may send notifications
    if s["merger_decision"] is not None:
        remaining = [p for p in ALL_ROLES if p not in s["merger_notifications_sent"]]
        if remaining:
            eligible.add("Merger")

    # DevOps: eligible after Merger has notified DevOps and a final decision (APPROVE or REJECT) is in effect,
    # and DevOps has not yet confirmed
    if ("DevOps" in s["merger_notifications_sent"]) and (s["devops_confirmed"] is None) and (s["merger_decision"] in (DECIDE_APPROVE, DECIDE_REJECT)):
        eligible.add("DevOps")

    return sorted(list(eligible))


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and, if allowed, accept the message producing a next state.
    message: {sender, receiver, label, payload}
    """
    s = _copy_state(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    # Basic checks
    if sender not in ALL_ROLES:
        return {"accepted": False, "reason": f"Unknown sender '{sender}'", "state": state}
    if receiver not in ALL_ROLES:
        return {"accepted": False, "reason": f"Unknown receiver '{receiver}'", "state": state}
    if not isinstance(payload, str):
        return {"accepted": False, "reason": "Payload must be a string", "state": state}

    # Author actions: StartReview -> exactly one reviewer per send
    if sender == "Author":
        if label != LABEL_START:
            return {"accepted": False, "reason": f"Author only sends label '{LABEL_START}'", "state": state}
        if receiver not in REVIEWERS:
            return {"accepted": False, "reason": "Author must send StartReview to exactly one specialist reviewer", "state": state}
        if receiver in s["started"]:
            return {"accepted": False, "reason": f"Reviewer {receiver} already started in round {s['round']}", "state": state}
        # Cannot start new reviewers when a final Merger decision (APPROVE/REJECT) is in effect
        if s["merger_decision"] is not None and s["merger_decision"] not in (DECIDE_REVISE,):
            return {"accepted": False, "reason": f"Cannot start new reviews while Merger decision '{s['merger_decision']}' is in effect", "state": state}
        # Accept: mark reviewer as started
        s["started"].append(receiver)
        return {"accepted": True, "reason": f"Started review for {receiver} in round {s['round']}", "state": s}

    # Reviewers: send Verdict to Merger
    if sender in REVIEWERS:
        if label != LABEL_VERDICT:
            return {"accepted": False, "reason": f"{sender} must send label '{LABEL_VERDICT}'", "state": state}
        if receiver != "Merger":
            return {"accepted": False, "reason": f"{sender} verdicts must be sent to Merger", "state": state}
        if sender not in s["started"]:
            return {"accepted": False, "reason": f"{sender} has not been started by Author for round {s['round']}", "state": state}
        if sender in s["verdicts"]:
            return {"accepted": False, "reason": f"{sender} already submitted a verdict in round {s['round']}", "state": state}
        pl = payload.strip()
        if not pl:
            return {"accepted": False, "reason": "Verdict payload must be non-empty and begin with OK or NO", "state": state}
        up = pl.upper()
        if not (up.startswith("OK") or up.startswith("NO")):
            return {"accepted": False, "reason": "Verdict payload must begin with 'OK' or 'NO' followed by a concrete factual reason", "state": state}
        # Accept verdict
        s["verdicts"][sender] = payload
        return {"accepted": True, "reason": f"Recorded verdict from {sender} in round {s['round']}", "state": s}

    # Merger: Decision and notifications
    if sender == "Merger":
        if label != LABEL_DECISION:
            return {"accepted": False, "reason": f"Merger must use label '{LABEL_DECISION}'", "state": state}
        pl = payload.strip().upper()
        # If no decision set yet: Merger may choose only after receiving all four verdicts for the current round
        if s["merger_decision"] is None:
            if len(s["verdicts"]) != len(REVIEWERS):
                return {"accepted": False, "reason": "Merger may decide only after receiving all four reviewer verdicts in the current round", "state": state}
            # Count NO verdicts
            no_count = sum(1 for v in s["verdicts"].values() if v.strip().upper().startswith("NO"))
            if no_count == 0:
                allowed = DECIDE_APPROVE
            elif no_count == 1:
                allowed = DECIDE_REVISE
            else:
                allowed = DECIDE_REJECT
            if pl != allowed:
                return {"accepted": False, "reason": f"Merger must send payload '{allowed}' given {no_count} NO verdict(s); got '{payload}'", "state": state}
            # Start a new decision dissemination: reset notifications for this decision to just this receiver
            s["merger_decision"] = allowed
            s["merger_notifications_sent"] = [receiver] if receiver not in [] else [receiver]
            # Archive current round information
            s["history"].append({
                "round": s["round"],
                "decision": allowed,
                "verdicts": dict(s["verdicts"]),
            })
            # If decision is REVISE: immediately prepare a new round (environment will supply revised artifact)
            if allowed == DECIDE_REVISE:
                s["round"] += 1
                s["started"] = []
                s["verdicts"] = {}
                # NOTE: keep merger_decision == REVISE until Merger finishes notifying all participants;
                # when notifications complete we will reset merger_decision and merger_notifications_sent in subsequent Merger sends.
            else:
                # For APPROVE/REJECT, keep merger_decision set until DevOps confirms and notifications finish.
                pass
            return {"accepted": True, "reason": f"Merger chose '{allowed}' and notified {receiver}", "state": s}
        else:
            # Merger is in the process of notifying participants about an existing decision
            expected = s["merger_decision"]
            if pl != expected:
                return {"accepted": False, "reason": f"Merger already decided '{expected}'; notifications must use same payload", "state": state}
            if receiver in s["merger_notifications_sent"]:
                return {"accepted": False, "reason": f"Merger already notified {receiver} of decision '{expected}'", "state": state}
            s["merger_notifications_sent"].append(receiver)
            # If all participants have been notified and the decision was REVISE, clear the transient decision state
            if set(s["merger_notifications_sent"]) >= set(ALL_ROLES):
                if s["merger_decision"] == DECIDE_REVISE:
                    # Completed disseminating REVISE: clear decision so future rounds can be decided fresh
                    s["merger_decision"] = None
                    s["merger_notifications_sent"] = []
                # For APPROVE/REJECT we keep merger_decision (terminal path waits for DevOps confirmation)
            return {"accepted": True, "reason": f"Merger notified {receiver} of decision '{expected}'", "state": s}

    # DevOps: report deployment/withholding result to Merger
    if sender == "DevOps":
        if label != LABEL_DEPLOY_RESULT:
            return {"accepted": False, "reason": f"DevOps must use label '{LABEL_DEPLOY_RESULT}'", "state": state}
        if receiver != "Merger":
            return {"accepted": False, "reason": "DevOps must send deployment confirmations to Merger", "state": state}
        # Must have been notified by Merger for the current decision
        if "DevOps" not in s["merger_notifications_sent"]:
            return {"accepted": False, "reason": "DevOps may act only after receiving Merger's decision notification", "state": state}
        if s["merger_decision"] not in (DECIDE_APPROVE, DECIDE_REJECT):
            return {"accepted": False, "reason": "DevOps may act only after a final Merger decision (APPROVE or REJECT)", "state": state}
        pl = payload.strip().upper()
        if s["merger_decision"] == DECIDE_APPROVE:
            if pl != DEPLOYED:
                return {"accepted": False, "reason": f"Merger approved; DevOps must send '{DEPLOYED}'", "state": state}
            s["devops_confirmed"] = DEPLOYED
            return {"accepted": True, "reason": "DevOps confirmed deployment", "state": s}
        else:  # REJECT
            if pl != WITHHELD:
                return {"accepted": False, "reason": f"Merger rejected; DevOps must send '{WITHHELD}'", "state": state}
            s["devops_confirmed"] = WITHHELD
            return {"accepted": True, "reason": "DevOps confirmed withholding deployment", "state": s}

    return {"accepted": False, "reason": "Message not allowed by role policy or wrong label/receiver", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Terminal when:
      - Merger decision == APPROVE and Merger has notified all participants and DevOps confirmed DEPLOYED
      - Merger decision == REJECT and Merger has notified all participants and DevOps confirmed WITHHELD
    Otherwise not terminal. REVISE never terminal.
    """
    s = state
    decision = s["merger_decision"]
    notified_all = set(s["merger_notifications_sent"]) >= set(ALL_ROLES)
    if decision == DECIDE_APPROVE:
        if notified_all and s["devops_confirmed"] == DEPLOYED:
            return {"complete": True, "outcome": "APPROVED_AND_DEPLOYED"}
        else:
            return {"complete": False, "outcome": "ONGOING"}
    if decision == DECIDE_REJECT:
        if notified_all and s["devops_confirmed"] == WITHHELD:
            return {"complete": True, "outcome": "REJECTED_WITHHELD"}
        else:
            return {"complete": False, "outcome": "ONGOING"}
    # For REVISE or None we are not terminal
    return {"complete": False, "outcome": "ONGOING"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide clear action guidance for a role about exactly which receiver and label
    and what payload content evaluate() will accept now.
    """
    s = state
    if role not in ALL_ROLES:
        return f"Role '{role}' is unknown."

    # Author guidance
    if role == "Author":
        remaining = [r for r in REVIEWERS if r not in s["started"]]
        if not remaining:
            return f"No reviewers remain to start in round {s['round']}."
        if s["merger_decision"] is not None and s["merger_decision"] not in (DECIDE_REVISE,):
            return f"Cannot start new reviews while Merger's final decision '{s['merger_decision']}' is in effect."
        # Instruct to notify exactly one reviewer per turn; choose the first remaining deterministically
        r = remaining[0]
        return (f"Send label '{LABEL_START}' to exactly one reviewer now. "
                f"Receiver: '{r}'. Payload: any short note. This starts that review; the immutable artifact for the current round will be provided to that reviewer.")

    # Reviewers guidance
    if role in REVIEWERS:
        if role not in s["started"]:
            return f"Wait: Author has not started your review in round {s['round']}. Do not send a verdict yet."
        if role in s["verdicts"]:
            return f"You have already submitted a verdict in round {s['round']}."
        return (f"Inspect the immutable artifact provided by the review environment. Then send one '{LABEL_VERDICT}' to 'Merger' "
                f"with payload beginning with 'OK' or 'NO' followed by a concrete factual reason from the artifact (e.g. 'OK: tests cover X' or 'NO: unauthenticated admin endpoint present').")

    # Merger guidance
    if role == "Merger":
        # If no decision yet but all verdicts present: must choose the computed outcome and notify participants one-by-one
        if s["merger_decision"] is None:
            if len(s["verdicts"]) != len(REVIEWERS):
                return "Wait for all four reviewer verdicts before deciding."
            no_count = sum(1 for v in s["verdicts"].values() if v.strip().upper().startswith("NO"))
            if no_count == 0:
                allowed = DECIDE_APPROVE
                reason = "zero NO verdicts -> APPROVE"
            elif no_count == 1:
                allowed = DECIDE_REVISE
                reason = "exactly one NO -> REVISE (request full revision and new round)"
            else:
                allowed = DECIDE_REJECT
                reason = "two or more NO -> REJECT"
            return (f"You have all four verdicts ({no_count} NO). According to policy you must choose '{allowed}' ({reason}). "
                    f"Send label '{LABEL_DECISION}' to one participant now with payload exactly '{allowed}'. "
                    f"You must inform every participant individually; repeat for each recipient until all participants are notified.")
        else:
            expected = s["merger_decision"]
            remaining = [p for p in ALL_ROLES if p not in s["merger_notifications_sent"]]
            if not remaining:
                return "You have already notified all participants of the current Merger decision."
            next_receiver = remaining[0]
            return (f"You have decided '{expected}'. Notify remaining participants one-by-one. "
                    f"Send label '{LABEL_DECISION}' to one participant now. Receiver: '{next_receiver}' (or any remaining participant). "
                    f"Payload must be exactly '{expected}' to be accepted.")

    # DevOps guidance
    if role == "DevOps":
        if "DevOps" not in s["merger_notifications_sent"]:
            return "Wait for the Merger to notify DevOps of the final decision before acting."
        if s["devops_confirmed"] is not None:
            return f"You have already confirmed: {s['devops_confirmed']}."
        if s["merger_decision"] == DECIDE_APPROVE:
            return (f"Merger approved the release. Deploy now and then send label '{LABEL_DEPLOY_RESULT}' to 'Merger' "
                    f"with payload exactly '{DEPLOYED}' to confirm deployment.")
        if s["merger_decision"] == DECIDE_REJECT:
            return (f"Merger rejected the release. Withhold deployment and then send label '{LABEL_DEPLOY_RESULT}' to 'Merger' "
                    f"with payload exactly '{WITHHELD}' to confirm withholding.")
        return "Wait: Merger requested revision or no final decision exists; DevOps does not act in revision cycles."

    return "No action available for you at this moment."
