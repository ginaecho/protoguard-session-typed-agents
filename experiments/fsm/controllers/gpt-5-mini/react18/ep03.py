# SUBMIT
import json
import copy
from typing import Any, Dict, List

# React18 Migration Coordination Controller
# Provides initial_state, eligible_roles, evaluate, is_terminal, action_request
# Uses only allowed standard-library imports.

ROLE_LIST = ["Commander", "Auditor", "DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian"]

PHASE_ROLE_MAP = {
    "audit": "Auditor",
    "deps": "DepSurgeon",
    "class-surgery": "ClassSurgeon",
    "batching": "BatchingFixer",
    "tests": "TestGuardian",
    "done": "Commander",
}

# Helpers ---------------------------------------------------------------------


def _safe_load_json(payload: str):
    try:
        return True, json.loads(payload), ""
    except Exception as e:
        return False, None, f"payload not valid JSON: {e}"


def _reject(accepted: bool, reason: str, state: Dict[str, Any]):
    return {"accepted": accepted, "reason": reason, "state": state}


def _accept(state: Dict[str, Any], reason: str):
    return {"accepted": True, "reason": reason, "state": state}


def _append_history(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    st = copy.deepcopy(state)
    # Use a simple monotonic tick counter as a lightweight timestamp surrogate
    st.setdefault("tick", 0)
    st["tick"] += 1
    st.setdefault("history", []).append(
        {
            "tick": st["tick"],
            "sender": message.get("sender"),
            "receiver": message.get("receiver"),
            "label": message.get("label"),
            "payload": message.get("payload"),
        }
    )
    st["lastRun"] = f"tick:{st['tick']}"
    return st


# Controller API -------------------------------------------------------------


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Initialize coordinator state from config.
    Preserve unchanged_C1_skills text in state['skills'] exactly as provided.
    Start in 'audit' phase to enforce the audit-first rule from the intent.
    """
    skills = config.get("unchanged_C1_skills", {}) or {}
    state = {
        "case_id": config.get("case_id", "react18_migration"),
        "phase": "audit",
        "reactVersion": None,
        "auditComplete": False,
        "depsComplete": False,
        "classSurgeryComplete": False,
        "batchingComplete": False,
        "testsComplete": False,
        "consoleWarnings": 0,
        "testFailures": None,
        "lastRun": None,
        "skills": skills,  # preserve the supplied skills text unmodified
        "history": [],
        "notes": [],
        "pending": {},  # structure: {"awaiting": [role names]}
        "rework_counts": {r: 0 for r in ROLE_LIST},
        "reports": {
            "audit": None,
            "deps": None,
            "class_surgery": None,
            "batching": None,
            "tests": None,
        },
        "blocked": {"enzyme": False},
        # simple monotonic tick for ordering/history
        "tick": 0,
        "skills_meta": {"role_count": len(config.get("roles", ROLE_LIST)), "loaded_at_tick": 0},
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Returns which declared roles can propose a message now.
    Commander is always eligible. The specialist responsible for the active phase
    is eligible only when the prior gates are satisfied (as encoded in state flags).
    Also include any roles explicitly recorded in state['pending']['awaiting'].
    """
    roles = set()
    roles.add("Commander")
    phase = state.get("phase", "audit")

    if phase == "audit":
        roles.add("Auditor")
    elif phase == "deps":
        if state.get("auditComplete", False):
            roles.add("DepSurgeon")
    elif phase == "class-surgery":
        # allow class surgery if deps complete OR reactVersion already indicates 18.3.x
        if state.get("depsComplete", False) or (isinstance(state.get("reactVersion"), str) and state["reactVersion"].startswith("18.3")):
            roles.add("ClassSurgeon")
    elif phase == "batching":
        if state.get("classSurgeryComplete", False):
            roles.add("BatchingFixer")
    elif phase == "tests":
        if state.get("batchingComplete", False):
            roles.add("TestGuardian")
    elif phase == "done":
        roles.add("Commander")

    # include any awaiting pending roles
    awaiting = state.get("pending", {}).get("awaiting", [])
    if isinstance(awaiting, list):
        for r in awaiting:
            roles.add(r)

    # Intersect with declared skill names (preserve exact case)
    declared = list(state.get("skills", {}).keys()) if isinstance(state.get("skills"), dict) and state.get("skills") else ROLE_LIST
    result = [r for r in roles if r in declared]
    # deterministic ordering: Commander first, then alphabetical
    result_sorted = sorted(result, key=lambda x: (0 if x == "Commander" else 1, x))
    return result_sorted


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and accept/reject a proposed message. Only apply state changes on acceptance.
    Message must be an envelope: {sender, receiver, label, payload}, payload JSON text.
    """
    s = copy.deepcopy(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload_text = message.get("payload", "")

    # Basic checks
    if sender not in ROLE_LIST:
        return _reject(False, f"Unknown sender role: {sender}", state)
    if not isinstance(receiver, str) or not receiver:
        return _reject(False, "Missing or malformed receiver", state)

    valid_labels = {
        "Commander": {"run_audit", "run_deps", "run_class_surgery", "run_batching", "run_tests", "note", "signoff"},
        "Auditor": {"audit_report"},
        "DepSurgeon": {"deps_result"},
        "ClassSurgeon": {"class_surgery_result"},
        "BatchingFixer": {"batching_result"},
        "TestGuardian": {"test_result"},
    }
    if label not in valid_labels.get(sender, set()):
        return _reject(False, f"Label '{label}' not allowed from sender {sender}", state)

    ok, payload, err = _safe_load_json(payload_text if isinstance(payload_text, str) else json.dumps(payload_text))
    if not ok:
        return _reject(False, f"Expected JSON payload. {err}", state)

    # Commander actions: run requests, notes, signoff
    if sender == "Commander":
        if label.startswith("run_"):
            # map run label to target role
            mapping = {
                "run_audit": "Auditor",
                "run_deps": "DepSurgeon",
                "run_class_surgery": "ClassSurgeon",
                "run_batching": "BatchingFixer",
                "run_tests": "TestGuardian",
            }
            target = mapping.get(label)
            if not target:
                return _reject(False, f"Unknown run label: {label}", state)
            if receiver != target:
                return _reject(False, f"Commander must send {label} to {target}. Got receiver: {receiver}", state)
            s.setdefault("pending", {}).setdefault("awaiting", [])
            if target not in s["pending"]["awaiting"]:
                s["pending"]["awaiting"].append(target)
            s = _append_history(s, message)
            s.setdefault("notes", []).append({"actor": "Commander", "note": payload.get("note", f"Requested {label}"), "tick": s["tick"]})
            return _accept(s, f"Run request recorded for {target}")
        if label == "note":
            s = _append_history(s, message)
            s.setdefault("notes", []).append({"actor": "Commander", "note": payload.get("note", ""), "tick": s["tick"]})
            return _accept(s, "Commander note recorded")
        if label == "signoff":
            if not s.get("testsComplete", False):
                return _reject(False, "Cannot sign off before tests complete and pass", state)
            s = _append_history(s, message)
            s["phase"] = "done"
            s.setdefault("notes", []).append({"actor": "Commander", "note": "Final signoff", "tick": s["tick"]})
            return _accept(s, "Signoff accepted; migration marked done")
        return _reject(False, f"Commander label '{label}' not implemented", state)

    # All specialist messages MUST be to Commander
    if receiver != "Commander":
        return _reject(False, f"Specialist messages must be addressed to 'Commander'. Got receiver: {receiver}", state)

    # Auditor -> audit_report
    if sender == "Auditor" and label == "audit_report":
        required_keys = {"auditComplete", "enzymeFound", "totalFiles"}
        if not required_keys.issubset(set(payload.keys())):
            return _reject(False, f"Audit report missing required keys. Required: {sorted(required_keys)}", state)
        if not isinstance(payload["auditComplete"], bool):
            return _reject(False, "auditComplete must be boolean", state)
        if not isinstance(payload["enzymeFound"], bool):
            return _reject(False, "enzymeFound must be boolean", state)
        s = _append_history(s, message)
        s["auditComplete"] = payload["auditComplete"]
        s["reports"]["audit"] = payload
        s["blocked"]["enzyme"] = payload.get("enzymeFound", False) or s["blocked"].get("enzyme", False)
        if payload.get("reactVersion"):
            s["reactVersion"] = payload.get("reactVersion")
        # remove Auditor from pending if present
        awaiting = s.get("pending", {}).get("awaiting", [])
        if "Auditor" in awaiting:
            awaiting.remove("Auditor")
        # Advance phase rules: audit must precede deps; if react already 18.3.x, allow skipping deps
        if s["auditComplete"]:
            rv = payload.get("reactVersion") or ""
            if isinstance(rv, str) and rv.startswith("18.3"):
                s["depsComplete"] = True
                s["phase"] = "class-surgery"
                s.setdefault("notes", []).append({"actor": "system", "note": "Audit detected react@18.3.x -> skipping deps phase", "tick": s["tick"]})
            else:
                s["phase"] = "deps"
        return _accept(s, "Audit accepted and recorded")

    # DepSurgeon -> deps_result
    if sender == "DepSurgeon" and label == "deps_result":
        if not s.get("auditComplete", False):
            return _reject(False, "Audit must complete before performing dependency surgery", state)
        if "result" not in payload:
            return _reject(False, "deps_result payload must include 'result' field", state)
        res = str(payload["result"]).upper()
        if res not in ("GO", "NO-GO"):
            return _reject(False, "deps_result.result must be 'GO' or 'NO-GO'", state)
        s = _append_history(s, message)
        s["reports"]["deps"] = payload
        awaiting = s.get("pending", {}).get("awaiting", [])
        if "DepSurgeon" in awaiting:
            awaiting.remove("DepSurgeon")
        enzyme_flag = bool(payload.get("enzymeFound", False))
        s["blocked"]["enzyme"] = enzyme_flag or s["blocked"].get("enzyme", False)
        if res == "GO":
            peer_errors = int(payload.get("peerErrors", 0) or 0)
            if peer_errors != 0:
                s.setdefault("notes", []).append({"actor": "DepSurgeon", "note": f"GO reported but peerErrors={peer_errors}", "tick": s["tick"]})
                s["depsComplete"] = False
                s["phase"] = "deps"
                return _accept(s, f"deps_result accepted: GO but unresolved peerErrors={peer_errors}")
            if payload.get("reactVersion"):
                s["reactVersion"] = payload.get("reactVersion")
            s["depsComplete"] = True
            s["phase"] = "class-surgery"
            s.setdefault("notes", []).append({"actor": "DepSurgeon", "note": "Dependencies upgraded and verified", "tick": s["tick"]})
            return _accept(s, "Dependencies upgraded and verified; moving to class-surgery")
        else:
            s["depsComplete"] = False
            s.setdefault("notes", []).append({"actor": "DepSurgeon", "note": f"NO-GO: {payload.get('notes', '')}", "tick": s["tick"]})
            if enzyme_flag:
                s.setdefault("notes", []).append({"actor": "system", "note": "Enzyme detected - blocker for React 18 upgrade", "tick": s["tick"]})
            return _accept(s, "Deps NO-GO recorded; waiting for resolution")

    # ClassSurgeon -> class_surgery_result
    if sender == "ClassSurgeon" and label == "class_surgery_result":
        if not (s.get("depsComplete", False) or (isinstance(s.get("reactVersion"), str) and s["reactVersion"].startswith("18.3"))):
            return _reject(False, "Dependency surgery must complete (or react is already 18.3.x) before class surgery", state)
        if "success" not in payload or "deprecated_remaining" not in payload:
            return _reject(False, "class_surgery_result must include 'success' and 'deprecated_remaining' fields", state)
        if not isinstance(payload["success"], bool):
            return _reject(False, "class_surgery_result.success must be boolean", state)
        if not isinstance(payload["deprecated_remaining"], int):
            return _reject(False, "class_surgery_result.deprecated_remaining must be integer", state)
        s = _append_history(s, message)
        s["reports"]["class_surgery"] = payload
        awaiting = s.get("pending", {}).get("awaiting", [])
        if "ClassSurgeon" in awaiting:
            awaiting.remove("ClassSurgeon")
        if payload["success"] and payload["deprecated_remaining"] == 0:
            s["classSurgeryComplete"] = True
            s["phase"] = "batching"
            s.setdefault("notes", []).append({"actor": "ClassSurgeon", "note": f"Class surgery complete, files_changed={payload.get('files_changed',0)}", "tick": s["tick"]})
            return _accept(s, "Class surgery completed and verified; moving to batching")
        else:
            s["classSurgeryComplete"] = False
            s.setdefault("notes", []).append({"actor": "ClassSurgeon", "note": f"Partial class surgery: deprecated_remaining={payload['deprecated_remaining']}", "tick": s["tick"]})
            return _accept(s, f"Class surgery recorded; {payload['deprecated_remaining']} deprecated patterns remain")

    # BatchingFixer -> batching_result
    if sender == "BatchingFixer" and label == "batching_result":
        if not s.get("classSurgeryComplete", False):
            return _reject(False, "Class surgery must complete before batching fixes", state)
        if "success" not in payload or "remaining_vulnerabilities" not in payload:
            return _reject(False, "batching_result must include 'success' and 'remaining_vulnerabilities'", state)
        if not isinstance(payload["success"], bool):
            return _reject(False, "batching_result.success must be boolean", state)
        if not isinstance(payload["remaining_vulnerabilities"], int):
            return _reject(False, "batching_result.remaining_vulnerabilities must be integer", state)
        s = _append_history(s, message)
        s["reports"]["batching"] = payload
        awaiting = s.get("pending", {}).get("awaiting", [])
        if "BatchingFixer" in awaiting:
            awaiting.remove("BatchingFixer")
        if payload["success"] and payload["remaining_vulnerabilities"] == 0:
            s["batchingComplete"] = True
            s["phase"] = "tests"
            s.setdefault("notes", []).append({"actor": "BatchingFixer", "note": f"Batching fixes complete, flushSyncInsertions={payload.get('flushSyncInsertions',0)}", "tick": s["tick"]})
            return _accept(s, "Batching fixes applied; moving to tests")
        else:
            s["batchingComplete"] = False
            s.setdefault("notes", []).append({"actor": "BatchingFixer", "note": f"Remaining batching vulnerabilities: {payload['remaining_vulnerabilities']}", "tick": s["tick"]})
            return _accept(s, f"Batching recorded; remaining vulnerabilities: {payload['remaining_vulnerabilities']}")

    # TestGuardian -> test_result
    if sender == "TestGuardian" and label == "test_result":
        if not s.get("batchingComplete", False):
            return _reject(False, "Batching fixes should complete before final test verification", state)
        if "tests_passed" not in payload or "failures" not in payload:
            return _reject(False, "test_result must include 'tests_passed' and 'failures' fields", state)
        if not isinstance(payload["tests_passed"], bool):
            return _reject(False, "test_result.tests_passed must be boolean", state)
        if not isinstance(payload["failures"], int):
            return _reject(False, "test_result.failures must be integer", state)
        s = _append_history(s, message)
        s["reports"]["tests"] = payload
        awaiting = s.get("pending", {}).get("awaiting", [])
        if "TestGuardian" in awaiting:
            awaiting.remove("TestGuardian")
        tests_passed = payload["tests_passed"]
        failures = int(payload["failures"])
        s["testFailures"] = failures
        if tests_passed and failures == 0:
            s["testsComplete"] = True
            s["phase"] = "done"
            s.setdefault("notes", []).append({"actor": "TestGuardian", "note": "All tests passing", "tick": s["tick"]})
            return _accept(s, "Tests green; migration complete")
        else:
            # tests failing - prefer to indicate a responsible rework role
            rework_role = payload.get("reworkRole")
            if rework_role:
                if rework_role not in ROLE_LIST:
                    return _reject(False, f"reworkRole '{rework_role}' is not a known role", state)
                role_to_phase = {
                    "ClassSurgeon": "class-surgery",
                    "BatchingFixer": "batching",
                    "DepSurgeon": "deps",
                    "Auditor": "audit",
                }
                target_phase = role_to_phase.get(rework_role, "class-surgery")
                # reset appropriate completion flags
                if rework_role == "ClassSurgeon":
                    s["classSurgeryComplete"] = False
                if rework_role == "BatchingFixer":
                    s["batchingComplete"] = False
                if rework_role == "DepSurgeon":
                    s["depsComplete"] = False
                s["rework_counts"][rework_role] = s["rework_counts"].get(rework_role, 0) + 1
                s["phase"] = target_phase
                s.setdefault("notes", []).append({"actor": "TestGuardian", "note": f"Tests failed: {failures}. Rework requested: {rework_role}", "tick": s["tick"]})
                return _accept(s, f"Tests failed recorded; rework requested from {rework_role}")
            else:
                s.setdefault("notes", []).append({"actor": "TestGuardian", "note": f"Tests failed: {failures}. No reworkRole specified", "tick": s["tick"]})
                s["testsComplete"] = False
                return _accept(s, f"Tests failed recorded ({failures} failures); awaiting clarification or rework request")

    return _reject(False, "Unhandled message type or invalid state transition", state)


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Terminal only when testsComplete True, phase == 'done', and zero test failures.
    """
    complete = False
    outcome = "incomplete"
    if state.get("phase") == "done" and state.get("testsComplete", False):
        failures = state.get("testFailures")
        if failures is None or failures == 0:
            complete = True
            outcome = "success"
        else:
            complete = False
            outcome = f"tests_failed:{failures}"
    return {"complete": complete, "outcome": outcome}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Communicate to the selected role exactly which receiver/label/payload fields are accepted now.
    The role sees this text and must produce a JSON payload matching the required fields.
    """
    phase = state.get("phase", "audit")
    if role not in ROLE_LIST:
        return f"You are not a recognized role for this case. Known roles: {', '.join(ROLE_LIST)}."

    def fmt(receiver: str, label: str, required_fields: List[tuple]):
        lines = []
        lines.append(f"Send to: {receiver}")
        lines.append(f"Label: {label}")
        lines.append("Payload: JSON text. Required fields and types:")
        for k, t in required_fields:
            lines.append(f"- {k}: {t}")
        # provide an example payload skeleton
        example = {}
        for k, t in required_fields:
            if "bool" in t:
                example[k] = False
            elif "int" in t:
                example[k] = 0
            else:
                example[k] = f"<{t}>"
        lines.append("Example JSON payload:")
        lines.append(json.dumps(example))
        return "\n".join(lines)

    if role == "Commander":
        if phase == "audit":
            return "You are Commander. Request the Auditor to run a full audit.\n\n" + fmt("Auditor", "run_audit", [("request", "string"), ("note", "string optional")]) + "\n\nAwait Auditor 'audit_report'."
        if phase == "deps":
            return "You are Commander. Request DepSurgeon to perform dependency surgery now.\n\n" + fmt("DepSurgeon", "run_deps", [("request", "string"), ("note", "string optional")]) + "\n\nDo not run deps until auditComplete is true."
        if phase == "class-surgery":
            return "You are Commander. Request ClassSurgeon to start class-component migrations.\n\n" + fmt("ClassSurgeon", "run_class_surgery", [("request", "string"), ("note", "string optional")])
        if phase == "batching":
            return "You are Commander. Request BatchingFixer to perform automatic batching fixes.\n\n" + fmt("BatchingFixer", "run_batching", [("request", "string"), ("note", "string optional")])
        if phase == "tests":
            return "You are Commander. Request TestGuardian to run tests and fix failures until all tests pass.\n\n" + fmt("TestGuardian", "run_tests", [("request", "string"), ("note", "string optional")])
        if phase == "done":
            return "You are Commander. Migration reached 'done'. To finalize, send label 'signoff' to yourself with payload {\"note\": \"final approval\"}.\n\n" + fmt("Commander", "signoff", [("note", "string")])
        return "Unknown phase; no action requested."

    if role == "Auditor":
        return "You are the Auditor. Produce the audit report and send it to Commander as JSON.\n\n" + fmt(
            "Commander",
            "audit_report",
            [
                ("auditComplete", "bool"),
                ("enzymeFound", "bool"),
                ("totalFiles", "int"),
                ("unsafeLifecycle", "int"),
                ("batching", "int"),
                ("legacyContext", "int"),
                ("stringRefs", "int"),
                ("findDOMNode", "int"),
                ("reactDOMrender", "int"),
                ("reactVersion", "string or null"),
                ("notes", "string optional"),
            ],
        ) + "\n\nAlso produce the human-readable .github/react18-audit.md as required by the skill (but send structured JSON here)."

    if role == "DepSurgeon":
        return "You are the Dependency Surgeon. Attempt to pin to react@18.3.1 and resolve peer deps. Send results to Commander.\n\n" + fmt(
            "Commander",
            "deps_result",
            [
                ("result", "string 'GO' or 'NO-GO'"),
                ("reactVersion", "string e.g. '18.3.1' or null"),
                ("peerErrors", "int"),
                ("enzymeFound", "bool"),
                ("notes", "string optional"),
            ],
        ) + "\n\nIf Enzyme is detected, return NO-GO with enzymeFound=true."

    if role == "ClassSurgeon":
        return "You are the Class Surgeon. Migrate unsafe lifecycles, legacy context, string refs, findDOMNode, and ReactDOM.render -> createRoot. Do not modify tests. Report to Commander:\n\n" + fmt(
            "Commander",
            "class_surgery_result",
            [
                ("success", "bool"),
                ("files_changed", "int"),
                ("deprecated_remaining", "int"),
                ("notes", "string optional"),
            ],
        ) + "\n\ndeprecated_remaining must be 0 to advance."

    if role == "BatchingFixer":
        return "You are the Batching Fixer. Identify and remediate automatic batching vulnerabilities. Send structured result to Commander:\n\n" + fmt(
            "Commander",
            "batching_result",
            [
                ("success", "bool"),
                ("flushSyncInsertions", "int"),
                ("remaining_vulnerabilities", "int"),
                ("notes", "string optional"),
            ],
        ) + "\n\nRecord impacted tests/files so TestGuardian can retest."

    if role == "TestGuardian":
        return "You are the Test Guardian. Run and fix tests for React 18 until zero failures. Send result to Commander:\n\n" + fmt(
            "Commander",
            "test_result",
            [
                ("tests_passed", "bool"),
                ("failures", "int"),
                ("reworkRole", "string optional (ClassSurgeon|BatchingFixer|DepSurgeon)"),
                ("notes", "string optional"),
            ],
        ) + "\n\nIf tests fail due to code, set reworkRole to the responsible surgeon."

    return "No action request configured for your role at this time."
