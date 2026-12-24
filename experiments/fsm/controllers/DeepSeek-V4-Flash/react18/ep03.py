# SUBMIT
import json
import copy
from typing import Any, List, Dict

def initial_state(config: dict) -> dict:
    """Initialize the React 18 migration controller state."""
    return {
        "phase": "init",
        "audit_complete": False,
        "deps_complete": False,
        "class_surgery_complete": False,
        "batching_complete": False,
        "tests_complete": False,
        "build_succeeded": False,
        "deprecation_warnings_cleared": False,
        "done": False,
        "outcome": "in_progress",
        "test_retry_count": 0,
        "max_test_retries": 3,
        "dep_go_received": False,
        "enzyme_blocked": False,
        "final_validation_count": 0
    }

def eligible_roles(state: dict) -> List[str]:
    """Determine which roles may legally send a message now."""
    if state.get("done") or state.get("enzyme_blocked"):
        return []
    
    phase = state.get("phase", "init")
    
    if phase == "init":
        return ["Commander"]
    
    if phase == "audit":
        if not state.get("audit_complete"):
            return ["Commander", "Auditor"]
        return ["Commander"]
    
    if phase == "deps":
        if not state.get("deps_complete"):
            return ["Commander", "DepSurgeon"]
        return ["Commander"]
    
    if phase == "class-surgery":
        if not state.get("class_surgery_complete"):
            return ["Commander", "ClassSurgeon"]
        return ["Commander"]
    
    if phase == "batching":
        if not state.get("batching_complete"):
            return ["Commander", "BatchingFixer"]
        return ["Commander"]
    
    if phase == "tests":
        return ["Commander", "TestGuardian"]
    
    if phase == "final-validation":
        return ["Commander"]
    
    return []

