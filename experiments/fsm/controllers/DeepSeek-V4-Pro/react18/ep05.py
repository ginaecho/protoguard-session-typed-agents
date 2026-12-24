# SUBMIT
from __future__ import annotations
import json
import re
import copy
from typing import Any, Dict, List

# ---------------------------------------------------------------------------
# Phases, roles, and the gating protocol
# ---------------------------------------------------------------------------
PHASES = ["audit", "deps", "class-surgery", "batching", "tests", "done"]
ROLES = ["Commander", "Auditor", "DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian"]

# Labels used in coordinator‑visible messages
LBL_AUDIT_REPORT = "AUDIT_REPORT"
LBL_DEP_GO_NOGO = "DEP_GO_NOGO"
LBL_CLASS_REPORT = "CLASS_SURGERY_REPORT"
LBL_BATCHING_REPORT = "BATCHING_REPORT"
LBL_TEST_REPORT = "TEST_REPORT"
LBL_GO_DEP = "GO_DEP_SURGERY"
LBL_GO_CLASS = "GO_CLASS_SURGERY"
LBL_GO_BATCH = "GO_BATCHING"
LBL_GO_TESTS = "GO_TESTS"
LBL_GO_CLASS_REV = "GO_CLASS_REVISION"
LBL_GO_BATCH_REV = "GO_BATCHING_REVISION"
LBL_SIGN_OFF = "SIGN_OFF"

# Fan‑in: what the Commander must receive before it can give the next GO.
GATE_EXPECTATIONS: Dict[str, List[Dict[str, str]]] = {
    "audit":         [{"sender": "Auditor",       "label": LBL_AUDIT_REPORT}],
    "deps":          [{"sender": "DepSurgeon",     "label": LBL_DEP_GO_NOGO}],
    "class-surgery": [{"sender": "ClassSurgeon",   "label": LBL_CLASS_REPORT}],
    "batching":      [{"sender": "BatchingFixer",  "label": LBL_BATCHING_REPORT}],
    "tests":         [{"sender": "TestGuardian",   "label": LBL_TEST_REPORT}],
}


# ---------------------------------------------------------------------------
# State helpers
# ---------------------------------------------------------------------------
def _fresh_state(config: dict) -> dict:
    return {
        "phase": "audit",
        "audit_complete": False,
        "deps_complete": False,
        "class_surgery_complete": False,
        "batching_complete": False,
        "tests_complete": False,
        "react_version": None,
        "regressions": 0,
        "max_regressions": 3,
        "history": [],
    }


def _gate_satisfied(state: dict, phase: str) -> bool:
    """True if the Commander has seen every required message for *phase*."""
    required = GATE_EXPECTATIONS.get(phase, [])
    history = state.get("history", [])
    for req in required:
        if not any(
                m.get("sender") == req["sender"]
                and m.get("label") == req["label"]
                and m.get("receiver") == "Commander"
                for m in history
        ):
            return False
    return True


def _clear_report(state: dict, label: str) -> None:
    """Remove a report message so a revised report can be re‑submitted."""
    state["history"] = [
        m for m in state.get("history", [])
        if not (m.get("label") == label and m.get("receiver") == "Commander")
    ]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def initial_state(config: dict) -> dict:
    return _fresh_state(config)


def eligible_roles(state: dict) -> list[str]:
    """
    Return the set of role names allowed to propose a message right now.
    The rules follow the business pipeline:
      - Specialist reports to Commander
      - Commander gates and sends GO to the next specialist
      - Regression loops re‑open earlier phases
    """
    phase = state.get("phase", "audit")

    if phase == "audit":
        if not state.get("audit_complete"):
            if not _gate_satisfied(state, "audit"):
                return ["Auditor"]
            return ["Commander"]
        return []

    if phase == "deps":
        if not state.get("deps_complete"):
            if not _gate_satisfied(state, "deps"):
                return ["DepSurgeon"]
            return ["Commander"]
        return []

    if phase == "class-surgery":
        if not state.get("class_surgery_complete"):
            if not _gate_satisfied(state, "class-surgery"):
                return ["ClassSurgeon"]
            return ["Commander"]
        return []

    if phase == "batching":
        if not state.get("batching_complete"):
            if not _gate_satisfied(state, "batching"):
                return ["BatchingFixer"]
            return ["Commander"]
        return []

    if phase == "tests":
        if not state.get("tests_complete"):
            if not _gate_satisfied(state, "tests"):
                return ["TestGuardian"]
            return ["Commander"]
        return []

    if phase == "done":
        return []

    return ["Commander"]


