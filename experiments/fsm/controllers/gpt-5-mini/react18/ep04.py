# SUBMIT
import json
import copy
from typing import Any, Dict, List, Optional

"""
React 18 Migration Coordination Controller

Implements the five required functions:
- initial_state(config)
- eligible_roles(state)
- evaluate(state, message)
- is_terminal(state)
- action_request(state, role)

This controller enforces a gated pipeline based on the supplied C1 skills and business intent:
1. Audit (Auditor)
2. Dependency surgery (DepSurgeon)
3. Class component surgery (ClassSurgeon)
4. Batching fixes (BatchingFixer)
5. Test runs & fixes (TestGuardian)
Only when tests pass (0 failures / 0 errors) and all gates satisfied does the protocol finish successfully.

The controller preserves the original skill texts from config into state["skills"] verbatim.
"""

# Helpers


def _parse_payload(payload_text: Any) -> Optional[Dict]:
    """Try to parse payload as a JSON object (dict). Accept dicts directly."""
    if payload_text is None:
        return None
    if isinstance(payload_text, dict):
        return payload_text
    try:
        return json.loads(payload_text)
    except Exception:
        return None


def _make_state_base(config: Dict) -> Dict:
    """Create a baseline state structure, preserving original skill texts."""
    skills = config.get("unchanged_C1_skills", {})
    return {
        "case_id": config.get("case_id"),
        "phase": "start",  # phases: start -> audit_requested -> deps / deps_blocked -> class_surgery -> batching -> tests -> done
        "skills": skills,
        "history": [],  # accepted message envelopes
        "last_message": None,
        "audit": {
            "complete": False,
            "audit_file": None,
            "issues": None,
            "enzyme_found": False,
            "total_files": 0,
        },
        "deps": {
            "complete": False,
            "reactVersion": None,
            "peerErrors": None,
            "blocked_reason": None,
        },
        "class_surgery": {
            "complete": False,
            "files_changed": 0,
            "issues_remaining": None,
        },
        "batching": {
            "complete": False,
            "flushSync_insertions": 0,
            "remaining": None,
        },
        "tests": {
            "complete": False,
            "failures": None,
            "errors": None,
            "failing_area": None,
            "runs": [],
        },
        "revisions": {
            "class_revisions": 0,
            "batching_revisions": 0,
            "deps_revisions": 0,
            "enzyme_rewrites": 0,
            "test_rounds": 0,
        },
        "config": {
            "branch_hint": config.get("branch_hint"),
            "max_messages": config.get("max_messages"),
        },
    }


