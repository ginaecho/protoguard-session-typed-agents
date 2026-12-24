# SUBMIT
import json
import copy
from typing import Any, Dict, List

# Controller for React 18 migration choreography
# Exposes: initial_state, eligible_roles, evaluate, is_terminal, action_request

# Role names must match exactly:
ALL_ROLES = ["Commander", "Auditor", "DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian"]

# Map surgeon names to phases for re-invocation
ROLE_TO_PHASE = {
    "Auditor": "audit",
    "DepSurgeon": "deps",
    "ClassSurgeon": "class-surgery",
    "BatchingFixer": "batching",
    "TestGuardian": "tests",
    "Commander": "commander",
}

# Expected labels by role in the normal happy-path flows
EXPECTED_LABEL_FOR_ROLE = {
    "Auditor": "audit.report",
    "DepSurgeon": "deps.result",
    "ClassSurgeon": "class.result",
    "BatchingFixer": "batching.result",
    "TestGuardian": "tests.result",
    "Commander": "commander.order",
}


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Create initial JSON-serializable state.
    config keys: case_id, roles, scenario, branch_hint, max_messages
    Preserve the supplied unchanged_C1_skills (if present) verbatim in state.
    Start at the audit phase (audit must run first per business intent).
    """
    # Defensive copy of skills if provided in config
    skills = config.get("unchanged_C1_skills", {})

    state = {
        "case_id": config.get("case_id"),
        "phase": "audit",  # audit must always be the first active phase per intent
        "skills": skills,  # preserved unchanged skill texts (do not edit)
        "history": [],  # list of accepted messages (envelopes) in order
        "last_message": None,
        # Per-step records
        "audit": {"complete": False, "report": None},
        "deps": {"complete": False, "result": None},
        "class": {"complete": False, "result": None},
        "batching": {"complete": False, "result": None},
        "tests": {"complete": False, "result": None},
        # blocking info and attempts to avoid infinite loop
        "blocked_reason": None,
        "attempts": 0,
        "max_attempts": max(5, int(config.get("max_messages", 20) // 2 or 5)),
        # last actor diagnostic for rejected proposals
        "last_rejection": None,
        # optional scenario hint preserved
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return a list of distinct role names that are legally allowed to propose a message now.
    """
    phase = state.get("phase", "")
    eligible = []

    # Always allow Commander if system is blocked so they can make decisions.
    if phase == "blocked":
        return ["Commander"]

    # Map phases to exactly one responsible agent per the pipeline.
    if phase == "audit":
        return ["Auditor"]

    if phase == "deps":
        return ["DepSurgeon"]

    if phase == "class-surgery":
        return ["ClassSurgeon"]

    if phase == "batching":
        return ["BatchingFixer"]

    if phase == "tests":
        return ["TestGuardian"]

    if phase == "done":
        return []

    # Fallback allow Commander if unsure
    return ["Commander"]


