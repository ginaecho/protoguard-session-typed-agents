# SUBMIT
import json
from enum import Enum, auto
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field, asdict

# ---------------------------------------------------------------------------
# Phase definitions (ordered pipeline)
# ---------------------------------------------------------------------------

class Phase(Enum):
    AUDIT = "audit"
    DEPS = "deps"
    CLASS_SURGERY = "class_surgery"
    BATCHING = "batching"
    TESTS = "tests"
    DONE = "done"

    def next(self) -> Optional["Phase"]:
        order = list(Phase)
        idx = order.index(self)
        return order[idx + 1] if idx + 1 < len(order) else None

# ---------------------------------------------------------------------------
# Surgery target for regression loops
# ---------------------------------------------------------------------------

class SurgeryTarget(Enum):
    NONE = "none"
    CLASS = "class"
    BATCHING = "batching"

# ---------------------------------------------------------------------------
# Per-phase worker mapping
# ---------------------------------------------------------------------------

PHASE_WORKER: Dict[Phase, str] = {
    Phase.AUDIT: "Auditor",
    Phase.DEPS: "DepSurgeon",
    Phase.CLASS_SURGERY: "ClassSurgeon",
    Phase.BATCHING: "BatchingFixer",
    Phase.TESTS: "TestGuardian",
}

EXPECTED_RETURN_LABELS: Dict[Phase, List[str]] = {
    Phase.AUDIT: ["audit_report"],
    Phase.DEPS: ["dep_upgrade_result"],
    Phase.CLASS_SURGERY: ["class_surgery_result"],
    Phase.BATCHING: ["batching_fix_result"],
    Phase.TESTS: ["test_verdict"],
}

REINVOKE_LABEL = "reinvoke"

# Commander dispatch labels
DISPATCH_LABELS: Dict[Phase, str] = {
    Phase.AUDIT: "audit",
    Phase.DEPS: "deps",
    Phase.CLASS_SURGERY: "class_surgery",
    Phase.BATCHING: "batching",
    Phase.TESTS: "tests",
}

# ---------------------------------------------------------------------------
# Helper: parse a worker payload for positive/negative signs.
# ---------------------------------------------------------------------------

def _payload_indicates_success(payload: str, phase: Phase) -> bool:
    """Conservative substring check based on skill-defined outputs."""
    lower = payload.lower()
    if phase == Phase.DEPS:
        # DepSurgeon prefixes with "GO" or "NO-GO"
        return lower.strip().startswith("go")
    if phase == Phase.AUDIT:
        # Auditor returns issue counts and saves report
        return ("report" in lower or "audit" in lower) and "issue" in lower
    if phase == Phase.CLASS_SURGERY:
        return "0" in lower or "zero" in lower or "complete" in lower
    if phase == Phase.BATCHING:
        return "complete" in lower or "confirmed" in lower
    if phase == Phase.TESTS:
        # TestGuardian returns only when zero failures
        return ("0 failures" in lower or "pass" in lower.split() or "passing" in lower or "passes" in lower)
    return False


def _test_failure_indicates_class_surgeon(payload: str) -> bool:
    lower = payload.lower()
    return any(w in lower for w in [
        "unsafe_", "componentwill", "finddomnode", "string ref",
        "legacy context", "class component", "lifecycle", "deprecated"
    ])

def _test_failure_indicates_batching(payload: str) -> bool:
    lower = payload.lower()
    return any(w in lower for w in [
        "batching", "setstate order", "intermediate render",
        "flushsync", "async setstate", "state not updating"
    ])

# ---------------------------------------------------------------------------
# State — serialisable dict-based for JSON compatibility
# ---------------------------------------------------------------------------

def _make_state_dict(
    phase: str = "audit",
    worker_dispatched: bool = False,
    pending_reinvoke: str = "none",
    audit_passed: bool = False,
    deps_passed: bool = False,
    class_surgery_passed: bool = False,
    batching_passed: bool = False,
    tests_passed: bool = False,
    last_test_failure_payload: str = "",
    reattempt_count: int = 0,
    stall_count: int = 0,
) -> Dict[str, Any]:
    return {
        "phase": phase,
        "worker_dispatched": worker_dispatched,
        "pending_reinvoke": pending_reinvoke,
        "audit_passed": audit_passed,
        "deps_passed": deps_passed,
        "class_surgery_passed": class_surgery_passed,
        "batching_passed": batching_passed,
        "tests_passed": tests_passed,
        "last_test_failure_payload": last_test_failure_payload,
        "reattempt_count": reattempt_count,
        "stall_count": stall_count,
    }

