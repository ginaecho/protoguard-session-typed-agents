# SUBMIT
from __future__ import annotations
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from enum import Enum
from copy import deepcopy


# ---------------------------------------------------------------------------
# Phase model – strictly derived from the Commander skill pipeline
# ---------------------------------------------------------------------------
class Phase(str, Enum):
    AUDIT = "audit"
    DEPS = "deps"
    CLASS_SURGERY = "class-surgery"
    BATCHING = "batching"
    TESTS = "tests"
    DONE = "done"

    @classmethod
    def linear_sequence(cls) -> List["Phase"]:
        return [cls.AUDIT, cls.DEPS, cls.CLASS_SURGERY, cls.BATCHING, cls.TESTS]


# Well‑known labels that the controller gates
LABEL_TASK = "run_task"             # Commander → specialist
LABEL_REPORT = "report_results"     # specialist → Commander
LABEL_SIGN_OFF = "sign_off"         # Commander → anyone (terminal action)

ALL_ROLES = [
    "Commander",
    "Auditor",
    "DepSurgeon",
    "ClassSurgeon",
    "BatchingFixer",
    "TestGuardian",
]

ROLE_TO_PHASE = {
    "Auditor": Phase.AUDIT,
    "DepSurgeon": Phase.DEPS,
    "ClassSurgeon": Phase.CLASS_SURGERY,
    "BatchingFixer": Phase.BATCHING,
    "TestGuardian": Phase.TESTS,
}


# ---------------------------------------------------------------------------
# Fresh state factory
# ---------------------------------------------------------------------------
def _fresh_state() -> dict:
    return {
        # Which gate has been *completed* (phase value or None).
        "completed_through": None,
        # Index into Phase.linear_sequence for the next phase to start.
        "next_phase_idx": 0,
        # Currently executing phase (None if no specialist is working).
        "active_phase": None,
        # Has the specialist of the active phase reported?
        "specialist_reported": False,
        # Per‑phase gate keepers
        "audit_done": False,
        "deps_go": False,
        "deps_no_go_reason": "",
        "class_surgery_done": False,
        "batching_done": False,
        "tests_pass": False,
        "test_failures": -1,
        # Regression loop management
        "regression_active": False,
        "regression_target": None,          # "ClassSurgeon" | "BatchingFixer"
        "regression_specialist_reported": False,
        # Terminal
        "signed_off": False,
        "terminal_outcome": "",
        # Bookkeeping
        "current_specialist": None,
    }


# ---------------------------------------------------------------------------
# Controller callbacks
# ---------------------------------------------------------------------------
def initial_state(config: dict) -> Any:
    return _fresh_state()


def eligible_roles(state: dict) -> List[str]:
    """Return distinct role names whose *next* message evaluate() might accept."""
    roles: List[str] = []

    if state.get("signed_off") or state.get("terminal_outcome") == "blocked_deps":
        return []

    # ---------- regression loop ----------
    if state.get("regression_active"):
        if state.get("regression_target") is None:
            # Commander must choose who to re‑invoke
            roles.append("Commander")
        elif not state.get("regression_specialist_reported"):
            # specialist must report
            roles.append(state["regression_target"])
        else:
            # specialist reported → Commander must act again (re‑run tests or sign off)
            roles.append("Commander")
        return roles

    # ---------- normal pipeline ----------
    active = state.get("active_phase")

    # No active phase → Commander starts the next gate.
    if active is None:
        pending = _pending_phase(state)
        if pending is not None:
            roles.append("Commander")
        elif state.get("completed_through") == Phase.TESTS.value and state.get("tests_pass"):
            # All gates done, tests green → Commander must sign off
            roles.append("Commander")
        return roles

    # Active phase exists – the specialist may report if not yet done.
    specialist = _specialist_for_phase(active)
    if specialist and not state.get("specialist_reported"):
        roles.append(specialist)

    # Always let Commander act as a fallback for deadlock avoidance.
    # Rationale: the Commander can decide to abort or re‑issue a task.
    if "Commander" not in roles:
        roles.append("Commander")

    return roles


