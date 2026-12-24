# SUBMIT
import json
import copy
from collections import defaultdict
from typing import Any, Dict, List, Optional

def initial_state(config: dict) -> dict:
    """Initialize migration state with phase gates and evidence trackers."""
    return {
        "phase": "audit",
        "auditComplete": False,
        "depsComplete": False,
        "classSurgeryComplete": False,
        "batchingComplete": False,
        "testsComplete": False,
        "testFailCount": 0,
        "auditEvidence": None,
        "depSurgeonGo": None,
        "classSurgeryDone": False,
        "batchingDone": False,
        "testsPassed": None,
        "depVersion": None,
        "routerUpgradeNote": None,
        "enzymedBlocked": False,
        "classSurgeonReinvokeNeeded": False,
        "batchingRetries": 0,
        "testLoopCount": 0,
        "lastAction": None,
        "lastFailures": 0,
        "phaseStep": 1,
        "classPatchedFiles": None,
        "batchingFixedFiles": None,
        "completedSteps": []
    }

def eligible_roles(state: dict) -> List[str]:
    """Return roles that can act based on current phase and completion gates."""
    phase = state["phase"]
    eligible = []

    if phase == "audit":
        if not state["auditComplete"]:
            eligible.append("Auditor")
    elif phase == "deps":
        if not state["depsComplete"] and not state["enzymedBlocked"]:
            eligible.append("DepSurgeon")
    elif phase == "class-surgery":
        if not state["classSurgeryComplete"] and not state["classSurgeryDone"]:
            eligible.append("ClassSurgeon")
    elif phase == "batching":
        if not state["batchingComplete"] and not state["batchingDone"]:
            eligible.append("BatchingFixer")
    elif phase == "tests":
        if not state["testsComplete"]:
            eligible.append("TestGuardian")
    elif phase == "done":
        pass

    if phase == "audit" and state["auditComplete"] and not state["depsComplete"]:
        eligible.append("Commander")
    elif phase == "deps" and state["depSurgeonGo"] is not None and not state["depsComplete"]:
        if state["depSurgeonGo"] == "GO" or (state["depSurgeonGo"] == "NO-GO" and "Commander" not in eligible):
            eligible.append("Commander")
    elif phase == "class-surgery" and state["classSurgeryDone"] and not state["classSurgeryComplete"]:
        eligible.append("Commander")
    elif phase == "batching" and state["batchingDone"] and not state["batchingComplete"]:
        eligible.append("Commander")
    elif phase == "tests" and state["testsPassed"] is not None and not state["testsComplete"]:
        eligible.append("Commander")

    if phase == "tests" and state["testFailCount"] > 0 and state["testLoopCount"] >= 1:
        if state.get("classSurgeonReinvokeNeeded") and "ClassSurgeon" not in eligible:
            eligible.append("ClassSurgeon")
        if not state["batchingDone"] and "BatchingFixer" not in eligible:
            eligible.append("BatchingFixer")

    if phase == "class-surgery" and state.get("classSurgeonReinvokeNeeded") and not state["classSurgeryComplete"]:
        if "ClassSurgeon" not in eligible:
            eligible.append("ClassSurgeon")

    return eligible

def evaluate(state: dict, message: dict) -> dict:
    """Check if message is allowed based on current state and business rules."""
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    if sender not in eligible_roles(state):
        return {"accepted": False, "reason": f"{sender} is not eligible to send now", "state": state}

    if not _valid_label(sender, label, state):
        return {"accepted": False, "reason": f"Label '{label}' is not allowed from {sender} in phase {state['phase']}", "state": state}

    if not _valid_receiver(sender, receiver, label):
        return {"accepted": False, "reason": f"Invalid receiver '{receiver}' for {sender}'s label '{label}'", "state": state}

    if not _valid_payload(sender, label, payload, state):
        return {"accepted": False, "reason": f"Payload does not meet requirements for {sender}'s label '{label}'", "state": state}

    return _process_message(state, message)

def is_terminal(state: dict) -> dict:
    """Check if migration is complete with outcome."""
    if state["phase"] == "done":
        if state["testsPassed"] is True and state["testFailCount"] == 0:
            return {"complete": True, "outcome": "SUCCESS"}
        else:
            return {"complete": True, "outcome": "FAILURE"}
    return {"complete": False, "outcome": "IN_PROGRESS"}

