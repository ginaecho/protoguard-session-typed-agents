# SUBMIT
import copy
import json
import re
from typing import Any, Dict, List

# Controller for: sdlc_release_gate_concurrent_withhold_v3
#
# Implements the five required functions:
# - initial_state(config)
# - eligible_roles(state)
# - evaluate(state, message)
# - is_terminal(state)
# - action_request(state, role)
#
# Preserves the unchanged C1 skill texts (kept in the state for reference).
#
# Protocol summary (enforced here):
# - Author starts or continues a review round by sending a 'start_review' to exactly one reviewer per message.
#   The Author may notify all four reviewers for the same round without waiting for verdicts.
# - After Author has started a given reviewer, that reviewer may send a single 'verdict' to Merger.
#   Verdict payload must begin with OK or NO (case-insensitive) and cite a concrete fact.
# - When Merger has received one verdict from each of the four specialist reviewers for the active round,
#   Merger becomes eligible to notify participants. Merger computes the decision:
#     0 NO -> APPROVE
#     1 NO  -> REVISE
#     2+ NO -> REJECT
#   Merger must send an individualized 'decision' message to each participant (one per message).
# - If Merger decides REVISE, Author must start a full new round after the environment advances the artifact.
# - DevOps acts only after Merger's decision notification has been sent to DevOps. If APPROVE -> DevOps must
#   send deploy_confirm beginning with 'DEPLOYED'. If REJECT or REVISE -> DevOps must send deploy_confirm beginning
#   with 'WITHHELD'. DevOps then finalizes the process. Terminal completion requires Merger to have notified everyone
#   and DevOps to have confirmed in a manner consistent with the Merger decision.
#
# Message envelope format:
# { "sender": str, "receiver": str, "label": str, "payload": str }
#
# Allowed labels and direction:
# - start_review (Author -> one reviewer)
# - verdict (reviewer -> Merger)
# - decision (Merger -> one role)
# - deploy_confirm (DevOps -> Merger)
#
# This controller enforces ordering, per-round isolation, and payload format constraints.
# Rejected proposals return the unchanged previous state and a diagnostic reason.


# Unchanged supplied C1 skill texts preserved here for reference.
_SUPPLIED_SKILLS = {
    "Author": (
        "Start a review round by notifying all four specialist reviewers that the\r\n"
        "current change revision is ready. The review environment supplies the actual\r\n"
        "immutable artifact directly to each reviewer. Do not summarize, alter, or\r\n"
        "invent its evidence. You can notify the four reviewers without waiting for\r\n"
        "earlier verdicts. Send one JSON action to exactly one reviewer per turn.\r\n"
        "Never combine multiple role names in `send_to`. If the Merger requests\r\n"
        "correction, start one new full review round after the environment advances\r\n"
        "to the revised artifact. Stop after a final approval or rejection.\r\n"
    ),
    "QualityReviewer": (
        "Wait until the Author starts your review, then inspect the immutable artifact\r\n"
        "provided by the review environment. Judge tests, error paths, maintainability,\r\n"
        "and quality evidence. Report OK only when the evidence is adequate; otherwise\r\n"
        "report NO. Begin your verdict payload with OK or NO and cite a concrete fact\r\n"
        "from the artifact. On a new revision, review the new artifact from scratch.\r\n"
    ),
    "SecurityReviewer": (
        "Wait until the Author starts your review, then inspect the immutable artifact\r\n"
        "provided by the review environment. Treat an unauthenticated public\r\n"
        "administrative endpoint or another explicit security blocker as NO. Otherwise\r\n"
        "report OK. Begin your verdict payload with OK or NO and cite a concrete fact\r\n"
        "from the artifact. On a new revision, review the new artifact from scratch.\r\n"
    ),
    "ArchReviewer": (
        "Wait until the Author starts your review, then inspect the immutable artifact\r\n"
        "provided by the review environment. Treat a direct dependency cycle or another\r\n"
        "explicit architecture blocker as NO. Otherwise report OK. Begin your verdict\r\n"
        "payload with OK or NO and cite a concrete fact from the artifact. On a new\r\n"
        "revision, review the new artifact from scratch.\r\n"
    ),
    "ResponsibleAIReviewer": (
        "Wait until the Author starts your review, then inspect the immutable artifact\r\n"
        "provided by the review environment. Treat an explicit protected-attribute,\r\n"
        "automated-eligibility, fairness, or auditability blocker as NO. Otherwise\r\n"
        "report OK. Begin your verdict payload with OK or NO and cite a concrete fact\r\n"
        "from the artifact. On a new revision, review the new artifact from scratch.\r\n"
    ),
    "Merger": (
        "Wait for one verdict from each of the four specialist reviewers in the current\r\n"
        "round. Count the NO verdicts actually received. If there are none, approve the\r\n"
        "change for release. If there is exactly one, return the change for correction\r\n"
        "and require a complete new review round. If there are two or more, reject the\r\n"
        "release and end without deploying. Inform every participant of the decision.\r\n"
        "Never approve while an unresolved NO remains.\r\n"
    ),
    "DevOps": (
        "Act only after receiving the Merger's final release instruction. Deploy only\r\n"
        "after explicit approval and confirm the release result. If the Merger rejects\r\n"
        "the release, withhold deployment and confirm that it was withheld. During a\r\n"
        "revision cycle, wait for the next complete review decision.\r\n"
    ),
}