def evaluate(state: dict, message: dict) -> Dict[str, Any]:
    """Admit or reject a proposed message.  Return {accepted, reason, state}."""
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    # Basic plumbing checks
    if sender not in ALL_ROLES or receiver not in ALL_ROLES:
        return {"accepted": False, "reason": "Unknown role.", "state": state}
    if sender == receiver:
        return {"accepted": False, "reason": "Self‑send not allowed.", "state": state}

    if receiver == "Commander":
        return _eval_to_commander(state, sender, label, payload)
    else:
        return _eval_to_specialist(state, sender, receiver, label, payload)


def is_terminal(state: dict) -> Dict[str, Any]:
    if state.get("signed_off"):
        return {"complete": True, "outcome": state.get("terminal_outcome", "migration_successful")}
    if state.get("terminal_outcome") == "blocked_deps":
        return {"complete": True, "outcome": "migration_blocked_by_dependencies"}
    return {"complete": False, "outcome": ""}


def action_request(state: dict, role: str) -> str:
    """Co‑ordination text for the selected role."""
    if role == "Commander":
        return _commander_prompt(state)

    # --- Specialists --------------------------------------------------------
    # Regression re‑invocation
    if state.get("regression_active") and state.get("regression_target") == role:
        if not state.get("regression_specialist_reported"):
            return _specialist_report_prompt(role, state)

    # Normal active phase
    if state.get("active_phase") == ROLE_TO_PHASE.get(role):
        if not state.get("specialist_reported"):
            return _specialist_report_prompt(role, state)

    # Idle
    return "You have no active task. Wait for the Commander to assign you work."


# ---------------------------------------------------------------------------
# Message evaluation helpers
# ---------------------------------------------------------------------------
def _eval_to_commander(state: dict, sender: str, label: str, payload: str) -> dict:
    """Validate specialist → Commander messages."""
    new = deepcopy(state)

    # ---- Sign‑off by Commander (Commander sends sign_off to any role) ----
    if sender == "Commander" and label == LABEL_SIGN_OFF:
        return _handle_sign_off(new, payload)

    if label != LABEL_REPORT:
        return {"accepted": False,
                "reason": f"Expected label '{LABEL_REPORT}', got '{label}'.",
                "state": state}

    # Determine which phase this report belongs to.
    # 1) Regression loop
    if state.get("regression_active"):
        if sender != state.get("regression_target"):
            return {"accepted": False,
                    "reason": f"Expected report from {state['regression_target']}, not {sender}.",
                    "state": state}
        if state.get("regression_specialist_reported"):
            return {"accepted": False,
                    "reason": f"{sender} already reported in regression.",
                    "state": state}
        return _handle_regression_report(new, sender, payload)

    # 2) Normal pipeline
    active = state.get("active_phase")
    if active is None:
        return {"accepted": False, "reason": "No active phase.", "state": state}
    expected_sender = _specialist_for_phase(active)
    if sender != expected_sender:
        return {"accepted": False,
                "reason": f"Expected report from {expected_sender}, not {sender}.",
                "state": state}
    if state.get("specialist_reported"):
        return {"accepted": False,
                "reason": f"{sender} already reported for this phase.",
                "state": state}
    return _handle_normal_report(new, active, payload)


def _eval_to_specialist(state: dict, sender: str, receiver: str,
                        label: str, payload: str) -> dict:
    """Validate Commander → specialist task assignments."""
    if sender != "Commander":
        return {"accepted": False, "reason": "Only Commander may assign tasks.", "state": state}

    if label != LABEL_TASK:
        # Allow sign_off sent to anyone (already handled above) – but not other labels
        if label == LABEL_SIGN_OFF:
            pass  # handled in _eval_to_commander when sender==Commander
        return {"accepted": False,
                "reason": f"Unknown label '{label}' for task assignment.",
                "state": state}

    new = deepcopy(state)

    # ---- Regression re‑invocation ----
    if state.get("regression_active"):
        if state.get("regression_target") is not None:
            return {"accepted": False,
                    "reason": "A regression specialist is already assigned.",
                    "state": state}
        if receiver not in ("ClassSurgeon", "BatchingFixer"):
            return {"accepted": False,
                    "reason": "Regression loop: may only re‑invoke ClassSurgeon or BatchingFixer.",
                    "state": state}
        new["regression_target"] = receiver
        new["regression_specialist_reported"] = False
        new["current_specialist"] = receiver
        return {"accepted": True,
                "reason": f"Regression re‑invocation of {receiver} accepted.",
                "state": new}

    # ---- Normal pipeline ----
    active = state.get("active_phase")
    if active is not None:
        return {"accepted": False,
                "reason": "A specialist is already working. Wait for their report.",
                "state": state}

    pending = _pending_phase(state)
    if pending is None:
        return {"accepted": False,
                "reason": "All migration phases have been started.",
                "state": state}

    expected_role = _specialist_for_phase(pending)
    if receiver != expected_role:
        return {"accepted": False,
                "reason": f"Expected task to {expected_role} for phase {pending.value}, not {receiver}.",
                "state": state}

    # Audit must be completed before any phase beyond audit itself.
    if pending != Phase.AUDIT and not state.get("audit_done"):
        return {"accepted": False,
                "reason": "Cannot start phase before the audit is complete.",
                "state": state}

    new["active_phase"] = pending.value
    new["specialist_reported"] = False
    new["current_specialist"] = receiver
    # Reset per‑phase success flags for idempotency
    _reset_phase_flags(new, pending)
    return {"accepted": True,
            "reason": f"Task assigned to {receiver} for phase {pending.value}.",
            "state": new}


