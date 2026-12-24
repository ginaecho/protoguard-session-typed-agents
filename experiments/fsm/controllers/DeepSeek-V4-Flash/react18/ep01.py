# SUBMIT
import json
from typing import Any, Dict, List, Optional, Tuple
from copy import deepcopy

def initial_state(config: Dict[str, Any]) -> Any:
    return {
        "phase": "audit",
        "audit_complete": False,
        "audit_task_issued": False,
        "deps_complete": False,
        "deps_task_issued": False,
        "deps_go": False,
        "deps_blocked": False,
        "class_surgery_complete": False,
        "class_surgery_task_issued": False,
        "batching_complete": False,
        "batching_task_issued": False,
        "tests_complete": False,
        "tests_task_issued": False,
        "tests_passed": False,
        "final_validation_started": False,
        "build_checked": False,
        "build_passed": False,
        "test_checked": False,
        "test_passed_final": False,
        "signed_off": False,
        "regression_loop_active": False,
        "regression_responsible": None,
        "regression_count": 0,
        "waiting_for_regression_fix": False,
        "regression_fix_delivered": False,
        "retest_requested": False,
        "retest_received": False
    }

def eligible_roles(state: Any) -> List[str]:
    roles = []
    
    # Regression loop takes priority
    if state.get("regression_loop_active") and state.get("regression_responsible"):
        if state["regression_responsible"] == "ClassSurgeon" and not state.get("regression_fix_delivered"):
            roles.append("ClassSurgeon")
        elif state["regression_responsible"] == "TestGuardian" and not state.get("regression_fix_delivered"):
            roles.append("TestGuardian")
        # Commander can also trigger the regression re-invoke
        if state.get("regression_loop_active") and not state.get("waiting_for_regression_fix"):
            roles.append("Commander")
        elif state.get("waiting_for_regression_fix") and not state.get("regression_fix_delivered"):
            pass  # already added responsible role above
        return list(set(roles))
    
    phase = state["phase"]
    
    if phase == "audit":
        if not state.get("audit_task_issued"):
            roles.append("Commander")
        elif not state.get("audit_complete"):
            roles.append("Auditor")
        else:
            roles.append("Commander")
    elif phase == "deps":
        if not state.get("deps_task_issued"):
            roles.append("Commander")
        elif not state.get("deps_complete"):
            roles.append("DepSurgeon")
        else:
            roles.append("Commander")
    elif phase == "class-surgery":
        if not state.get("class_surgery_task_issued"):
            roles.append("Commander")
        elif not state.get("class_surgery_complete"):
            roles.append("ClassSurgeon")
        else:
            roles.append("Commander")
    elif phase == "batching":
        if not state.get("batching_task_issued"):
            roles.append("Commander")
        elif not state.get("batching_complete"):
            roles.append("BatchingFixer")
        else:
            roles.append("Commander")
    elif phase == "tests":
        if state.get("retest_requested") and not state.get("retest_received"):
            roles.append("TestGuardian")
        elif not state.get("tests_task_issued"):
            roles.append("Commander")
        elif not state.get("tests_complete"):
            roles.append("TestGuardian")
        else:
            roles.append("Commander")
    elif phase == "done":
        if not state.get("signed_off"):
            roles.append("Commander")
    
    return list(set(roles))