# ---------------------------------------------------------------------------
# API Functions
# ---------------------------------------------------------------------------

def initial_state(config: dict) -> dict:
    """Return JSON-serialisable initial state."""
    return _make_state_dict(phase="audit")


def eligible_roles(state: dict) -> List[str]:
    """Return list of role names that can legally propose a message now."""
    roles: List[str] = []
    phase = Phase(state["phase"])
    pending = SurgeryTarget(state["pending_reinvoke"])

    if phase == Phase.DONE:
        return []  # No further actions needed

    # Regression loop active
    if pending != SurgeryTarget.NONE:
        target_role = "ClassSurgeon" if pending == SurgeryTarget.CLASS else "BatchingFixer"
        if not state["worker_dispatched"]:
            roles.append("Commander")  # Must send reinvoke
        else:
            roles.append(target_role)  # Surgeon must respond
        return roles

    # Normal pipeline
    if not state["worker_dispatched"]:
        roles.append("Commander")  # Must dispatch worker
    else:
        worker = PHASE_WORKER.get(phase)
        if worker:
            roles.append(worker)  # Worker must report back

    return roles


def evaluate(state: dict, message: dict) -> dict:
    """
    Evaluate a proposed message. Returns {"accepted": bool, "reason": str, "state": dict}.
    The next state is returned on acceptance, original state on rejection.
    """
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = str(message.get("payload", ""))

    def reject(reason: str) -> dict:
        return {"accepted": False, "reason": reason, "state": state}

    phase = Phase(state["phase"])
    pending = SurgeryTarget(state["pending_reinvoke"])
    worker = PHASE_WORKER.get(phase)

    # --------------------------------------------------------------
    # 1. Regression loop handling
    # --------------------------------------------------------------
    if pending != SurgeryTarget.NONE:
        target_role = "ClassSurgeon" if pending == SurgeryTarget.CLASS else "BatchingFixer"
        target_phase = Phase.CLASS_SURGERY if pending == SurgeryTarget.CLASS else Phase.BATCHING

        # Commander sends reinvoke
        if sender == "Commander" and receiver == target_role and label == REINVOKE_LABEL:
            if state["worker_dispatched"]:
                return reject("Worker already dispatched")
            new_state = _make_state_dict(
                phase=phase.value,
                worker_dispatched=True,
                pending_reinvoke=pending.value,
                audit_passed=state["audit_passed"],
                deps_passed=state["deps_passed"],
                class_surgery_passed=state["class_surgery_passed"],
                batching_passed=state["batching_passed"],
                tests_passed=False,
                last_test_failure_payload=state["last_test_failure_payload"],
                reattempt_count=state["reattempt_count"] + 1,
            )
            return {"accepted": True, "reason": f"Reinvoke dispatched to {target_role}", "state": new_state}

        # Surgeon responds
        expected_labels = EXPECTED_RETURN_LABELS[target_phase]
        if sender == target_role and receiver == "Commander" and label in expected_labels:
            if not state["worker_dispatched"]:
                return reject("Worker not dispatched")
            success = _payload_indicates_success(payload, target_phase)
            new_state = _make_state_dict(
                phase="tests",  # Return to test phase
                worker_dispatched=False,
                pending_reinvoke="none",
                audit_passed=state["audit_passed"],
                deps_passed=state["deps_passed"],
                class_surgery_passed=state["class_surgery_passed"] or (pending == SurgeryTarget.CLASS and success),
                batching_passed=state["batching_passed"] or (pending == SurgeryTarget.BATCHING and success),
                tests_passed=False,
                last_test_failure_payload="",
                reattempt_count=state["reattempt_count"],
            )
            return {"accepted": True, "reason": "Reinvoke report received", "state": new_state}

        return reject(f"Unexpected message in reinvoke loop: {sender}→{receiver} label={label}")

    # --------------------------------------------------------------
    # 2. Normal pipeline
    # --------------------------------------------------------------

    # A. Commander dispatch
    if sender == "Commander" and not state["worker_dispatched"]:
        if receiver != worker:
            return reject(f"Commander must dispatch {worker} for phase {phase.value}, not {receiver}")
        allowed_labels = {DISPATCH_LABELS.get(phase, ""), "start", "command"}
        if label not in allowed_labels:
            return reject(f"Invalid dispatch label '{label}' for phase {phase.value}. Expected one of {allowed_labels}")
        new_state = _make_state_dict(
            phase=phase.value,
            worker_dispatched=True,
            pending_reinvoke="none",
            audit_passed=state["audit_passed"],
            deps_passed=state["deps_passed"],
            class_surgery_passed=state["class_surgery_passed"],
            batching_passed=state["batching_passed"],
            tests_passed=state["tests_passed"],
            reattempt_count=state["reattempt_count"],
        )
        return {"accepted": True, "reason": f"Worker {receiver} dispatched for phase {phase.value}", "state": new_state}

    # B. Worker report
    if sender == worker and receiver == "Commander" and state["worker_dispatched"]:
        expected_labels = EXPECTED_RETURN_LABELS.get(phase, [])
        if label not in expected_labels:
            return reject(f"Unexpected label '{label}' from {worker}. Expected one of {expected_labels}")

        success = _payload_indicates_success(payload, phase)

        if phase == Phase.AUDIT:
            new_state = _make_state_dict(
                phase=Phase.DEPS.value if success else phase.value,
                worker_dispatched=False,
                audit_passed=success,
            )
            return {"accepted": True, "reason": "Audit report processed", "state": new_state}

        if phase == Phase.DEPS:
            new_state = _make_state_dict(
                phase=Phase.CLASS_SURGERY.value if success else phase.value,
                worker_dispatched=False,
                audit_passed=state["audit_passed"],
                deps_passed=success,
            )
            return {"accepted": True, "reason": "Dep upgrade result processed", "state": new_state}

        if phase == Phase.CLASS_SURGERY:
            new_state = _make_state_dict(
                phase=Phase.BATCHING.value if success else phase.value,
                worker_dispatched=False,
                audit_passed=state["audit_passed"],
                deps_passed=state["deps_passed"],
                class_surgery_passed=success,
            )
            return {"accepted": True, "reason": "Class surgery result processed", "state": new_state}

        if phase == Phase.BATCHING:
            new_state = _make_state_dict(
                phase=Phase.TESTS.value if success else phase.value,
                worker_dispatched=False,
                audit_passed=state["audit_passed"],
                deps_passed=state["deps_passed"],
                class_surgery_passed=state["class_surgery_passed"],
                batching_passed=success,
            )
            return {"accepted": True, "reason": "Batching fix result processed", "state": new_state}

        if phase == Phase.TESTS:
            if success:
                new_state = _make_state_dict(
                    phase=Phase.DONE.value,
                    worker_dispatched=False,
                    audit_passed=state["audit_passed"],
                    deps_passed=state["deps_passed"],
                    class_surgery_passed=state["class_surgery_passed"],
                    batching_passed=state["batching_passed"],
                    tests_passed=True,
                )
                return {"accepted": True, "reason": "All tests passed — migration complete", "state": new_state}
            else:
                # Determine which surgeon to re-invoke
                lower = payload.lower()
                if _test_failure_indicates_batching(payload):
                    new_target = SurgeryTarget.BATCHING
                elif _test_failure_indicates_class_surgeon(payload):
                    new_target = SurgeryTarget.CLASS
                else:
                    new_target = SurgeryTarget.CLASS  # Default: class surgeon for unknown failures

                # Check for excessive reattempts (guard against infinite loops)
                reattempts = state.get("reattempt_count", 0) + 1
                if reattempts > 6:
                    # Deadlock: too many reattempts without progress
                    return reject(f"Excessive reattempts ({reattempts}) without test success. Deadlock detected.")

                new_state = _make_state_dict(
                    phase=phase.value,
                    worker_dispatched=False,
                    pending_reinvoke=new_target.value,
                    audit_passed=state["audit_passed"],
                    deps_passed=state["deps_passed"],
                    class_surgery_passed=state["class_surgery_passed"],
                    batching_passed=state["batching_passed"],
                    tests_passed=False,
                    last_test_failure_payload=payload,
                    reattempt_count=reattempts,
                )
                return {"accepted": True, "reason": f"Test failure — preparing to re-invoke {new_target.value} surgeon", "state": new_state}

    return reject(f"Unexpected message: {sender}→{receiver} label={label} in phase {phase.value}")