def _accept_and_record(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Record accepted message in state's history and update last_message.
    Return new state object (copy).
    """
    new_state = copy.deepcopy(state)
    new_state["history"].append(message)
    new_state["last_message"] = message
    new_state["attempts"] = 0  # reset attempt counter on progress
    new_state["last_rejection"] = None
    return new_state


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and accept or reject a proposed message envelope:
    {sender, receiver, label, payload}
    On accept, return accepted: True and next_state; on reject, accepted: False and reason.
    """
    # Defensive copy of state
    st = copy.deepcopy(state)

    # Basic envelope validation
    required_fields = {"sender", "receiver", "label", "payload"}
    if not isinstance(message, dict) or not required_fields.issubset(set(message.keys())):
        return {"accepted": False, "reason": "Malformed envelope: missing fields", "state": state}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload_text = message["payload"]

    # Check known role
    if sender not in ALL_ROLES:
        return {"accepted": False, "reason": f"Unknown sender role: {sender}", "state": state}

    # Check sender eligibility now
    elig = eligible_roles(st)
    if sender not in elig:
        return {
            "accepted": False,
            "reason": f"Role '{sender}' is not eligible to send a message in phase '{st.get('phase')}'. Eligible: {elig}",
            "state": state,
        }

    # Check label matches expected for this role
    expected_label = EXPECTED_LABEL_FOR_ROLE.get(sender)
    if label != expected_label:
        return {
            "accepted": False,
            "reason": f"Unexpected label '{label}' from {sender}. Expected label: '{expected_label}'",
            "state": state,
        }

    # Try to parse payload as JSON. Our action_request instructs roles to send JSON payloads.
    parsed = None
    if isinstance(payload_text, (dict, list)):
        parsed = payload_text
    else:
        try:
            parsed = json.loads(payload_text)
        except Exception:
            parsed = None

    # Route per-role validation and transitions
    phase = st.get("phase")

    # AUDITOR sends audit.report
    if sender == "Auditor":
        # Expect JSON with at least "report_present": true and "issues" dictionary
        if not isinstance(parsed, dict) or not parsed.get("report_present"):
            return {
                "accepted": False,
                "reason": "Auditor payload must be JSON with 'report_present': true and 'issues' details.",
                "state": state,
            }
        # record audit details
        new_state = _accept_and_record(st, message)
        new_state["audit"]["complete"] = True
        new_state["audit"]["report"] = parsed
        new_state["phase"] = "deps"  # advance to dependency surgery
        new_state["blocked_reason"] = None
        return {"accepted": True, "reason": "Audit accepted; proceeding to dependency surgery.", "state": new_state}

    # DEPS surgeon sends deps.result
    if sender == "DepSurgeon":
        if not isinstance(parsed, dict) or "decision" not in parsed:
            return {
                "accepted": False,
                "reason": "DepSurgeon payload must be JSON with key 'decision' (GO or NO-GO) and details.",
                "state": state,
            }
        decision = parsed.get("decision")
        if decision not in ("GO", "NO-GO"):
            return {
                "accepted": False,
                "reason": "DepSurgeon 'decision' must be 'GO' or 'NO-GO'.",
                "state": state,
            }
        new_state = _accept_and_record(st, message)
        new_state["deps"]["complete"] = (decision == "GO")
        new_state["deps"]["result"] = parsed
        if decision == "GO":
            new_state["phase"] = "class-surgery"
            new_state["blocked_reason"] = None
            return {"accepted": True, "reason": "Dependencies GO. Proceed to class component surgery.", "state": new_state}
        else:
            # NO-GO: record blocking details and move to blocked so Commander can decide
            blocker = parsed.get("blocker", "unspecified")
            new_state["blocked_reason"] = {"by": "DepSurgeon", "detail": parsed}
            new_state["phase"] = "blocked"
            return {
                "accepted": True,
                "reason": f"Dependencies NO-GO recorded (blocker: {blocker}). Commander must decide next steps.",
                "state": new_state,
            }

    # CLASS SURGEON sends class.result
    if sender == "ClassSurgeon":
        if not isinstance(parsed, dict) or "status" not in parsed:
            return {
                "accepted": False,
                "reason": "ClassSurgeon payload must be JSON with 'status' (DONE or BLOCKED) and details.",
                "state": state,
            }
        status = parsed.get("status")
        if status not in ("DONE", "BLOCKED"):
            return {
                "accepted": False,
                "reason": "ClassSurgeon 'status' must be 'DONE' or 'BLOCKED'.",
                "state": state,
            }
        new_state = _accept_and_record(st, message)
        new_state["class"]["complete"] = (status == "DONE")
        new_state["class"]["result"] = parsed
        if status == "DONE":
            # proceed to batching
            new_state["phase"] = "batching"
            new_state["blocked_reason"] = None
            return {"accepted": True, "reason": "Class surgery done. Proceed to batching fixes.", "state": new_state}
        else:
            new_state["blocked_reason"] = {"by": "ClassSurgeon", "detail": parsed}
            new_state["phase"] = "blocked"
            return {
                "accepted": True,
                "reason": "Class surgeon reported BLOCKED. Commander must inspect and decide next steps.",
                "state": new_state,
            }

    # BATCHING fixes result
    if sender == "BatchingFixer":
        if not isinstance(parsed, dict) or "status" not in parsed:
            return {
                "accepted": False,
                "reason": "BatchingFixer payload must be JSON with 'status' (DONE or BLOCKED) and details.",
                "state": state,
            }
        status = parsed.get("status")
        if status not in ("DONE", "BLOCKED"):
            return {
                "accepted": False,
                "reason": "BatchingFixer 'status' must be 'DONE' or 'BLOCKED'.",
                "state": state,
            }
        new_state = _accept_and_record(st, message)
        new_state["batching"]["complete"] = (status == "DONE")
        new_state["batching"]["result"] = parsed
        if status == "DONE":
            new_state["phase"] = "tests"
            new_state["blocked_reason"] = None
            return {"accepted": True, "reason": "Batching fixes done. Proceed to test runs.", "state": new_state}
        else:
            new_state["blocked_reason"] = {"by": "BatchingFixer", "detail": parsed}
            new_state["phase"] = "blocked"
            return {
                "accepted": True,
                "reason": "BatchingFixer reported BLOCKED. Commander must decide next steps.",
                "state": new_state,
            }

    # TEST GUARDIAN sends tests.result
    if sender == "TestGuardian":
        if not isinstance(parsed, dict) or "result" not in parsed:
            return {
                "accepted": False,
                "reason": "TestGuardian payload must be JSON with 'result' (PASS or FAIL), 'fail_count', and 'responsible' fields.",
                "state": state,
            }
        result = parsed.get("result")
        if result not in ("PASS", "FAIL"):
            return {
                "accepted": False,
                "reason": "TestGuardian 'result' must be 'PASS' or 'FAIL'.",
                "state": state,
            }
        new_state = _accept_and_record(st, message)
        new_state["tests"]["result"] = parsed
        new_state["tests"]["complete"] = (result == "PASS")
        if result == "PASS":
            new_state["phase"] = "done"
            new_state["blocked_reason"] = None
            return {"accepted": True, "reason": "Tests PASS. Migration can be signed off.", "state": new_state}
        else:
            # FAIL -> parsed must include 'responsible' mapping to re-invoke surgeon
            responsible = parsed.get("responsible")
            if responsible not in ROLE_TO_PHASE:
                # If TestGuardian didn't identify responsible party, escalate to Commander
                new_state["blocked_reason"] = {"by": "TestGuardian", "detail": parsed}
                new_state["phase"] = "blocked"
                return {
                    "accepted": True,
                    "reason": "Tests FAIL but responsible actor not identified. Commander must triage.",
                    "state": new_state,
                }
            # increment attempt counter - if too many, escalate to blocked
            new_state["attempts"] = st.get("attempts", 0) + 1
            if new_state["attempts"] > new_state.get("max_attempts", 10):
                new_state["phase"] = "blocked"
                new_state["blocked_reason"] = {
                    "by": "TestGuardian",
                    "detail": parsed,
                    "note": "Too many re-test attempts; escalated to Commander.",
                }
                return {
                    "accepted": True,
                    "reason": "Tests FAIL repeatedly; too many attempts. Escalating to Commander.",
                    "state": new_state,
                }
            # Otherwise, re-invoke responsible surgeon by setting phase accordingly
            target_phase = ROLE_TO_PHASE.get(responsible)
            if not target_phase:
                new_state["phase"] = "blocked"
                new_state["blocked_reason"] = {"by": "TestGuardian", "detail": parsed}
                return {
                    "accepted": True,
                    "reason": "Tests FAIL and responsible mapping invalid; Commander must triage.",
                    "state": new_state,
                }
            # Reset that surgeon's completion so they can re-run (fan-in reset)
            if responsible == "ClassSurgeon":
                new_state["class"] = {"complete": False, "result": None}
            if responsible == "BatchingFixer":
                new_state["batching"] = {"complete": False, "result": None}
            if responsible == "DepSurgeon":
                new_state["deps"] = {"complete": False, "result": None}
            # Set phase to responsible's phase
            new_state["phase"] = target_phase
            new_state["blocked_reason"] = {
                "by": "TestGuardian",
                "detail": parsed,
                "note": f"Re-invoking {responsible} to address failing tests.",
            }
            return {
                "accepted": True,
                "reason": f"Tests FAIL. Re-invoking {responsible} (phase {target_phase}).",
                "state": new_state,
            }

    # COMMANDER messages: used for decisions and re-invoke orders
    if sender == "Commander":
        # Expect payload JSON with action: 'reinvoke' or 'proceed' or 'abort'
        if not isinstance(parsed, dict) or "action" not in parsed:
            return {
                "accepted": False,
                "reason": "Commander payload must be JSON with 'action' (reinvoke|proceed|abort) and details.",
                "state": state,
            }
        action = parsed.get("action")
        if action == "reinvoke":
            target = parsed.get("target")
            if target not in ROLE_TO_PHASE:
                return {
                    "accepted": False,
                    "reason": f"Commander 'reinvoke' target must be one of known roles. Got: {target}",
                    "state": state,
                }
            target_phase = ROLE_TO_PHASE[target]
            new_state = _accept_and_record(st, message)
            # Clear that role's prior result and re-open phase
            if target == "ClassSurgeon":
                new_state["class"] = {"complete": False, "result": None}
            elif target == "BatchingFixer":
                new_state["batching"] = {"complete": False, "result": None}
            elif target == "DepSurgeon":
                new_state["deps"] = {"complete": False, "result": None}
            elif target == "Auditor":
                new_state["audit"] = {"complete": False, "report": None}
            elif target == "TestGuardian":
                new_state["tests"] = {"complete": False, "result": None}
            new_state["phase"] = target_phase
            new_state["blocked_reason"] = None
            return {"accepted": True, "reason": f"Commander re-invoked {target}.", "state": new_state}
        elif action == "proceed":
            # Commander forces a phase forward if safe. Provide simple guard: if we're blocked, allow commander to move to next logical phase if provided.
            next_phase = parsed.get("to_phase")
            if not next_phase:
                return {
                    "accepted": False,
                    "reason": "Commander 'proceed' must include 'to_phase'.",
                    "state": state,
                }
            # Validate next_phase is a legal phase
            legal_phases = {"audit", "deps", "class-surgery", "batching", "tests", "done"}
            if next_phase not in legal_phases:
                return {
                    "accepted": False,
                    "reason": f"Commander 'to_phase' must be one of {sorted(legal_phases)}.",
                    "state": state,
                }
            new_state = _accept_and_record(st, message)
            new_state["phase"] = next_phase
            new_state["blocked_reason"] = None
            return {"accepted": True, "reason": f"Commander moved phase to {next_phase}.", "state": new_state}
        elif action == "abort":
            new_state = _accept_and_record(st, message)
            new_state["phase"] = "blocked"
            new_state["blocked_reason"] = {"by": "Commander", "detail": parsed.get("reason", "aborted by commander")}
            return {"accepted": True, "reason": "Commander aborted the migration; system blocked.", "state": new_state}
        else:
            return {
                "accepted": False,
                "reason": "Commander 'action' must be one of 'reinvoke', 'proceed', or 'abort'.",
                "state": state,
            }

    # By default reject unknown role handling
    return {"accepted": False, "reason": f"No handler for sender role: {sender}", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    complete is True only after all obligations for an allowed terminal branch finish.
    Return {"complete": bool, "outcome": str}
    """
    phase = state.get("phase")
    if phase == "done":
        # Verify final checks: tests complete and passed
        tests = state.get("tests", {})
        if tests.get("complete") and tests.get("result", {}).get("result") == "PASS":
            return {"complete": True, "outcome": "success"}
        else:
            # If phase is done but tests not recorded as PASS, treat as incomplete
            return {"complete": False, "outcome": "incomplete"}
    # Deadlock detection: if blocked and attempts exceeded
    if phase == "blocked":
        # Commander can always act, so not terminal unless attempts exceeded
        attempts = state.get("attempts", 0)
        if attempts > state.get("max_attempts", 5):
            return {"complete": True, "outcome": "deadlock"}
        return {"complete": False, "outcome": "blocked"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide the exact receiver(s) and label(s) that evaluate will accept from this role now,
    and the business content the payload must carry.
    This string is shown to the selected role as the team's coordination request.
    """
    phase = state.get("phase", "")
    # Generic guard: role must be eligible
    elig = eligible_roles(state)
    if role not in elig:
        return f"You are not eligible to act now. Eligible roles: {elig}"

    # Provide role-specific action requests describing exact label and JSON schema
    if role == "Auditor":
        return (
            "Send a message to Commander with label 'audit.report' and payload JSON. Required keys:\n"
            "- report_present: true\n"
            "- issues: an object summarizing counts, e.g. { 'unsafe_lifecycles': N, 'batching_vulns': N, 'enzyme_files': N, ... }\n"
            "- file: path to saved audit report (e.g. '.github/react18-audit.md')\n"
            "Example payload: {\"report_present\": true, \"issues\": {\"unsafe_lifecycles\": 12}, \"file\": \".github/react18-audit.md\"}\n"
            "Do not modify files — this is an audit-only report."
        )

    if role == "DepSurgeon":
        return (
            "Send a message to Commander with label 'deps.result' and payload JSON. Required keys:\n"
            "- decision: 'GO' or 'NO-GO'\n"
            "- reactVersion: exact installed version string if GO (e.g. '18.3.1')\n"
            "- details: textual evidence or npm output\n"
            "- blocker (optional, required if NO-GO): one of ['enzyme','peer-errors','router_v5','other']\n"
            "Example GO payload: {\"decision\":\"GO\",\"reactVersion\":\"18.3.1\",\"details\":\"npm ls OK\"}\n"
            "Example NO-GO payload: {\"decision\":\"NO-GO\",\"blocker\":\"enzyme\",\"details\":\"enzyme present in devDependencies\"}"
        )

    if role == "ClassSurgeon":
        return (
            "Send a message to Commander with label 'class.result' and payload JSON. Required keys:\n"
            "- status: 'DONE' or 'BLOCKED'\n"
            "- files_changed: integer count\n"
            "- deprecated_counts: object e.g. { 'componentWillMount': 0, 'componentWillReceiveProps': 0, ... }\n"
            "- details: textual summary\n"
            "If BLOCKED, include 'blocker' describing why (e.g. complex legacy context mapping)."
        )

    if role == "BatchingFixer":
        return (
            "Send a message to Commander with label 'batching.result' and payload JSON. Required keys:\n"
            "- status: 'DONE' or 'BLOCKED'\n"
            "- flushSync_insertions: integer\n"
            "- refactored_count: integer\n"
            "- remaining_concerns: list of short strings (may be empty)\n"
            "- details: textual summary\n"
            "If BLOCKED, include 'blocker' describing why."
        )

    if role == "TestGuardian":
        return (
            "Send a message to Commander with label 'tests.result' and payload JSON. Required keys:\n"
            "- result: 'PASS' or 'FAIL'\n"
            "- fail_count: integer\n            - logs: short textual test output or path to logs\n"
            "- responsible: if FAIL, indicate which role should be re-invoked to fix (one of: 'ClassSurgeon','BatchingFixer','DepSurgeon','TestGuardian').\n"
            "Example PASS: {\"result\":\"PASS\",\"fail_count\":0,\"logs\":\"All tests green\"}\n"
            "Example FAIL: {\"result\":\"FAIL\",\"fail_count\":12,\"logs\":\"See npm test output...\",\"responsible\":\"BatchingFixer\"}"
        )

    if role == "Commander":
        return (
            "You are the orchestrator. Send a message to the system with label 'commander.order' and payload JSON. "
            "Use one of these actions:\n"
            "- {\"action\":\"reinvoke\",\"target\":\"<RoleName>\"}  // re-invoke a surgeon (ClassSurgeon, BatchingFixer, DepSurgeon, Auditor, TestGuardian)\n"
            "- {\"action\":\"proceed\",\"to_phase\":\"<phase>\"}  // forcefully move to a phase (audit|deps|class-surgery|batching|tests|done)\n"
            "- {\"action\":\"abort\",\"reason\":\"explain why\"}  // abort the migration and block\n"
            "Use 'reinvoke' when tests failed and you want a specific specialist to run again. Use 'proceed' only when you (Commander) accept the risk."
        )

    # Default fallback
    return "No action requested for your role at this time."
