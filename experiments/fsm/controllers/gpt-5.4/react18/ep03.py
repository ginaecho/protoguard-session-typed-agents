# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional


ROLE_COMMANDER = "Commander"
ROLE_AUDITOR = "Auditor"
ROLE_DEP = "DepSurgeon"
ROLE_CLASS = "ClassSurgeon"
ROLE_BATCH = "BatchingFixer"
ROLE_TEST = "TestGuardian"

ALL_ROLES = [
    ROLE_COMMANDER,
    ROLE_AUDITOR,
    ROLE_DEP,
    ROLE_CLASS,
    ROLE_BATCH,
    ROLE_TEST,
]


def initial_state(config) -> Any:
    declared = [r for r in config.get("roles", []) if r in ALL_ROLES]
    return {
        "case_id": config.get("case_id"),
        "declared_roles": declared,
        "intent": config.get("scenario") or config.get("branch_hint") or "",
        "phase": "audit",
        "history": [],
        "last_rejection": {},
        "audit": {
            "requested": False,
            "done": False,
            "summary": None,
            "report_produced": None,
            "blockers": [],
        },
        "deps": {
            "requested": False,
            "done": False,
            "go": None,
            "summary": None,
            "react_1831": False,
            "peer_zero": False,
            "blocked": False,
        },
        "class_surgery": {
            "requested": False,
            "done": False,
            "summary": None,
            "revision_count": 0,
        },
        "batching": {
            "requested": False,
            "done": False,
            "summary": None,
            "revision_count": 0,
        },
        "tests": {
            "requested": False,
            "done": False,
            "passed": None,
            "summary": None,
            "attempt": 0,
            "failure_owner": None,
            "failure_count_text": None,
        },
        "awaiting_revision_from": None,
        "final_signoff": {
            "done": False,
            "outcome": None,
            "summary": None,
        },
    }


def eligible_roles(state) -> List[str]:
    s = copy.deepcopy(state)
    if _terminal_complete(s):
        return []

    declared = _declared(s)
    phase = s.get("phase")

    if phase == "audit":
        roles = []
        if not s["audit"]["requested"]:
            roles.append(ROLE_COMMANDER)
        if s["audit"]["requested"] and not s["audit"]["done"]:
            roles.append(ROLE_AUDITOR)
        return _distinct_declared(roles, declared)

    if phase == "deps":
        roles = []
        if not s["deps"]["requested"]:
            roles.append(ROLE_COMMANDER)
        elif not s["deps"]["done"] and s["deps"]["go"] is None:
            roles.append(ROLE_DEP)
        elif s["deps"]["done"] and s["deps"]["go"] is True and not s["class_surgery"]["requested"]:
            roles.append(ROLE_COMMANDER)
        return _distinct_declared(roles, declared)

    if phase == "class_surgery":
        roles = []
        if s["class_surgery"]["requested"] and not s["class_surgery"]["done"]:
            roles.append(ROLE_CLASS)
        elif s["class_surgery"]["done"] and not s["batching"]["requested"]:
            roles.append(ROLE_COMMANDER)
        return _distinct_declared(roles, declared)

    if phase == "batching":
        roles = []
        if s["batching"]["requested"] and not s["batching"]["done"]:
            roles.append(ROLE_BATCH)
        elif s["batching"]["done"] and not s["tests"]["requested"] and not s["tests"]["done"]:
            roles.append(ROLE_COMMANDER)
        return _distinct_declared(roles, declared)

    if phase == "tests":
        roles = []
        awaiting = s.get("awaiting_revision_from")
        if awaiting == ROLE_CLASS:
            if not s["class_surgery"]["done"]:
                roles.append(ROLE_CLASS)
            elif not s["tests"]["requested"] and not s["tests"]["done"]:
                roles.append(ROLE_COMMANDER)
        elif awaiting == ROLE_BATCH:
            if not s["batching"]["done"]:
                roles.append(ROLE_BATCH)
            elif not s["tests"]["requested"] and not s["tests"]["done"]:
                roles.append(ROLE_COMMANDER)
        else:
            if not s["tests"]["requested"] and not s["tests"]["done"]:
                roles.append(ROLE_COMMANDER)
            elif s["tests"]["requested"] and not s["tests"]["done"]:
                roles.append(ROLE_TEST)
            elif s["tests"]["done"] and s["tests"]["passed"] is True and not s["final_signoff"]["done"]:
                roles.append(ROLE_COMMANDER)
            elif s["tests"]["done"] and s["tests"]["passed"] is False:
                roles.append(ROLE_COMMANDER)
        return _distinct_declared(roles, declared)

    if phase == "done":
        return []

    return []