# ---------------------------------------------------------------------------
# Report handlers
# ---------------------------------------------------------------------------
def _handle_normal_report(new: dict, phase: str, payload: str) -> dict:
    """Process a specialist report during the normal linear pipeline."""
    new["specialist_reported"] = True

    if phase == Phase.AUDIT.value:
        if not _audit_evidence(payload):
            return {"accepted": False, "reason": "Audit evidence missing.", "state": new}
        new["audit_done"] = True
        new["completed_through"] = Phase.AUDIT.value
        new["active_phase"] = None
        new["next_phase_idx"] = new["next_phase_idx"] + 1
        new["current_specialist"] = None
        return {"accepted": True, "reason": "Audit accepted.", "state": new}

    if phase == Phase.DEPS.value:
        go, no_go_reason = _parse_go_nogo(payload)
        if go is None:
            return {"accepted": False, "reason": "Must report GO or NO-GO.", "state": new}
        new["deps_go"] = go
        new["deps_no_go_reason"] = no_go_reason
        if not go:
            new["terminal_outcome"] = "blocked_deps"
            new["active_phase"] = None
            new["completed_through"] = Phase.DEPS.value
            return {"accepted": True,
                    "reason": "NO-GO – migration blocked by dependencies.",
                    "state": new}
        new["completed_through"] = Phase.DEPS.value
        new["active_phase"] = None
        new["next_phase_idx"] = new["next_phase_idx"] + 1
        new["current_specialist"] = None
        return {"accepted": True, "reason": "Dependency surgery GO.", "state": new}

    if phase == Phase.CLASS_SURGERY.value:
        if not _class_surgery_success(payload):
            return {"accepted": False, "reason": "Class surgeon must confirm zero deprecated patterns.", "state": new}
        new["class_surgery_done"] = True
        new["completed_through"] = Phase.CLASS_SURGERY.value
        new["active_phase"] = None
        new["next_phase_idx"] = new["next_phase_idx"] + 1
        new["current_specialist"] = None
        return {"accepted": True, "reason": "Class surgery accepted.", "state": new}

    if phase == Phase.BATCHING.value:
        if not _batching_success(payload):
            return {"accepted": False, "reason": "Batching fixer must confirm resolution of batching risks.", "state": new}
        new["batching_done"] = True
        new["completed_through"] = Phase.BATCHING.value
        new["active_phase"] = None
        new["next_phase_idx"] = new["next_phase_idx"] + 1
        new["current_specialist"] = None
        return {"accepted": True, "reason": "Batching fix accepted.", "state": new}

    if phase == Phase.TESTS.value:
        failures = _extract_failures(payload)
        if failures is None:
            return {"accepted": False, "reason": "Test guardian must report failure count.", "state": new}
        new["test_failures"] = failures
        if failures == 0:
            new["tests_pass"] = True
            new["completed_through"] = Phase.TESTS.value
            new["active_phase"] = None
            new["next_phase_idx"] = new["next_phase_idx"] + 1
            new["current_specialist"] = None
            # Regression not active yet; Commander will sign off.
            return {"accepted": True, "reason": "All tests pass.", "state": new}
        else:
            # Tests failed → enter regression loop
            new["regression_active"] = True
            new["regression_target"] = None
            new["regression_specialist_reported"] = False
            new["active_phase"] = None
            new["completed_through"] = Phase.TESTS.value
            new["current_specialist"] = None
            return {"accepted": True,
                    "reason": f"Tests reported {failures} failures – entering regression loop.",
                    "state": new}

    return {"accepted": False, "reason": "Unknown phase.", "state": new}


