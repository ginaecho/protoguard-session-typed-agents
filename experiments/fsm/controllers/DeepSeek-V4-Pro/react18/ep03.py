# SUBMIT
"""
Coordination controller for React 18 migration case (react18_migration).
Implements a strict phase-sequential pipeline with ordered fan-out and fan-in.
All state is JSON-serializable using plain dicts.
"""

from __future__ import annotations

import json
import re
from typing import Dict, List, Set, Any, Optional, Tuple
from enum import Enum
from copy import deepcopy

# ------------------------------------------------------------
# Domain model
# ------------------------------------------------------------
ROLE_COMMANDER = "Commander"
ROLE_AUDITOR = "Auditor"
ROLE_DEP_SURGEON = "DepSurgeon"
ROLE_CLASS_SURGEON = "ClassSurgeon"
ROLE_BATCHING_FIXER = "BatchingFixer"
ROLE_TEST_GUARDIAN = "TestGuardian"

ALL_ROLES = [
    ROLE_COMMANDER,
    ROLE_AUDITOR,
    ROLE_DEP_SURGEON,
    ROLE_CLASS_SURGEON,
    ROLE_BATCHING_FIXER,
    ROLE_TEST_GUARDIAN,
]

# Skill-derived action labels (must match what evaluate accepts)
ACTION_AUDIT_RUN = "audit_run"
ACTION_AUDIT_REPORT = "audit_report"
ACTION_GO_NOGO = "go_nogo"
ACTION_CLASS_SURGERY_DONE = "class_surgery_done"
ACTION_BATCHING_DONE = "batching_done"
ACTION_TEST_DONE = "test_done"
ACTION_REINVOKE = "reinvoke"
ACTION_SIGN_OFF = "sign_off"

# Phase constants
PHASE_AUDIT = "audit"
PHASE_DEPS = "deps"
PHASE_CLASS = "class-surgery"
PHASE_BATCHING = "batching"
PHASE_TESTS = "tests"
PHASE_DONE = "done"

PIPELINE_PHASES = [PHASE_AUDIT, PHASE_DEPS, PHASE_CLASS, PHASE_BATCHING, PHASE_TESTS]

# ------------------------------------------------------------
# JSON-serializable state
# All state lives in a plain dict; no dataclass instances.
# ------------------------------------------------------------


def _make_phase_state() -> Dict[str, Any]:
    return {
        "specialist_invoked": False,
        "specialist_completed": False,
        "last_completed_by": None,
        "retry_count": 0,
    }


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """Return initial controller state as a plain JSON-serializable dict."""
    st = {
        "current_phase": PHASE_AUDIT,
        "phases": {ph: _make_phase_state() for ph in PIPELINE_PHASES},
        "audit_received": False,
        "dep_go_received": False,
        "class_done_received": False,
        "batching_done_received": False,
        "tests_passed_received": False,
        "test_retry_target": None,
        "signoff_complete": False,
        "rejected_count": 0,
        "max_cycles": 20,
    }
    return st


def _get(st: Dict[str, Any], key: str, default=None):
    return st.get(key, default)


def _set(st: Dict[str, Any], key: str, value):
    st[key] = value
    return st


def _phase_st(st: Dict[str, Any], phase: str) -> Dict[str, Any]:
    return st["phases"][phase]