def evaluate(state: dict, message: dict) -> dict:
    """Accept or reject a proposed message, returning updated state if accepted."""
    sender = message.get("sender", "")
    label = message.get("label", "")
    payload = message.get("payload", "")
    
    if sender not in eligible_roles(state):
        return {
            "accepted": False,
            "reason": f"{sender} is not eligible now. Eligible: {eligible_roles(state)}",
            "state": state
        }
    
    st = copy.deepcopy(state)
    
    # ============ COMMANDER ============
    if sender == "Commander":
        if label == "begin_migration":
            if st["phase"] != "init":
                return {"accepted": False, "reason": "Migration already started", "state": state}
            st["phase"] = "audit"
            return {"accepted": True, "reason": "Starting audit phase", "state": st}
        
        elif label == "advance_to_deps":
            if st["phase"] != "audit" or not st["audit_complete"]:
                return {"accepted": False, "reason": "Audit must complete first", "state": state}
            st["phase"] = "deps"
            return {"accepted": True, "reason": "Advancing to deps phase", "state": st}
        
        elif label == "advance_to_class_surgery":
            if st["phase"] != "deps" or not st["deps_complete"]:
                return {"accepted": False, "reason": "Deps must complete first", "state": state}
            st["phase"] = "class-surgery"
            return {"accepted": True, "reason": "Advancing to class surgery", "state": st}
        
        elif label == "advance_to_batching":
            if st["phase"] != "class-surgery" or not st["class_surgery_complete"]:
                return {"accepted": False, "reason": "Class surgery must complete first", "state": state}
            st["phase"] = "batching"
            return {"accepted": True, "reason": "Advancing to batching", "state": st}
        
        elif label == "advance_to_tests":
            if st["phase"] != "batching" or not st["batching_complete"]:
                return {"accepted": False, "reason": "Batching must complete first", "state": state}
            st["phase"] = "tests"
            st["test_retry_count"] = 0
            return {"accepted": True, "reason": "Advancing to tests", "state": st}
        
        elif label == "reinvoke_class_surgeon":
            if st["phase"] not in ("tests", "final-validation"):
                return {"accepted": False, "reason": "Can only reinvoke from tests or final validation", "state": state}
            st["phase"] = "class-surgery"
            st["class_surgery_complete"] = False
            return {"accepted": True, "reason": "Reinvoking ClassSurgeon", "state": st}
        
        elif label == "reinvoke_batching_fixer":
            if st["phase"] not in ("tests", "final-validation"):
                return {"accepted": False, "reason": "Can only reinvoke from tests or final validation", "state": state}
            st["phase"] = "batching"
            st["batching_complete"] = False
            return {"accepted": True, "reason": "Reinvoking BatchingFixer", "state": st}
        
        elif label == "reinvoke_dep_surgeon":
            if st["phase"] not in ("tests", "final-validation"):
                return {"accepted": False, "reason": "Can only reinvoke from tests or final validation", "state": state}
            st["phase"] = "deps"
            st["deps_complete"] = False
            return {"accepted": True, "reason": "Reinvoking DepSurgeon", "state": st}
        
        elif label == "begin_final_validation":
            if st["phase"] != "tests" or not st["tests_complete"]:
                return {"accepted": False, "reason": "Tests must pass first", "state": state}
            st["phase"] = "final-validation"
            return {"accepted": True, "reason": "Beginning final validation", "state": st}
        
        elif label == "final_validation_success":
            if st["phase"] != "final-validation":
                return {"accepted": False, "reason": "Not in final validation", "state": state}
            st["done"] = True
            st["outcome"] = "success"
            st["phase"] = "done"
            return {"accepted": True, "reason": "Migration complete: build, tests, zero deprecations", "state": st}
        
        elif label == "final_validation_failed_deprecations":
            if st["phase"] != "final-validation":
                return {"accepted": False, "reason": "Not in final validation", "state": state}
            st["phase"] = "class-surgery"
            st["class_surgery_complete"] = False
            st["tests_complete"] = False
            return {"accepted": True, "reason": "Deprecation warnings remain, reinvoking ClassSurgeon", "state": st}
        
        elif label == "final_validation_failed_build":
            if st["phase"] != "final-validation":
                return {"accepted": False, "reason": "Not in final validation", "state": state}
            st["phase"] = "tests"
            st["tests_complete"] = False
            return {"accepted": True, "reason": "Build failed, returning to tests", "state": st}
        
        elif label == "abort_migration":
            st["done"] = True
            st["outcome"] = "failed"
            st["phase"] = "done"
            return {"accepted": True, "reason": f"Migration aborted", "state": st}
        
        else:
            return {"accepted": False, "reason": f"Unknown label: {label}", "state": state}
    
    # ============ AUDITOR ============
    elif sender == "Auditor":
        if st["phase"] != "audit" or st["audit_complete"]:
            return {"accepted": False, "reason": "Auditor not eligible now", "state": state}
        if label == "audit_complete":
            st["audit_complete"] = True
            return {"accepted": True, "reason": "Audit complete", "state": st}
        return {"accepted": False, "reason": f"Unknown label: {label}", "state": state}
    
    # ============ DEP SURGEON ============
    elif sender == "DepSurgeon":
        if st["phase"] != "deps" or st["deps_complete"]:
            return {"accepted": False, "reason": "DepSurgeon not eligible now", "state": state}
        if label == "go":
            st["deps_complete"] = True
            return {"accepted": True, "reason": "Deps upgrade GO", "state": st}
        elif label == "nogo":
            st["enzyme_blocked"] = "enzyme" in (payload or "").lower()
            if st["enzyme_blocked"]:
                st["done"] = True
                st["outcome"] = "blocked_enzyme"
                st["phase"] = "done"
                return {"accepted": True, "reason": "Blocked by Enzyme", "state": st}
            return {"accepted": True, "reason": f"Blocked: {payload}", "state": st}
        return {"accepted": False, "reason": f"Unknown label: {label}", "state": state}
    
    # ============ CLASS SURGEON ============
    elif sender == "ClassSurgeon":
        if st["phase"] != "class-surgery":
            return {"accepted": False, "reason": "ClassSurgeon not eligible now", "state": state}
        if label == "class_surgery_complete":
            st["class_surgery_complete"] = True
            return {"accepted": True, "reason": "Class surgery complete", "state": st}
        return {"accepted": False, "reason": f"Unknown label: {label}", "state": state}
    
    # ============ BATCHING FIXER ============
    elif sender == "BatchingFixer":
        if st["phase"] != "batching":
            return {"accepted": False, "reason": "BatchingFixer not eligible now", "state": state}
        if label == "batching_complete":
            st["batching_complete"] = True
            return {"accepted": True, "reason": "Batching fixes complete", "state": st}
        return {"accepted": False, "reason": f"Unknown label: {label}", "state": state}
    
    # ============ TEST GUARDIAN ============
    elif sender == "TestGuardian":
        if st["phase"] != "tests":
            return {"accepted": False, "reason": "TestGuardian not eligible now", "state": state}
        if label == "tests_passing":
            st["tests_complete"] = True
            return {"accepted": True, "reason": "All tests passing", "state": st}
        elif label == "tests_failing":
            st["tests_complete"] = False
            st["test_retry_count"] = st.get("test_retry_count", 0) + 1
            if st["test_retry_count"] >= st["max_test_retries"]:
                st["done"] = True
                st["outcome"] = "failed"
                st["phase"] = "done"
                return {"accepted": True, "reason": "Max retries exceeded, migration failed", "state": st}
            return {"accepted": True, "reason": "Tests failing, retry needed", "state": st}
        return {"accepted": False, "reason": f"Unknown label: {label}", "state": state}
    
    return {"accepted": False, "reason": f"Unknown sender: {sender}", "state": state}