def action_request(state: dict, role: str) -> str:
    """Tell the role what they should do now."""
    phase = state["phase"]

    if role == "Auditor":
        return "Scan the codebase and save full audit report to .github/react18-audit.md. Return issue counts by category."
    elif role == "DepSurgeon":
        if state.get("enzymedBlocked"):
            return "Blocked due to Enzyme. Report BLOCKED to Commander with details. Otherwise, upgrade to react@18.3.1 exactly, upgrade RTL v14+, resolve peer conflicts, and return GO with version evidence or NO-GO with reason."
        return "Upgrade dependencies: react@18.3.1, react-dom@18.3.1, RTL v14+, resolve peer conflicts. Check for Enzyme block. Return GO with version or NO-GO reason."
    elif role == "ClassSurgeon":
        if state.get("classSurgeonReinvokeNeeded"):
            return "Re-invoke: Fix remaining React 18 deprecation warnings in class components. Migrate unsafe lifecycles, legacy context, string refs, findDOMNode, and ReactDOM.render. Return files changed and zero deprecated patterns."
        return "Migrate all class components: componentWillMount, componentWillReceiveProps, componentWillUpdate, legacy context, string refs, findDOMNode, ReactDOM.render. Do not just add UNSAFE_ prefix. Return files changed and count zeroed."
    elif role == "BatchingFixer":
        return "Fix automatic batching regressions: find async class methods with setState after await/async boundaries. Use flushSync where intermediate render is semantically required. Return count of fixes and flushSync insertions."
    elif role == "TestGuardian":
        return "Fix all failing tests for React 18. Handle act() async, auto-batching, RTL v14 changes, StrictMode double-invoke. Rewrite Enzyme tests to RTL if found. Run tests until zero failures. Return final test output."
    elif role == "Commander":
        if phase == "audit":
            return "Audit phase complete. Review audit report and proceed to dependency surgery. Confirm phase transition to 'deps'."
        elif phase == "deps":
            if state.get("depSurgeonGo") == "GO":
                return "Dependency surgery GO. Proceed to class surgery phase. Update state phase to 'class-surgery'."
            elif state.get("depSurgeonGo") == "NO-GO":
                return f"Dependency surgery NO-GO. Resolve issues: {state.get('lastAction', 'unknown')}. Instruct DepSurgeon to retry or make decision on router/enzyme block."
            else:
                return "Await DepSurgeon report. Check if deps are ready."
        elif phase == "class-surgery":
            if state.get("classSurgeryDone"):
                return "Class surgery complete. Move to batching phase. Update phase to 'batching'."
            elif state.get("classSurgeonReinvokeNeeded"):
                return "Re-invoke ClassSurgeon to fix remaining warnings from build output. Do not advance phase until zero deprecated patterns."
            else:
                return "Await ClassSurgeon completion. Check for zero deprecated patterns."
        elif phase == "batching":
            if state.get("batchingDone"):
                return "Batching fix complete. Move to test phase. Update phase to 'tests'."
            else:
                return "Await BatchingFixer completion."
        elif phase == "tests":
            if state.get("testsPassed") == True:
                return "All tests passing. Verify final build and deprecation warnings. If build passes with zero warnings, set phase to 'done'. Otherwise, re-invoke ClassSurgeon with specific warning messages."
            elif state.get("testsPassed") == False:
                return f"Tests failing ({state.get('testFailCount', 'unknown')} failures). Re-invoke TestGuardian to fix remaining failures. If deprecation warnings exist, re-invoke ClassSurgeon first."
            else:
                return "Await TestGuardian results."
        return "Monitor progress and advance phases as gates are met."
    return "No action currently needed."

# --- Internal helper functions ---

def _valid_label(sender: str, label: str, state: dict) -> bool:
    """Check if the label is allowed from this sender."""
    allowed = {
        "Auditor": ["audit_report", "audit_done"],
        "DepSurgeon": ["go_report", "nog_report", "blocked_report"],
        "ClassSurgeon": ["surgery_done", "surgery_report", "reinvoke_report"],
        "BatchingFixer": ["batching_done", "batching_report"],
        "TestGuardian": ["test_report", "test_done", "test_failure"],
        "Commander": ["phase_advance", "reinstruct", "reinvoke", "done_declaration"]
    }
    return label in allowed.get(sender, [])

def _valid_receiver(sender: str, receiver: str, label: str) -> bool:
    """Validate receiver for this label."""
    if sender == "Commander":
        return receiver in ["Auditor", "DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian", "Commander"]
    else:
        return receiver == "Commander"

def _valid_payload(sender: str, label: str, payload: str, state: dict) -> bool:
    """Validate payload content requirements per label."""
    if sender == "Auditor":
        if label == "audit_report":
            return bool(payload)
        if label == "audit_done":
            return "complete" in payload.lower() or "done" in payload.lower()
    elif sender == "DepSurgeon":
        if label == "go_report":
            return any(x in payload.lower() for x in ["go", "version", "18.3.1"])
        if label == "nog_report":
            return any(x in payload.lower() for x in ["no-go", "blocked", "error"])
        if label == "blocked_report":
            return "enzyme" in payload.lower() or "block" in payload.lower()
    elif sender == "ClassSurgeon":
        if label == "surgery_done":
            return any(x in payload.lower() for x in ["complete", "done", "zero", "0"])
        if label == "surgery_report":
            return any(x in payload.lower() for x in ["file", "pattern", "changed"])
    elif sender == "BatchingFixer":
        if label == "batching_done":
            return any(x in payload.lower() for x in ["complete", "done", "fix", "insertion"])
    elif sender == "TestGuardian":
        if label == "test_done":
            return "0 failure" in payload.lower() or "pass" in payload.lower()
        if label == "test_failure":
            return "failure" in payload.lower() or "error" in payload.lower()
        if label == "test_report":
            return "test" in payload.lower()
    elif sender == "Commander":
        if label == "phase_advance":
            return any(p in payload.lower() for p in ["audit", "deps", "class-surgery", "batching", "tests", "done"])
        if label == "reinvoke":
            return "reinvoke" in payload.lower()
        if label == "reinstruct":
            return "reinstruct" in payload.lower() or "fix" in payload.lower()
    return True

