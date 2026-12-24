# SUBMIT
import json
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Agents
# ---------------------------------------------------------------------------
_AUDITOR = "Auditor"
_DEP_SURGEON = "DepSurgeon"
_CLASS_SURGEON = "ClassSurgeon"
_BATCHING_FIXER = "BatchingFixer"
_TEST_GUARDIAN = "TestGuardian"
_COMMANDER = "Commander"

_ALL_ROLES = [_COMMANDER, _AUDITOR, _DEP_SURGEON, _CLASS_SURGEON, _BATCHING_FIXER, _TEST_GUARDIAN]

# ---------------------------------------------------------------------------
# Recognised message labels
# ---------------------------------------------------------------------------
# Commander → agent start signals
_START_AUDIT = "start_audit"
_START_DEPS = "start_dep_surgery"
_START_CLASS = "start_class_surgery"
_START_BATCHING = "start_batching"
_START_TESTS = "start_tests"
# Commander → agent re-invoke signals (after test failure)
_REINVOKE_CLASS = "reinvoke_class_surgeon"
_REINVOKE_BATCHING = "reinvoke_batching_fixer"
_REINVOKE_TESTS = "reinvoke_test_guardian"
# Commander self‑sign‑off
_SIGN_OFF = "sign_off_migration"
# Agent → Commander completion reports
_AUDIT_DONE = "audit_done"
_DEP_GO = "dep_surgeon_go"
_DEP_NOGO = "dep_surgeon_no_go"
_CLASS_DONE = "class_surgery_done"
_BATCHING_DONE = "batching_done"
_TESTS_PASS = "test_guardian_passed"
_TESTS_FAIL = "test_guardian_failed"

# ---------------------------------------------------------------------------
# Pipeline phases
# ---------------------------------------------------------------------------
_PHASES = [
    "init",
    "audit",
    "deps",
    "class_surgery",
    "batching",
    "tests",
    "done",
    "sign_off",
]

# max re‑invocations per surgeon when tests fail
_MAX_REINVOCATIONS = 3


# ---------------------------------------------------------------------------
# State helpers – plain dict manipulation only (no setattr mutability)
# ---------------------------------------------------------------------------

def _get_phase(s: dict) -> str:
    return s.get("phase", "init")


def _set_phase(s: dict, phase: str) -> dict:
    s = dict(s)
    s["phase"] = phase
    return s


def _is_terminal_phase(phase: str) -> bool:
    return phase == "sign_off"


def _next_phase(phase: str) -> Optional[str]:
    try:
        idx = _PHASES.index(phase)
    except ValueError:
        return None
    return _PHASES[idx + 1] if idx + 1 < len(_PHASES) else None


# ---------------------------------------------------------------------------
# Required API
# ---------------------------------------------------------------------------

def initial_state(config: dict) -> dict:
    """Return a fresh coordinator state (always JSON‑serialisable)."""
    return {
        "phase": "init",
        "audit_done": False,
        "dep_surgeon_go": False,
        "class_surgery_done": False,
        "batching_done": False,
        "tests_passing": False,
        "class_surgery_invocations": 0,
        "batching_invocations": 0,
        "test_invocations": 0,
        "signed_off": False,
        "max_reinvocations": _MAX_REINVOCATIONS,
    }


def eligible_roles(state: dict) -> List[str]:
    """Roles that may legally send a message right now."""
    phase = _get_phase(state)
    s = state

    if s.get("signed_off"):
        return []          # terminal – no further messages

    # Commander can *always* speak (to start, re‑invoke, or sign‑off).
    # Workers can only speak when they are the active worker for the current
    # phase and have not yet reported completion.
    base = [_COMMANDER]

    if phase == "audit" and not s.get("audit_done"):
        base.append(_AUDITOR)

    if phase == "deps" and not s.get("dep_surgeon_go"):
        base.append(_DEP_SURGEON)

    if phase == "class_surgery" and not s.get("class_surgery_done"):
        base.append(_CLASS_SURGEON)

    if phase == "batching" and not s.get("batching_done"):
        base.append(_BATCHING_FIXER)

    if phase == "tests":
        # TestGuardian can report pass or fail even after a previous
        # attempt, but only while we are still in the 'tests' phase.
        base.append(_TEST_GUARDIAN)

    return base