def _handle_regression_report(new: dict, sender: str, payload: str) -> dict:
    """Process a specialist report after a regression re‑invocation."""
    new["regression_specialist_reported"] = True

    if sender == "ClassSurgeon":
        if not _class_surgery_success(payload):
            return {"accepted": False,
                    "reason": "Class surgeon regression report must confirm fixes.",
                    "state": new}
        new["class_surgery_done"] = True
        # Commander must now re‑invoke TestGuardian or resume tests.
        # We exit the regression-active state so Commander can act.
        new["regression_active"] = False
        new["regression_target"] = None
        new["current_specialist"] = None
        return {"accepted": True, "reason": "Regression class surgery accepted.", "state": new}

    if sender == "BatchingFixer":
        if not _batching_success(payload):
            return {"accepted": False,
                    "reason": "Batching fixer regression report must confirm fixes.",
                    "state": new}
        new["batching_done"] = True
        new["regression_active"] = False
        new["regression_target"] = None
        new["current_specialist"] = None
        return {"accepted": True, "reason": "Regression batching fix accepted.", "state": new}

    return {"accepted": False, "reason": "Unknown regression sender.", "state": new}


def _handle_sign_off(new: dict, payload: str) -> dict:
    """Commander signs off.  Only allowed when tests pass."""
    if not new.get("tests_pass"):
        return {"accepted": False,
                "reason": "Cannot sign off – tests are not passing.",
                "state": new}
    # Must not sign off with building blockers (dep NO-GO already terminal).
    if new.get("terminal_outcome") == "blocked_deps":
        return {"accepted": False,
                "reason": "Cannot sign off – dependencies are blocked.",
                "state": new}
    new["signed_off"] = True
    new["terminal_outcome"] = "migration_successful"
    return {"accepted": True, "reason": "Migration signed off successfully.", "state": new}


# ---------------------------------------------------------------------------
# Commander prompt
# ---------------------------------------------------------------------------
def _commander_prompt(state: dict) -> str:
    # Regression
    if state.get("regression_active"):
        if state.get("regression_target") is None:
            return (
                f"Tests failed ({state.get('test_failures', '?')} failures). "
                "Decide which specialist to re‑invoke: send a message to "
                "ClassSurgeon or BatchingFixer with label 'run_task'. "
                "Payload should describe the symptoms so they can fix the root cause."
            )
        if not state.get("regression_specialist_reported"):
            return "Wait for the re‑invoked specialist to send 'report_results'."
        # Specialist reported → Commander must re‑run tests or sign off.
        return (
            "The re‑invoked specialist has reported.  Send a message to "
            "TestGuardian with label 'run_task' to re‑run the test suite, "
            "or, if you are confident the tests are green, send 'sign_off' to "
            "any role."
        )

    # Normal pipeline
    if state.get("completed_through") == Phase.TESTS.value and state.get("tests_pass"):
        if not state.get("signed_off"):
            return (
                "All gates passed: tests are green, build succeeds. "
                "Sign off the migration by sending a message with label "
                "'sign_off' to any role (e.g., Auditor)."
            )
        return "Migration complete."

    active = state.get("active_phase")
    if active is not None:
        return "Wait for the specialist to send 'report_results'."

    pending = _pending_phase(state)
    if pending is None:
        return "No pending phases.  If tests pass, sign off."

    prompts = {
        Phase.AUDIT:   "Start audit: send 'run_task' to Auditor.",
        Phase.DEPS:    "Start dependency surgery: send 'run_task' to DepSurgeon.",
        Phase.CLASS_SURGERY: "Start class surgery: send 'run_task' to ClassSurgeon.",
        Phase.BATCHING: "Start batching fix: send 'run_task' to BatchingFixer.",
        Phase.TESTS:   "Start test suite fix: send 'run_task' to TestGuardian.",
    }
    return prompts.get(pending, "Unknown phase.")