def _process_message(state: dict, message: dict) -> dict:
    """Process a valid message and return new state."""
    s = copy.deepcopy(state)
    sender = message["sender"]
    label = message["label"]
    payload = message.get("payload", "").strip()

    if sender == "Auditor":
        if label in ["audit_report", "audit_done"]:
            s["auditComplete"] = True
            s["auditEvidence"] = payload
            s["phase"] = "deps"
            s["lastAction"] = "audit_done"

    elif sender == "DepSurgeon":
        if label == "go_report":
            s["depSurgeonGo"] = "GO"
            s["depVersion"] = "18.3.1"
            s["lastAction"] = "dep_go"
        elif label == "nog_report":
            s["depSurgeonGo"] = "NO-GO"
            s["lastAction"] = f"dep_nogo: {payload}"
        elif label == "blocked_report":
            s["enzymedBlocked"] = True
            s["depSurgeonGo"] = "NO-GO"
            s["lastAction"] = f"dep_blocked: {payload}"

    elif sender == "Commander":
        if label == "phase_advance":
            new_phase = payload.lower().strip()
            valid_transitions = {
                "deps": ["audit", "deps"],
                "class-surgery": ["deps", "class-surgery"],
                "batching": ["class-surgery", "batching"],
                "tests": ["batching", "tests"],
                "done": ["tests", "done"]
            }
            if new_phase in valid_transitions and s["phase"] in valid_transitions[new_phase]:
                s["phase"] = new_phase
                s["lastAction"] = f"phase_advance_to_{new_phase}"
        elif label == "reinvoke":
            target = payload.lower()
            if "class" in target or "surgeon" in target:
                s["classSurgeonReinvokeNeeded"] = True
                s["phase"] = "class-surgery"
                s["classSurgeryComplete"] = False
                s["classSurgeryDone"] = False
                s["lastAction"] = "reinvoke_class_surgeon"
            elif "batching" in target or "fixer" in target:
                s["phase"] = "batching"
                s["batchingComplete"] = False
                s["batchingDone"] = False
                s["batchingRetries"] = s.get("batchingRetries", 0) + 1
                s["lastAction"] = "reinvoke_batching_fixer"
            elif "test" in target or "guardian" in target:
                s["phase"] = "tests"
                s["testsComplete"] = False
                s["testsPassed"] = None
                s["testLoopCount"] = s.get("testLoopCount", 0) + 1
                s["lastAction"] = "reinvoke_test_guardian"
        elif label == "reinstruct":
            s["lastAction"] = f"reinstruct: {payload}"

    elif sender == "ClassSurgeon":
        if label in ["surgery_done", "surgery_report"]:
            s["classSurgeryDone"] = True
            s["classSurgeryComplete"] = True
            s["classSurgeonReinvokeNeeded"] = False
            s["lastAction"] = "surgery_done"

    elif sender == "BatchingFixer":
        if label in ["batching_done", "batching_report"]:
            s["batchingDone"] = True
            s["batchingComplete"] = True
            s["lastAction"] = "batching_done"

    elif sender == "TestGuardian":
        if label == "test_done":
            s["testsPassed"] = True
            s["testFailCount"] = 0
            s["testsComplete"] = True
            s["lastAction"] = "tests_done"
        elif label == "test_failure":
            s["testsPassed"] = False
            s["testFailCount"] = s.get("testFailCount", 0) + 1
            s["lastAction"] = "tests_failure"
        elif label == "test_report":
            s["lastAction"] = f"test_report: {payload}"
            if "0 failure" in payload.lower() or "pass" in payload.lower():
                s["testsPassed"] = True
                s["testFailCount"] = 0
                s["testsComplete"] = True
            else:
                s["testsPassed"] = False
                try:
                    for word in payload.split():
                        if word.isdigit():
                            s["testFailCount"] = int(word)
                            break
                except:
                    s["testFailCount"] = s.get("testFailCount", 0) + 1

    if s["phase"] == "tests" and s.get("testsPassed") == False and s.get("testLoopCount", 0) >= 1:
        if "deprecat" in payload.lower() or "warn" in payload.lower() or "UNSAFE" in payload.upper():
            s["classSurgeonReinvokeNeeded"] = True
            s["phase"] = "class-surgery"
            s["classSurgeryComplete"] = False
            s["classSurgeryDone"] = False

    return s