# ------------------------------------------------------------
# Role eligibility
# ------------------------------------------------------------
def eligible_roles(state: Dict[str, Any]) -> List[str]:
    st = state
    if _get(st, "signoff_complete"):
        return []

    phase = _get(st, "current_phase", PHASE_AUDIT)
    ph_st = _phase_st(st, phase)
    eligible: List[str] = []

    # Commander is always potentially eligible to issue commands
    commander_needed = False

    if phase == PHASE_AUDIT:
        if not _get(ph_st, "specialist_invoked"):
            commander_needed = True
        elif not _get(ph_st, "specialist_completed"):
            eligible.append(ROLE_AUDITOR)
        else:
            commander_needed = True

    elif phase == PHASE_DEPS:
        if not _get(st, "audit_received"):
            commander_needed = True
        elif not _get(ph_st, "specialist_invoked"):
            commander_needed = True
        elif not _get(ph_st, "specialist_completed"):
            eligible.append(ROLE_DEP_SURGEON)
        else:
            commander_needed = True

    elif phase == PHASE_CLASS:
        if not _get(st, "dep_go_received"):
            commander_needed = True
        elif not _get(ph_st, "specialist_invoked"):
            commander_needed = True
        elif not _get(ph_st, "specialist_completed"):
            eligible.append(ROLE_CLASS_SURGEON)
        else:
            commander_needed = True

    elif phase == PHASE_BATCHING:
        if not _get(st, "class_done_received"):
            commander_needed = True
        elif not _get(ph_st, "specialist_invoked"):
            commander_needed = True
        elif not _get(ph_st, "specialist_completed"):
            eligible.append(ROLE_BATCHING_FIXER)
        else:
            commander_needed = True

    elif phase == PHASE_TESTS:
        if not _get(st, "batching_done_received"):
            commander_needed = True
        elif not _get(ph_st, "specialist_invoked"):
            commander_needed = True
        elif not _get(ph_st, "specialist_completed"):
            retry = _get(st, "test_retry_target")
            if retry:
                eligible.append(retry)
            else:
                eligible.append(ROLE_TEST_GUARDIAN)
        else:
            commander_needed = True

    elif phase == PHASE_DONE:
        if _get(st, "tests_passed_received") and not _get(st, "signoff_complete"):
            eligible.append(ROLE_COMMANDER)

    if commander_needed:
        if ROLE_COMMANDER not in eligible:
            eligible.append(ROLE_COMMANDER)

    return sorted(set(eligible), key=lambda r: ALL_ROLES.index(r) if r in ALL_ROLES else 99)