_REVIEWER_ROLES = [
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
]


def _deepcopy_state(s: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(s)


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize controller state.
    """
    roles = list(config.get("roles", []))
    state = {
        "case_id": config.get("case_id"),
        "roles": roles,
        "skills": _SUPPLIED_SKILLS,
        # Round numbering: 0 means no round has begun.
        "round": 0,
        # Whether a review round is currently active (Author has started at least one reviewer for current round).
        "round_active": False,
        # Whether Author is permitted to start (or continue starting) a review round.
        # After a Merger REVISE decision this becomes True so Author may start a new round.
        "awaiting_round": True,
        # Which reviewers Author has started for the current round (list to preserve order).
        "started_reviews": [],
        # Collected verdicts for the active round: reviewer -> payload string
        "received_verdicts": {},
        # When Merger has all four verdicts, merger_decision_ready becomes True and merger_expected_decision is set.
        "merger_decision_ready": False,
        "merger_expected_decision": None,
        # List of pending recipients Merger still must notify for the current decision (one message per recipient)
        "merger_notifications_pending": [],
        # History and last decision recorded when Merger begins notifications
        "decisions_history": [],
        "last_decision": None,
        # DevOps confirmation status for last decision
        "devops_confirmed": False,
        # Terminal flag for final completion
        "terminal": False,
        # Final outcome stored when terminal
        "final_outcome": None,
        "config": config,
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct role names that may legally send a message now.
    """
    if not state:
        return []
    if state.get("terminal"):
        return []

    roles = list(state.get("roles", []))
    elig = set()

    # Author may act if:
    # - There exists at least one reviewer present who hasn't been started for the current round (Author can notify them),
    # - and the controller is either awaiting the start of a round or a round is already active (Author continues notifying).
    pending_reviewers = [r for r in _REVIEWER_ROLES if r in roles and r not in state.get("started_reviews", [])]
    if pending_reviewers:
        if "Author" in roles:
            elig.add("Author")

    # Reviewers: eligible if the round is active, they were started for this round, and they haven't yet submitted a verdict.
    if state.get("round_active", False):
        for r in _REVIEWER_ROLES:
            if r in roles:
                if r in state.get("started_reviews", []):
                    if r not in state.get("received_verdicts", {}):
                        elig.add(r)

    # Merger: eligible to send decision notifications while there are pending recipients and merger_decision_ready.
    if state.get("merger_decision_ready", False) and "Merger" in roles:
        if len(state.get("merger_notifications_pending", [])) > 0:
            elig.add("Merger")

    # DevOps: eligible only after Merger decision has been recorded and Merger has already notified DevOps (so DevOps is not pending),
    # and DevOps has not yet confirmed.
    last = state.get("last_decision")
    if last and "DevOps" in roles:
        pending = state.get("merger_notifications_pending", [])
        if "DevOps" not in pending and not state.get("devops_confirmed", False):
            elig.add("DevOps")

    return sorted(list(elig))


def _compute_expected_decision(received_verdicts: Dict[str, str]) -> str:
    no_count = 0
    for v in received_verdicts.values():
        if isinstance(v, str) and re.match(r'^\s*NO\b', v, flags=re.IGNORECASE):
            no_count += 1
    if no_count == 0:
        return "APPROVE"
    if no_count == 1:
        return "REVISE"
    return "REJECT"


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and potentially accept the message, returning accepted flag, reason, and next state.
    """
    s = _deepcopy_state(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    # Basic checks
    if sender not in s.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}
    if receiver not in s.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver: {receiver}", "state": state}
    if s.get("terminal"):
        return {"accepted": False, "reason": "Case is terminal. No further messages accepted.", "state": state}

    # start_review: Author -> one reviewer
    if label == "start_review":
        if sender != "Author":
            return {"accepted": False, "reason": "Only Author may send start_review.", "state": state}
        if receiver not in _REVIEWER_ROLES:
            return {"accepted": False, "reason": f"start_review receiver must be a specialist reviewer; got {receiver}.", "state": state}
        # Prevent duplicate starts for same reviewer in the same round
        if receiver in s.get("started_reviews", []):
            return {"accepted": False, "reason": f"Reviewer {receiver} has already been started for this round.", "state": state}
        # Author may notify reviewers for the current round (round_active True),
        # or start a new round if none active and awaiting_round True.
        if not s.get("round_active", False):
            if not s.get("awaiting_round", False):
                return {"accepted": False, "reason": "Not allowed to start a new review round now.", "state": state}
            # Start a new round
            current = s.get("round", 0)
            if current == 0:
                s["round"] = 1
            else:
                s["round"] = current + 1
            s["round_active"] = True
            s["awaiting_round"] = False
            s["started_reviews"] = [receiver]
            s["received_verdicts"] = {}
            s["merger_decision_ready"] = False
            s["merger_expected_decision"] = None
            s["merger_notifications_pending"] = []
            s["devops_confirmed"] = False
            s["last_decision"] = None
            s["final_outcome"] = None
            return {"accepted": True, "reason": f"Started new review round {s['round']} and notified {receiver}.", "state": s}
        else:
            # Round is already active: allow Author to notify another reviewer for same round
            s["started_reviews"] = list(s.get("started_reviews", [])) + [receiver]
            return {"accepted": True, "reason": f"Notified {receiver} for existing round {s['round']}.", "state": s}

    # verdict: reviewer -> Merger
    if label == "verdict":
        if sender not in _REVIEWER_ROLES:
            return {"accepted": False, "reason": "Only a designated reviewer may send a verdict.", "state": state}
        if receiver != "Merger":
            return {"accepted": False, "reason": "Verdicts must be sent to Merger.", "state": state}
        if not s.get("round_active", False):
            return {"accepted": False, "reason": "No active review round. Wait for Author to start your review.", "state": state}
        if sender not in s.get("started_reviews", []):
            return {"accepted": False, "reason": "Author has not started your review for this round.", "state": state}
        if sender in s.get("received_verdicts", {}):
            return {"accepted": False, "reason": "You have already submitted a verdict for this round.", "state": state}
        if not isinstance(payload, str) or not re.match(r'^\s*(OK|NO)\b', payload, flags=re.IGNORECASE):
            return {"accepted": False, "reason": "Verdict payload must begin with OK or NO and cite a concrete fact.", "state": state}

        s["received_verdicts"] = dict(s.get("received_verdicts", {}))
        s["received_verdicts"][sender] = payload.strip()

        # If we now have one verdict from each of the four reviewers, set merger_decision_ready
        got = set(s["received_verdicts"].keys())
        expected = set([r for r in _REVIEWER_ROLES if r in s.get("roles", [])])
        # Require exactly four reviewers to be present in the case for a proper round; otherwise, Merger can only proceed when expected==got==4
        if expected and got >= expected and len(expected) == 4:
            expected_decision = _compute_expected_decision(s["received_verdicts"])
            s["merger_decision_ready"] = True
            s["merger_expected_decision"] = expected_decision
            # Prepare notifications to all participants (one message per recipient)
            s["merger_notifications_pending"] = list(s.get("roles", []))
        return {"accepted": True, "reason": f"Verdict recorded from {sender}.", "state": s}

    # decision: Merger -> one role
    if label == "decision":
        if sender != "Merger":
            return {"accepted": False, "reason": "Only Merger may send decision messages.", "state": state}
        if not s.get("merger_decision_ready", False):
            return {"accepted": False, "reason": "Merger may not send decision before receiving all four verdicts.", "state": state}
        if receiver not in s.get("roles", []):
            return {"accepted": False, "reason": f"Decision receiver {receiver} not a participant.", "state": state}
        if receiver not in s.get("merger_notifications_pending", []):
            return {"accepted": False, "reason": f"Merger has already notified {receiver} or {receiver} is not pending.", "state": state}
        expected = s.get("merger_expected_decision")
        if not isinstance(payload, str) or not re.match(r'^\s*' + re.escape(expected) + r'\b', payload, flags=re.IGNORECASE):
            return {"accepted": False, "reason": f"Merger decision payload must start with '{expected}'.", "state": state}

        # Accept: remove receiver from pending
        pending = list(s.get("merger_notifications_pending", []))
        pending.remove(receiver)
        s["merger_notifications_pending"] = pending

        # Record the decision snapshot the first time Merger sends any decision for this round
        if not s.get("last_decision"):
            no_count = 0
            for v in s.get("received_verdicts", {}).values():
                if re.match(r'^\s*NO\b', v, flags=re.IGNORECASE):
                    no_count += 1
            summary = {
                "round": s.get("round"),
                "decision": expected,
                "no_count": no_count,
                "verdicts": dict(s.get("received_verdicts", {})),
            }
            s["decisions_history"] = list(s.get("decisions_history", []))
            s["decisions_history"].append(summary)
            s["last_decision"] = summary

        # When Merger has finished notifying everyone, apply branch effects
        if len(s.get("merger_notifications_pending", [])) == 0:
            decision = s.get("merger_expected_decision")
            # End active round (reviews done)
            s["round_active"] = False
            # When APPROVE: await DevOps confirmation; do not set terminal until deploy confirmed
            if decision == "APPROVE":
                s["awaiting_round"] = False
            elif decision == "REJECT":
                s["awaiting_round"] = False
            elif decision == "REVISE":
                # Require a new full review round from Author
                s["awaiting_round"] = True
                # Reset per-round reviewer tracking so next round is clean
                s["started_reviews"] = []
                s["received_verdicts"] = {}
                s["merger_decision_ready"] = False
                s["merger_expected_decision"] = None
            # devops_confirmed remains as is until DevOps acts
        return {"accepted": True, "reason": f"Merger notified {receiver}.", "state": s}

    # deploy_confirm: DevOps -> Merger
    if label == "deploy_confirm":
        if sender != "DevOps":
            return {"accepted": False, "reason": "Only DevOps may send deploy_confirm.", "state": state}
        if receiver != "Merger":
            return {"accepted": False, "reason": "deploy_confirm must be sent to Merger.", "state": state}
        last = s.get("last_decision")
        if not last:
            return {"accepted": False, "reason": "No Merger decision available to act on.", "state": state}
        # Ensure Merger has already notified DevOps
        if "DevOps" in s.get("merger_notifications_pending", []):
            return {"accepted": False, "reason": "DevOps has not yet been notified by Merger.", "state": state}

        expected_decision = s.get("merger_expected_decision")
        if expected_decision is None and last:
            expected_decision = last.get("decision")

        if expected_decision == "APPROVE":
            if not isinstance(payload, str) or not re.match(r'^\s*DEPLOYED\b', payload, flags=re.IGNORECASE):
                return {"accepted": False, "reason": "Merger approved: deploy_confirm must begin with 'DEPLOYED'.", "state": state}
            s["devops_confirmed"] = True
            s["terminal"] = True
            s["final_outcome"] = {"outcome": "APPROVED", "round": s.get("round")}
            return {"accepted": True, "reason": "Deployment confirmed after approval.", "state": s}
        elif expected_decision in ("REJECT", "REVISE"):
            if not isinstance(payload, str) or not re.match(r'^\s*WITHHELD\b', payload, flags=re.IGNORECASE):
                return {"accepted": False, "reason": "Merger did not approve: deploy_confirm must begin with 'WITHHELD'.", "state": state}
            s["devops_confirmed"] = True
            if expected_decision == "REJECT":
                s["terminal"] = True
                s["final_outcome"] = {"outcome": "REJECTED", "round": s.get("round")}
            else:
                # REVISE: not terminal; next round will be started by Author
                s["terminal"] = False
            return {"accepted": True, "reason": "Withheld confirmed.", "state": s}
        else:
            return {"accepted": False, "reason": "Unknown Merger decision state.", "state": state}

    return {"accepted": False, "reason": f"Unknown or disallowed label: {label}", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return {"complete": bool, "outcome": str}.
    Completion occurs only after:
      - Merger has made a final decision (APPROVE or REJECT) and has notified everyone
      - DevOps has confirmed deployment (for APPROVE) or withholding (for REJECT)
    For REVISE the process is not terminal.
    """
    if not state:
        return {"complete": False, "outcome": "unknown"}
    last = state.get("last_decision")
    if not last:
        return {"complete": False, "outcome": "no_decision"}
    # Ensure Merger has finished notifications
    if state.get("merger_notifications_pending", []):
        return {"complete": False, "outcome": "waiting_for_merger_notifications"}
    decision = last.get("decision")
    if decision == "APPROVE":
        if state.get("devops_confirmed", False) and state.get("final_outcome", {}).get("outcome") == "APPROVED":
            return {"complete": True, "outcome": "approved"}
        else:
            return {"complete": False, "outcome": "awaiting_deploy_confirmation"}
    if decision == "REJECT":
        if state.get("devops_confirmed", False) and state.get("final_outcome", {}).get("outcome") == "REJECTED":
            return {"complete": True, "outcome": "rejected"}
        else:
            return {"complete": False, "outcome": "awaiting_withhold_confirmation"}
    if decision == "REVISE":
        return {"complete": False, "outcome": "revision_requested"}
    return {"complete": False, "outcome": "unknown_decision_state"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Return coordination guidance string for the specified role describing the exact
    receiver(s), label(s), and payload requirements acceptable now.
    """
    if role not in state.get("roles", []):
        return f"You are unknown to this case: {role}. No actions permitted."

    if state.get("terminal"):
        return f"No action: the case reached terminal outcome {state.get('final_outcome', {})}."

    # AUTHOR
    if role == "Author":
        # Determine next reviewer to notify if any remain unstarted for the current round.
        pending = [r for r in _REVIEWER_ROLES if r in state.get("roles", []) and r not in state.get("started_reviews", [])]
        if not pending:
            return ("No reviewer remains to start for the current round. If Merger requested a revision, "
                    "start the next round only after the Merger's decision notification indicated REVISE. "
                    "No action now.")
        next_reviewer = pending[0]
        # If no active round, indicate this will start a new round number
        round_num = state.get("round", 0)
        if not state.get("round_active", False):
            round_num = round_num + 1 if round_num >= 0 else 1
        return (
            f"Send one 'start_review' to exactly one reviewer now.\n"
            f"Receiver: {next_reviewer}\n"
            f"Label: start_review\n"
            f"Payload: A short notification that the current artifact revision is ready for review. "
            f"The review environment will provide the immutable artifact to reviewers. "
            f"Do not alter or summarize the artifact. One reviewer per message; you may notify all four reviewers for the same round without waiting for verdicts. "
            f"This will apply to round {round_num}."
        )

    # REVIEWERS
    if role in _REVIEWER_ROLES:
        if not state.get("round_active", False):
            return "No active review round. Wait until Author starts your review."
        if role not in state.get("started_reviews", []):
            return "Author has not started your review for the current round. Wait for Author's start_review message."
        if role in state.get("received_verdicts", {}):
            return "You have already submitted a verdict for the current round. No further action."
        return (
            "Send your verdict to Merger now.\n"
            "Receiver: Merger\n"
            "Label: verdict\n"
            "Payload: Begin the payload with OK or NO and cite a concrete fact from the immutable artifact. "
            "Examples: 'OK: tests cover error paths' or 'NO: unauthenticated admin endpoint exists'. "
            "The controller accepts any payload that starts with OK or NO."
        )

    # MERGER
    if role == "Merger":
        if not state.get("merger_decision_ready", False):
            return "Merger must wait for one verdict from each of the four specialist reviewers before issuing decisions."
        pending = state.get("merger_notifications_pending", [])
        if not pending:
            return "Merger has already notified everyone for the current decision. No action now."
        next_recipient = pending[0]
        expected = state.get("merger_expected_decision")
        return (
            f"Send a decision notification to one participant now.\n"
            f"Receiver: {next_recipient}\n"
            f"Label: decision\n"
            f"Payload: Must begin with the decision keyword '{expected}' (case-insensitive), followed by explanation. "
            f"Decision must match the rule: 0 NO -> APPROVE, 1 NO -> REVISE, 2+ NO -> REJECT. "
            f"Send one individualized message per participant until all have been notified."
        )

    # DEVOPS
    if role == "DevOps":
        last = state.get("last_decision")
        if not last:
            return "No Merger decision has been issued yet. Wait for Merger."
        if "DevOps" in state.get("merger_notifications_pending", []):
            return "DevOps has not yet been notified by Merger. Wait for Merger decision notification."
        if state.get("devops_confirmed", False):
            return "DevOps has already confirmed. No further action."
        expected = state.get("merger_expected_decision") or last.get("decision")
        if expected == "APPROVE":
            return (
                "Merger approved. Deploy and confirm.\n"
                "Receiver: Merger\n"
                "Label: deploy_confirm\n"
                "Payload: Must begin with 'DEPLOYED' and then confirm the release result (e.g. 'DEPLOYED: release succeeded')."
            )
        else:
            return (
                "Merger did not approve. Withhold deployment and confirm.\n"
                "Receiver: Merger\n"
                "Label: deploy_confirm\n"
                "Payload: Must begin with 'WITHHELD' and explain reason (e.g. 'WITHHELD: Merger requested revision')."
            )

    return "No coordinated action requested for your role at this time."
