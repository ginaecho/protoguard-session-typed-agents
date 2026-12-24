# SUBMIT
import json
import copy
from typing import Any, Dict, List

def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """Initialize the React 18 migration state machine."""
    return {
        "phase": "audit",
        "audit_complete": False,
        "audit_report_exists": False,
        "audit_issue_counts": None,
        "deps_complete": False,
        "deps_go": False,
        "class_surgery_complete": False,
        "class_zero_patterns": False,
        "class_files_changed": 0,
        "batching_complete": False,
        "batching_flushsync_count": 0,
        "tests_complete": False,
        "tests_passed": False,
        "test_failures_count": None,
        "final_signed_off": False,
        "regression_loops": 0,
        "last_responsible_surgeon": None,
        "config": config
    }

def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """Return which roles can propose a message now based on state and phase gates."""
    roles = []
    phase = state["phase"]
    
    if phase == "audit":
        if not state["audit_complete"]:
            roles.append("Auditor")
    elif phase == "deps":
        if state["audit_complete"] and not state["deps_complete"]:
            roles.append("DepSurgeon")
    elif phase == "class-surgery":
        if state["deps_complete"] and not state["class_surgery_complete"]:
            roles.append("ClassSurgeon")
    elif phase == "batching":
        if state["class_surgery_complete"] and not state["batching_complete"]:
            roles.append("BatchingFixer")
    elif phase == "tests":
        if state["batching_complete"] and not state["tests_complete"]:
            roles.append("TestGuardian")
            # Allow re-invoked surgeon to act
            if state.get("last_responsible_surgeon") == "class-surgeon":
                roles.append("ClassSurgeon")
            elif state.get("last_responsible_surgeon") == "batching-fixer":
                roles.append("BatchingFixer")
    elif phase == "final-validation":
        if not state["final_signed_off"]:
            roles.append("Commander")
            if state.get("tests_passed", False) == False:
                roles.extend(["ClassSurgeon", "BatchingFixer", "TestGuardian"])
    elif phase == "done":
        pass
    
    return roles