def evaluate(state: dict, message: dict) -> dict:
    """
    Validate *message* against the current phase and gate rules.
    Returns {accepted, reason, state}.  On acceptance the state is evolved;
    on rejection the original state is returned unchanged.
    """
    sender = message.get("sender", "")
    receiver = message.get("receiver", "")
    label = message.get("label", "")
    payload = message.get("payload", "")

    if sender not in ROLES or receiver not in ROLES:
        return {"accepted": False, "reason": "Unknown role", "state": state}
    if sender == receiver:
        return {"accepted": False, "reason": "Self‑loop not allowed", "state": state}
    if sender not in eligible_roles(state):
        return {"accepted": False,
                "reason": f"Sender {sender} not eligible in phase {state.get('phase')}",
                "state": state}

    new_state = copy.deepcopy(state)
    result = _evaluate_internal(sender, receiver, label, payload, new_state)

    if result["accepted"]:
        new_state.setdefault("history", []).append({
            "sender": sender,
            "receiver": receiver,
            "label": label,
            "payload": payload,
        })
        return {"accepted": True, "reason": result["reason"], "state": new_state}
    return {"accepted": False, "reason": result["reason"], "state": state}


def is_terminal(state: dict) -> dict:
    if state.get("phase") == "done":
        return {"complete": True, "outcome": "Migration signed off successfully."}
    return {"complete": False, "outcome": f"Active phase: {state.get('phase')}"}


