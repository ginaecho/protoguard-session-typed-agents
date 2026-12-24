# SUBMIT
import json
import copy
from typing import Any, Dict, List

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "phase": "audit",
        "audit_complete": False,
        "deps_complete": False,
        "class_surgery_complete": False,
        "batching_complete": False,
        "tests_complete": False,
        "migration_complete": False,
        "test_run_count": 0,
        "regression_loop_active": False
    }

def eligible_roles(state: Dict[str, Any]) -> List[str]:
    phase = state["phase"]
    eligible = []
    if phase == "audit":
        if not state["audit_complete"]:
            eligible.append("Auditor")
        eligible.append("Commander")
    elif phase == "deps":
        if not state["deps_complete"] and state["audit_complete"]:
            eligible.append("DepSurgeon")
        eligible.append("Commander")
    elif phase == "class-surgery":
        if not state["class_surgery_complete"] and state["deps_complete"]:
            eligible.append("ClassSurgeon")
        eligible.append("Commander")
    elif phase == "batching":
        if not state["batching_complete"] and state["class_surgery_complete"]:
            eligible.append("BatchingFixer")
        eligible.append("Commander")
    elif phase == "tests":
        if not state["tests_complete"] and state["batching_complete"]:
            eligible.append("TestGuardian")
        eligible.append("Commander")
    elif phase == "done":
        if not state["migration_complete"]:
            eligible.append("Commander")
    return eligible

def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    sender = message["sender"]
    label = message["label"]
    payload = message.get("payload", "")
    phase = state["phase"]
    new_state = copy.deepcopy(state)

    # Basic validation
    allowed_roles = {"Commander", "Auditor", "DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian"}
    if sender not in allowed_roles:
        return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}
    if sender not in eligible_roles(state):
        return {"accepted": False, "reason": f"Role {sender} not eligible in phase {phase}", "state": state}

    # Auditor
    if sender == "Auditor":
        if phase != "audit":
            return {"accepted": False, "reason": "Not audit phase", "state": state}
        if label == "audit_report":
            new_state["audit_complete"] = True
            new_state["phase"] = "deps"
            return {"accepted": True, "reason": "Audit complete", "state": new_state}
        return {"accepted": False, "reason": "Expected label 'audit_report'", "state": state}

    # DepSurgeon
    if sender == "DepSurgeon":
        if phase not in ("deps",):
            return {"accepted": False, "reason": "Not deps phase", "state": state}
        if not state["audit_complete"]:
            return {"accepted": False, "reason": "Audit must complete first", "state": state}
        if label == "dep_complete":
            if "go" in payload.lower() or "completed" in payload.lower():
                new_state["deps_complete"] = True
                new_state["phase"] = "class-surgery"
                return {"accepted": True, "reason": "Deps complete", "state": new_state}
            return {"accepted": True, "reason": "Deps not yet go", "state": new_state}
        return {"accepted": False, "reason": "Expected label 'dep_complete'", "state": state}

    # ClassSurgeon
    if sender == "ClassSurgeon":
        if phase not in ("class-surgery",):
            return {"accepted": False, "reason": "Not class-surgery phase", "state": state}
        if not state["deps_complete"]:
            return {"accepted": False, "reason": "Deps must complete first", "state": state}
        if label == "class_complete":
            if "zero" in payload.lower() or "complete" in payload.lower():
                new_state["class_surgery_complete"] = True
                new_state["phase"] = "batching"
                return {"accepted": True, "reason": "Class surgery complete", "state": new_state}
            return {"accepted": True, "reason": "Class surgery in progress", "state": new_state}
        return {"accepted": False, "reason": "Expected label 'class_complete'", "state": state}

    # BatchingFixer
    if sender == "BatchingFixer":
        if phase not in ("batching",):
            return {"accepted": False, "reason": "Not batching phase", "state": state}
        if not state["class_surgery_complete"]:
            return {"accepted": False, "reason": "Class surgery must complete first", "state": state}
        if label == "batching_complete":
            if "complete" in payload.lower() or "done" in payload.lower():
                new_state["batching_complete"] = True
                new_state["phase"] = "tests"
                return {"accepted": True, "reason": "Batching complete", "state": new_state}
            return {"accepted": True, "reason": "Batching in progress", "state": new_state}
        return {"accepted": False, "reason": "Expected label 'batching_complete'", "state": state}

    # TestGuardian
    if sender == "TestGuardian":
        if phase not in ("tests",):
            return {"accepted": False, "reason": "Not tests phase", "state": state}
        if not state["batching_complete"]:
            return {"accepted": False, "reason": "Batching must complete first", "state": state}
        if label in ("test_result", "tests_pass"):
            if "0 failure" in payload.lower() or "pass" in payload.lower():
                new_state["tests_complete"] = True
                new_state["phase"] = "done"
                return {"accepted": True, "reason": "Tests pass", "state": new_state}
            new_state["test_run_count"] += 1
            return {"accepted": True, "reason": "Tests failing, continuing", "state": new_state}
        return {"accepted": False, "reason": "Expected label 'test_result' or 'tests_pass'", "state": state}

    # Commander
    if sender == "Commander":
        if label == "verify_and_signoff":
            if phase == "done" and state["tests_complete"]:
                new_state["migration_complete"] = True
                return {"accepted": True, "reason": "Migration signed off", "state": new_state}
            return {"accepted": False, "reason": "Cannot sign off before all phases pass", "state": state}
        if label == "reinvoke_class_surgeon":
            if phase == "done" and state["tests_complete"]:
                new_state["regression_loop_active"] = True
                new_state["phase"] = "class-surgery"
                new_state["class_surgery_complete"] = False
                new_state["batching_complete"] = False
                new_state["tests_complete"] = False
                return {"accepted": True, "reason": "Re-invoking class surgeon", "state": new_state}
            return {"accepted": False, "reason": "Cannot re-invoke class surgeon now", "state": state}
        if label == "reinvoke_test_guardian":
            if phase == "done":
                new_state["phase"] = "tests"
                new_state["tests_complete"] = False
                return {"accepted": True, "reason": "Re-invoking test guardian", "state": new_state}
            return {"accepted": False, "reason": "Cannot re-invoke test guardian now", "state": state}
        # Commander status/start messages always accepted
        if label in ("start_migration", "check_status"):
            return {"accepted": True, "reason": f"Commander action in phase {phase}", "state": new_state}

    return {"accepted": False, "reason": f"No rule for {sender}/{label}", "state": state}