def is_terminal(state: dict) -> dict:
    """Check if the migration process is complete."""
    phase = Phase(state["phase"])
    if phase == Phase.DONE and state["tests_passed"]:
        return {"complete": True, "outcome": "Migration successfully completed — all phases passed and tests are green."}
    return {"complete": False, "outcome": f"Migration in progress — current phase: {phase.value}"}


def action_request(state: dict, role: str) -> str:
    """Provide coordination guidance to the given role for their next action."""
    phase = Phase(state["phase"])
    pending = SurgeryTarget(state["pending_reinvoke"])

    # -------------------------------------------------------------------
    # Regression loop guidance
    # -------------------------------------------------------------------
    if pending != SurgeryTarget.NONE:
        target_role = "ClassSurgeon" if pending == SurgeryTarget.CLASS else "BatchingFixer"
        target_phase = Phase.CLASS_SURGERY if pending == SurgeryTarget.CLASS else Phase.BATCHING
        return_label = EXPECTED_RETURN_LABELS[target_phase][0]

        if role == "Commander":
            return (
                f"Tests have failed. The failure payload suggests that {target_role} must fix remaining issues.\n"
                f"Send a message to '{target_role}' with label '{REINVOKE_LABEL}'.\n"
                f"The payload must describe the specific test failures and ask them to fix the root cause:\n\n"
                f"{state['last_test_failure_payload']}\n\n"
                f"After the fix, {target_role} should send back '{return_label}' to Commander."
            )
        if role == target_role:
            return (
                f"You have been re-invoked to fix test failures from the {target_phase.value} phase.\n"
                f"Read the Commander's reinvoke payload carefully — it describes the specific failures.\n"
                f"Apply the required fixes following your skill instructions for {target_phase.value}.\n"
                f"Send your completion report to 'Commander' with label '{return_label}'.\n"
                f"Include counts of changes made and evidence that the failures are resolved."
            )
        return ""

    # -------------------------------------------------------------------
    # Normal pipeline guidance
    # -------------------------------------------------------------------
    if role == "Commander":
        if phase == Phase.DONE:
            return "All phases complete. No further actions needed. The migration is signed off."

        worker = PHASE_WORKER.get(phase, "unknown")
        dispatch_label = DISPATCH_LABELS.get(phase, "command")

        instructions: Dict[Phase, str] = {
            Phase.AUDIT: (
                f"Dispatch the auditor '{worker}'.\n"
                f"Send a message to '{worker}' with label '{dispatch_label}'.\n"
                f"Payload: Full audit instruction to scan the entire codebase for React 18 migration issues.\n"
                f"Must request saving the report to .github/react18-audit.md with issue counts by category."
            ),
            Phase.DEPS: (
                f"Dispatch the dependency surgeon '{worker}'.\n"
                f"Send a message to '{worker}' with label '{dispatch_label}'.\n"
                f"Payload: Read .github/react18-audit.md and upgrade to react@18.3.1/react-dom@18.3.1 plus all compatible packages.\n"
                f"Return GO or NO-GO with exact installed versions and evidence of zero peer errors."
            ),
            Phase.CLASS_SURGERY: (
                f"Dispatch the class surgeon '{worker}'.\n"
                f"Send a message to '{worker}' with label '{dispatch_label}'.\n"
                f"Payload: Read the audit report and migrate every unsafe lifecycle, legacy context, "
                f"string ref, findDOMNode, and ReactDOM.render pattern. "
                f"Return counts of changes and confirmation of zero deprecated patterns remaining."
            ),
            Phase.BATCHING: (
                f"Dispatch the batching fixer '{worker}'.\n"
                f"Send a message to '{worker}' with label '{dispatch_label}'.\n"
                f"Payload: Audit all async setState chains and add flushSync where intermediate renders are "
                f"semantically required. Return count of flushSync insertions and behavior confirmation."
            ),
            Phase.TESTS: (
                f"Dispatch the test guardian '{worker}'.\n"
                f"Send a message to '{worker}' with label '{dispatch_label}'.\n"
                f"Payload: Fix all failing tests for React 18 — handle RTL v14 changes, batching regressions, "
                f"StrictMode double-calls, and Enzyme rewrites if present. Run the full test suite. "
                f"Return your verdict only when zero failures are achieved."
            ),
        }
        return instructions.get(phase, "No active phase to dispatch for.")

    # -------------------------------------------------------------------
    # Worker guidance (return report)
    # -------------------------------------------------------------------
    worker = PHASE_WORKER.get(phase)
    if role == worker and state["worker_dispatched"]:
        return_label = EXPECTED_RETURN_LABELS.get(phase, ["report"])[0]
        return (
            f"You are the active worker for phase '{phase.value}'.\n"
            f"Complete the work described in the Commander's dispatch message.\n"
            f"When finished, send a message to 'Commander' with label '{return_label}'.\n"
            f"The payload must contain your report, evidence, and outcome as defined in your skill for this phase."
        )

    return ""