def evaluate(state: Dict[str, Any], message: Dict[str, str]) -> Dict[str, Any]:
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload_str = message.get("payload", "{}")
    
    VALID_ROLES = {"Commander", "Auditor", "DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian"}
    if sender not in VALID_ROLES or receiver not in VALID_ROLES:
        return {"accepted": False, "reason": f"Unknown sender or receiver: {sender} -> {receiver}", "state": state}
    
    try:
        payload = json.loads(payload_str) if isinstance(payload_str, str) else payload_str
    except (json.JSONDecodeError, TypeError):
        payload = {}
    
    new_state = deepcopy(state)
    phase = state["phase"]
    
    # ---- REGRESSION LOOP HANDLING (highest priority) ----
    if state.get("regression_loop_active") and state.get("waiting_for_regression_fix") and not state.get("regression_fix_delivered"):
        if sender == state.get("regression_responsible") and label == "FIX_DONE":
            new_state["regression_fix_delivered"] = True
            new_state["retest_requested"] = True
            new_state["retest_received"] = False
            return {"accepted": True, "reason": f"Regression fix delivered by {sender}", "state": new_state}
        
        if sender == "TestGuardian" and label == "RETEST_RESULT":
            result = payload
            if result.get("passed", False):
                new_state["tests_passed"] = True
                new_state["tests_complete"] = True
                new_state["regression_loop_active"] = False
                new_state["waiting_for_regression_fix"] = False
                new_state["retest_requested"] = False
                new_state["retest_received"] = True
                # Move to done if all tests passed
                if state.get("phase") == "tests" or state.get("phase") == "done":
                    new_state["phase"] = "done"
                    new_state["final_validation_started"] = True
                return {"accepted": True, "reason": "Retest passed, regression resolved", "state": new_state}
            else:
                # Still failing, increment regression count but allow another round
                new_state["regression_count"] += 1
                new_state["waiting_for_regression_fix"] = True
                new_state["regression_fix_delivered"] = False
                new_state["retest_requested"] = False
                new_state["retest_received"] = True
                return {"accepted": True, "reason": "Retest still failing, re-entering regression loop", "state": new_state}
        
        return {"accepted": False, "reason": f"In regression loop waiting for fix from {state.get('regression_responsible')}", "state": state}
    
    # ---- PHASE: AUDIT ----
    if phase == "audit":
        if sender == "Commander" and label == "START_AUDIT" and not state.get("audit_task_issued"):
            new_state["audit_task_issued"] = True
            return {"accepted": True, "reason": "Audit phase started", "state": new_state}
        
        if sender == "Auditor" and label == "AUDIT_COMPLETE" and state.get("audit_task_issued") and not state.get("audit_complete"):
            result = payload
            if result.get("audit_report_exists", False):
                new_state["audit_complete"] = True
                return {"accepted": True, "reason": "Audit complete with report", "state": new_state}
            else:
                return {"accepted": False, "reason": "Audit report must exist before marking complete", "state": state}
        
        if sender == "Commander" and label == "NEXT_PHASE" and state.get("audit_complete"):
            new_state["phase"] = "deps"
            new_state["audit_task_issued"] = False
            return {"accepted": True, "reason": "Moving to deps phase", "state": new_state}
        
        return {"accepted": False, "reason": f"Unexpected message in audit phase: {sender} -> {label}", "state": state}
    
    # ---- PHASE: DEPS ----
    if phase == "deps":
        if sender == "Commander" and label == "START_DEPS" and not state.get("deps_task_issued"):
            new_state["deps_task_issued"] = True
            return {"accepted": True, "reason": "Deps phase started", "state": new_state}
        
        if sender == "DepSurgeon" and label == "GO" and state.get("deps_task_issued") and not state.get("deps_complete"):
            new_state["deps_complete"] = True
            new_state["deps_go"] = True
            new_state["deps_blocked"] = False
            return {"accepted": True, "reason": "Deps upgrade successful (GO)", "state": new_state}
        
        if sender == "DepSurgeon" and label == "NO_GO" and state.get("deps_task_issued") and not state.get("deps_complete"):
            result = payload
            new_state["deps_complete"] = True
            new_state["deps_go"] = False
            new_state["deps_blocked"] = result.get("blocked", True)
            return {"accepted": True, "reason": "Deps upgrade blocked (NO_GO)", "state": new_state}
        
        if sender == "Commander" and label == "NEXT_PHASE" and state.get("deps_complete") and state.get("deps_go"):
            new_state["phase"] = "class-surgery"
            new_state["deps_task_issued"] = False
            return {"accepted": True, "reason": "Moving to class surgery phase", "state": new_state}
        
        return {"accepted": False, "reason": f"Unexpected message in deps phase: {sender} -> {label}", "state": state}
    
    # ---- PHASE: CLASS SURGERY ----
    if phase == "class-surgery":
        if sender == "Commander" and label == "START_SURGERY" and not state.get("class_surgery_task_issued"):
            new_state["class_surgery_task_issued"] = True
            return {"accepted": True, "reason": "Class surgery phase started", "state": new_state}
        
        if sender == "ClassSurgeon" and label == "SURGERY_COMPLETE" and state.get("class_surgery_task_issued") and not state.get("class_surgery_complete"):
            result = payload
            new_state["class_surgery_complete"] = True
            return {"accepted": True, "reason": "Class surgery complete", "state": new_state}
        
        if sender == "Commander" and label == "NEXT_PHASE" and state.get("class_surgery_complete"):
            new_state["phase"] = "batching"
            new_state["class_surgery_task_issued"] = False
            return {"accepted": True, "reason": "Moving to batching phase", "state": new_state}
        
        return {"accepted": False, "reason": f"Unexpected message in class-surgery phase: {sender} -> {label}", "state": state}
    
    # ---- PHASE: BATCHING ----
    if phase == "batching":
        if sender == "Commander" and label == "START_BATCHING" and not state.get("batching_task_issued"):
            new_state["batching_task_issued"] = True
            return {"accepted": True, "reason": "Batching phase started", "state": new_state}
        
        if sender == "BatchingFixer" and label == "BATCHING_COMPLETE" and state.get("batching_task_issued") and not state.get("batching_complete"):
            new_state["batching_complete"] = True
            return {"accepted": True, "reason": "Batching fix complete", "state": new_state}
        
        if sender == "Commander" and label == "NEXT_PHASE" and state.get("batching_complete"):
            new_state["phase"] = "tests"
            new_state["batching_task_issued"] = False
            return {"accepted": True, "reason": "Moving to tests phase", "state": new_state}
        
        return {"accepted": False, "reason": f"Unexpected message in batching phase: {sender} -> {label}", "state": state}
    
    # ---- PHASE: TESTS ----
    if phase == "tests":
        # Handle retest requests (from regression loop re-invoke)
        if state.get("retest_requested") and not state.get("retest_received"):
            if sender == "TestGuardian" and label == "RETEST_RESULT":
                result = payload
                if result.get("passed", False):
                    new_state["tests_passed"] = True
                    new_state["tests_complete"] = True
                    new_state["retest_requested"] = False
                    new_state["retest_received"] = True
                    new_state["regression_loop_active"] = False
                    new_state["waiting_for_regression_fix"] = False
                    new_state["regression_fix_delivered"] = True
                    return {"accepted": True, "reason": "Retest passed after regression fix", "state": new_state}
                else:
                    # Still failing - need another round
                    new_state["retest_requested"] = False
                    new_state["retest_received"] = True
                    # Re-enter regression loop
                    new_state["regression_loop_active"] = True
                    new_state["waiting_for_regression_fix"] = True
                    new_state["regression_fix_delivered"] = False
                    return {"accepted": True, "reason": "Retest still failing, another fix needed", "state": new_state}
            return {"accepted": False, "reason": "Waiting for retest result from TestGuardian", "state": state}
        
        # Normal test phase flow
        if sender == "Commander" and label == "START_TESTS" and not state.get("tests_task_issued"):
            new_state["tests_task_issued"] = True
            return {"accepted": True, "reason": "Tests phase started", "state": new_state}
        
        if sender == "TestGuardian" and label == "TESTS_PASSING" and state.get("tests_task_issued") and not state.get("tests_complete"):
            result = payload
            new_state["tests_complete"] = True
            new_state["tests_passed"] = True
            new_state["test_failures"] = 0
            return {"accepted": True, "reason": "All tests passing", "state": new_state}
        
        if sender == "TestGuardian" and label == "TESTS_FAILING" and state.get("tests_task_issued") and not state.get("tests_complete"):
            new_state["tests_complete"] = True
            new_state["tests_passed"] = False
            new_state["test_failures"] = payload.get("failures", 0)
            return {"accepted": True, "reason": "Tests failing, need regression handling", "state": new_state}
        
        if sender == "Commander" and label == "NEXT_PHASE" and state.get("tests_complete") and state.get("tests_passed"):
            new_state["phase"] = "done"
            new_state["tests_task_issued"] = False
            new_state["final_validation_started"] = True
            return {"accepted": True, "reason": "Moving to final validation", "state": new_state}
        
        # Regression loop: commander re-invokes a surgeon
        if sender == "Commander" and label == "REINVOKE" and not state.get("tests_passed"):
            result = payload
            responsible = result.get("responsible", "ClassSurgeon")
            if responsible not in {"ClassSurgeon", "TestGuardian"}:
                return {"accepted": False, "reason": "Regression responsible must be ClassSurgeon or TestGuardian", "state": state}
            new_state["regression_loop_active"] = True
            new_state["waiting_for_regression_fix"] = True
            new_state["regression_responsible"] = responsible
            new_state["regression_fix_delivered"] = False
            new_state["retest_requested"] = False
            new_state["retest_received"] = False
            return {"accepted": True, "reason": f"Regression loop started, re-invoking {responsible}", "state": new_state}
        
        return {"accepted": False, "reason": f"Unexpected message in tests phase: {sender} -> {label}", "state": state}
    
    # ---- PHASE: DONE (final validation) ----
    if phase == "done":
        if not state.get("final_validation_started"):
            new_state["final_validation_started"] = True
        
        if sender == "Commander" and label == "BUILD_CHECK" and not state.get("build_checked"):
            result = payload
            new_state["build_checked"] = True
            new_state["build_passed"] = result.get("build_passed", False)
            return {"accepted": True, "reason": "Build check completed", "state": new_state}
        
        if sender == "Commander" and label == "TEST_CHECK" and state.get("build_checked") and not state.get("test_checked"):
            result = payload
            new_state["test_checked"] = True
            new_state["test_passed_final"] = result.get("test_passed", False)
            new_state["test_failures_final"] = result.get("failures", 0)
            return {"accepted": True, "reason": "Final test check completed", "state": new_state}
        
        # If build or test fails during final validation, trigger regression
        if sender == "Commander" and label == "SIGN_OFF" and state.get("build_passed") and state.get("test_passed_final"):
            new_state["signed_off"] = True
            return {"accepted": True, "reason": "Migration signed off successfully", "state": new_state}
        
        # Handle        # Handle regression during final validation
        if sender == "Commander" and label == "REGRESSION_FINAL" and (state.get("build_checked") or state.get("test_checked")):
            result = payload
            responsible = result.get("responsible", "ClassSurgeon")
            if responsible not in {"ClassSurgeon", "TestGuardian", "BatchingFixer"}:
                return {"accepted": False, "reason": "Unknown regression responsible", "state": state}
            new_state["regression_loop_active"] = True
            new_state["waiting_for_regression_fix"] = True
            new_state["regression_responsible"] = responsible
            new_state["regression_fix_delivered"] = False
            new_state["regression_count"] += 1
            new_state["phase"] = "tests"
            new_state["tests_task_issued"] = False
            new_state["tests_complete"] = False
            new_state["tests_passed"] = False
            return {"accepted": True, "reason": f"Regression during final validation, re-invoking {responsible}", "state": new_state}
        
        return {"accepted": False, "reason": f"Unexpected message in done phase: {sender} -> {label}", "state": state}
    
    return {"accepted": False, "reason": f"Unknown phase {phase}", "state": state}