# ------------------------------------------------------------
# Evaluate messages
# ------------------------------------------------------------
def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    message: {sender, receiver, label, payload}
    Returns {accepted, reason, state}
    """
    st = deepcopy(state)  # work on a copy
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    if _get(st, "signoff_complete"):
        return {"accepted": False, "reason": "Migration already signed off.", "state": state}

    if sender not in ALL_ROLES or receiver not in ALL_ROLES:
        return {"accepted": False, "reason": f"Unknown role {sender} or {receiver}.", "state": state}

    known_labels = {
        ACTION_AUDIT_RUN,
        ACTION_AUDIT_REPORT,
        ACTION_GO_NOGO,
        ACTION_CLASS_SURGERY_DONE,
        ACTION_BATCHING_DONE,
        ACTION_TEST_DONE,
        ACTION_REINVOKE,
        ACTION_SIGN_OFF,
    }
    if label not in known_labels:
        return {"accepted": False, "reason": f"Unknown label '{label}'.", "state": state}

    # Dispatch
    if label == ACTION_AUDIT_RUN:
        return _eval_audit_run(st, sender, receiver, payload, state)
    if label == ACTION_AUDIT_REPORT:
        return _eval_audit_report(st, sender, receiver, payload, state)
    if label == ACTION_GO_NOGO:
        return _eval_go_nogo(st, sender, receiver, payload, state)
    if label == ACTION_CLASS_SURGERY_DONE:
        return _eval_class_done(st, sender, receiver, payload, state)
    if label == ACTION_BATCHING_DONE:
        return _eval_batching_done(st, sender, receiver, payload, state)
    if label == ACTION_TEST_DONE:
        return _eval_test_done(st, sender, receiver, payload, state)
    if label == ACTION_REINVOKE:
        return _eval_reinvoke(st, sender, receiver, payload, state)
    if label == ACTION_SIGN_OFF:
        return _eval_sign_off(st, sender, receiver, payload, state)

    return {"accepted": False, "reason": "Unhandled label.", "state": state}


def _accept(st: Dict[str, Any]) -> Dict[str, Any]:
    return {"accepted": True, "reason": "Accepted.", "state": st}


def _reject(reason: str, original: Dict[str, Any]) -> Dict[str, Any]:
    return {"accepted": False, "reason": reason, "state": original}


# ------------------------------------------------------------
# Evaluation helpers
# ------------------------------------------------------------
def _eval_audit_run(st, sender, receiver, payload, original):
    if _get(st, "current_phase") != PHASE_AUDIT:
        return _reject("Not in audit phase.", original)
    if sender != ROLE_COMMANDER or receiver != ROLE_AUDITOR:
        return _reject("Only Commander may invoke Auditor.", original)
    ph = _phase_st(st, PHASE_AUDIT)
    if _get(ph, "specialist_invoked"):
        return _reject("Auditor already invoked.", original)
    ph["specialist_invoked"] = True
    return _accept(st)


def _eval_audit_report(st, sender, receiver, payload, original):
    if _get(st, "current_phase") != PHASE_AUDIT:
        return _reject("Not in audit phase.", original)
    if sender != ROLE_AUDITOR or receiver != ROLE_COMMANDER:
        return _reject("Only Auditor reports to Commander.", original)
    ph = _phase_st(st, PHASE_AUDIT)
    if not _get(ph, "specialist_invoked"):
        return _reject("Auditor not invoked.", original)
    if _get(ph, "specialist_completed"):
        return _reject("Audit already completed.", original)
    if not _contains_audit_evidence(payload):
        return _reject("Audit report must reference .github/react18-audit.md and include issue counts by category.", original)
    ph["specialist_completed"] = True
    st["audit_received"] = True
    return _accept(st)


def _eval_go_nogo(st, sender, receiver, payload, original):
    if _get(st, "current_phase") != PHASE_DEPS:
        return _reject("Not in dependency phase.", original)
    if sender != ROLE_DEP_SURGEON or receiver != ROLE_COMMANDER:
        return _reject("Only DepSurgeon sends GO/NO-GO.", original)
    ph = _phase_st(st, PHASE_DEPS)
    if not _get(ph, "specialist_invoked"):
        return _reject("DepSurgeon not invoked.", original)
    if _get(ph, "specialist_completed"):
        return _reject("Dependency phase already completed.", original)
    if not _contains_go_evidence(payload):
        return _reject("GO/NO-GO must confirm react@18.3.1, RTL v14, 0 peer errors.", original)
    ph["specialist_completed"] = True
    st["dep_go_received"] = True
    return _accept(st)


def _eval_class_done(st, sender, receiver, payload, original):
    if _get(st, "current_phase") != PHASE_CLASS:
        return _reject("Not in class-surgery phase.", original)
    if sender != ROLE_CLASS_SURGEON or receiver != ROLE_COMMANDER:
        return _reject("Only ClassSurgeon reports surgery done.", original)
    ph = _phase_st(st, PHASE_CLASS)
    if not _get(ph, "specialist_invoked"):
        return _reject("ClassSurgeon not invoked.", original)
    if _get(ph, "specialist_completed"):
        return _reject("Class surgery already completed.", original)
    if not _contains_class_evidence(payload):
        return _reject("Must confirm zero deprecated patterns and successful build.", original)
    ph["specialist_completed"] = True
    st["class_done_received"] = True
    return _accept(st)


def _eval_batching_done(st, sender, receiver, payload, original):
    if _get(st, "current_phase") != PHASE_BATCHING:
        return _reject("Not in batching phase.", original)
    if sender != ROLE_BATCHING_FIXER or receiver != ROLE_COMMANDER:
        return _reject("Only BatchingFixer reports done.", original)
    ph = _phase_st(st, PHASE_BATCHING)
    if not _get(ph, "specialist_invoked"):
        return _reject("BatchingFixer not invoked.", original)
    if _get(ph, "specialist_completed"):
        return _reject("Batching already completed.", original)
    if not _contains_batching_evidence(payload):
        return _reject("Must confirm batching audit complete and no runtime state-order bugs.", original)
    ph["specialist_completed"] = True
    st["batching_done_received"] = True
    return _accept(st)


def _eval_test_done(st, sender, receiver, payload, original):
    if _get(st, "current_phase") != PHASE_TESTS:
        return _reject("Not in test phase.", original)
    if receiver != ROLE_COMMANDER:
        return _reject("Test report must go to Commander.", original)
    ph = _phase_st(st, PHASE_TESTS)
    retry = _get(st, "test_retry_target")
    if retry:
        if sender != retry:
            return _reject(f"Expected report from {retry}, not {sender}.", original)
    else:
        if sender != ROLE_TEST_GUARDIAN:
            return _reject("Only TestGuardian reports test done initially.", original)
    if not _contains_test_pass_evidence(payload):
        return _reject("Must confirm 0 test failures, 0 errors.", original)
    ph["specialist_completed"] = True
    st["tests_passed_received"] = True
    st["test_retry_target"] = None
    return _accept(st)


def _eval_reinvoke(st, sender, receiver, payload, original):
    if _get(st, "current_phase") != PHASE_TESTS:
        return _reject("Reinvoke only allowed in test phase.", original)
    if sender != ROLE_COMMANDER:
        return _reject("Only Commander may reinvoke.", original)
    if receiver not in {ROLE_CLASS_SURGEON, ROLE_BATCHING_FIXER}:
        return _reject("Reinvoke target must be ClassSurgeon or BatchingFixer.", original)
    st["test_retry_target"] = receiver
    ph = _phase_st(st, PHASE_TESTS)
    ph["specialist_completed"] = False
    st["tests_passed_received"] = False
    return _accept(st)


def _eval_sign_off(st, sender, receiver, payload, original):
    if sender != ROLE_COMMANDER or receiver != ROLE_COMMANDER:
        return _reject("Only Commander signs off to self.", original)
    if _get(st, "current_phase") != PHASE_DONE:
        return _reject("Cannot sign off before reaching done phase.", original)
    if not _get(st, "tests_passed_received"):
        return _reject("Cannot sign off with failing build/tests.", original)
    st["signoff_complete"] = True
    return _accept(st)


# ------------------------------------------------------------
# Evidence checks
# ------------------------------------------------------------
def _contains_audit_evidence(payload: str) -> bool:
    p = payload.lower()
    return (".github/react18-audit.md" in p or "audit report" in p) and (
        "issue count" in p or "category" in p or "hits" in p
    )


def _contains_go_evidence(payload: str) -> bool:
    p = payload.lower()
    return "go" in p and ("react@18.3.1" in p or "18.3.1" in p) and ("peer" in p or "0 error" in p or "zero" in p)


def _contains_class_evidence(payload: str) -> bool:
    p = payload.lower()
    return ("deprecated" in p or "pattern" in p or "unsafe" in p or "lifecycle" in p) and (
        "zero" in p or "0" in p or "build" in p or "succeed" in p
    )


def _contains_batching_evidence(payload: str) -> bool:
    p = payload.lower()
    return ("batching" in p or "flushsync" in p) and (
        "complete" in p or "done" in p or "fixed" in p or "confirm" in p
    )


def _contains_test_pass_evidence(payload: str) -> bool:
    p = payload.lower()
    return "0 fail" in p or "zero fail" in p or "all test" in p or "passing" in p or "tests:" in p


# ------------------------------------------------------------
# Terminal check
# ------------------------------------------------------------
def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    if _get(state, "signoff_complete"):
        return {"complete": True, "outcome": "Migration signed off successfully."}
    if _get(state, "rejected_count", 0) > _get(state, "max_cycles", 20):
        return {"complete": True, "outcome": "Deadlock: too many rejections."}
    return {"complete": False, "outcome": ""}


# ------------------------------------------------------------
# Action request (guidance to role LLM)
# ------------------------------------------------------------
def action_request(state: Dict[str, Any], role: str) -> str:
    st = state
    phase = _get(st, "current_phase", PHASE_AUDIT)

    if role == ROLE_COMMANDER:
        return _commander_guidance(st, phase)
    elif role == ROLE_AUDITOR:
        return _auditor_guidance(st, phase)
    elif role == ROLE_DEP_SURGEON:
        return _dep_surgeon_guidance(st, phase)
    elif role == ROLE_CLASS_SURGEON:
        return _class_surgeon_guidance(st, phase)
    elif role == ROLE_BATCHING_FIXER:
        return _batching_fixer_guidance(st, phase)
    elif role == ROLE_TEST_GUARDIAN:
        return _test_guardian_guidance(st, phase)
    return "No guidance available for this role."


def _commander_guidance(st, phase):
    if phase == PHASE_AUDIT:
        ph = _phase_st(st, phase)
        if not _get(ph, "specialist_invoked"):
            return (
                "Send 'audit_run' to Auditor. The payload must instruct Auditor to scan the "
                "entire codebase and save the report to .github/react18-audit.md with issue counts by category."
            )
        if not _get(ph, "specialist_completed"):
            return "Await Auditor's 'audit_report' message. No new message to send."
        return "Audit complete. Transition to dependency phase by advancing internal state (no message needed)."
    elif phase == PHASE_DEPS:
        if not _get(st, "audit_received"):
            return "Wait for audit before proceeding. Ensure 'audit_report' was accepted."
        ph = _phase_st(st, phase)
        if not _get(ph, "specialist_invoked"):
            return (
                "Send 'audit_run' to DepSurgeon. Payload must instruct: read .github/react18-audit.md, "
                "upgrade to react@18.3.1 react-dom@18.3.1, RTL v14, resolve peer deps, return GO/NO-GO."
            )
        if not _get(ph, "specialist_completed"):
            return "Await DepSurgeon's 'go_nogo' message."
        return "Dependency phase complete. Transition to class-surgery phase internally."
    elif phase == PHASE_CLASS:
        if not _get(st, "dep_go_received"):
            return "Wait for dependency GO before advancing."
        ph = _phase_st(st, phase)
        if not _get(ph, "specialist_invoked"):
            return (
                "Send 'audit_run' to ClassSurgeon. Payload must instruct: read audit report, migrate all unsafe "
                "lifecycles, legacy context, string refs, findDOMNode, ReactDOM.render->createRoot, zero deprecated patterns."
            )
        if not _get(ph, "specialist_completed"):
            return "Await ClassSurgeon's 'class_surgery_done' message."
        return "Class surgery complete. Transition to batching phase internally."
    elif phase == PHASE_BATCHING:
        if not _get(st, "class_done_received"):
            return "Wait for class surgery completion."
        ph = _phase_st(st, phase)
        if not _get(ph, "specialist_invoked"):
            return (
                "Send 'audit_run' to BatchingFixer. Payload: read audit report, find async setState chains, "
                "add flushSync where needed, confirm zero runtime state-order bugs."
            )
        if not _get(ph, "specialist_completed"):
            return "Await BatchingFixer's 'batching_done' message."
        return "Batching complete. Transition to tests phase internally."
    elif phase == PHASE_TESTS:
        if not _get(st, "batching_done_received"):
            return "Wait for batching completion."
        ph = _phase_st(st, phase)
        if not _get(ph, "specialist_invoked"):
            return (
                "Send 'audit_run' to TestGuardian. Payload: run full test suite, fix all failures, "
                "loop until zero failures. Return 'test_done' with final passing output."
            )
        if _get(st, "tests_passed_received"):
            return "Tests passed. Transition to done phase and then send 'sign_off' to yourself (Commander)."
        if _get(st, "test_retry_target"):
            tgt = _get(st, "test_retry_target")
            return (
                f"Send 'reinvoke' to {tgt} with regression details from failed test run. "
                "Instruct them to fix issues and then send 'test_done' when resolved. "
                f"Payload must describe which tests failed and reference {tgt}'s areas."
            )
        return "Await TestGuardian's 'test_done' message."
    elif phase == PHASE_DONE:
        if _get(st, "tests_passed_received") and not _get(st, "signoff_complete"):
            return "All gates passed. Sign off by sending 'sign_off' to yourself (Commander)."
        return "Migration complete."
    return "Unknown phase."


def _auditor_guidance(st, phase):
    if phase == PHASE_AUDIT:
        ph = _phase_st(st, phase)
        if _get(ph, "specialist_invoked") and not _get(ph, "specialist_completed"):
            return (
                "Send 'audit_report' to Commander. Payload must include path to .github/react18-audit.md "
                "and issue counts broken down by category (unsafe lifecycles, legacy context, string refs, "
                "findDOMNode, ReactDOM.render, batching vulnerabilities, dependency issues)."
            )
    return "No action. Wait for Commander's invocation via 'audit_run'."


def _dep_surgeon_guidance(st, phase):
    if phase == PHASE_DEPS:
        ph = _phase_st(st, phase)
        if _get(ph, "specialist_invoked") and not _get(ph, "specialist_completed"):
            return (
                "Send 'go_nogo' to Commander. Payload must state GO or NO-GO, confirm exact react@18.3.1 and "
                "react-dom@18.3.1 versions, RTL v14 upgrade, 0 peer dependency errors, and note any blockers."
            )
    return "No action. Wait for Commander."


def _class_surgeon_guidance(st, phase):
    if phase == PHASE_CLASS:
        ph = _phase_st(st, phase)
        if _get(ph, "specialist_invoked") and not _get(ph, "specialist_completed"):
            return (
                "Send 'class_surgery_done' to Commander. Confirm: all componentWillMount/ReceiveProps/Update migrated, "
                "legacy context->createContext, string refs->createRef, findDOMNode removed, ReactDOM.render->createRoot, "
                "zero deprecated patterns in source, build succeeds."
            )
    if phase == PHASE_TESTS and _get(st, "test_retry_target") == ROLE_CLASS_SURGEON:
        return (
            "Receive 'reinvoke' from Commander with regression details. Fix the reported issues in source files "
            "(do NOT touch test files), then send 'test_done' to Commander confirming 0 test failures."
        )
    return "No action. Wait for Commander."


def _batching_fixer_guidance(st, phase):
    if phase == PHASE_BATCHING:
        ph = _phase_st(st, phase)
        if _get(ph, "specialist_invoked") and not _get(ph, "specialist_completed"):
            return (
                "Send 'batching_done' to Commander. Confirm: async setState chains audited, flushSync insertions "
                "counted where semantically required, no runtime state-order bugs remain."
            )
    if phase == PHASE_TESTS and _get(st, "test_retry_target") == ROLE_BATCHING_FIXER:
        return (
            "Receive 'reinvoke' from Commander with test regression details. Fix batching-related issues, "
            "then send 'test_done' to Commander confirming 0 test failures."
        )
    return "No action. Wait for Commander."


def _test_guardian_guidance(st, phase):
    if phase == PHASE_TESTS:
        ph = _phase_st(st, phase)
        if _get(ph, "specialist_invoked") and not _get(ph, "specialist_completed") and not _get(st, "test_retry_target"):
            return (
                "Send 'test_done' to Commander. Payload must include final 'npm test' output showing "
                "0 failures, 0 errors, all test suites green."
            )
    return "No action. Wait for Commander."