def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    if state["migration_complete"]:
        return {"complete": True, "outcome": "success"}
    return {"complete": False, "outcome": "in_progress"}

def action_request(state: Dict[str, Any], role: str) -> str:
    phase = state["phase"]
    if role == "Auditor":
        return "Send to Commander with label 'audit_report'. Payload must confirm codebase audit complete with issue counts by category and report saved to .github/react18-audit.md."
    elif role == "DepSurgeon":
        return "Send to Commander with label 'dep_complete'. Payload must state GO (react@18.3.1 confirmed, 0 peer errors) or NO-GO with blocker reason."
    elif role == "ClassSurgeon":
        return "Send to Commander with label 'class_complete'. Payload must confirm all unsafe lifecycle methods, legacy context, string refs, findDOMNode, ReactDOM.render migrated. Report zero deprecated patterns remaining."
    elif role == "BatchingFixer":
        return "Send to Commander with label 'batching_complete'. Payload must confirm all async setState chains reviewed, flushSync added where needed, no runtime state-order bugs."
    elif role == "TestGuardian":
        return "Send to Commander with label 'test_result'. Payload must contain final test output showing pass/fail count. Include '0 failures' when all pass."
    elif role == "Commander":
        if phase != "done":
            return "You may send 'start_migration' or 'check_status' to coordinate. Wait for phase completion before signoff."
        if not state["tests_complete"]:
            return "Send 'check_status' to monitor test progress."
        return "Run 'npm run build' and 'npm test' then send 'verify_and_signoff' to complete migration. If deprecation warnings remain, send 'reinvoke_class_surgeon' with the warning details."
