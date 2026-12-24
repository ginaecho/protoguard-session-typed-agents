# SUBMIT
"""
Controller for "sdlc_release_gate_concurrent_withhold_v3"

This controller implements the coordination described by the supplied C1 skills and intent.
It preserves the original skill texts below (unchanged) for reference and uses them to
shape the state machine, allowed messages, guards, and branch handling.

Unchanged C1 skills (preserved exactly as supplied):

Author:
Start a review round by notifying all four specialist reviewers that the
current change revision is ready. The review environment supplies the actual
immutable artifact directly to each reviewer. Do not summarize, alter, or
invent its evidence. You can notify the four reviewers without waiting for
earlier verdicts. Send one JSON action to exactly one reviewer per turn.
Never combine multiple role names in `send_to`. If the Merger requests
correction, start one new full review round after the environment advances
to the revised artifact. Stop after a final approval or rejection.

QualityReviewer:
Wait until the Author starts your review, then inspect the immutable artifact
provided by the review environment. Judge tests, error paths, maintainability,
and quality evidence. Report OK only when the evidence is adequate; otherwise
report NO. Begin your verdict payload with OK or NO and cite a concrete fact
from the artifact. On a new revision, review the new artifact from scratch.

SecurityReviewer:
Wait until the Author starts your review, then inspect the immutable artifact
provided by the review environment. Treat an unauthenticated public
administrative endpoint or another explicit security blocker as NO. Otherwise
report OK. Begin your verdict payload with OK or NO and cite a concrete fact
from the artifact. On a new revision, review the new artifact from scratch.

ArchReviewer:
Wait until the Author starts your review, then inspect the immutable artifact
provided by the review environment. Treat a direct dependency cycle or another
explicit architecture blocker as NO. Otherwise report OK. Begin your verdict
payload with OK or NO and cite a concrete fact from the artifact. On a new
revision, review the new artifact from scratch.

ResponsibleAIReviewer:
Wait until the Author starts your review, then inspect the immutable artifact
provided by the review environment. Treat an explicit protected-attribute,
automated-eligibility, fairness, or auditability blocker as NO. Otherwise
report OK. Begin your verdict payload with OK or NO and cite a concrete fact
from the artifact. On a new revision, review the new artifact from scratch.

Merger:
Wait for one verdict from each of the four specialist reviewers in the current
round. Count the NO verdicts actually received. If there are none, approve the
change for release. If there is exactly one, return the change for correction
and require a complete new review round. If there are two or more, reject the
release and end without deploying. Inform every participant of the decision.
Never approve while an unresolved NO remains.

DevOps:
Act only after receiving the Merger's final release instruction. Deploy only
after explicit approval and confirm the release result. If the Merger rejects
the release, withhold deployment and confirm that it was withheld. During a
revision cycle, wait for the next complete review decision.

Design notes and decisions made to resolve circular waits:
- The Merger informs every other participant (Author, 4 reviewers, DevOps). The Merger itself is considered already informed; the Merger will not need to send a Decision to itself.
- The Merger's final internal decision (approve/reject/revise) is recorded once the Merger has informed all participants. DevOps may only act after that final decision has been recorded (i.e., after the Merger has finished informing everyone). This avoids inconsistencies where DevOps attempts to act before the Merger completes informing.
- Author starts rounds by sending 'Notify' to one reviewer at a time. The Author can notify reviewers in any order and need not wait for verdicts to notify others.
- On 'Revise', the Author must start a new round (the controller increments the artifact_version on the first Notify after a revise). All specialist verdicts are cleared when a new round starts.

The controller exposes the required five functions:
- initial_state(config)
- eligible_roles(state)
- evaluate(state, message)
- is_terminal(state)
- action_request(state, role)
"""

import copy
import re
import json
from typing import Any, Dict, List