def evaluate(state, message) -> Dict[str, Any]:
    original = copy.deepcopy(state)
    s = copy.deepcopy(state)

    ok, reason = _validate_message_shape(s, message)
    if not ok:
        return {"accepted": False, "reason": reason, "state": original}

    sender = message["sender"]
    if sender not in eligible_roles(s):
        return {"accepted": False, "reason": f"{sender} is not eligible to act now in phase '{s.get('phase')}'.", "state": original}

    phase = s.get("phase")
    if phase == "audit":
        return _eval_audit(s, message, original)
    if phase == "deps":
        return _eval_deps(s, message, original)
    if phase == "class_surgery":
        return _eval_class(s, message, original)
    if phase == "batching":
        return _eval_batching(s, message, original)
    if phase == "tests":
        return _eval_tests(s, message, original)
    if phase == "done":
        return {"accepted": False, "reason": "The case is already complete.", "state": original}
    return {"accepted": False, "reason": f"Unknown phase '{phase}'.", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    if _terminal_complete(state):
        return {"complete": True, "outcome": state["final_signoff"]["outcome"] or "completed"}
    if _deadlocked_no_path(state):
        return {"complete": True, "outcome": "deadlock"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state, role) -> str:
    s = copy.deepcopy(state)
    diag = s.get("last_rejection", {}).get(role)
    suffix = f" Previous rejection to correct: {diag}." if diag else ""

    if role not in _declared(s):
        return f"You are not a declared role for this case.{suffix}"

    eligible = eligible_roles(s)
    if role not in eligible:
        return f"You are not eligible to act now in phase '{s.get('phase')}'.{suffix}"

    phase = s.get("phase")

    if phase == "audit":
        if role == ROLE_COMMANDER:
            return (
                "Send to Auditor with label REQUEST_AUDIT. "
                "Payload must request the audit first, before any dependency or code changes, and ask for a completed audit summary including whether .github/react18-audit.md was produced, issue categories/counts, and blockers such as Enzyme."
                + suffix
            )
        if role == ROLE_AUDITOR:
            return (
                "Send to Commander with label AUDIT_REPORT. "
                "Payload must report audit completion, state whether .github/react18-audit.md was produced, summarize issue categories or counts, and note blockers if any. Do not claim fixes were performed."
                + suffix
            )

    if phase == "deps":
        if role == ROLE_COMMANDER:
            return (
                "Send to DepSurgeon with label REQUEST_DEPS. "
                "Payload must request dependency surgery only after the completed audit, targeting react@18.3.1 and react-dom@18.3.1, resolving peer conflicts, and returning GO or NO-GO with evidence."
                + suffix
            )
        if role == ROLE_DEP:
            return (
                "Send to Commander with label DEPS_RESULT. "
                "Payload must clearly say GO or NO-GO. If GO, include evidence that React and ReactDOM are at 18.3.1 and npm ls peer/dependency errors are zero. If blocked, explain the blocker such as Enzyme or router incompatibility."
                + suffix
            )

    if phase == "class_surgery":
        if role == ROLE_COMMANDER:
            return (
                "Send to ClassSurgeon with label REQUEST_CLASS_SURGERY. "
                "Payload must request migration of deprecated class-component patterns from the audit: unsafe lifecycles, legacy context, string refs, findDOMNode, and root API changes. No test-file work."
                + suffix
            )
        if role == ROLE_CLASS:
            label = "CLASS_SURGERY_RESULT" if s.get("awaiting_revision_from") != ROLE_CLASS else "CLASS_REVISION_RESULT"
            return (
                f"Send to Commander with label {label}. "
                "Payload must summarize source-file changes and whether class/deprecated source issues were addressed. If this is a revision, tie it to the test regression feedback received."
                + suffix
            )

    if phase == "batching":
        if role == ROLE_COMMANDER:
            return (
                "Send to BatchingFixer with label REQUEST_BATCHING_FIX. "
                "Payload must request review and fixes for React 18 automatic batching vulnerabilities based on the audit and migrated source."
                + suffix
            )
        if role == ROLE_BATCH:
            label = "BATCHING_RESULT" if s.get("awaiting_revision_from") != ROLE_BATCH else "BATCHING_REVISION_RESULT"
            return (
                f"Send to Commander with label {label}. "
                "Payload must summarize batching review completion and fixes such as refactors or flushSync where semantically required. If this is a revision, tie it to the reported test regressions."
                + suffix
            )

    if phase == "tests":
        awaiting = s.get("awaiting_revision_from")
        if role == ROLE_COMMANDER:
            if s["tests"]["done"] and s["tests"]["passed"] is True:
                return (
                    "Send to Commander with label SIGN_OFF. "
                    "Payload must sign off the migration only because the prior phases completed and the latest test result passed. Do not sign off with a failing build or failing tests."
                    + suffix
                )
            if s["tests"]["done"] and s["tests"]["passed"] is False:
                owner = s["tests"].get("failure_owner")
                if owner == ROLE_CLASS:
                    return (
                        "Send to ClassSurgeon with label REQUEST_CLASS_REVISION. "
                        "Payload must cite the failing test result and ask for source revisions to the class/deprecation-related area implicated by that failure, then await a revision result."
                        + suffix
                    )
                if owner == ROLE_BATCH:
                    return (
                        "Send to BatchingFixer with label REQUEST_BATCHING_REVISION. "
                        "Payload must cite the failing test result and ask for batching-related revisions implicated by that failure, then await a revision result."
                        + suffix
                    )
                return (
                    "Send to TestGuardian with label REQUEST_TESTS. "
                    "Payload must request another test-fix-and-run cycle using the actual failure results already observed, because no responsible surgeon could be assigned confidently."
                    + suffix
                )
            return (
                "Send to TestGuardian with label REQUEST_TESTS. "
                "Payload must request a full test run/fix cycle and require a clear PASS or FAIL result with any failure count and suspected responsible area if failing."
                + suffix
            )
        if role == ROLE_TEST:
            return (
                "Send to Commander with label TEST_RESULT. "
                "Payload must clearly state PASS or FAIL. If FAIL, include failure details and, if you can, identify whether the likely responsible area is ClassSurgeon, BatchingFixer, or unknown."
                + suffix
            )
        if role == ROLE_CLASS and awaiting == ROLE_CLASS:
            return (
                "Send to Commander with label CLASS_REVISION_RESULT. "
                "Payload must summarize the requested class-related source revisions made in response to the failing tests."
                + suffix
            )
        if role == ROLE_BATCH and awaiting == ROLE_BATCH:
            return (
                "Send to Commander with label BATCHING_REVISION_RESULT. "
                "Payload must summarize the requested batching-related revisions made in response to the failing tests."
                + suffix
            )

    return f"No legal action is available for {role} now.{suffix}"


# ---------- phase evaluators ----------


def _eval_audit(s: Dict[str, Any], message: Dict[str, str], original: Dict[str, Any]) -> Dict[str, Any]:
    sender, receiver, label, payload = message["sender"], message["receiver"], message["label"], message["payload"]

    if sender == ROLE_COMMANDER:
        if receiver != ROLE_AUDITOR or label != "REQUEST_AUDIT":
            return _reject(original, s, sender, "During audit phase, Commander may only send REQUEST_AUDIT to Auditor.")
        if s["audit"]["requested"]:
            return _reject(original, s, sender, "Audit has already been requested.")
        s["audit"]["requested"] = True
        _record(s, message)
        return {"accepted": True, "reason": "Audit requested.", "state": s}

    if sender == ROLE_AUDITOR:
        if receiver != ROLE_COMMANDER or label != "AUDIT_REPORT":
            return _reject(original, s, sender, "During audit phase, Auditor may only send AUDIT_REPORT to Commander.")
        if not s["audit"]["requested"]:
            return _reject(original, s, sender, "Audit must be requested before Auditor can report.")
        report_produced = _mentions_audit_report(payload)
        if not report_produced:
            return _reject(original, s, sender, "AUDIT_REPORT must say whether .github/react18-audit.md was produced.")
        s["audit"]["done"] = True
        s["audit"]["summary"] = payload
        s["audit"]["report_produced"] = True
        s["audit"]["blockers"] = _extract_blockers(payload)
        s["phase"] = "deps"
        _record(s, message)
        return {"accepted": True, "reason": "Audit completed.", "state": s}

    return _reject(original, s, sender, "Only Commander and Auditor can act in audit phase.")


def _eval_deps(s: Dict[str, Any], message: Dict[str, str], original: Dict[str, Any]) -> Dict[str, Any]:
    sender, receiver, label, payload = message["sender"], message["receiver"], message["label"], message["payload"]

    if not s["audit"]["done"]:
        return _reject(original, s, sender, "Dependencies cannot start before the audit is complete.")

    if sender == ROLE_COMMANDER:
        if receiver != ROLE_DEP or label != "REQUEST_DEPS":
            return _reject(original, s, sender, "During deps phase, Commander may only send REQUEST_DEPS to DepSurgeon.")
        if s["deps"]["requested"]:
            return _reject(original, s, sender, "Dependency work has already been requested.")
        s["deps"]["requested"] = True
        _record(s, message)
        return {"accepted": True, "reason": "Dependency work requested.", "state": s}

    if sender == ROLE_DEP:
        if receiver != ROLE_COMMANDER or label != "DEPS_RESULT":
            return _reject(original, s, sender, "During deps phase, DepSurgeon may only send DEPS_RESULT to Commander.")
        if not s["deps"]["requested"]:
            return _reject(original, s, sender, "Dependency work must be requested before DepSurgeon can report.")

        go = _parse_go_nogo(payload)
        if go is None:
            return _reject(original, s, sender, "DEPS_RESULT must clearly state GO or NO-GO.")

        react_ok = _mentions_react_1831(payload)
        peer_zero = _mentions_zero_peer_errors(payload)

        s["deps"]["summary"] = payload
        s["deps"]["done"] = True
        s["deps"]["go"] = go
        s["deps"]["react_1831"] = react_ok
        s["deps"]["peer_zero"] = peer_zero
        s["deps"]["blocked"] = not go

        if go:
            if not react_ok:
                return _reject(original, s, sender, "GO requires evidence that react and react-dom are confirmed at 18.3.1.")
            if not peer_zero:
                return _reject(original, s, sender, "GO requires evidence that npm ls peer/dependency errors are zero.")
            s["phase"] = "class_surgery"
            _record(s, message)
            return {"accepted": True, "reason": "Dependency phase completed with GO.", "state": s}

        _record(s, message)
        return {"accepted": True, "reason": "Dependency phase reported NO-GO.", "state": s}

    return _reject(original, s, sender, "Only Commander and DepSurgeon can act in deps phase.")


def _eval_class(s: Dict[str, Any], message: Dict[str, str], original: Dict[str, Any]) -> Dict[str, Any]:
    sender, receiver, label, payload = message["sender"], message["receiver"], message["label"], message["payload"]

    if not (s["deps"]["done"] and s["deps"]["go"] is True):
        return _reject(original, s, sender, "Class surgery cannot begin until dependencies are GO.")

    awaiting = s.get("awaiting_revision_from")

    if sender == ROLE_COMMANDER:
        if receiver != ROLE_CLASS:
            return _reject(original, s, sender, "Commander must send class-phase requests to ClassSurgeon.")
        if label != "REQUEST_CLASS_SURGERY":
            return _reject(original, s, sender, "Commander must use REQUEST_CLASS_SURGERY to start class surgery.")
        if s["class_surgery"]["requested"] and not s["class_surgery"]["done"]:
            return _reject(original, s, sender, "Class surgery is already in progress.")
        if s["class_surgery"]["done"]:
            return _reject(original, s, sender, "Class surgery is already complete.")
        if awaiting is not None:
            return _reject(original, s, sender, "A test-driven revision is pending; do not restart class surgery from this phase.")
        s["class_surgery"]["requested"] = True
        _record(s, message)
        return {"accepted": True, "reason": "Class surgery requested.", "state": s}

    if sender == ROLE_CLASS:
        if receiver != ROLE_COMMANDER or label != "CLASS_SURGERY_RESULT":
            return _reject(original, s, sender, "ClassSurgeon may only send CLASS_SURGERY_RESULT to Commander in class_surgery phase.")
        if not s["class_surgery"]["requested"]:
            return _reject(original, s, sender, "Class surgery must be requested before ClassSurgeon can report.")
        s["class_surgery"]["done"] = True
        s["class_surgery"]["summary"] = payload
        s["phase"] = "batching"
        _record(s, message)
        return {"accepted": True, "reason": "Class surgery completed.", "state": s}

    return _reject(original, s, sender, "Only Commander and ClassSurgeon can act in class_surgery phase.")


def _eval_batching(s: Dict[str, Any], message: Dict[str, str], original: Dict[str, Any]) -> Dict[str, Any]:
    sender, receiver, label, payload = message["sender"], message["receiver"], message["label"], message["payload"]

    if not s["class_surgery"]["done"]:
        return _reject(original, s, sender, "Batching fixes cannot begin until class surgery is complete.")

    awaiting = s.get("awaiting_revision_from")

    if sender == ROLE_COMMANDER:
        if receiver != ROLE_BATCH or label != "REQUEST_BATCHING_FIX":
            return _reject(original, s, sender, "During batching phase, Commander may only send REQUEST_BATCHING_FIX to BatchingFixer.")
        if s["batching"]["requested"] and not s["batching"]["done"]:
            return _reject(original, s, sender, "Batching work is already in progress.")
        if s["batching"]["done"]:
            return _reject(original, s, sender, "Batching work is already complete.")
        if awaiting is not None:
            return _reject(original, s, sender, "A test-driven revision is pending; do not restart batching from this phase.")
        s["batching"]["requested"] = True
        _record(s, message)
        return {"accepted": True, "reason": "Batching work requested.", "state": s}

    if sender == ROLE_BATCH:
        if receiver != ROLE_COMMANDER or label != "BATCHING_RESULT":
            return _reject(original, s, sender, "BatchingFixer may only send BATCHING_RESULT to Commander in batching phase.")
        if not s["batching"]["requested"]:
            return _reject(original, s, sender, "Batching work must be requested before BatchingFixer can report.")
        s["batching"]["done"] = True
        s["batching"]["summary"] = payload
        s["phase"] = "tests"
        _record(s, message)
        return {"accepted": True, "reason": "Batching work completed.", "state": s}

    return _reject(original, s, sender, "Only Commander and BatchingFixer can act in batching phase.")


def _eval_tests(s: Dict[str, Any], message: Dict[str, str], original: Dict[str, Any]) -> Dict[str, Any]:
    sender, receiver, label, payload = message["sender"], message["receiver"], message["label"], message["payload"]
    awaiting = s.get("awaiting_revision_from")

    if sender == ROLE_COMMANDER:
        if s["tests"]["done"] and s["tests"]["passed"] is True:
            if receiver != ROLE_COMMANDER or label != "SIGN_OFF":
                return _reject(original, s, sender, "After a passing test result, Commander may only send SIGN_OFF to Commander.")
            if not (s["audit"]["done"] and s["deps"]["done"] and s["deps"]["go"] is True and s["class_surgery"]["done"] and s["batching"]["done"]):
                return _reject(original, s, sender, "Cannot sign off before all gated phases have completed successfully.")
            if not _mentions_pass(payload):
                return _reject(original, s, sender, "SIGN_OFF payload should state that sign-off follows a passing test result.")
            s["final_signoff"]["done"] = True
            s["final_signoff"]["outcome"] = "migration_signed_off"
            s["final_signoff"]["summary"] = payload
            s["phase"] = "done"
            _record(s, message)
            return {"accepted": True, "reason": "Migration signed off.", "state": s}

        if s["tests"]["done"] and s["tests"]["passed"] is False:
            owner = s["tests"]["failure_owner"]
            if owner == ROLE_CLASS:
                if receiver != ROLE_CLASS or label != "REQUEST_CLASS_REVISION":
                    return _reject(original, s, sender, "Failing tests attributed to class work require REQUEST_CLASS_REVISION to ClassSurgeon.")
                s["awaiting_revision_from"] = ROLE_CLASS
                s["class_surgery"]["done"] = False
                s["class_surgery"]["revision_count"] += 1
                s["tests"]["done"] = False
                s["tests"]["passed"] = None
                s["tests"]["requested"] = False
                _record(s, message)
                return {"accepted": True, "reason": "Class revision requested after test regression.", "state": s}
            if owner == ROLE_BATCH:
                if receiver != ROLE_BATCH or label != "REQUEST_BATCHING_REVISION":
                    return _reject(original, s, sender, "Failing tests attributed to batching require REQUEST_BATCHING_REVISION to BatchingFixer.")
                s["awaiting_revision_from"] = ROLE_BATCH
                s["batching"]["done"] = False
                s["batching"]["revision_count"] += 1
                s["tests"]["done"] = False
                s["tests"]["passed"] = None
                s["tests"]["requested"] = False
                _record(s, message)
                return {"accepted": True, "reason": "Batching revision requested after test regression.", "state": s}
            if receiver != ROLE_TEST or label != "REQUEST_TESTS":
                return _reject(original, s, sender, "If no responsible surgeon can be assigned, Commander may only request another test cycle from TestGuardian.")
            s["tests"]["requested"] = True
            s["tests"]["attempt"] += 1
            s["tests"]["done"] = False
            s["tests"]["passed"] = None
            _record(s, message)
            return {"accepted": True, "reason": "Another test cycle requested.", "state": s}

        if awaiting is not None:
            return _reject(original, s, sender, "Await the requested revision result before requesting tests or sign-off.")

        if receiver != ROLE_TEST or label != "REQUEST_TESTS":
            return _reject(original, s, sender, "In tests phase, Commander may request tests from TestGuardian, or sign off after a pass.")
        if s["tests"]["requested"]:
            return _reject(original, s, sender, "A test cycle is already in progress.")
        s["tests"]["requested"] = True
        s["tests"]["attempt"] += 1
        s["tests"]["done"] = False
        s["tests"]["passed"] = None
        s["tests"]["summary"] = None
        s["tests"]["failure_owner"] = None
        s["tests"]["failure_count_text"] = None
        _record(s, message)
        return {"accepted": True, "reason": "Test cycle requested.", "state": s}

    if sender == ROLE_TEST:
        if receiver != ROLE_COMMANDER or label != "TEST_RESULT":
            return _reject(original, s, sender, "TestGuardian may only send TEST_RESULT to Commander in tests phase.")
        if not s["tests"]["requested"]:
            return _reject(original, s, sender, "Tests must be requested before TestGuardian can report.")

        passed = _parse_pass_fail(payload)
        if passed is None:
            return _reject(original, s, sender, "TEST_RESULT must clearly state PASS or FAIL.")
        s["tests"]["requested"] = False
        s["tests"]["done"] = True
        s["tests"]["passed"] = passed
        s["tests"]["summary"] = payload
        s["tests"]["failure_count_text"] = _extract_failure_count_text(payload)
        s["tests"]["failure_owner"] = None if passed else _infer_failure_owner(payload)
        _record(s, message)
        return {"accepted": True, "reason": "Test result recorded.", "state": s}

    if sender == ROLE_CLASS:
        if awaiting != ROLE_CLASS:
            return _reject(original, s, sender, "ClassSurgeon may send a revision result only when a class revision has been requested from failing tests.")
        if receiver != ROLE_COMMANDER or label != "CLASS_REVISION_RESULT":
            return _reject(original, s, sender, "ClassSurgeon must send CLASS_REVISION_RESULT to Commander.")
        s["class_surgery"]["done"] = True
        s["class_surgery"]["summary"] = payload
        s["awaiting_revision_from"] = None
        _record(s, message)
        return {"accepted": True, "reason": "Class revision result recorded.", "state": s}

    if sender == ROLE_BATCH:
        if awaiting != ROLE_BATCH:
            return _reject(original, s, sender, "BatchingFixer may send a revision result only when a batching revision has been requested from failing tests.")
        if receiver != ROLE_COMMANDER or label != "BATCHING_REVISION_RESULT":
            return _reject(original, s, sender, "BatchingFixer must send BATCHING_REVISION_RESULT to Commander.")
        s["batching"]["done"] = True
        s["batching"]["summary"] = payload
        s["awaiting_revision_from"] = None
        _record(s, message)
        return {"accepted": True, "reason": "Batching revision result recorded.", "state": s}

    return _reject(original, s, sender, "Only Commander, TestGuardian, and the specifically requested revising surgeon can act in tests phase.")


# ---------- helpers ----------


def _declared(state: Dict[str, Any]) -> List[str]:
    return [r for r in state.get("declared_roles", []) if r in ALL_ROLES]


def _distinct_declared(candidates: List[str], declared: List[str]) -> List[str]:
    out = []
    seen = set()
    for r in candidates:
        if r in declared and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _validate_message_shape(state: Dict[str, Any], message: Any) -> (bool, str):
    if not isinstance(message, dict):
        return False, "Message must be a dict."
    for field in ("sender", "receiver", "label", "payload"):
        if field not in message:
            return False, f"Message missing required field '{field}'."
    if message["sender"] not in _declared(state):
        return False, f"Unknown sender '{message['sender']}'."
    if message["receiver"] not in _declared(state):
        return False, f"Unknown receiver '{message['receiver']}'."
    if not isinstance(message["label"], str) or not message["label"].strip():
        return False, "Label must be non-empty text."
    if not isinstance(message["payload"], str) or not message["payload"].strip():
        return False, "Payload must be non-empty text."
    return True, ""


def _reject(original: Dict[str, Any], state_copy: Dict[str, Any], sender: str, reason: str) -> Dict[str, Any]:
    _ = state_copy
    return {"accepted": False, "reason": reason, "state": original}


def _record(state: Dict[str, Any], message: Dict[str, str]) -> None:
    state["history"].append(
        {
            "sender": message["sender"],
            "receiver": message["receiver"],
            "label": message["label"],
            "payload": message["payload"],
        }
    )
    state["last_rejection"][message["sender"]] = ""


def _terminal_complete(state: Dict[str, Any]) -> bool:
    return bool(state.get("final_signoff", {}).get("done"))


def _deadlocked_no_path(state: Dict[str, Any]) -> bool:
    if _terminal_complete(state):
        return False
    if not _declared(state):
        return True
    if ROLE_COMMANDER not in _declared(state):
        return True
    if state.get("phase") == "deps" and state["deps"]["done"] and state["deps"]["go"] is False:
        return True
    return False


def _mentions_audit_report(text: str) -> bool:
    t = text.lower()
    return ".github/react18-audit.md" in t or "react18-audit.md" in t or ("audit" in t and "report" in t)


def _extract_blockers(text: str) -> List[str]:
    t = text.lower()
    blockers = []
    if "enzyme" in t:
        blockers.append("Enzyme")
    if "react-router-dom v5" in t or "router v5" in t or "react-router v5" in t:
        blockers.append("RouterV5")
    return blockers


def _mentions_react_1831(text: str) -> bool:
    t = text.lower()
    return "18.3.1" in t and ("react" in t or "react-dom" in t)


def _mentions_zero_peer_errors(text: str) -> bool:
    t = text.lower()
    patterns = [
        "0 peer",
        "zero peer",
        "0 errors",
        "zero errors",
        "0 peer errors",
        "zero peer errors",
        "npm ls - zero warnings allowed",
        "npm ls",
    ]
    if any(p in t for p in patterns):
        if "peer" in t or "npm ls" in t or "errors" in t:
            return True
    return False


def _parse_go_nogo(text: str) -> Optional[bool]:
    t = text.lower()
    if "no-go" in t or "nogo" in t:
        return False
    if re.search(r"\bgo\b", t):
        return True
    return None


def _parse_pass_fail(text: str) -> Optional[bool]:
    t = text.lower()
    has_pass = bool(re.search(r"\bpass(?:ed|ing)?\b", t))
    has_fail = bool(re.search(r"\bfail(?:ed|ing|ures?)\b", t))
    if has_pass and not has_fail:
        return True
    if has_fail:
        return False
    return None


def _mentions_pass(text: str) -> bool:
    return _parse_pass_fail(text) is True


def _infer_failure_owner(text: str) -> Optional[str]:
    t = text.lower()
    class_terms = [
        "classsurgeon",
        "class surgeon",
        "unsafe lifecycle",
        "legacy context",
        "finddomnode",
        "string ref",
        "string refs",
        "createroot",
        "reactdom.render",
        "componentwillmount",
        "componentwillreceiveprops",
        "componentwillupdate",
        "deprecated source",
        "class component",
    ]
    batch_terms = [
        "batchingfixer",
        "batching fixer",
        "automatic batching",
        "batching",
        "flushsync",
        "flush sync",
        "async setstate",
        "setstate",
        "intermediate render",
    ]
    if any(term in t for term in class_terms):
        return ROLE_CLASS
    if any(term in t for term in batch_terms):
        return ROLE_BATCH
    return None


def _extract_failure_count_text(text: str) -> Optional[str]:
    m = re.search(r"(\d+\s+(?:failures?|failed))", text.lower())
    if m:
        return m.group(1)
    m = re.search(r"(tests:\s*[^,\n]+)", text.lower())
    if m:
        return m.group(1)
    return None