def is_terminal(state: dict) -> dict:
    """Check if the migration workflow has completed."""
    if state.get("done"):
        return {"complete": True, "outcome": state.get("outcome", "in_progress")}
    if state.get("enzyme_blocked"):
        return {"complete": True, "outcome": "blocked_enzyme"}
    return {"complete": False, "outcome": "in_progress"}

def action_request(state: dict, role: str) -> str:
    """Provide coordination guidance to the selected role."""
    if role == "Commander":
        if state["phase"] == "init":
            return 'Send "begin_migration" to start the React 18 migration pipeline.'
        elif state["phase"] == "audit" and not state["audit_complete"]:
            return 'Instruct the Auditor to run the codebase scan. Await "audit_complete" from Auditor.'
        elif state["phase"] == "audit" and state["audit_complete"]:
            return 'Send "advance_to_deps" to proceed to dependency upgrade.'
        elif state["phase"] == "deps" and not state["deps_complete"]:
            return 'Instruct DepSurgeon to upgrade to React 18.3.1. Await "go" or "nogo".'
        elif state["phase"] == "deps" and state["deps_complete"]:
            return 'Send "advance_to_class_surgery".'
        elif state["phase"] == "class-surgery" and not state["class_surgery_complete"]:
            return 'Instruct ClassSurgeon to migrate all deprecated lifecycle methods, legacy context, string refs, findDOMNode, and ReactDOM.render. Await "class_surgery_complete".'
        elif state["phase"] == "class-surgery" and state["class_surgery_complete"]:
            return 'Send "advance_to_batching".'
        elif state["phase"] == "batching" and not state["batching_complete"]:
            return 'Instruct BatchingFixer to fix automatic batching regressions. Await "batching_complete".'
        elif state["phase"] == "batching" and state["batching_complete"]:
            return 'Send "advance_to_tests".'
        elif state["phase"] == "tests":
            if not state.get("tests_complete"):
                return 'Instruct TestGuardian to fix and run the full test suite. Await "tests_passing" or "tests_failing". If tests fail, you may send "reinvoke_class_surgeon", "reinvoke_batching_fixer", or "reinvoke_dep_surgeon" to loop back.'
            else:
                return 'Tests pass. Send "begin_final_validation" to run build and deprecation check.'
        elif state["phase"] == "final-validation":
            return 'Run the final validation (build, tests, deprecation warnings). Send "final_validation_success" if clean, "final_validation_failed_deprecations" if warnings remain, or "final_validation_failed_build" if build fails.'
        return "Phase: {}".format(state["phase"])
    
    elif role == "Auditor":
        return 'Run the full codebase scan. Send "audit_complete" when done.'
    elif role == "DepSurgeon":
        return 'Upgrade deps exactly to react@18.3.1, react-dom@18.3.1, RTL v14+. Send "go" on success or "nogo" with reason if blocked.'
    elif role == "ClassSurgeon":
        return 'Migrate all deprecated class component patterns. Send "class_surgery_complete" when done.'
    elif role == "BatchingFixer":
        return 'Fix all automatic batching regressions. Send "batching_complete" when done.'
    elif role == "TestGuardian":
        return 'Run and fix the test suite. Send "tests_passing" if zero failures, "tests_failing" otherwise.'
    
    return f"Role {role} should wait for the appropriate phase."