def action_request(state: dict, role: str) -> str:
    """
    Return coordination guidance for *role* telling it which receiver(s)
    and label(s) are acceptable right now and what business content to supply.
    """
    phase = state.get("phase", "audit")
    history = state.get("history", [])

    if role not in eligible_roles(state):
        return (
            f"WAIT: you are not eligible to act in phase '{phase}'. "
            f"Wait for your turn according to the migration pipeline."
        )

    # ── A U D I T ─────────────────────────────────────────────────
    if phase == "audit":
        if role == "Auditor":
            return (
                "ACTION: Perform the full React 18 audit per your Auditor skill. "
                "Scan unsafe lifecycles, batching vulnerabilities, legacy context, string refs, "
                "findDOMNode, ReactDOM.render, event delegation, dependencies, and test files. "
                "Save the report to .github/react18-audit.md. "
                "When finished send AUDIT_REPORT to Commander with a summary of issue counts "
                "and confirmation that the file exists."
            )
        if role == "Commander":
            if not _gate_satisfied(state, "audit"):
                return "WAIT: still waiting for AUDIT_REPORT from Auditor."
            return (
                "ACTION: Audit phase complete. Verify the audit report. "
                "Send GO_DEP_SURGERY to DepSurgeon to start dependency upgrades."
            )

    # ── D E P S ───────────────────────────────────────────────────
    if phase == "deps":
        if role == "DepSurgeon":
            return (
                "ACTION: Read .github/react18-audit.md and upgrade dependencies per your DepSurgeon skill. "
                "Pin react@18.3.1 and react-dom@18.3.1, upgrade testing‑library to v14+, "
                "Apollo, Emotion, react‑router as applicable. Resolve all peer conflicts. "
                "Return DEP_GO_NOGO to Commander with GO or NO‑GO and exact installed versions."
            )
        if role == "Commander":
            deps = [m for m in history if m.get("label") == LBL_DEP_GO_NOGO]
            if not deps:
                return "WAIT: waiting for DEP_GO_NOGO from DepSurgeon."
            if "NO-GO" in deps[-1].get("payload", "").upper():
                return (
                    "ACTION: DepSurgeon returned NO‑GO. Review the evidence. "
                    "If the block can be resolved by further instructions, reply to DepSurgeon. "
                    "If it is a hard blocker (e.g. Enzyme detected), report DEADLOCK."
                )
            return (
                "ACTION: Dependencies are GO. Send GO_CLASS_SURGERY to ClassSurgeon "
                "to begin lifecycle and API migrations."
            )

    # ── C L A S S   S U R G E R Y ─────────────────────────────────
    if phase == "class-surgery":
        if role == "ClassSurgeon":
            return (
                "ACTION: Migrate all class components per your ClassSurgeon skill. "
                "Use the audit report for the hit list. Migrate componentWillMount / "
                "componentWillReceiveProps / componentWillUpdate, legacy context, string refs, "
                "findDOMNode, and ReactDOM.render → createRoot. "
                "Do not touch test files. Confirm zero deprecated patterns with terminal grep. "
                "Return CLASS_SURGERY_REPORT to Commander with files changed and counts zeroed."
            )
        if role == "Commander":
            if not _gate_satisfied(state, "class-surgery"):
                return "WAIT: waiting for CLASS_SURGERY_REPORT from ClassSurgeon."
            return (
                "ACTION: Class surgery report received. Verify counts. "
                "Send GO_BATCHING to BatchingFixer to begin automatic batching audit."
            )

    # ── B A T C H I N G ───────────────────────────────────────────
    if phase == "batching":
        if role == "BatchingFixer":
            return (
                "ACTION: Audit async setState chains per your BatchingFixer skill. "
                "Find patterns that read this.state after await or inside setTimeout/.then/.catch. "
                "Apply flushSync only where intermediate renders are semantically required. "
                "Flag test patterns that may be affected. "
                "Return BATCHING_REPORT to Commander with flushSync insertion count and summary."
            )
        if role == "Commander":
            if not _gate_satisfied(state, "batching"):
                return "WAIT: waiting for BATCHING_REPORT from BatchingFixer."
            return (
                "ACTION: Batching report received. Send GO_TESTS to TestGuardian "
                "to fix and run the test suite."
            )

    # ── T E S T S ─────────────────────────────────────────────────
    if phase == "tests":
        if role == "TestGuardian":
            return (
                "ACTION: Fix all test failures per your TestGuardian skill. "
                "Handle Enzyme rewrites, RTL v14 act() changes, batching regressions, "
                "StrictMode call‑count updates, and Apollo MockedProvider timing. "
                "Run the full test suite. When zero failures, return TEST_REPORT to Commander "
                "with the final pass count and '0 failures' explicitly stated."
            )
        if role == "Commander":
            reports = [m for m in history if m.get("label") == LBL_TEST_REPORT]
            if not reports:
                return "WAIT: waiting for TEST_REPORT from TestGuardian."
            last = reports[-1].get("payload", "")
            fail_match = re.search(r"\b0\s+failures?\b", last.lower())
            if fail_match:
                return (
                    "ACTION: All tests pass! Send SIGN_OFF to finalise the migration. "
                    "This is the last action."
                )
            # Tests still failing – trigger a regression loop
            reg = state.get("regressions", 0)
            if reg >= state.get("max_regressions", 3):
                return (
                    "DEADLOCK: Maximum regression cycles reached. "
                    "Tests still failing. Review the last report manually."
                )
            # Heuristic: choose which surgeon to re‑invoke
            if any(kw in last.lower() for kw in
                   ["batching", "flushsync", "intermediate render", "rendering", "asynchronous state"]):
                return (
                    "ACTION: Test failures indicate batching regressions. "
                    "Send GO_BATCHING_REVISION to BatchingFixer to re‑audit and fix."
                )
            if any(kw in last.lower() for kw in
                   ["lifecycle", "componentwill", "componentdid", "context", "finddomnode",
                    "createroot", "unsafe_", "string ref"]):
                return (
                    "ACTION: Test failures indicate class component issues. "
                    "Send GO_CLASS_REVISION to ClassSurgeon to re‑check deprecated patterns."
                )
            return (
                "ACTION: Test failures detected. Determine the root cause from the report "
                "and send the appropriate revision (GO_CLASS_REVISION or GO_BATCHING_REVISION)."
            )

    if phase == "done":
        return "MIGRATION COMPLETE. No further actions are required."

    return f"ACTION: In phase '{phase}', coordinate with Commander per your skill."


