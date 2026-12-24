# SUBMIT
import json
import copy
import re
from typing import Any, Dict, List

# Controller for: sdlc_release_gate_concurrent_withhold_v3
# Implements required functions: initial_state, eligible_roles, evaluate, is_terminal, action_request
#
# Roles:
# Author, QualityReviewer, SecurityReviewer, ArchReviewer, ResponsibleAIReviewer, Merger, DevOps
#
# Message labels used by this controller:
# - "start_review"       : Author -> single SpecialistReviewer (payload: JSON string {"revision": N})
# - "verdict"            : SpecialistReviewer -> Merger (payload: text starting with OK or NO and ending with ' [revision=N]')
# - "decision"           : Merger -> single recipient (payload: begins with APPROVE/REVISE/REJECT and ends with ' [revision=N]')
# - "deployment_confirm" : DevOps -> Merger (payload: DEPLOYED or WITHHELD and ends with ' [revision=N]')
#
# Business rules implemented (from intent & unchanged C1 skills):
# - Author starts review rounds by sending start_review to each reviewer (one reviewer per message).
# - The immutable artifact for a revision is provided externally by the review environment to reviewers.
# - Reviewers may only submit a verdict for a revision after Author started them for that revision.
# - Each specialist verdict payload must begin with OK or NO and include a concrete fact; it must end with ' [revision=N]'.
# - Merger must wait until it has one verdict from each of the four specialist reviewers for the same revision.
# - Merger counts NO verdicts:
#     0 NO => APPROVE
#     1 NO  => REVISE (require a new full review round on a new revision)
#     >=2 NO => REJECT
# - Merger must notify every participant individually of its decision (one message per recipient). The first decision message sets the canonical decision for that revision and subsequent notifications must match it.
# - If Merger chooses REVISE, the controller sets the next expected revision (rev+1) and waits for Author to start the new revision.
# - DevOps acts only after Merger has decided and has notified DevOps; DevOps must send DEPLOYED for APPROVE and WITHHELD for REJECT. DevOps must not act for REVISE.
# - Terminal states: after DevOps confirmation matching Merger's instruction, the run finalizes as APPROVED (if deployed) or REJECTED (if withheld).
#
# The controller preserves the original skill texts in state for reference.

SPECIALISTS = ["QualityReviewer", "SecurityReviewer", "ArchReviewer", "ResponsibleAIReviewer"]
ALL_ROLES = [
    "Author",
    "QualityReviewer",
    "SecurityReviewer",
    "ArchReviewer",
    "ResponsibleAIReviewer",
    "Merger",
    "DevOps",
]