def evaluate(state: dict, message: dict) -> Dict[str, Any]:
    """Validate a proposed message and, if accepted, return next state."""
    s = dict(state)               # work on a copy
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")

    def accept(updates: Dict) -> Dict:
        """Return accepted dict with updated state fields."""
        new_s = dict(s)           # fresh copy from captured outer
        for k, v in updates.items():
            new_s[k] = v
        return {"accepted": True, "reason": "ok", "state": new_s}

    def reject(reason: str) -> Dict:
        return {"accepted": False, "reason": reason, "state": dict(s)}

    # ------------------------------------------------------------------
    # Commander‑issued actions
    # ------------------------------------------------------------------
    if sender == _COMMANDER:
        # ---- Sign‑off (self‑addressed) ----
        if label == _SIGN_OFF and receiver == _COMMANDER:
            if _get_phase(s) != "done":
                return reject("Sign-off only allowed after test results are known")
            if not s.get("tests_passing"):
                return reject("Cannot sign off while tests are failing")
            return accept({"signed_off": True, "phase": "sign_off"})

        # ---- Phase‑start commands ----
        if label == _START_AUDIT and receiver == _AUDITOR:
            if _get_phase(s) != "init":
                return reject("Audit can only start from init phase")
            return accept({"phase": "audit", "audit_done": False})

        if label == _START_DEPS and receiver == _DEP_SURGEON:
            if _get_phase(s) != "audit" or not s.get("audit_done"):
                return reject("Cannot start dependency surgery before audit completes")
            return accept({"phase": "deps", "dep_surgeon_go": False})

        if label == _START_CLASS and receiver == _CLASS_SURGEON:
            if _get_phase(s) != "deps" or not s.get("dep_surgeon_go"):
                return reject("Cannot start class surgery before deps GO is received")
            return accept({
                "phase": "class_surgery",
                "class_surgery_done": False,
                "class_surgery_invocations": s.get("class_surgery_invocations", 0) + 1,
            })

        if label == _START_BATCHING and receiver == _BATCHING_FIXER:
            if _get_phase(s) != "class_surgery" or not s.get("class_surgery_done"):
                return reject("Cannot start batching fixes before class surgery completes")
            return accept({
                "phase": "batching",
                "batching_done": False,
                "batching_invocations": s.get("batching_invocations", 0) + 1,
            })

        if label == _START_TESTS and receiver == _TEST_GUARDIAN:
            if _get_phase(s) != "batching" or not s.get("batching_done"):
                return reject("Cannot start tests before batching completes")
            return accept({
                "phase": "tests",
                "tests_passing": False,
                "test_invocations": s.get("test_invocations", 0) + 1,
            })

        # ---- Re‑invocations after test failure (only from 'done' phase) ----
        max_reinv = s.get("max_reinvocations", _MAX_REINVOCATIONS)
        if _get_phase(s) != "done":
            return reject(f"Commander label '{label}' not allowed in phase {_get_phase(s)}")
        if s.get("tests_passing"):
            return reject("Tests are passing – re-invocation unnecessary")

        if label == _REINVOKE_CLASS and receiver == _CLASS_SURGEON:
            if s.get("class_surgery_invocations", 0) >= max_reinv:
                return reject("Max class-surgery re-invocations reached")
            return accept({
                "phase": "class_surgery",
                "class_surgery_done": False,
                "class_surgery_invocations": s.get("class_surgery_invocations", 0) + 1,
                "tests_passing": False,
            })

        if label == _REINVOKE_BATCHING and receiver == _BATCHING_FIXER:
            if s.get("batching_invocations", 0) >= max_reinv:
                return reject("Max batching re-invocations reached")
            return accept({
                "phase": "batching",
                "batching_done": False,
                "batching_invocations": s.get("batching_invocations", 0) + 1,
                "tests_passing": False,
            })

        if label == _REINVOKE_TESTS and receiver == _TEST_GUARDIAN:
            if s.get("test_invocations", 0) >= max_reinv:
                return reject("Max test re-invocations reached")
            return accept({
                "phase": "tests",
                "tests_passing": False,
                "test_invocations": s.get("test_invocations", 0) + 1,
            })

        return reject(f"Unknown Commander message label '{label}' to {receiver}")

    # ------------------------------------------------------------------
    # Agent → Commander completion reports
    # ------------------------------------------------------------------
    if receiver != _COMMANDER:
        return reject(f"Only Commander can receive completion reports, got {receiver}")

    phase = _get_phase(s)

    if sender == _AUDITOR:
        if phase != "audit":
            return reject("Auditor can only report during audit phase")
        if label != _AUDIT_DONE:
            return reject(f"Auditor must use '{_AUDIT_DONE}' label")
        return accept({"audit_done": True})

    if sender == _DEP_SURGEON:
        if phase != "deps":
            return reject("DepSurgeon can only report during deps phase")
        if label not in (_DEP_GO, _DEP_NOGO):
            return reject(f"DepSurgeon must use '{_DEP_GO}' or '{_DEP_NOGO}'")
        if label == _DEP_GO:
            return accept({"dep_surgeon_go": True})
        else:
            # NO-GO → restart audit (dependencies can't be fixed yet)
            return accept({"phase": "audit", "audit_done": False, "dep_surgeon_go": False})

    if sender == _CLASS_SURGEON:
        if phase != "class_surgery":
            return reject("ClassSurgeon can only report during class_surgery phase")
        if label != _CLASS_DONE:
            return reject(f"ClassSurgeon must use '{_CLASS_DONE}' label")
        return accept({"class_surgery_done": True})

    if sender == _BATCHING_FIXER:
        if phase != "batching":
            return reject("BatchingFixer can only report during batching phase")
        if label != _BATCHING_DONE:
            return reject(f"BatchingFixer must use '{_BATCHING_DONE}' label")
        return accept({"batching_done": True})

    if sender == _TEST_GUARDIAN:
        if phase != "tests":
            return reject("TestGuardian can only report during tests phase")
        if label not in (_TESTS_PASS, _TESTS_FAIL):
            return reject(f"TestGuardian must use '{_TESTS_PASS}' or '{_TESTS_FAIL}'")
        if label == _TESTS_PASS:
            return accept({"tests_passing": True, "phase": "done"})
        else:
            return accept({"tests_passing": False, "phase": "done"})

    return reject(f"Unrecognised message: {sender}→{receiver} label='{label}'")