# ---------------------------------------------------------------------------
# Internal evaluation engine
# ---------------------------------------------------------------------------
def _evaluate_internal(sender: str, receiver: str, label: str, payload: str, state: dict) -> dict:
    phase = state.get("phase", "audit")

    # 1. Specialist reports (accepted in any state of their phase)
    if phase == "audit" and sender == "Auditor" and receiver == "Commander" and label == LBL_AUDIT_REPORT:
        return {"accepted": True, "reason": "Audit report registered"}

    if phase == "deps" and sender == "DepSurgeon" and receiver == "Commander" and label == LBL_DEP_GO_NOGO:
        return {"accepted": True, "reason": "Dep GO/NO‑GO registered"}

    if phase == "class-surgery" and sender == "ClassSurgeon" and receiver == "Commander" and label == LBL_CLASS_REPORT:
        return {"accepted": True, "reason": "Class surgery report registered"}

    if phase == "batching" and sender == "BatchingFixer" and receiver == "Commander" and label == LBL_BATCHING_REPORT:
        return {"accepted": True, "reason": "Batching report registered"}

    if phase == "tests" and sender == "TestGuardian" and receiver == "Commander" and label == LBL_TEST_REPORT:
        return {"accepted": True, "reason": "Test report registered"}

    # 2. Commander GO messages – advance to next phase
    if sender == "Commander" and phase == "audit" and label == LBL_GO_DEP and receiver == "DepSurgeon":
        if not _gate_satisfied(state, "audit"):
            return {"accepted": False, "reason": "Audit report not yet received"}
        state["audit_complete"] = True
        state["phase"] = "deps"
        return {"accepted": True, "reason": "Proceeding to dependency phase"}

    if sender == "Commander" and phase == "deps" and label == LBL_GO_CLASS and receiver == "ClassSurgeon":
        deps = [m for m in state.setdefault("history", []) if m.get("label") == LBL_DEP_GO_NOGO]
        if not deps:
            return {"accepted": False, "reason": "No DEP_GO_NOGO yet"}
        if "NO-GO" in deps[-1].get("payload", "").upper():
            return {"accepted": False, "reason": "Dep surgeon returned NO‑GO; cannot proceed"}
        state["deps_complete"] = True
        state["phase"] = "class-surgery"
        return {"accepted": True, "reason": "Proceeding to class surgery"}

    if sender == "Commander" and phase == "class-surgery" and label == LBL_GO_BATCH and receiver == "BatchingFixer":
        if not _gate_satisfied(state, "class-surgery"):
            return {"accepted": False, "reason": "Class surgery report missing"}
        state["class_surgery_complete"] = True
        state["phase"] = "batching"
        return {"accepted": True, "reason": "Proceeding to batching"}

    if sender == "Commander" and phase == "batching" and label == LBL_GO_TESTS and receiver == "TestGuardian":
        if not _gate_satisfied(state, "batching"):
            return {"accepted": False, "reason": "Batching report missing"}
        state["batching_complete"] = True
        state["phase"] = "tests"
        return {"accepted": True, "reason": "Proceeding to test phase"}

    # 3. Commander SIGNOFF – only accepted when tests pass
    if sender == "Commander" and label == LBL_SIGN_OFF:
        if phase != "tests":
            return {"accepted": False, "reason": "Can only sign off during tests phase"}
        reports = [m for m in state.setdefault("history", []) if m.get("label") == LBL_TEST_REPORT]
        if not reports:
            return {"accepted": False, "reason": "No test report to sign off on"}
        last_report = reports[-1].get("payload", "")
        if not re.search(r"\b0\s+failures?\b", last_report.lower()):
            return {"accepted": False, "reason": "Test report does not show 0 failures"}
        state["tests_complete"] = True
        state["phase"] = "done"
        return {"accepted": True, "reason": "Migration signed off — complete"}
    # Sign-off as a self-message (sender == receiver) is rejected earlier.

    # 4. Regression loops – re‑open a previous phase
    if sender == "Commander":
        # Re‑invoke ClassSurgeon
        if receiver == "ClassSurgeon" and label == LBL_GO_CLASS_REV:
            if phase not in ("class-surgery", "tests"):
                return {"accepted": False, "reason": "Class revision only allowed in class-surgery or tests"}
            _clear_report(state, LBL_CLASS_REPORT)
            state["class_surgery_complete"] = False
            state["phase"] = "class-surgery"
            state["regressions"] = state.get("regressions", 0) + 1
            return {"accepted": True, "reason": "Re‑invoking ClassSurgeon"}

        # Re‑invoke BatchingFixer
        if receiver == "BatchingFixer" and label == LBL_GO_BATCH_REV:
            if phase not in ("batching", "tests"):
                return {"accepted": False, "reason": "Batching revision only allowed in batching or tests"}
            _clear_report(state, LBL_BATCHING_REPORT)
            state["batching_complete"] = False
            state["phase"] = "batching"
            state["regressions"] = state.get("regressions", 0) + 1
            return {"accepted": True, "reason": "Re‑invoking BatchingFixer"}

    return {"accepted": False, "reason": f"Invalid message {label} from {sender} to {receiver} in phase {phase}"}