def evaluate(state: Dict[str, Any], message: Dict[str, str]) -> Dict[str, Any]:
    """Evaluate a proposed message against current state constraints."""
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")
    
    new_state = copy.deepcopy(state)
    phase = state["phase"]
    
    def reject(reason: str) -> Dict[str, Any]:
        return {"accepted": False, "reason": reason, "state": state}
    
    def accept(updated_state: Dict[str, Any]) -> Dict[str, Any]:
        return {"accepted": True, "reason": "OK", "state": updated_state}
    
    # Phase: Audit
    if phase == "audit":
        if sender != "Auditor" or receiver != "Commander":
            return reject("Only Auditor can send in audit phase, must send to Commander.")
        if label not in ["audit_done", "audit_failed"]:
            return reject("Auditor must send 'audit_done' or 'audit_failed'.")
        if state["audit_complete"]:
            return reject("Audit already complete.")
        if label == "audit_done":
            new_state["audit_complete"] = True
            new_state["audit_report_exists"] = True
            new_state["phase"] = "deps"
            return accept(new_state)
        return reject("Auditor reported failure. Must retry.")
    
    # Phase: Dependencies
    if phase == "deps":
        if sender != "DepSurgeon" or receiver != "Commander":
            return reject("Only DepSurgeon can send in deps phase, must send to Commander.")
        if label not in ["go", "no_go", "blocked"]:
            return reject("DepSurgeon must send 'go', 'no_go', or 'blocked'.")
        if not state["audit_complete"]:
            return reject("Audit must be complete before dependency surgery.")
        if state["deps_complete"]:
            return reject("Dependencies already complete.")
        if label == "go":
            new_state["deps_go"] = True
            new_state["deps_complete"] = True
            new_state["phase"] = "class-surgery"
            return accept(new_state)
        elif label == "no_go" or label == "blocked":
            new_state["deps_go"] = False
            return reject(f"DepSurgeon reported {label}. Must retry.")
        return reject("Unexpected dep surgeon response.")
    
    # Phase: Class Surgery
    if phase == "class-surgery":
        if sender != "ClassSurgeon" or receiver != "Commander":
            return reject("Only ClassSurgeon can send in class-surgery phase, must send to Commander.")
        if label not in ["surgery_done", "surgery_failed"]:
            return reject("ClassSurgeon must send 'surgery_done' or 'surgery_failed'.")
        if not state["deps_complete"]:
            return reject("Dependency upgrade must be complete before class surgery.")
        if label == "surgery_done":
            new_state["class_surgery_complete"] = True
            new_state["class_zero_patterns"] = True
            if state["phase"] == "tests" and state.get("last_responsible_surgeon") == "class-surgeon":
                new_state["phase"] = "tests"
                new_state["last_responsible_surgeon"] = None
            else:
                new_state["phase"] = "batching"
            return accept(new_state)
        elif label == "surgery_failed":
            new_state["class_zero_patterns"] = False
            return reject("Class surgery failed. Must retry.")
        return reject("Unexpected class surgery label.")
    
    # Phase: Batching
    if phase == "batching":
        if sender != "BatchingFixer" or receiver != "Commander":
            return reject("Only BatchingFixer can send in batching phase, must send to Commander.")
        if label not in ["batching_done", "batching_failed"]:
            return reject("BatchingFixer must send 'batching_done' or 'batching_failed'.")
        if not state["class_surgery_complete"]:
            return reject("Class surgery must be complete before batching fix.")
        if label == "batching_done":
            new_state["batching_complete"] = True
            new_state["batching_flushsync_count"] = 1
            if state["phase"] == "tests" and state.get("last_responsible_surgeon") == "batching-fixer":
                new_state["phase"] = "tests"
                new_state["last_responsible_surgeon"] = None
            else:
                new_state["phase"] = "tests"
            return accept(new_state)
        elif label == "batching_failed":
            return reject("Batching fix failed. Must retry.")
        return reject("Unexpected batching label.")
    
    # Phase: Tests
    if phase == "tests":
        # TestGuardian primary
        if sender == "TestGuardian" and receiver == "Commander":
            if label not in ["tests_passed", "tests_failed", "enzyme_blocked"]:
                return reject("TestGuardian must send 'tests_passed', 'tests_failed', or 'enzyme_blocked'.")
            if not state["batching_complete"]:
                return reject("Batching fix must be complete before tests.")
            if state["tests_complete"]:
                return reject("Tests already complete.")
            
            if label == "tests_passed":
                new_state["tests_passed"] = True
                new_state["tests_complete"] = True
                new_state["test_failures_count"] = 0
                new_state["phase"] = "final-validation"
                return accept(new_state)
            
            elif label == "tests_failed":
                new_state["tests_passed"] = False
                new_state["test_failures_count"] = state.get("test_failures_count", 0) + 1
                new_state["regression_loops"] = state.get("regression_loops", 0) + 1
                
                # Determine which surgeon from payload
                pl = payload.lower() if payload else ""
                rst = "test-guardian"  # default retry with TestGuardian
                if "class_surgery" in pl or "class-surgeon" in pl or "unsafe" in pl:
                    rst = "class-surgeon"
                elif "batching" in pl or "batching-fixer" in pl or "flush" in pl:
                    rst = "batching-fixer"
                
                new_state["last_responsible_surgeon"] = rst
                if rst == "class-surgeon":
                    new_state["class_surgery_complete"] = False
                elif rst == "batching-fixer":
                    new_state["batching_complete"] = False
                # else stay in tests with TestGuardian
                if rst != "test-guardian":
                    new_state["phase"] = rst.replace("-", "-")  # class-surgery or batching
                return accept(new_state)
            
            elif label == "enzyme_blocked":
                return reject("Enzyme rewrite needed before tests can pass.")
            
            return reject("Unexpected test guardian label.")
        
        # Re-invoked surgeons during tests phase
        if sender == "ClassSurgeon" and receiver == "Commander":
            if label not in ["surgery_done", "surgery_failed"]:
                return reject("ClassSurgeon must send 'surgery_done' or 'surgery_failed'.")
            if state.get("last_responsible_surgeon") != "class-surgeon":
                return reject("ClassSurgeon not expected here.")
            if label == "surgery_done":
                new_state["class_surgery_complete"] = True
                new_state["class_zero_patterns"] = True
                new_state["phase"] = "tests"
                new_state["last_responsible_surgeon"] = None
                return accept(new_state)
            return reject("Re-invoked ClassSurgeon failed again.")
        
        if sender == "BatchingFixer" and receiver == "Commander":
            if label not in ["batching_done", "batching_failed"]:
                return reject("BatchingFixer must send 'batching_done' or 'batching_failed'.")
            if state.get("last_responsible_surgeon") != "batching-fixer":
                return reject("BatchingFixer not expected here.")
            if label == "batching_done":
                new_state["batching_complete"] = True
                new_state["batching_flushsync_count"] = 1
                new_state["phase"] = "tests"
                new_state["last_responsible_surgeon"] = None
                return accept(new_state)
            return reject("Re-invoked BatchingFixer failed again.")
        
        return reject(f"Sender {sender} not eligible in tests phase.")
    
    # Phase: Final Validation by Commander
    if phase == "final-validation":
        if sender != "Commander":
            return reject("Only Commander can act in final validation.")
        if receiver not in ["Auditor", "DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian"]:
            return reject("Commander must send to a known role during validation.")
        if label not in ["sign_off", "validation_failed", "reinvoke_surgeon"]:
            return reject("Commander must send 'sign_off', 'validation_failed', or 'reinvoke_surgeon'.")
        
        if label == "sign_off":
            if not state.get("tests_passed", False):
                return reject("Cannot sign off without passing tests first.")
            new_state["final_signed_off"] = True
            new_state["phase"] = "done"
            return accept(new_state)
        elif label == "validation_failed":
            new_state["final_signed_off"] = False
            return reject("Validation failed. Commander must retry.")
        elif label == "reinvoke_surgeon":
            pl = payload.lower() if payload else ""
            rst = None
            if "class" in pl or "unsafe" in pl or "deprecated" in pl:
                rst = "class-surgeon"
            elif "batching" in pl or "flush" in pl:
                rst = "batching-fixer"
            elif "test" in pl:
                rst = "test-guardian"
            if rst:
                new_state["last_responsible_surgeon"] = rst
                new_state["tests_complete"] = False
                new_state["tests_passed"] = False
                if rst == "class-surgeon":
                    new_state["class_surgery_complete"] = False
                    new_state["phase"] = "class-surgery"
                elif rst == "batching-fixer":
                    new_state["batching_complete"] = False
                    new_state["phase"] = "batching"
                else:
                    new_state["phase"] = "tests"
                return accept(new_state)
            return reject("Unknown surgeon to re-invoke from payload.")
        
        return reject("Unexpected commander label in final validation.")
    
    if phase == "done":
        return reject("Migration already complete. No messages accepted.")
    
    return reject(f"Unknown phase: {phase}")