def is_terminal(state: Dict[str, Any]) -> Dict[str, bool]:
    if state.get("signed_off"):
        return {"complete": True, "outcome": "React 18 migration signed off successfully"}
    if state.get("deps_blocked") and not state.get("deps_go"):
        return {"complete": True, "outcome": "Dependency upgrade blocked (Enzyme or peer conflict)"}
    return {"complete": False, "outcome": ""}

def action_request(state: Dict[str, Any], role: str) -> str:
    phase = state["phase"]
    
    # Regression loop guidance
    if state.get("regression_loop_active"):
        if role == "Commander":
            if not state.get("waiting_for_regression_fix"):
                return f"Send REINVOKE with payload {{'responsible': '{state.get('regression_responsible', 'ClassSurgeon')}'}} to re-invoke the responsible surgeon."
            else:
                return "Wait for the regression fix to be delivered."
        if role == state.get("regression_responsible") and not state.get("regression_fix_delivered"):
            return "Send FIX_DONE with payload {'files_fixed': N} to deliver the regression fix."
        if role == "TestGuardian" and state.get("retest_requested") and not state.get("retest_received"):
            return "Send RETEST_RESULT with payload {'passed': true/false, 'failures': N}."
        return f"Role {role} has no action in regression loop."
    
    if role == "Commander":
        if phase == "audit" and not state.get("audit_task_issued"):
            return "Send START_AUDIT to Auditor to begin the audit phase."
        elif phase == "audit" and state.get("audit_complete"):
            return "Send NEXT_PHASE to proceed to dependency upgrade phase."
        elif phase == "deps" and not state.get("deps_task_issued"):
            return "Send START_DEPS to DepSurgeon to begin dependency upgrades."
        elif phase == "deps" and state.get("deps_complete") and state.get("deps_go"):
            return "Send NEXT_PHASE to proceed to class surgery phase."
        elif phase == "deps" and state.get("deps_blocked"):
            return "Dependency upgrade blocked. Evaluate options or terminate."
        elif phase == "class-surgery" and not state.get("class_surgery_task_issued"):
            return "Send START_SURGERY to ClassSurgeon to begin class component migration."
        elif phase == "class-surgery" and state.get("class_surgery_complete"):
            return "Send NEXT_PHASE to proceed to batching fix phase."
        elif phase == "batching" and not state.get("batching_task_issued"):
            return "Send START_BATCHING to BatchingFixer to begin batching fix."
        elif phase == "batching" and state.get("batching_complete"):
            return "Send NEXT_PHASE to proceed to tests phase."
        elif phase == "tests" and not state.get("tests_task_issued"):
            return "Send START_TESTS to TestGuardian to begin test fixing."
        elif phase == "tests" and state.get("tests_complete") and state.get("tests_passed"):
            return "Send NEXT_PHASE to proceed to final validation."
        elif phase == "tests" and state.get("tests_complete") and not state.get("tests_passed"):
            return "Tests failed. Send REINVOKE with payload {'responsible': 'ClassSurgeon'} to start regression loop."
        elif phase == "done" and not state.get("build_checked"):
            return "Send BUILD_CHECK with payload {'build_passed': true/false}."
        elif phase == "done" and state.get("build_checked") and not state.get("test_checked"):
            return "Send TEST_CHECK with payload {'test_passed': true/false, 'failures': N}."
        elif phase == "done" and state.get("build_passed") and state.get("test_passed_final"):
            return "Send SIGN_OFF to finalize the migration."
        elif phase == "done" and (not state.get("build_passed") or not state.get("test_passed_final")):
            return "Build or tests failed. Send REGRESSION_FINAL with payload {'responsible': 'ClassSurgeon'} to start regression loop."
        else:
            return "Wait for current phase to complete."
    
    elif role == "Auditor":
        if state.get("audit_task_issued") and not state.get("audit_complete"):
            return "Send AUDIT_COMPLETE with payload {'audit_report_exists': true, 'issue_counts': {...}}."
    
    elif role == "DepSurgeon":
        if state.get("deps_task_issued") and not state.get("deps_complete"):
            return "Send GO with payload {'react_version': '18.3.1', 'peer_errors': 0} if successful, or NO_GO with {'blocked': true} if Enzyme found."
    
    elif role == "ClassSurgeon":
        if state.get("class_surgery_task_issued") and not state.get("class_surgery_complete"):
            return "Send SURGERY_COMPLETE with payload {'files_changed': N, 'zeroed': true}."
        if state.get("regression_loop_active") and state.get("regression_responsible") == "ClassSurgeon" and not state.get("regression_fix_delivered"):
            return "Send FIX_DONE with payload {'files_fixed': N}."
    
    elif role == "BatchingFixer":
        if state.get("batching_task_issued") and not state.get("batching_complete"):
            return "Send BATCHING_COMPLETE with payload {'flushSync_insertions': N, 'methods_reviewed': N}."
    
    elif role == "TestGuardian":
        if state.get("tests_task_issued") and not state.get("tests_complete"):
            return "Send TESTS_PASSING with payload {'passed': true, 'failures': 0} if all tests pass, or TESTS_FAILING with {'failures': N} if failures remain."
        if state.get("retest_requested") and not state.get("retest_received"):
            return "Send RETEST_RESULT with payload {'passed': true/false, 'failures': N}."
    
    return f"Role {role} has no actionable guidance in current state."