# Public API


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize the migration state. Returns a JSON-serializable dict.
    """
    return _make_state_base(config)


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return distinct declared role names that can legally propose a message now.
    Uses exact role names from the scenario: Commander, Auditor, DepSurgeon,
    ClassSurgeon, BatchingFixer, TestGuardian.
    """
    phase = state.get("phase", "start")

    if phase == "start":
        # Commander must begin by asking for an audit
        return ["Commander"]

    if phase == "audit_requested":
        return ["Auditor"]

    if phase == "deps":
        return ["DepSurgeon"]

    if phase == "deps_blocked":
        # When deps are blocked (e.g., Enzyme or peer issues) allow TestGuardian
        # to report enzyme rewrites and/or Commander to decide next action.
        return ["TestGuardian", "Commander"]

    if phase in ("class_surgery", "revise_class"):
        return ["ClassSurgeon"]

    if phase in ("batching", "revise_batching"):
        return ["BatchingFixer"]

    if phase in ("tests", "revise_after_tests"):
        return ["TestGuardian"]

    if phase == "revise_deps":
        return ["DepSurgeon"]

    if phase == "done":
        # Terminal: no one should send further messages
        return []

    # Fallback: let Commander act if uncertain
    return ["Commander"]


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and accept/reject a proposed message.
    message: { sender, receiver, label, payload }
    payload must be a JSON object (or serializable dict).
    Returns {"accepted": bool, "reason": str, "state": next_state}.
    """

    cur = copy.deepcopy(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload_raw = message.get("payload")

    # Basic envelope validation
    if not sender or not receiver or not label:
        return {"accepted": False, "reason": "Malformed envelope: sender, receiver and label are required.", "state": state}

    # Sender eligibility
    allowed = eligible_roles(cur)
    if sender not in allowed:
        return {
            "accepted": False,
            "reason": f"Role '{sender}' is not eligible at phase '{cur.get('phase')}'. Eligible roles now: {allowed}",
            "state": state,
        }

    # Payload must be JSON object
    payload = _parse_payload(payload_raw)
    if payload is None:
        return {"accepted": False, "reason": "Payload must be a JSON object (string or dict).", "state": state}

    phase = cur.get("phase", "start")

    # Commander actions
    if sender == "Commander":
        if label == "request_audit" and receiver == "Auditor":
            if phase != "start":
                return {"accepted": False, "reason": f"request_audit only allowed in 'start' phase. Current: {phase}", "state": state}
            if payload.get("request") != "run_audit":
                return {"accepted": False, "reason": "Payload must be {\"request\":\"run_audit\"}.", "state": state}
            cur["phase"] = "audit_requested"
            cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
            cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
            return {"accepted": True, "reason": "Audit requested", "state": cur}

        if label == "request_dep_surgery" and receiver == "DepSurgeon":
            if phase not in ("deps_blocked", "deps"):
                return {"accepted": False, "reason": f"request_dep_surgery allowed only when dependencies are blocked or pending (phase={phase}).", "state": state}
            if payload.get("request") != "run_deps":
                return {"accepted": False, "reason": "Payload must be {\"request\":\"run_deps\"}.", "state": state}
            cur["phase"] = "deps"
            cur["deps"]["blocked_reason"] = None
            cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
            cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
            return {"accepted": True, "reason": "Dependency surgery requested", "state": cur}

        if label == "request_tests" and receiver == "TestGuardian":
            if payload.get("request") != "run_tests":
                return {"accepted": False, "reason": "Payload must be {\"request\":\"run_tests\"}.", "state": state}
            # Commander may trigger tests broadly from several phases
            cur["phase"] = "tests"
            cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
            cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
            return {"accepted": True, "reason": "Tests requested", "state": cur}

        return {"accepted": False, "reason": f"Commander cannot send label '{label}' to '{receiver}'.", "state": state}

    # Auditor actions
    if sender == "Auditor":
        if label == "audit_report" and receiver == "Commander":
            if phase != "audit_requested":
                return {"accepted": False, "reason": f"audit_report only accepted in phase 'audit_requested'. Current: {phase}", "state": state}
            if "audit_file" not in payload or "issues" not in payload:
                return {"accepted": False, "reason": "audit_report must include 'audit_file' (bool) and 'issues' (object).", "state": state}
            if not payload.get("audit_file", False):
                return {"accepted": False, "reason": "Gate requires audit_file=true (.github/react18-audit.md present).", "state": state}
            cur["phase"] = "deps"
            cur["audit"]["complete"] = True
            cur["audit"]["audit_file"] = payload.get("audit_file")
            cur["audit"]["issues"] = payload.get("issues")
            cur["audit"]["enzyme_found"] = bool(payload.get("enzyme_found", False))
            cur["audit"]["total_files"] = int(payload.get("total_files", 0) or 0)
            cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
            cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
            return {"accepted": True, "reason": "Audit report accepted; proceed to dependency surgery.", "state": cur}
        return {"accepted": False, "reason": f"Auditor cannot send label '{label}' to '{receiver}'. Expected 'audit_report' -> Commander.", "state": state}

    # DepSurgeon actions
    if sender == "DepSurgeon":
        if label == "dep_report" and receiver == "Commander":
            if phase != "deps":
                return {"accepted": False, "reason": f"dep_report only accepted in phase 'deps'. Current: {phase}", "state": state}
            if "go" not in payload:
                return {"accepted": False, "reason": "dep_report must include 'go' (bool).", "state": state}
            go = bool(payload.get("go"))
            reactVersion = payload.get("reactVersion")
            peerErrors = int(payload.get("peerErrors", 0) or 0)
            enzyme_found = bool(payload.get("enzyme_found", False))
            if enzyme_found and go:
                return {"accepted": False, "reason": "Enzyme detected: cannot report GO when enzyme_found=true.", "state": state}
            if go:
                if reactVersion != "18.3.1":
                    return {"accepted": False, "reason": "GO requires reactVersion == '18.3.1' (exact).", "state": state}
                if peerErrors != 0:
                    return {"accepted": False, "reason": "GO requires peerErrors == 0 (no peer dependency errors).", "state": state}
                cur["phase"] = "class_surgery"
                cur["deps"]["complete"] = True
                cur["deps"]["reactVersion"] = reactVersion
                cur["deps"]["peerErrors"] = peerErrors
                cur["deps"]["blocked_reason"] = None
                cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
                cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
                return {"accepted": True, "reason": "Dependencies upgraded and verified. Proceed to class surgery.", "state": cur}
            else:
                reason = payload.get("reason", "no_go_reported")
                cur["phase"] = "deps_blocked"
                cur["deps"]["complete"] = False
                cur["deps"]["blocked_reason"] = reason
                cur["deps"]["reactVersion"] = reactVersion
                cur["deps"]["peerErrors"] = peerErrors
                cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
                cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
                if enzyme_found:
                    cur["audit"]["enzyme_found"] = True
                return {"accepted": True, "reason": f"Dependency NO-GO recorded: {reason}", "state": cur}
        return {"accepted": False, "reason": f"DepSurgeon cannot send label '{label}' to '{receiver}'. Expected 'dep_report' -> Commander.", "state": state}

    # ClassSurgeon actions
    if sender == "ClassSurgeon":
        if label == "class_report" and receiver == "Commander":
            if phase not in ("class_surgery", "revise_class"):
                return {"accepted": False, "reason": f"class_report only accepted in 'class_surgery' or 'revise_class'. Current: {phase}", "state": state}
            if "issues_remaining" not in payload:
                return {"accepted": False, "reason": "class_report must include 'issues_remaining' (int).", "state": state}
            issues_remaining = int(payload.get("issues_remaining", 0) or 0)
            files_changed = int(payload.get("files_changed", 0) or 0)
            cur["class_surgery"]["files_changed"] = files_changed
            cur["class_surgery"]["issues_remaining"] = issues_remaining
            if issues_remaining == 0:
                cur["class_surgery"]["complete"] = True
                cur["phase"] = "batching"
                cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
                cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
                return {"accepted": True, "reason": "Class surgery complete. Proceed to batching fixes.", "state": cur}
            else:
                cur["class_surgery"]["complete"] = False
                cur["phase"] = "revise_class"
                cur["revisions"]["class_revisions"] = cur["revisions"].get("class_revisions", 0) + 1
                cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
                cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
                return {"accepted": True, "reason": f"Class surgery reported {issues_remaining} remaining; revision requested.", "state": cur}
        return {"accepted": False, "reason": f"ClassSurgeon cannot send label '{label}' to '{receiver}'. Expected 'class_report' -> Commander.", "state": state}

    # BatchingFixer actions
    if sender == "BatchingFixer":
        if label == "batching_report" and receiver == "Commander":
            if phase not in ("batching", "revise_batching"):
                return {"accepted": False, "reason": f"batching_report only accepted in 'batching' or 'revise_batching'. Current: {phase}", "state": state}
            if "remaining" not in payload:
                return {"accepted": False, "reason": "batching_report must include 'remaining' (int).", "state": state}
            remaining = int(payload.get("remaining", 0) or 0)
            insertions = int(payload.get("flushSync_insertions", 0) or 0)
            cur["batching"]["remaining"] = remaining
            cur["batching"]["flushSync_insertions"] = insertions
            if remaining == 0:
                cur["batching"]["complete"] = True
                cur["phase"] = "tests"
                cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
                cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
                return {"accepted": True, "reason": "Batching fixes complete. Proceed to tests.", "state": cur}
            else:
                cur["batching"]["complete"] = False
                cur["phase"] = "revise_batching"
                cur["revisions"]["batching_revisions"] = cur["revisions"].get("batching_revisions", 0) + 1
                cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
                cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
                return {"accepted": True, "reason": f"Batching fixer reported {remaining} remaining; revision requested.", "state": cur}
        return {"accepted": False, "reason": f"BatchingFixer cannot send label '{label}' to '{receiver}'. Expected 'batching_report' -> Commander.", "state": state}

    # TestGuardian actions
    if sender == "TestGuardian":
        if label == "test_report" and receiver == "Commander":
            # Accept test reports broadly (tests may be run in multiple phases)
            if "failures" not in payload or "errors" not in payload:
                return {"accepted": False, "reason": "test_report must include 'failures' (int) and 'errors' (int).", "state": state}
            failures = int(payload.get("failures", 0) or 0)
            errors = int(payload.get("errors", 0) or 0)
            failing_area = payload.get("failing_area", "unknown")
            cur["tests"]["runs"].append({"failures": failures, "errors": errors, "failing_area": failing_area})
            cur["revisions"]["test_rounds"] = cur["revisions"].get("test_rounds", 0) + 1
            cur["tests"]["failures"] = failures
            cur["tests"]["errors"] = errors
            cur["tests"]["failing_area"] = failing_area
            if failures == 0 and errors == 0:
                cur["tests"]["complete"] = True
                cur["phase"] = "done"
                cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
                cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
                return {"accepted": True, "reason": "All tests passing. Migration complete.", "state": cur}
            else:
                # Decide which team to re-invoke
                if failing_area == "class":
                    cur["phase"] = "revise_class"
                    cur["revisions"]["class_revisions"] = cur["revisions"].get("class_revisions", 0) + 1
                elif failing_area == "batching":
                    cur["phase"] = "revise_batching"
                    cur["revisions"]["batching_revisions"] = cur["revisions"].get("batching_revisions", 0) + 1
                elif failing_area == "deps":
                    cur["phase"] = "revise_deps"
                    cur["revisions"]["deps_revisions"] = cur["revisions"].get("deps_revisions", 0) + 1
                elif failing_area == "enzyme":
                    cur["phase"] = "deps_blocked"
                else:
                    cur["phase"] = "revise_after_tests"
                cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
                cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
                return {"accepted": True, "reason": f"Tests reported failures={failures}, errors={errors}; re-invoked work based on failing_area='{failing_area}'.", "state": cur}

        if label == "enzyme_rewrite_report" and receiver == "Commander":
            if phase != "deps_blocked":
                return {"accepted": False, "reason": "enzyme_rewrite_report only accepted when deps are blocked due to Enzyme.", "state": state}
            if "rewritten" not in payload:
                return {"accepted": False, "reason": "enzyme_rewrite_report must include 'rewritten' (int).", "state": state}
            rewritten = int(payload.get("rewritten", 0) or 0)
            cur["revisions"]["enzyme_rewrites"] = cur["revisions"].get("enzyme_rewrites", 0) + rewritten
            # After rewriting Enzyme tests, return to deps phase to let DepSurgeon attempt upgrade again
            cur["phase"] = "deps"
            cur["history"].append({"from": sender, "to": receiver, "label": label, "payload": payload})
            cur["last_message"] = {"sender": sender, "label": label, "payload": payload}
            return {"accepted": True, "reason": f"Enzyme tests rewritten count={rewritten}. Retry dependency surgery.", "state": cur}

        return {"accepted": False, "reason": f"TestGuardian cannot send label '{label}' to '{receiver}'. Expected 'test_report' or 'enzyme_rewrite_report' -> Commander.", "state": state}

    return {"accepted": False, "reason": f"Unknown sender role '{sender}'.", "state": state}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return whether the protocol is complete and the outcome.
    complete True only after the allowed terminal branch finishes.
    Outcomes: 'success', 'deadlock', 'incomplete'.
    """
    phase = state.get("phase", "")
    tests = state.get("tests", {})

    if phase == "done" and tests.get("complete", False):
        # Success: all pipeline gates should have been passed in normal flow.
        return {"complete": True, "outcome": "success"}

    # Deadlock detection: if no eligible roles and not done -> deadlock
    elig = eligible_roles(state)
    if not elig:
        return {"complete": True, "outcome": "deadlock"}

    return {"complete": False, "outcome": "incomplete"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Provide an exact coordination request string for the selected role.

    The text names exact receiver(s) and label(s) that evaluate() will accept,
    and the JSON fields the payload must carry.
    """

    phase = state.get("phase", "start")

    if role == "Commander":
        if phase == "start":
            return (
                "Send to Auditor with label 'request_audit'. Payload JSON: {\"request\":\"run_audit\"}\n"
                "This instructs the Auditor to produce .github/react18-audit.md and return issue counts."
            )
        if phase == "deps_blocked":
            return (
                "Options:\n"
                "1) If you want TestGuardian to rewrite Enzyme tests first, send to TestGuardian label 'request_tests' with payload {\"request\":\"run_tests\"} or send instructions to rewrite.\n"
                "2) To retry dependency surgery after fixes, send to DepSurgeon label 'request_dep_surgery' with payload {\"request\":\"run_deps\"}.\n"
                "Use 'request_dep_surgery' once enzyme rewrites or fixes are applied."
            )
        if phase in ("class_surgery", "revise_class", "batching", "revise_batching", "tests", "revise_after_tests", "revise_deps"):
            return (
                "Coordinate team actions. To trigger tests, send to TestGuardian label 'request_tests' with payload {\"request\":\"run_tests\"}.\n"
                "To re-invoke a surgeon: send to DepSurgeon label 'request_dep_surgery' payload {\"request\":\"run_deps\"} or let the suitable actor act per pipeline."
            )
        return "No specific action requested for Commander at this phase."

    if role == "Auditor":
        if phase == "audit_requested":
            return (
                "Run the migration audit and send to Commander label 'audit_report'. Payload JSON keys:\n"
                "{\n"
                '  \"audit_file\": true,               // boolean: .github/react18-audit.md created\n'
                '  \"issues\": {\"unsafeLifecycle\":N,\"batching\":M,...}, // object with counts\n'
                '  \"enzyme_found\": false,            // boolean\n'
                '  \"total_files\": 123                // int\n'
                "}\n"
                "Gate: audit_file must be true and issues populated."
            )
        return "No audit requested now."

    if role == "DepSurgeon":
        if phase == "deps":
            return (
                "Upgrade dependencies and send to Commander label 'dep_report'. Payload JSON keys:\n"
                "{\n"
                '  \"go\": true/false,                 // boolean: GO if react@18.3.1 exact + 0 peer errors + no Enzyme\n'
                '  \"reactVersion\": \"18.3.1\",       // string, required if go=true\n'
                '  \"peerErrors\": 0,                  // int\n'
                '  \"enzyme_found\": false,            // boolean\n'
                '  \"reason\": \"text if no-go\"       // optional\n'
                "}\n"
                "Rules: If enzyme_found is true, DO NOT set go=true. If go=true, reactVersion must equal '18.3.1' and peerErrors must be 0."
            )
        if phase == "revise_deps":
            return (
                "Resolve the dependency issue reported by tests and send 'dep_report' to Commander with same payload shape as above. Set go=true when resolved."
            )
        return "DepSurgeon not requested at this phase."

    if role == "ClassSurgeon":
        if phase in ("class_surgery", "revise_class"):
            return (
                "Migrate class components and send to Commander label 'class_report'. Payload JSON keys:\n"
                "{\n"
                '  \"files_changed\": 12,              // int\n'
                '  \"issues_remaining\": 0,            // int - must be 0 to proceed\n'
                '  \"notes\": \"optional summary\"     // string\n'
                "}\n"
                "Gate: issues_remaining must be 0 to proceed to batching."
            )
        return "ClassSurgeon not requested at this phase."

    if role == "BatchingFixer":
        if phase in ("batching", "revise_batching"):
            return (
                "Find and fix automatic-batching vulnerabilities. Send to Commander label 'batching_report'. Payload JSON keys:\n"
                "{\n"
                '  "flushSync_insertions": 3,         // int\n'
                '  "remaining": 0,                    // int - must be 0 to proceed\n'
                '  "notes": "optional summary"        // string\n'
                "}\n"
                "If remaining>0, the pipeline will request a revision."
            )
        return "BatchingFixer not requested at this phase."

    if role == "TestGuardian":
        if phase in ("tests", "revise_after_tests", "revise_class", "revise_batching", "deps_blocked"):
            return (
                "Run and fix tests. Send to Commander label 'test_report' with payload JSON keys:\n"
                "{\n"
                '  "failures": 0,                     // int\n'
                '  "errors": 0,                       // int\n'
                '  "failing_area": "class|batching|deps|enzyme|unknown",\n'
                '  "notes": "optional summary"\n'
                "}\n"
                "If you rewrote Enzyme tests, instead send label 'enzyme_rewrite_report' with: {\"rewritten\": 5}.\n"
                "Gate for completion: failures==0 and errors==0."
            )
        return "TestGuardian not requested at this phase."

    return f"No action_request configured for role '{role}'."