def _deepcopy_state(s: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(s)


def _serialize_sets(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convert any set objects in state to lists and ensure dict keys are JSON-serializable (strings).
    """
    st = copy.deepcopy(state)
    # started: revision -> set -> list
    started = {}
    for k, v in st.get("started", {}).items():
        ks = str(k)
        if isinstance(v, set):
            started[ks] = list(v)
        else:
            # assume list or other iterable
            started[ks] = list(v) if v is not None else []
    st["started"] = started
    # verdicts: revision -> dict(role->payload) (payloads are strings) - convert keys to str
    verdicts = {}
    for k, v in st.get("verdicts", {}).items():
        verdicts[str(k)] = dict(v) if v is not None else {}
    st["verdicts"] = verdicts
    # decision: revision -> dict with 'outcome' and 'notified' (set)
    decision = {}
    for k, v in st.get("decision", {}).items():
        if v is None:
            decision[str(k)] = {"outcome": None, "notified": [], "notifications_complete": False}
        else:
            dv = dict(v)
            notified = dv.get("notified", set())
            if isinstance(notified, set):
                dv["notified"] = list(notified)
            else:
                dv["notified"] = list(notified) if notified is not None else []
            decision[str(k)] = dv
    st["decision"] = decision
    # devops_confirmed: revision -> payload string
    devc = {}
    for k, v in st.get("devops_confirmed", {}).items():
        devc[str(k)] = v
    st["devops_confirmed"] = devc
    # next_expected_revision ensure int or None
    if "next_expected_revision" in st and st["next_expected_revision"] is not None:
        st["next_expected_revision"] = int(st["next_expected_revision"])
    return st


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize controller state. Preserve unchanged_C1_skills texts (if present) in state.
    """
    skills_texts = config.get("unchanged_C1_skills") or {}
    state = {
        "case_id": config.get("case_id"),
        "skills_texts": skills_texts,
        "roles": ALL_ROLES,
        # starting revision number
        "revision": 1,
        # phase values: awaiting_start, in_review, merging, awaiting_revision, awaiting_devops, finalized
        "phase": "awaiting_start",
        # started: revision(str) -> list of specialists started by Author (stored as list via serialization)
        "started": {},
        # verdicts: revision(str) -> {role: payload}
        "verdicts": {},
        # decision: revision(str) -> {"outcome": None/"APPROVE"/"REVISE"/"REJECT", "notified": [], "notifications_complete": bool}
        "decision": {},
        # next_expected_revision when Merger requested REVISE
        "next_expected_revision": None,
        # devops_confirmed: revision(str) -> payload string
        "devops_confirmed": {},
        # terminal outcome after finalization: "APPROVED" or "REJECTED" or None
        "terminal_outcome": None,
        # history of accepted actions (not authoritative for decision logic)
        "history": [],
    }
    return _serialize_sets(state)


def _active_revision_for_start(state: Dict[str, Any]) -> int:
    """
    Determine which revision the Author should reference for starting reviewers.
    If awaiting_revision, use next_expected_revision; otherwise use current revision.
    """
    phase = state.get("phase")
    if phase == "awaiting_revision" and state.get("next_expected_revision") is not None:
        return int(state["next_expected_revision"])
    return int(state.get("revision", 1))


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct declared role names that can legally propose a message now.
    """
    s = copy.deepcopy(state)
    phase = s.get("phase")
    if phase == "finalized":
        return []

    eligible = []

    # Author: can start any remaining specialist for the active revision (including when awaiting_revision)
    active_rev = _active_revision_for_start(s)
    started_for_active = set(s.get("started", {}).get(str(active_rev), []))
    remaining = [r for r in SPECIALISTS if r not in started_for_active]
    if phase in ("awaiting_start", "in_review", "awaiting_revision") and len(remaining) > 0:
        eligible.append("Author")

    # Specialists: eligible if Author started them for the current canonical revision and they haven't sent verdict
    current_rev = int(s.get("revision"))
    started_for_current = set(s.get("started", {}).get(str(current_rev), []))
    verdicts_for_current = s.get("verdicts", {}).get(str(current_rev), {}) or {}
    for r in SPECIALISTS:
        if r in started_for_current and r not in verdicts_for_current:
            eligible.append(r)

    # Merger: eligible when all four verdicts are present and either no decision set yet or not all participants notified
    verdicts_map = s.get("verdicts", {}).get(str(current_rev), {}) or {}
    if isinstance(verdicts_map, dict) and len(verdicts_map) == 4:
        dec = s.get("decision", {}).get(str(current_rev), {}) or {}
        notified = set(dec.get("notified", []))
        outcome = dec.get("outcome")
        participants = set(ALL_ROLES)
        if outcome is None or notified != participants:
            eligible.append("Merger")

    # DevOps: eligible only after Merger decided and notified DevOps for current revision and DevOps hasn't confirmed yet
    dec = s.get("decision", {}).get(str(current_rev), {}) or {}
    if dec and dec.get("outcome") is not None:
        if "DevOps" in set(dec.get("notified", [])):
            if str(current_rev) not in s.get("devops_confirmed", {}):
                eligible.append("DevOps")

    # Deduplicate preserving order
    final = []
    for r in eligible:
        if r in ALL_ROLES and r not in final:
            final.append(r)
    return final


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and commit a proposed message.
    message: {sender, receiver, label, payload}
    Returns {"accepted": bool, "reason": str, "state": next_state}
    """
    # Basic envelope validation
    if not isinstance(message, dict):
        return {"accepted": False, "reason": "Malformed message envelope", "state": state}
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload")

    st = copy.deepcopy(state)

    if sender not in ALL_ROLES:
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}
    if receiver not in ALL_ROLES:
        return {"accepted": False, "reason": f"Unknown receiver: {receiver}", "state": state}

    # Ensure sender is currently eligible
    elig = eligible_roles(state)
    if sender not in elig:
        return {"accepted": False, "reason": f"Sender {sender} not eligible now (eligible: {elig})", "state": state}

    # Helper getters/setters
    def _get_started(rev: int):
        v = st.get("started", {}).get(str(rev), None)
        if v is None:
            v = st.get("started", {}).get(rev, None)
        if v is None:
            return set()
        return set(v) if isinstance(v, (list, set)) else set()

    def _set_started(rev: int, sset):
        if "started" not in st:
            st["started"] = {}
        st["started"][str(rev)] = set(sset)

    def _get_verdicts(rev: int):
        v = st.get("verdicts", {}).get(str(rev), None)
        if v is None:
            v = st.get("verdicts", {}).get(rev, None)
        return dict(v) if v else {}

    def _set_verdicts(rev: int, dct):
        if "verdicts" not in st:
            st["verdicts"] = {}
        st["verdicts"][str(rev)] = dict(dct)

    def _get_decision(rev: int):
        d = st.get("decision", {}).get(str(rev), None)
        if d is None:
            d = st.get("decision", {}).get(rev, None)
        if d is None:
            return {"outcome": None, "notified": set(), "notifications_complete": False}
        dd = dict(d)
        nv = dd.get("notified", [])
        dd["notified"] = set(nv) if isinstance(nv, list) else set(nv)
        return dd

    def _set_decision(rev: int, dct):
        if "decision" not in st:
            st["decision"] = {}
        dd = dict(dct)
        notified = dd.get("notified", set())
        dd["notified"] = set(notified) if isinstance(notified, (list, set)) else set()
        st["decision"][str(rev)] = dd

    phase = st.get("phase")
    rev = int(st.get("revision"))

    # Author: start_review -> single specialist
    if label == "start_review" and sender == "Author":
        # Receiver must be one of the specialists
        if receiver not in SPECIALISTS:
            return {"accepted": False, "reason": f"Author may only start specialists: attempted {receiver}", "state": state}
        # Payload must be JSON with revision field
        try:
            payload_obj = json.loads(payload)
            if not isinstance(payload_obj, dict) or "revision" not in payload_obj:
                return {"accepted": False, "reason": "start_review payload must be JSON object with 'revision' field", "state": state}
            req_rev = int(payload_obj["revision"])
        except Exception:
            return {"accepted": False, "reason": "start_review payload must be valid JSON with numeric 'revision'", "state": state}

        # If awaiting_revision, Author must use next_expected_revision
        if phase == "awaiting_revision":
            expected = st.get("next_expected_revision")
            if expected is None:
                return {"accepted": False, "reason": "No expected revision available to start", "state": state}
            if req_rev != int(expected):
                return {"accepted": False, "reason": f"Author must start the next expected revision {expected}", "state": state}
            # Accept starting new revision: set revision, initialize containers
            st["revision"] = int(req_rev)
            _set_started(req_rev, set())
            _set_verdicts(req_rev, {})
            _set_decision(req_rev, {"outcome": None, "notified": set(), "notifications_complete": False})
            st["next_expected_revision"] = None
            st["phase"] = "in_review"
        else:
            # For normal start, req_rev must match current revision
            if req_rev != int(st.get("revision")):
                return {"accepted": False, "reason": f"Author must start reviews for current revision {st.get('revision')}", "state": state}
            # Ensure structures exist
            if str(req_rev) not in st.get("started", {}):
                _set_started(req_rev, set())
            if str(req_rev) not in st.get("verdicts", {}):
                _set_verdicts(req_rev, {})
            if str(req_rev) not in st.get("decision", {}):
                _set_decision(req_rev, {"outcome": None, "notified": set(), "notifications_complete": False})

        active_rev = int(st.get("revision"))
        started_set = _get_started(active_rev)
        if receiver in started_set:
            return {"accepted": False, "reason": f"{receiver} already started for revision {active_rev}", "state": state}
        started_set.add(receiver)
        _set_started(active_rev, started_set)
        # Ensure phase transitions to in_review
        st["phase"] = "in_review"
        st["history"].append({"action": "start_review", "sender": sender, "receiver": receiver, "revision": active_rev, "payload": payload})
        return {"accepted": True, "reason": "start_review accepted", "state": _serialize_sets(st)}

    # Specialist verdict -> Merger
    if label == "verdict" and sender in SPECIALISTS and receiver == "Merger":
        if not isinstance(payload, str):
            return {"accepted": False, "reason": "verdict payload must be a text string", "state": state}
        payload_str = payload.strip()
        m = re.match(r"^(OK|NO)\b(.*)\s\[revision=(\d+)\]$", payload_str, flags=re.DOTALL)
        if not m:
            return {"accepted": False, "reason": "verdict payload must start with OK or NO and end with ' [revision=N]'", "state": state}
        verdict_prefix = m.group(1)
        rev_spec = int(m.group(3))
        if rev_spec != rev:
            return {"accepted": False, "reason": f"verdict revision {rev_spec} does not match current revision {rev}", "state": state}
        # Reviewer must have been started for this revision
        started_set = _get_started(rev)
        if sender not in started_set:
            return {"accepted": False, "reason": f"{sender} has not been started for revision {rev}", "state": state}
        existing = _get_verdicts(rev)
        if sender in existing:
            return {"accepted": False, "reason": f"{sender} already submitted a verdict for revision {rev}", "state": state}
        # Accept verdict
        existing[sender] = payload_str
        _set_verdicts(rev, existing)
        st["history"].append({"action": "verdict", "sender": sender, "receiver": receiver, "revision": rev, "payload": payload_str})
        # If all four verdicts present, move to merging
        if len(existing) == 4:
            st["phase"] = "merging"
            dec = _get_decision(rev)
            _set_decision(rev, dec)
        else:
            st["phase"] = "in_review"
        return {"accepted": True, "reason": "verdict accepted", "state": _serialize_sets(st)}

    # Merger decision notification to a single participant
    if label == "decision" and sender == "Merger":
        if not isinstance(payload, str):
            return {"accepted": False, "reason": "decision payload must be a text string", "state": state}
        payload_str = payload.strip()
        m = re.match(r"^(APPROVE|REVISE|REJECT)\b(.*)\s\[revision=(\d+)\]$", payload_str, flags=re.DOTALL)
        if not m:
            return {"accepted": False, "reason": "decision payload must start with APPROVE, REVISE, or REJECT and end with ' [revision=N]'", "state": state}
        decision_word = m.group(1)
        rev_spec = int(m.group(3))
        if rev_spec != rev:
            return {"accepted": False, "reason": f"decision revision {rev_spec} does not match current revision {rev}", "state": state}
        # Ensure all four verdicts present
        verdicts_map = _get_verdicts(rev)
        if len(verdicts_map) != 4:
            return {"accepted": False, "reason": "Merger cannot decide until all four verdicts for current revision exist", "state": state}
        # Compute expected decision
        no_count = sum(1 for v in verdicts_map.values() if v.strip().startswith("NO"))
        if no_count == 0:
            expected = "APPROVE"
        elif no_count == 1:
            expected = "REVISE"
        else:
            expected = "REJECT"
        dec = _get_decision(rev)
        existing_outcome = dec.get("outcome")
        notified = set(dec.get("notified", []))
        # First decision sets canonical outcome and must match expected
        if existing_outcome is None:
            if decision_word != expected:
                return {"accepted": False, "reason": f"Merger decision {decision_word} inconsistent with NO count ({no_count}) which requires {expected}", "state": state}
            dec["outcome"] = expected
            notified.add(receiver)
            dec["notified"] = notified
            _set_decision(rev, dec)
            st["history"].append({"action": "decision", "sender": sender, "receiver": receiver, "revision": rev, "payload": payload_str})
        else:
            # Subsequent notifications must match existing outcome
            if decision_word != existing_outcome:
                return {"accepted": False, "reason": f"Merger's decision must remain {existing_outcome} for revision {rev}", "state": state}
            if receiver in notified:
                return {"accepted": False, "reason": f"{receiver} already notified for revision {rev}", "state": state}
            notified.add(receiver)
            dec["notified"] = notified
            _set_decision(rev, dec)
            st["history"].append({"action": "decision", "sender": sender, "receiver": receiver, "revision": rev, "payload": payload_str})

        # After each notification, check if all participants have been notified
        participants = set(ALL_ROLES)
        if dec["notified"] >= participants:
            dec["notifications_complete"] = True
            _set_decision(rev, dec)
            # Move phase according to outcome
            if dec["outcome"] == "APPROVE":
                st["phase"] = "awaiting_devops"
            elif dec["outcome"] == "REJECT":
                st["phase"] = "awaiting_devops"
            elif dec["outcome"] == "REVISE":
                st["next_expected_revision"] = rev + 1
                st["phase"] = "awaiting_revision"
            else:
                st["phase"] = "in_review"
        else:
            st["phase"] = "merging"
        return {"accepted": True, "reason": "decision notification accepted", "state": _serialize_sets(st)}

    # DevOps deployment confirmation to Merger
    if label == "deployment_confirm" and sender == "DevOps" and receiver == "Merger":
        if not isinstance(payload, str):
            return {"accepted": False, "reason": "deployment_confirm payload must be a text string", "state": state}
        payload_str = payload.strip()
        m = re.match(r"^(DEPLOYED|WITHHELD)\b(.*)\s\[revision=(\d+)\]$", payload_str, flags=re.DOTALL)
        if not m:
            return {"accepted": False, "reason": "deployment_confirm must be 'DEPLOYED' or 'WITHHELD' and end with ' [revision=N]'", "state": state}
        action_word = m.group(1)
        rev_spec = int(m.group(3))
        if rev_spec != rev:
            return {"accepted": False, "reason": f"deployment_confirm revision {rev_spec} does not match current revision {rev}", "state": state}
        dec = _get_decision(rev)
        if not dec or dec.get("outcome") is None:
            return {"accepted": False, "reason": f"No Merger decision exists yet for revision {rev}", "state": state}
        if "DevOps" not in dec.get("notified", set()):
            return {"accepted": False, "reason": "DevOps has not been notified by Merger for this revision", "state": state}
        outcome = dec.get("outcome")
        if outcome == "APPROVE" and action_word != "DEPLOYED":
            return {"accepted": False, "reason": "Merger approved; DevOps must send DEPLOYED confirmation", "state": state}
        if outcome == "REJECT" and action_word != "WITHHELD":
            return {"accepted": False, "reason": "Merger rejected; DevOps must send WITHHELD confirmation", "state": state}
        if outcome == "REVISE":
            return {"accepted": False, "reason": "Merger requested revision; DevOps must not act until a final decision", "state": state}
        # Accept confirmation
        if "devops_confirmed" not in st:
            st["devops_confirmed"] = {}
        st["devops_confirmed"][str(rev)] = payload_str
        st["history"].append({"action": "deployment_confirm", "sender": sender, "receiver": receiver, "revision": rev, "payload": payload_str})
        # Finalize terminal outcome
        if outcome == "APPROVE":
            st["terminal_outcome"] = "APPROVED"
            st["phase"] = "finalized"
        elif outcome == "REJECT":
            st["terminal_outcome"] = "REJECTED"
            st["phase"] = "finalized"
        return {"accepted": True, "reason": "DevOps confirmation accepted", "state": _serialize_sets(st)}

    # Anything else is disallowed
    return {"accepted": False, "reason": f"Unexpected or disallowed message from {sender} with label {label} to {receiver}", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return {"complete": bool, "outcome": str}
    complete is true only after all obligations for an allowed terminal branch finish.
    """
    st = copy.deepcopy(state)
    phase = st.get("phase")
    if phase != "finalized":
        return {"complete": False, "outcome": ""}
    outcome = st.get("terminal_outcome")
    if outcome == "APPROVED":
        return {"complete": True, "outcome": "APPROVED"}
    if outcome == "REJECTED":
        return {"complete": True, "outcome": "REJECTED"}
    return {"complete": False, "outcome": ""}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide the exact receiver(s), label(s), and payload requirements that evaluate will accept from this role now.
    This string is shown to the selected role as the coordination request.
    """
    s = copy.deepcopy(state)
    phase = s.get("phase")
    rev = int(s.get("revision"))

    def _started_for(revision: int):
        val = s.get("started", {}).get(str(revision), None)
        if val is None:
            val = s.get("started", {}).get(revision, [])
        return set(val) if val is not None else set()

    def _verdicts_for(revision: int):
        v = s.get("verdicts", {}).get(str(revision), None)
        if v is None:
            v = s.get("verdicts", {}).get(revision, {})
        return dict(v) if v else {}

    def _decision_for(revision: int):
        d = s.get("decision", {}).get(str(revision), None)
        if d is None:
            d = s.get("decision", {}).get(revision, None)
        if d is None:
            return {"outcome": None, "notified": set(), "notifications_complete": False}
        dd = dict(d)
        nv = dd.get("notified", [])
        dd["notified"] = set(nv) if isinstance(nv, list) else set(nv)
        return dd

    elig = eligible_roles(s)
    if role not in elig:
        return f"You are not eligible to act now. Eligible roles: {elig}"

    if role == "Author":
        active_rev = _active_revision_for_start(s)
        started = _started_for(active_rev)
        remaining = [r for r in SPECIALISTS if r not in started]
        if not remaining:
            return f"No remaining reviewers to start for revision {active_rev}."
        rem_list = ", ".join(remaining)
        return (
            "Send one message to exactly one reviewer to start their review for revision {}.\n"
            "Receiver: choose exactly one of: {}\n"
            "Label: start_review\n"
            "Payload: a JSON object string with numeric 'revision' equal to {}. Example: '{{\"revision\": {}}}'.\n"
            "Do not combine multiple reviewer names in send_to; send to only one reviewer per turn."
        ).format(active_rev, rem_list, active_rev, active_rev)

    if role in SPECIALISTS:
        return (
            "You were started by the Author to review revision {}. Send your verdict to the Merger now.\n"
            "Receiver: Merger\n"
            "Label: verdict\n"
            "Payload: a plain text string beginning with OK or NO, cite a concrete fact from the immutable artifact (do not invent), "
            "and MUST end with ' [revision={}]'.\n"
            "Examples: 'NO Missing authentication on admin endpoint [revision={}]' or "
            "'OK Tests cover error paths for input decoding [revision={}]'."
        ).format(rev, rev, rev, rev)

    if role == "Merger":
        verdicts = _verdicts_for(rev)
        if len(verdicts) != 4:
            return f"Cannot decide yet: waiting for all four specialist verdicts for revision {rev}."
        dec = _decision_for(rev)
        notified = dec.get("notified", set())
        participants = [r for r in ALL_ROLES if r not in notified]
        if not participants:
            return f"All participants have been notified for revision {rev}."
        part_list = ", ".join(participants)
        no_count = sum(1 for v in verdicts.values() if v.strip().startswith("NO"))
        required = "APPROVE" if no_count == 0 else ("REVISE" if no_count == 1 else "REJECT")
        return (
            "Notify exactly one participant now with the final decision for revision {}.\n"
            "Allowed receivers: choose exactly one of: {}\n"
            "Label: decision\n"
            "Payload must begin with APPROVE, REVISE, or REJECT. The decision MUST match the actual NO count "
            "(0 NO => APPROVE, 1 NO => REVISE, 2+ NO => REJECT). Include an optional short explanation and end with ' [revision={}]'.\n"
            "You must send one notification per participant until every participant (including yourself) is notified."
        ).format(rev, part_list, rev)

    if role == "DevOps":
        dec = _decision_for(rev)
        outcome = dec.get("outcome")
        if outcome is None:
            return f"No Merger decision to act on for revision {rev}."
        if "DevOps" not in dec.get("notified", set()):
            return f"Merger has not yet notified DevOps for revision {rev}."
        if outcome == "APPROVE":
            return (
                "Merger approved revision {}. Confirm deployment to the Merger now.\n"
                "Receiver: Merger\n"
                "Label: deployment_confirm\n"
                "Payload: must be 'DEPLOYED [revision={}]' (you may add a short note before the bracket)."
            ).format(rev, rev)
        elif outcome == "REJECT":
            return (
                "Merger rejected revision {}. Confirm withholding to the Merger now.\n"
                "Receiver: Merger\n"
                "Label: deployment_confirm\n"
                "Payload: must be 'WITHHELD [revision={}]' (you may add a short note before the bracket)."
            ).format(rev, rev)
        else:  # REVISE
            return f"Merger requested a revision for revision {rev}. DevOps must not act until a final decision."

    return "No coordinated action defined for your role at this time."