# ---------------------------------------------------------------------------
# Specialist prompts
# ---------------------------------------------------------------------------
def _specialist_report_prompt(role: str, state: dict) -> str:
    """Tell the specialist exactly what payload evaluate() will accept."""
    base = f"Send a message to Commander with label '{LABEL_REPORT}'."
    if role == "Auditor":
        return (
            base + "  Payload must contain evidence of a complete audit: "
            "mention the report file (.github/react18-audit.md) and include "
            "issue counts for unsafe lifecycle methods, batching vulnerabilities, "
            "legacy context, string refs, findDOMNode, ReactDOM.render, "
            "dependency issues, and Enzyme detection."
        )
    if role == "DepSurgeon":
        return (
            base + "  Payload must clearly state 'GO' or 'NO-GO' and list "
            "the exact installed versions of react, react-dom, and "
            "@testing-library/react.  Include the reason if NO-GO."
        )
    if role == "ClassSurgeon":
        return (
            base + "  Payload must confirm: zero remaining deprecated patterns "
            "(componentWillMount, componentWillReceiveProps, componentWillUpdate, "
            "legacy context, string refs, findDOMNode, ReactDOM.render) and "
            "a successful build after migration."
        )
    if role == "BatchingFixer":
        return (
            base + "  Payload must include: number of async methods reviewed, "
            "number of flushSync insertions, and confirmation that no runtime "
            "state-order bugs remain.  Mention test patterns flagged."
        )
    if role == "TestGuardian":
        return (
            base + "  Payload must report the exact number of remaining test "
            "failures (e.g., '0 failures' or 'Tests: 3 failed').  Include "
            "Enzyme rewrite status if applicable."
        )
    return base


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------
def _pending_phase(state: dict) -> Optional[Phase]:
    idx = state.get("next_phase_idx", 0)
    seq = Phase.linear_sequence()
    if idx < len(seq):
        return seq[idx]
    return None


def _specialist_for_phase(phase_val: str) -> Optional[str]:
    for role, p in ROLE_TO_PHASE.items():
        if p.value == phase_val:
            return role
    return None


def _reset_phase_flags(new: dict, pending: Phase):
    """Clear per‑phase flags when a new task is assigned."""
    if pending == Phase.AUDIT:
        new["audit_done"] = False
    elif pending == Phase.DEPS:
        new["deps_go"] = False
        new["deps_no_go_reason"] = ""
    elif pending == Phase.CLASS_SURGERY:
        new["class_surgery_done"] = False
    elif pending == Phase.BATCHING:
        new["batching_done"] = False
    elif pending == Phase.TESTS:
        new["tests_pass"] = False
        new["test_failures"] = -1
        new["regression_active"] = False
        new["regression_target"] = None


# ---------------------------------------------------------------------------
# Payload analysis (loose heuristics, never block on exact wording)
# ---------------------------------------------------------------------------
def _audit_evidence(payload: str) -> bool:
    lower = payload.lower()
    keywords = ["unsafe lifecycle", "batching", "context", "string ref",
                "finddomnode", "reactdom.render", ".github/react18-audit"]
    return sum(1 for kw in keywords if kw in lower) >= 3


def _parse_go_nogo(payload: str) -> Tuple[Optional[bool], str]:
    """Return (True/False, reason_string) or (None, "")."""
    upper = payload.upper()
    if "NO-GO" in upper or "NO GO" in upper:
        return False, "DepSurgeon reported NO-GO"
    if "GO" in upper:
        # Guard against "NO-GO"
        if "NO-GO" not in upper and "NO GO" not in upper:
            return True, ""
    return None, ""


def _class_surgery_success(payload: str) -> bool:
    lower = payload.lower()
    return (("0" in lower and "deprecated" in lower) or
            "zero deprecated" in lower or
            "above should be 0" in lower) and \
           ("build" in lower or "compile" in lower)


def _batching_success(payload: str) -> bool:
    lower = payload.lower()
    return ("flushsync" in lower or
            "batching audit complete" in lower or
            "no runtime" in lower or
            "batching fix" in lower)


def _extract_failures(payload: str) -> Optional[int]:
    m = re.search(r'(\d+)\s*failures?', payload)
    if m:
        return int(m.group(1))
    m = re.search(r'Tests:\s*(\d+)\s*failed', payload)
    if m:
        return int(m.group(1))
    if re.search(r'0\s+failures|all\s+tests?\s+pass', payload, re.IGNORECASE):
        return 0
    return None