def is_terminal(state: dict) -> Dict[str, Any]:
    """Return (complete, outcome)."""
    s = state
    if s.get("signed_off"):
        return {"complete": True, "outcome": "migration_signed_off"}
    # Deadlock detection: all re‑invocation budgets exhausted and tests still failing
    if (
        _get_phase(s) == "done"
        and not s.get("tests_passing")
        and s.get("class_surgery_invocations", 0) >= s.get("max_reinvocations", _MAX_REINVOCATIONS)
        and s.get("batching_invocations", 0) >= s.get("max_reinvocations", _MAX_REINVOCATIONS)
        and s.get("test_invocations", 0) >= s.get("max_reinvocations", _MAX_REINVOCATIONS)
    ):
        return {"complete": True, "outcome": "deadlock_cannot_pass_tests"}
    return {"complete": False, "outcome": ""}


def action_request(state: dict, role: str) -> str:
    """Return the exact coordination prompt for *role* to send the one
    legal message that evaluate() will accept right now."""
    s = state
    phase = _get_phase(s)

    # ------------------------------------------------------------------
    # Commander
    # ------------------------------------------------------------------
    if role == _COMMANDER:
        if phase == "init":
            return (
                f"Send '{_START_AUDIT}' to {_AUDITOR}. "
                "Payload: Scan the entire codebase for React 18 migration issues "
                "and save the full report to .github/react18-audit.md. "
                f"Then send '{_AUDIT_DONE}' to {_COMMANDER}."
            )

        if phase == "audit":
            if not s.get("audit_done"):
                return f"Wait for {_AUDITOR} to send '{_AUDIT_DONE}' to you."
            return (
                f"Send '{_START_DEPS}' to {_DEP_SURGEON}. "
                "Payload: Read .github/react18-audit.md, upgrade to react@18.3.1 "
                "and react-dom@18.3.1, upgrade all compatible libraries, resolve "
                f"peer conflicts. Report back with '{_DEP_GO}' or '{_DEP_NOGO}'."
            )

        if phase == "deps":
            if not s.get("dep_surgeon_go"):
                return f"Wait for {_DEP_SURGEON} to send '{_DEP_GO}' to you."
            return (
                f"Send '{_START_CLASS}' to {_CLASS_SURGEON}. "
                "Payload: Migrate all unsafe lifecycle methods, legacy context, "
                "string refs, findDOMNode, and ReactDOM.render. "
                f"Report back with '{_CLASS_DONE}'."
            )

        if phase == "class_surgery":
            if not s.get("class_surgery_done"):
                return f"Wait for {_CLASS_SURGEON} to send '{_CLASS_DONE}' to you."
            return (
                f"Send '{_START_BATCHING}' to {_BATCHING_FIXER}. "
                "Payload: Fix all automatic batching vulnerabilities identified in "
                f"the audit. Report back with '{_BATCHING_DONE}'."
            )

        if phase == "batching":
            if not s.get("batching_done"):
                return f"Wait for {_BATCHING_FIXER} to send '{_BATCHING_DONE}' to you."
            return (
                f"Send '{_START_TESTS}' to {_TEST_GUARDIAN}. "
                "Payload: Run the full test suite, fix all failures for React 18. "
                f"Report back with '{_TESTS_PASS}' or '{_TESTS_FAIL}'."
            )

        if phase == "tests":
            return f"Wait for {_TEST_GUARDIAN} to report '{_TESTS_PASS}' or '{_TESTS_FAIL}'."

        if phase == "done":
            if s.get("tests_passing"):
                return (
                    f"Send '{_SIGN_OFF}' to yourself ({_COMMANDER}) to complete "
                    "the migration."
                )
            # Tests failed – re‑invoke responsible surgeons in order
            max_r = s.get("max_reinvocations", _MAX_REINVOCATIONS)
            if s.get("class_surgery_invocations", 0) < max_r:
                return (
                    f"Send '{_REINVOKE_CLASS}' to {_CLASS_SURGEON}. "
                    "Payload: Tests are failing – fix remaining class component issues."
                )
            if s.get("batching_invocations", 0) < max_r:
                return (
                    f"Send '{_REINVOKE_BATCHING}' to {_BATCHING_FIXER}. "
                    "Payload: Tests are failing – fix remaining batching issues."
                )
            if s.get("test_invocations", 0) < max_r:
                return (
                    f"Send '{_REINVOKE_TESTS}' to {_TEST_GUARDIAN}. "
                    "Payload: Tests are still failing – fix remaining test compatibility issues."
                )
            return "All re-invocation limits reached. No allowed action – deadlock."

        return f"Commander has no action in phase '{phase}'."

    # ------------------------------------------------------------------
    # Auditor
    # ------------------------------------------------------------------
    if role == _AUDITOR:
        if phase == "audit" and not s.get("audit_done"):
            return (
                f"Send '{_AUDIT_DONE}' to {_COMMANDER} with a summary of audit findings."
            )
        return "Auditor: no pending action."

    # ------------------------------------------------------------------
    # DepSurgeon
    # ------------------------------------------------------------------
    if role == _DEP_SURGEON:
        if phase == "deps" and not s.get("dep_surgeon_go"):
            return (
                f"Send '{_DEP_GO}' to {_COMMANDER} if all dependencies upgraded to "
                f"React 18.3.1 with zero peer errors. Otherwise send '{_DEP_NOGO}'."
            )
        return "DepSurgeon: no pending action."

    # ------------------------------------------------------------------
    # ClassSurgeon
    # ------------------------------------------------------------------
    if role == _CLASS_SURGEON:
        if phase == "class_surgery" and not s.get("class_surgery_done"):
            return (
                f"Send '{_CLASS_DONE}' to {_COMMANDER} after migrating all class "
                "component patterns and confirming zero deprecated patterns remain."
            )
        return "ClassSurgeon: no pending action."

    # ------------------------------------------------------------------
    # BatchingFixer
    # ------------------------------------------------------------------
    if role == _BATCHING_FIXER:
        if phase == "batching" and not s.get("batching_done"):
            return (
                f"Send '{_BATCHING_DONE}' to {_COMMANDER} after fixing all "
                "automatic batching vulnerabilities."
            )
        return "BatchingFixer: no pending action."

    # ------------------------------------------------------------------
    # TestGuardian
    # ------------------------------------------------------------------
    if role == _TEST_GUARDIAN:
        if phase == "tests":
            return (
                f"Send '{_TESTS_PASS}' to {_COMMANDER} if all tests pass with "
                f"zero failures. Otherwise send '{_TESTS_FAIL}'."
            )
        return "TestGuardian: no pending action."

    return f"No action available for role '{role}' in phase '{phase}'."