SPECIALISTS = [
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


def _fresh_round_state(artifact_version: int) -> Dict[str, Any]:
    return {
        "artifact_version": artifact_version,
        "notified": {r: False for r in SPECIALISTS},
        "verdicts": {r: None for r in SPECIALISTS},
        "revision_started": False,
    }


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize a JSON-serializable state structure.

    Fields:
      - case_id
      - roles: declared roles
      - artifact_version: integer revision number (starts at 1)
      - round: per-round data (notified/verdicts/artifact_version/revision_started)
      - phase: 'collecting'|'informing'|'revision'|'awaiting_deploy'|'terminal'
      - merger_informed: map role->bool whether Merger has sent Decision to that role for current decision.
                        Merger itself is considered already informed (True) to avoid self-notification.
      - last_merger_decision: None|'approve'|'revise'|'reject'
      - devops_confirmed: bool whether DevOps has confirmed deploy/withhold
      - history: list of delivered envelopes
    """
    state: Dict[str, Any] = {}
    state["case_id"] = config.get("case_id")
    state["roles"] = config.get("roles", ALL_ROLES)
    state["artifact_version"] = 1
    state["round"] = _fresh_round_state(artifact_version=1)
    state["phase"] = "collecting"
    # Merger doesn't need to inform itself, mark Merger as already informed.
    merger_informed = {role: False for role in state["roles"]}
    if "Merger" in merger_informed:
        merger_informed["Merger"] = True
    state["merger_informed"] = merger_informed
    state["last_merger_decision"] = None
    state["devops_confirmed"] = False
    state["history"] = []
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct declared role names that can legally propose a message now.
    """
    roles: List[str] = []
    phase = state.get("phase", "collecting")
    round_state = state.get("round", {})
    notified = round_state.get("notified", {})
    verdicts = round_state.get("verdicts", {})

    # Collecting phase: Author may notify reviewers; notified reviewers may send verdicts.
    if phase == "collecting":
        # Author eligible if any specialist not yet notified for this round
        if "Author" in state.get("roles", []):
            for r in SPECIALISTS:
                if not notified.get(r, False):
                    roles.append("Author")
                    break
        # Any notified specialist who has not yet returned a verdict is eligible
        for r in SPECIALISTS:
            if notified.get(r, False) and verdicts.get(r) is None:
                roles.append(r)
        # Merger eligible only when all four verdicts are present
        if all(verdicts.get(r) is not None for r in SPECIALISTS) and "Merger" in state.get("roles", []):
            roles.append("Merger")
        return sorted(set(roles))

    # Informing phase: Merger must continue informing uninformed participants
    if phase == "informing":
        if "Merger" in state.get("roles", []):
            uninformed = [r for r, v in state.get("merger_informed", {}).items() if not v]
            if uninformed:
                return ["Merger"]
        return []

    # Revision phase: Author can start new review round after Merger requested revise
    if phase == "revision":
        if state.get("last_merger_decision") == "revise" and "Author" in state.get("roles", []):
            return ["Author"]
        return []

    # Awaiting deploy: DevOps may act only after Merger's final decision has been recorded and DevOps was informed
    if phase == "awaiting_deploy":
        if "DevOps" in state.get("roles", []):
            if state.get("merger_informed", {}).get("DevOps", False) and not state.get("devops_confirmed", False):
                return ["DevOps"]
        return []

    # Terminal: no eligible roles
    return []


def _count_no(verdicts: Dict[str, Any]) -> int:
    cnt = 0
    for v in verdicts.values():
        if isinstance(v, str) and re.match(r'^\s*NO\b', v, re.IGNORECASE):
            cnt += 1
    return cnt


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and apply a proposed message.
    Returns {"accepted": bool, "reason": str, "state": next_state}
    """
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "") if message.get("payload") is not None else ""

    def reject(reason: str):
        return {"accepted": False, "reason": reason, "state": copy.deepcopy(state)}

    if sender not in state.get("roles", []):
        return reject(f"Sender '{sender}' is not a declared role in this case.")
    if receiver not in state.get("roles", []):
        return reject(f"Receiver '{receiver}' is not a declared role in this case.")
    if not isinstance(label, str):
        return reject("Label must be a string.")

    next_state = copy.deepcopy(state)
    phase = state.get("phase", "collecting")
    round_state = next_state.get("round", {})
    artifact_version = round_state.get("artifact_version", next_state.get("artifact_version", 1))
    notified = round_state.get("notified", {})
    verdicts = round_state.get("verdicts", {})

    # AUTHOR -> Notify reviewer
    if sender == "Author" and label == "Notify":
        # Allowed in collecting or as the first action in a revision phase (start new round)
        if phase == "collecting":
            if receiver not in SPECIALISTS:
                return reject("Author may only send 'Notify' to one of the specialist reviewers.")
            if notified.get(receiver, False):
                return reject(f"{receiver} has already been notified for artifact_version {artifact_version}.")
            payload_text = str(payload)
            # Require mention of the token 'artifact_version' and current version (lenient check)
            if "artifact_version" not in payload_text or str(artifact_version) not in payload_text:
                return reject(f"Notify payload must include the token 'artifact_version' and the current artifact version {artifact_version}.")
            next_state["round"]["notified"][receiver] = True
            next_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Notified reviewer accepted.", "state": next_state}

        if phase == "revision":
            if next_state.get("last_merger_decision") != "revise":
                return reject("Author may only start a new review round after the Merger requested a revision.")
            # If revision round hasn't been started yet, start it now
            if not next_state["round"].get("revision_started", False):
                next_state["artifact_version"] = next_state.get("artifact_version", 1) + 1
                new_version = next_state["artifact_version"]
                next_state["round"] = _fresh_round_state(artifact_version=new_version)
                next_state["round"]["revision_started"] = True
                # reset merger informed map for the new decision; Merger considered informed about its own decision
                merger_informed = {role: False for role in next_state["roles"]}
                if "Merger" in merger_informed:
                    merger_informed["Merger"] = True
                next_state["merger_informed"] = merger_informed
                next_state["last_merger_decision"] = None
                next_state["devops_confirmed"] = False
                next_state["phase"] = "collecting"
                artifact_version = new_version
                notified = next_state["round"]["notified"]
                verdicts = next_state["round"]["verdicts"]
            # Now handle the Notify in the new collecting round
            if receiver not in SPECIALISTS:
                return reject("Author may only send 'Notify' to one of the specialist reviewers.")
            if notified.get(receiver, False):
                return reject(f"{receiver} has already been notified for artifact_version {artifact_version}.")
            payload_text = str(payload)
            if "artifact_version" not in payload_text or str(artifact_version) not in payload_text:
                return reject(f"Notify payload must include the token 'artifact_version' and the current artifact version {artifact_version}.")
            next_state["round"]["notified"][receiver] = True
            next_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Revision round started and reviewer notified.", "state": next_state}

        return reject(f"Author may not notify reviewers in phase '{phase}'.")

    # REVIEWER -> Verdict to Merger
    if sender in SPECIALISTS and label == "Verdict" and receiver == "Merger":
        if phase != "collecting":
            return reject("Reviews are only accepted during an active collecting phase for the current artifact.")
        if not notified.get(sender, False):
            return reject("Reviewer has not been notified to start this round.")
        if verdicts.get(sender) is not None:
            return reject("Reviewer has already submitted a verdict for this round.")
        payload_text = str(payload)
        if not re.match(r'^\s*(OK|NO)\b', payload_text, re.IGNORECASE):
            return reject("Verdict payload must begin with 'OK' or 'NO' followed by a factual citation from the artifact.")
        next_state["round"]["verdicts"][sender] = payload_text.strip()
        next_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
        # If all verdicts present, Merger becomes eligible (phase remains 'collecting' until Merger acts)
        return {"accepted": True, "reason": "Verdict accepted.", "state": next_state}

    # MERGER -> Decision notifications to roles
    if sender == "Merger" and label == "Decision":
        # Merger may only send Decision messages after all four verdicts present
        if not all(state["round"]["verdicts"].get(r) is not None for r in SPECIALISTS):
            return reject("Merger may only make and broadcast a decision after all four reviewers have submitted a verdict for the current round.")
        # Receiver must not have been informed yet
        if next_state.get("merger_informed", {}).get(receiver, True):
            return reject(f"Merger has already informed {receiver} for this decision or {receiver} is not eligible for a decision message.")
        # Compute decision from actual verdicts
        count_no = _count_no(state["round"]["verdicts"])
        if count_no == 0:
            expected_word = "Approve"
            decision_key = "approve"
        elif count_no == 1:
            expected_word = "Revise"
            decision_key = "revise"
        else:
            expected_word = "Reject"
            decision_key = "reject"
        payload_text = str(payload)
        if not re.match(r'^\s*' + re.escape(expected_word) + r'\b', payload_text, re.IGNORECASE):
            return reject(f"Merger's Decision payload must begin with '{expected_word}' consistent with the collected verdicts (NO count = {count_no}).")
        # Accept: mark receiver as informed
        next_state["merger_informed"][receiver] = True
        next_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
        # If Merger has now informed every participant (excluding itself which is pre-marked), record decision and advance phase
        if all(next_state["merger_informed"].get(r, False) for r in next_state["roles"]):
            next_state["last_merger_decision"] = decision_key
            if decision_key in ("approve", "reject"):
                next_state["phase"] = "awaiting_deploy"
            elif decision_key == "revise":
                next_state["phase"] = "revision"
                # The next Author Notify will reset round and artifact_version
                next_state["round"]["revision_started"] = False
            # else: defensive
        else:
            # Still informing other participants; ensure phase indicates informing
            next_state["phase"] = "informing"
        return {"accepted": True, "reason": f"Merger notified {receiver}.", "state": next_state}

    # DEVOPS -> DeployResult to Merger (confirmation)
    if sender == "DevOps" and label == "DeployResult" and receiver == "Merger":
        if not next_state.get("merger_informed", {}).get("DevOps", False):
            return reject("DevOps has not been informed by the Merger yet.")
        if next_state.get("devops_confirmed", False):
            return reject("DevOps has already confirmed deployment/withhold for this decision.")
        decision = next_state.get("last_merger_decision")
        payload_text = str(payload)
        if decision == "approve":
            if not re.match(r'^\s*Deployed\b', payload_text, re.IGNORECASE):
                return reject("Merger approved release; DevOps must confirm with a payload beginning 'Deployed'.")
            next_state["devops_confirmed"] = True
            next_state["phase"] = "terminal"
            next_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "Deployment confirmed by DevOps. Release approved and deployed.", "state": next_state}
        elif decision == "reject":
            if not re.match(r'^\s*Withheld\b', payload_text, re.IGNORECASE):
                return reject("Merger rejected release; DevOps must confirm withholding with a payload beginning 'Withheld'.")
            next_state["devops_confirmed"] = True
            next_state["phase"] = "terminal"
            next_state["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            return {"accepted": True, "reason": "DevOps confirmed withholding. Release rejected.", "state": next_state}
        else:
            return reject("DevOps should not act on a revision decision. Await a completed approve or reject decision.")

    return reject("This message is not allowed in the current protocol state or uses unsupported label/receiver combination.")


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return {"complete": bool, "outcome": str}

    The process completes only after DevOps confirms deployment or withholding following a non-revision Merger decision.
    Outcomes:
      - 'released' when approved and DevOps confirmed deployment
      - 'rejected' when rejected and DevOps confirmed withholding
    """
    phase = state.get("phase")
    if phase == "terminal" and state.get("devops_confirmed", False):
        decision = state.get("last_merger_decision")
        if decision == "approve":
            return {"complete": True, "outcome": "released"}
        elif decision == "reject":
            return {"complete": True, "outcome": "rejected"}
    return {"complete": False, "outcome": ""}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide the exact receiver(s), label(s), and required payload format for the role's next legal action.

    The returned string is shown to the real role LLM and must name the exact receiver(s) and label(s)
    that evaluate() will accept from this role now, and the business content the payload must carry.
    """
    if role not in state.get("roles", []):
        return f"Role '{role}' is not part of the case."

    phase = state.get("phase", "collecting")
    round_state = state.get("round", {})
    artifact_version = round_state.get("artifact_version", state.get("artifact_version", 1))
    notified = round_state.get("notified", {})
    verdicts = round_state.get("verdicts", {})
    merger_informed = state.get("merger_informed", {})

    # AUTHOR instructions
    if role == "Author":
        if phase == "collecting":
            for r in SPECIALISTS:
                if not notified.get(r, False):
                    return (
                        f"Send to {r} with label 'Notify'. Payload must be a JSON text announcing the start of review for the current artifact.\n"
                        f"Include an 'artifact_version' field equal to {artifact_version}. Example payload:\n"
                        f'{{"action":"start","artifact_version":{artifact_version}}}\n'
                        f"Send one JSON action to exactly one reviewer on this turn."
                    )
            return "No reviewers remain to notify for the current round."
        if phase == "revision":
            if state.get("last_merger_decision") != "revise":
                return "No revision is currently requested."
            # Starting new round: first Notify will increment artifact_version in the controller
            # Recommend any specialist (controller will set the new artifact_version upon acceptance)
            r = SPECIALISTS[0]
            return (
                f"Start the new review round by sending to {r} with label 'Notify'. Payload must be a JSON text announcing the start of review for the revised artifact.\n"
                f"Include an 'artifact_version' field equal to the new artifact version (the controller will increment artifact_version on your first Notify). Example payload:\n"
                f'{{"action":"start","artifact_version":<new_version>}}\n'
                f"Send one JSON action to exactly one reviewer on this turn."
            )
        return "Author has no permitted actions at this time."

    # REVIEWER instructions
    if role in SPECIALISTS:
        if notified.get(role, False) and verdicts.get(role) is None and phase == "collecting":
            return (
                "You were notified and may now submit your verdict to the Merger.\n"
                "Send to Merger with label 'Verdict'. Payload MUST begin with 'OK' or 'NO' followed by a factual citation from the immutable artifact.\n"
                "Example: \"OK: unit tests cover the new parsing branch\" or \"NO: public admin endpoint lacks authentication\".\n"
                "Do not include non-artifact evidence; inspect the immutable artifact provided by the environment."
            )
        if phase == "collecting" and not notified.get(role, False):
            return "You have not been notified for this round yet. Wait for the Author's Notify."
        return "No action available for this reviewer at this time."

    # MERGER instructions
    if role == "Merger":
        if all(verdicts.get(r) is not None for r in SPECIALISTS):
            count_no = _count_no(verdicts)
            if count_no == 0:
                decision_word = "Approve"
            elif count_no == 1:
                decision_word = "Revise"
            else:
                decision_word = "Reject"
            # Find a role still uninformed by Merger
            for recipient, informed in merger_informed.items():
                if not informed:
                    return (
                        f"Send to {recipient} with label 'Decision'. Payload must begin with '{decision_word}' and may include a brief factual summary.\n"
                        f"For example: '{decision_word}: {count_no} NO verdict(s); reason summary...'\n"
                        f"Merger must inform every participant individually. Do not send if you have already informed {recipient}."
                    )
            return "Merger has informed all participants for this decision; no further Merger actions are required now."
        else:
            return "Merger must wait until all four specialist verdicts have been received for the current round."

    # DEVOPS instructions
    if role == "DevOps":
        # DevOps acts only after the Merger has informed DevOps and the Merger's final decision has been recorded
        if not merger_informed.get("DevOps", False):
            return "DevOps must wait until the Merger informs DevOps of the final decision."
        decision = state.get("last_merger_decision")
        if decision is None:
            return "DevOps must wait until the Merger has finished informing all participants and recorded the final decision."
        if decision == "approve":
            return (
                "Merger approved the release. Deploy now and confirm back to the Merger.\n"
                "Send to Merger with label 'DeployResult'. Payload must begin with 'Deployed' and may include deployment evidence, e.g., 'Deployed: success, commit abc123'."
            )
        if decision == "reject":
            return (
                "Merger rejected the release. Withhold deployment and confirm back to the Merger.\n"
                "Send to Merger with label 'DeployResult'. Payload must begin with 'Withheld' and may include a brief confirmation, e.g., 'Withheld: rejection upheld'."
            )
        if decision == "revise":
            return "Merger requested a revision. DevOps should wait for the next complete review decision; do not deploy."
        return "No DevOps action available."

    return "No coordinated action available for your role at this time."