def is_terminal(state: Dict[str, Any]) -> Dict[str, object]:
    """Check if the migration has completed all phases successfully."""
    complete = state.get("phase") == "done" and state.get("final_signed_off", False)
    outcome = "success" if complete else (
        "failed" if state.get("phase") == "done" and not state.get("final_signed_off", False) else "in_progress"
    )
    return {"complete": complete, "outcome": outcome}

def action_request(state: Dict[str, Any], role: str) -> str:
    """Provide guidance to the role about what to do next."""
    phase = state["phase"]
    
    if role == "Auditor":
        if phase == "audit":
            return (
                "Send to Commander with label 'audit_done' and payload containing issue counts by category. "
                "Scan the entire codebase for React 18 migration issues: unsafe lifecycle methods, "
                "legacy context, string refs, findDOMNode, ReactDOM.render, automatic batching vulnerabilities, "
                "event delegation assumptions, and all patterns that React 18.3.1 will warn about. "
                "Save full report to .github/react18-audit.md."
            )
        return "Wait for your turn."
    
    if role == "DepSurgeon":
        if phase == "deps":
            return (
                "Send to Commander with label 'go' or 'no_go'. "
                "Read .github/react18-audit.md. Upgrade to react@18.3.1 and react-dom@18.3.1. "
                "Upgrade @testing-library/react@14+, @testing-library/jest-dom@6+. "
                "Resolve ALL peer dependency conflicts. "
                "Send GO with evidence only when react@18.3.1 confirmed and 0 peer errors."
            )
        return "Wait for your turn."
    
    if role == "ClassSurgeon":
        if phase == "class-surgery":
            return (
                "Send to Commander with label 'surgery_done' or 'surgery_failed'. "
                "Read .github/react18-audit.md. Migrate every instance of: "
                "componentWillMount->componentDidMount/constructor, "
                "componentWillReceiveProps->getDerivedStateFromProps/componentDidUpdate, "
                "componentWillUpdate->getSnapshotBeforeUpdate/componentDidUpdate, "
                "Legacy Context->createContext, String refs->React.createRef(), "
                "findDOMNode->direct refs, ReactDOM.render->createRoot. "
                "Verify zero deprecated patterns remain in source. "
                "Include files changed count in payload."
            )
        return "Wait for your turn."
    
    if role == "BatchingFixer":
        if phase == "batching":
            return (
                "Send to Commander with label 'batching_done' or 'batching_failed'. "
                "Read .github/react18-audit.md for batching vulnerabilities. "
                "React 18 batches ALL state updates including in setTimeout, Promises, "
                "and native event handlers. Fix async state chains that read this.state after await. "
                "Add flushSync where intermediate render is semantically required. "
                "Include flushSync insertion count in payload."
            )
        return "Wait for your turn."
    
    if role == "TestGuardian":
        if phase == "tests":
            return (
                "Send to Commander with label 'tests_passed', 'tests_failed', or 'enzyme_blocked'. "
                "Fix all test files for React 18 compatibility: update act() usage, "
                "fix automatic batching test regressions, update StrictMode count assertions, "
                "rewrite Enzyme tests to RTL if required. "
                "Run npm test after each batch. Do not stop until zero failures. "
                "On failure, include which surgeon (ClassSurgeon or BatchingFixer) may need re-invocation in payload."
            )
        return "Wait for your turn."
    
    if role == "Commander":
        if phase == "final-validation":
            return (
                "Run final validation: build, test suite, and check for deprecation warnings. "
                "If all pass (build exit 0, 0 test failures, 0 deprecation warnings), "
                "send 'sign_off' to any role to complete. "
                "If deprecation warnings remain, send 'reinvoke_surgeon' with details in payload. "
                "Never sign off with failing tests or deprecation warnings."
            )
        return "Wait for your turn."
    
    return "No action available for this role."
