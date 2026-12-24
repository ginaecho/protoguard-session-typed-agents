# SUBMIT
from __future__ import annotations

import re
from copy import deepcopy
from typing import Any, Dict, List


DECLARED = [
    "Commander",
    "Auditor",
    "DepSurgeon",
    "ClassSurgeon",
    "BatchingFixer",
    "TestGuardian",
]


def initial_state(config) -> Any:
    roles = [r for r in config.get("roles", []) if r in DECLARED]
    return {
        "case_id": config.get("case_id"),
        "intent": config.get("intent", ""),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": roles,
        "skills": dict(config.get("unchanged_C1_skills", {})),
        "phase": "audit",
        "audit": {
            "requested": False,
            "complete": False,
            "report_exists_claimed": False,
            "summary_received": False,
        },
        "deps": {
            "requested": False,
            "complete": False,
            "go": None,
            "react_1831": None,
            "peer_errors_zero": None,
        },
        "class_surgery": {
            "requested_count": 0,
            "complete": False,
            "deprecated_zero": None,
            "build_succeeds_claimed": None,
            "rework_requested": False,
            "last_completed_request": 0,
        },
        "batching": {
            "requested_count": 0,
            "complete": False,
            "audit_complete_claimed": None,
            "behavior_correct_claimed": None,
            "rework_requested": False,
            "last_completed_request": 0,
        },
        "tests": {
            "requested_count": 0,
            "current_cycle": 1,
            "status": "not_started",  # not_started|requested|reported|regressed|passed
            "failures": None,
            "errors": None,
            "passed_claimed": False,
            "last_completed_request": 0,
        },
        "final_validation": {
            "requested": False,
            "received": False,
            "build_ok": None,
            "warnings_clear": None,
            "failures": None,
        },
        "termination": {
            "complete": False,
            "outcome": "",
        },
        "history": [],
        "last_rejection": {},
    }


def eligible_roles(state) -> List[str]:
    if is_terminal(state)["complete"]:
        return []

    roles = _roles(state)
    out: List[str] = []

    phase = state.get("phase")

    if phase == "audit":
        if "Commander" in roles and not state["audit"]["requested"]:
            out.append("Commander")
        if "Auditor" in roles and state["audit"]["requested"] and not state["audit"]["complete"]:
            out.append("Auditor")

    elif phase == "deps":
        if "Commander" in roles and not state["deps"]["requested"]:
            out.append("Commander")
        if (
            "DepSurgeon" in roles
            and state["deps"]["requested"]
            and not state["deps"]["complete"]
        ):
            out.append("DepSurgeon")

    elif phase == "class_surgery":
        if "Commander" in roles and _commander_needs_to_request_class(state):
            out.append("Commander")
        if "ClassSurgeon" in roles and _class_surgeon_may_report(state):
            out.append("ClassSurgeon")

    elif phase == "batching":
        if "Commander" in roles and _commander_needs_to_request_batching(state):
            out.append("Commander")
        if "BatchingFixer" in roles and _batching_fixer_may_report(state):
            out.append("BatchingFixer")

    elif phase == "tests":
        if "Commander" in roles and _commander_needs_to_request_tests(state):
            out.append("Commander")
        if "TestGuardian" in roles and _test_guardian_may_report_test_cycle(state):
            out.append("TestGuardian")

    elif phase == "final_validation":
        if "Commander" in roles and not state["final_validation"]["requested"]:
            out.append("Commander")
        if "TestGuardian" in roles and state["final_validation"]["requested"] and not state["final_validation"]["received"]:
            out.append("TestGuardian")

    # dedupe, preserve order
    seen = set()
    result = []
    for r in out:
        if r not in seen:
            seen.add(r)
            result.append(r)
    return result


def evaluate(state, message) -> Dict[str, Any]:
    original = deepcopy(state)
    st = deepcopy(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = (message.get("label") or "").strip()
    payload = (message.get("payload") or "").strip()

    if sender not in _roles(st):
        return _reject(original, st, sender, f"Unknown sender role: {sender}")
    if receiver not in _roles(st):
        return _reject(original, st, sender, f"Unknown receiver role: {receiver}")
    if sender not in eligible_roles(st):
        return _reject(original, st, sender, f"{sender} is not eligible to act now.")
    if not label:
        return _reject(original, st, sender, "Missing label.")
    if not isinstance(payload, str):
        return _reject(original, st, sender, "Payload must be text.")
    if sender == receiver:
        return _reject(original, st, sender, "Self-send is not used in this coordination.")

    phase = st["phase"]

    if sender == "Commander":
        return _eval_commander(original, st, receiver, label, payload, phase, message)

    if sender == "Auditor":
        return _eval_auditor(original, st, receiver, label, payload, phase, message)

    if sender == "DepSurgeon":
        return _eval_dep_surgeon(original, st, receiver, label, payload, phase, message)

    if sender == "ClassSurgeon":
        return _eval_class_surgeon(original, st, receiver, label, payload, phase, message)

    if sender == "BatchingFixer":
        return _eval_batching_fixer(original, st, receiver, label, payload, phase, message)

    if sender == "TestGuardian":
        return _eval_test_guardian(original, st, receiver, label, payload, phase, message)

    return _reject(original, st, sender, "Unsupported transition.")


def is_terminal(state) -> Dict[str, Any]:
    term = state.get("termination", {})
    if term.get("complete"):
        return {
            "complete": True,
            "outcome": term.get("outcome", ""),
        }

    fv = state.get("final_validation", {})
    if (
        state.get("phase") == "done"
        and fv.get("received") is True
        and fv.get("build_ok") is True
        and fv.get("warnings_clear") is True
        and fv.get("failures") == 0
    ):
        return {
            "complete": True,
            "outcome": "React 18 migration completed with passing tests, successful build, and no deprecation warnings.",
        }

    return {"complete": False, "outcome": ""}


def action_request(state, role) -> str:
    phase = state.get("phase")

    if role == "Commander":
        if phase == "audit" and not state["audit"]["requested"]:
            return (
                "Send to Auditor with label REQUEST_AUDIT. "
                "Require the audit to happen first, before any dependency or source changes. "
                "Ask for a read-only React 18 migration audit, confirmation that .github/react18-audit.md was produced, "
                "and issue counts or categorized findings."
            )
        if phase == "deps" and not state["deps"]["requested"]:
            return (
                "Send to DepSurgeon with label REQUEST_DEPS. "
                "Direct them to read .github/react18-audit.md first, then perform dependency surgery targeting react@18.3.1 and react-dom@18.3.1, "
                "resolve peer conflicts, and return only when they can provide GO-style completion evidence."
            )
        if phase == "class_surgery" and _commander_needs_to_request_class(state):
            if state["class_surgery"]["rework_requested"]:
                return (
                    "Send to ClassSurgeon with label REQUEST_CLASS_REWORK. "
                    "Ask for targeted source rework because later validation or tests pointed back to source migration issues. "
                    "Require updated files changed, deprecated-pattern status, and build/deprecation impact."
                )
            return (
                "Send to ClassSurgeon with label REQUEST_CLASS_SURGERY. "
                "Ask for migration of deprecated class-component patterns, legacy context, string refs, findDOMNode, and root API issues, "
                "using .github/react18-audit.md as the work order. Require files changed and evidence about deprecated-pattern cleanup."
            )
        if phase == "batching" and _commander_needs_to_request_batching(state):
            if state["batching"]["rework_requested"]:
                return (
                    "Send to BatchingFixer with label REQUEST_BATCHING_REWORK. "
                    "Ask for targeted batching regression repair because later tests or validation exposed batching-related behavior issues. "
                    "Require a summary of the vulnerable patterns reviewed, fixes applied, and any remaining concerns."
                )
            return (
                "Send to BatchingFixer with label REQUEST_BATCHING_FIX. "
                "Ask for automatic batching review and fixes based on .github/react18-audit.md, "
                "using flushSync only where semantically required, and require a summary of fixes and confidence in behavior."
            )
        if phase == "tests" and _commander_needs_to_request_tests(state):
            return (
                "Send to TestGuardian with label REQUEST_TEST_CYCLE. "
                "Ask them to run and fix the test suite for the current cycle, report the actual test result they reached, "
                "and if tests still fail, identify which specialist should be re-invoked before another re-test."
            )
        if phase == "final_validation" and not state["final_validation"]["requested"]:
            return (
                "Send to TestGuardian with label REQUEST_FINAL_VALIDATION. "
                "Ask for explicit final validation evidence from the actual run: "
                "build_ok:<bool>, warnings_clear:<bool>, failures:<int>. "
                "State clearly that sign-off is allowed only if build_ok:true, warnings_clear:true, and failures:0."
            )
        return "No action available."

    if role == "Auditor":
        return (
            "Send to Commander with label AUDIT_REPORT. "
            "Payload must say the audit was performed first, that .github/react18-audit.md was produced or exists, "
            "and summarize issue counts, categories, blockers, or files requiring changes."
        )

    if role == "DepSurgeon":
        return (
            "Send to Commander with label DEPS_REPORT. "
            "Payload must report dependency completion evidence after the audit, including whether the result is GO, "
            "whether react@18.3.1 and react-dom@18.3.1 were confirmed, and whether peer dependency errors are at zero."
        )

    if role == "ClassSurgeon":
        if _class_surgeon_may_report(state):
            expected = _class_expected_label(state)
            return (
                f"Send to Commander with label {expected}. "
                "Payload must summarize source-file changes and the status of deprecated class-component patterns, "
                "legacy context, string refs, findDOMNode, and root API migration. "
                "Include whether deprecated patterns were reduced to zero and whether the build succeeds if you know it."
            )
        return "No action available."

    if role == "BatchingFixer":
        if _batching_fixer_may_report(state):
            expected = _batching_expected_label(state)
            return (
                f"Send to Commander with label {expected}. "
                "Payload must summarize batching vulnerabilities reviewed, fixes applied, any flushSync insertions, "
                "and whether batching audit is complete with behavior confirmed correct."
            )
        return "No action available."

    if role == "TestGuardian":
        if state.get("phase") == "tests" and _test_guardian_may_report_test_cycle(state):
            return (
                "Send to Commander with label TEST_REPORT. "
                "Payload must report the actual current test outcome for this cycle, preferably with failures:<int> and errors:<int> if known. "
                "If tests failed or regressed, identify which specialist should be re-invoked next using one of: "
                "responsible:ClassSurgeon, responsible:BatchingFixer, responsible:DepSurgeon, or responsible:TestGuardian. "
                "Do not claim sign-off here."
            )
        if state.get("phase") == "final_validation" and state["final_validation"]["requested"] and not state["final_validation"]["received"]:
            return (
                "Send to Commander with label FINAL_REPORT. "
                "Payload must include explicit fields build_ok:<bool>, warnings_clear:<bool>, failures:<int>. "
                "These values must reflect the actual final validation result. "
                "Do not report success if the build fails, warnings remain, or failures is nonzero."
            )
        return "No action available."

    return "No action available."


# ---------------- helpers ----------------


def _roles(state: Dict[str, Any]) -> List[str]:
    roles = [r for r in state.get("roles", []) if r in DECLARED]
    return roles if roles else DECLARED[:]


def _reject(original: Dict[str, Any], st: Dict[str, Any], sender: Any, reason: str) -> Dict[str, Any]:
    if isinstance(sender, str) and sender:
        st["last_rejection"][sender] = reason
    return {"accepted": False, "reason": reason, "state": original}


def _accept(st: Dict[str, Any], message: Dict[str, Any], note: str) -> Dict[str, Any]:
    st["history"].append(
        {
            "sender": message.get("sender"),
            "receiver": message.get("receiver"),
            "label": message.get("label"),
            "payload": message.get("payload", ""),
            "phase_after": st.get("phase"),
            "note": note,
        }
    )
    return {"accepted": True, "reason": "Accepted.", "state": st}


def _contains(text: str, parts: List[str]) -> bool:
    low = text.lower()
    return any(p.lower() in low for p in parts)


def _parse_int(text: str, keys: List[str]) -> Any:
    low = text.lower()
    for k in keys:
        m = re.search(r"\b" + re.escape(k.lower()) + r"\s*[:=]\s*(-?\d+)\b", low)
        if m:
            try:
                return int(m.group(1))
            except Exception:
                return None
    return None


def _parse_bool(text: str, keys: List[str]) -> Any:
    low = text.lower()
    patterns = [
        ("true", True),
        ("false", False),
        ("yes", True),
        ("no", False),
        ("ok", True),
        ("not ok", False),
        ("passed", True),
        ("failed", False),
        ("pass", True),
        ("fail", False),
        ("clear", True),
        ("unclear", False),
    ]
    for k in keys:
        m = re.search(r"\b" + re.escape(k.lower()) + r"\s*[:=]\s*([a-z ]+)\b", low)
        if not m:
            continue
        val = m.group(1).strip()
        for token, out in patterns:
            if val.startswith(token):
                return out
    return None


def _commander_needs_to_request_class(state: Dict[str, Any]) -> bool:
    cs = state["class_surgery"]
    return cs["requested_count"] == cs["last_completed_request"] and not cs["complete"]


def _class_surgeon_may_report(state: Dict[str, Any]) -> bool:
    cs = state["class_surgery"]
    return cs["requested_count"] > cs["last_completed_request"] and not cs["complete"]


def _class_expected_label(state: Dict[str, Any]) -> str:
    return "CLASS_REWORK_REPORT" if state["class_surgery"]["rework_requested"] else "CLASS_REPORT"


def _commander_needs_to_request_batching(state: Dict[str, Any]) -> bool:
    bt = state["batching"]
    return bt["requested_count"] == bt["last_completed_request"] and not bt["complete"]


def _batching_fixer_may_report(state: Dict[str, Any]) -> bool:
    bt = state["batching"]
    return bt["requested_count"] > bt["last_completed_request"] and not bt["complete"]


def _batching_expected_label(state: Dict[str, Any]) -> str:
    return "BATCHING_REWORK_REPORT" if state["batching"]["rework_requested"] else "BATCHING_REPORT"


def _commander_needs_to_request_tests(state: Dict[str, Any]) -> bool:
    t = state["tests"]
    return (
        t["status"] in ("not_started", "regressed")
        and t["requested_count"] < t["current_cycle"]
    )


def _test_guardian_may_report_test_cycle(state: Dict[str, Any]) -> bool:
    t = state["tests"]
    return (
        state["phase"] == "tests"
        and t["requested_count"] == t["current_cycle"]
        and t["status"] == "requested"
    )


def _payload_has_report_evidence(payload: str) -> bool:
    return _contains(
        payload,
        [
            ".github/react18-audit.md",
            "issue counts",
            "counts",
            "blocker",
            "files requiring changes",
            "categories",
            "report",
        ],
    )


def _eval_commander(original, st, receiver, label, payload, phase, message):
    if phase == "audit":
        if receiver != "Auditor" or label != "REQUEST_AUDIT":
            return _reject(original, st, "Commander", "Commander must send REQUEST_AUDIT to Auditor first.")
        if not payload:
            return _reject(original, st, "Commander", "REQUEST_AUDIT payload must describe the required audit output.")
        st["audit"]["requested"] = True
        return _accept(st, message, "audit requested")

    if phase == "deps":
        if receiver != "DepSurgeon" or label != "REQUEST_DEPS":
            return _reject(original, st, "Commander", "Commander must send REQUEST_DEPS to DepSurgeon now.")
        if not payload:
            return _reject(original, st, "Commander", "REQUEST_DEPS payload must describe dependency evidence required.")
        st["deps"]["requested"] = True
        return _accept(st, message, "deps requested")

    if phase == "class_surgery":
        expected = "REQUEST_CLASS_REWORK" if st["class_surgery"]["rework_requested"] else "REQUEST_CLASS_SURGERY"
        if receiver != "ClassSurgeon" or label != expected:
            return _reject(original, st, "Commander", f"Commander must send {expected} to ClassSurgeon now.")
        if not payload:
            return _reject(original, st, "Commander", "Class surgery request payload must describe the required source fixes.")
        st["class_surgery"]["requested_count"] += 1
        return _accept(st, message, "class surgery requested")

    if phase == "batching":
        expected = "REQUEST_BATCHING_REWORK" if st["batching"]["rework_requested"] else "REQUEST_BATCHING_FIX"
        if receiver != "BatchingFixer" or label != expected:
            return _reject(original, st, "Commander", f"Commander must send {expected} to BatchingFixer now.")
        if not payload:
            return _reject(original, st, "Commander", "Batching request payload must describe the required batching fixes.")
        st["batching"]["requested_count"] += 1
        return _accept(st, message, "batching requested")

    if phase == "tests":
        if receiver != "TestGuardian" or label != "REQUEST_TEST_CYCLE":
            return _reject(original, st, "Commander", "Commander must send REQUEST_TEST_CYCLE to TestGuardian now.")
        if not payload:
            return _reject(original, st, "Commander", "Test cycle request payload must describe the re-test and repair objective.")
        st["tests"]["requested_count"] = st["tests"]["current_cycle"]
        st["tests"]["status"] = "requested"
        return _accept(st, message, "test cycle requested")

    if phase == "final_validation":
        if receiver != "TestGuardian" or label != "REQUEST_FINAL_VALIDATION":
            return _reject(original, st, "Commander", "Commander must send REQUEST_FINAL_VALIDATION to TestGuardian now.")
        if not payload:
            return _reject(original, st, "Commander", "Final validation request payload must specify build, warning, and failure evidence.")
        st["final_validation"]["requested"] = True
        return _accept(st, message, "final validation requested")

    return _reject(original, st, "Commander", "Commander has no valid action in the current phase.")


def _eval_auditor(original, st, receiver, label, payload, phase, message):
    if phase != "audit":
        return _reject(original, st, "Auditor", "Audit reporting is only allowed during the audit phase.")
    if receiver != "Commander" or label != "AUDIT_REPORT":
        return _reject(original, st, "Auditor", "Auditor may only send AUDIT_REPORT to Commander now.")
    if not st["audit"]["requested"]:
        return _reject(original, st, "Auditor", "Wait until Commander requests the audit.")
    if not payload:
        return _reject(original, st, "Auditor", "AUDIT_REPORT payload must summarize audit findings.")
    if not _payload_has_report_evidence(payload):
        return _reject(
            original,
            st,
            "Auditor",
            "AUDIT_REPORT must mention the audit report and summarize findings, counts, categories, blockers, or affected files.",
        )

    low = payload.lower()
    st["audit"]["complete"] = True
    st["audit"]["summary_received"] = True
    st["audit"]["report_exists_claimed"] = ".github/react18-audit.md" in low or "audit report" in low
    st["phase"] = "deps"
    return _accept(st, message, "audit complete")


def _eval_dep_surgeon(original, st, receiver, label, payload, phase, message):
    if phase != "deps":
        return _reject(original, st, "DepSurgeon", "Dependency reporting is only allowed during the dependency phase.")
    if receiver != "Commander" or label != "DEPS_REPORT":
        return _reject(original, st, "DepSurgeon", "DepSurgeon may only send DEPS_REPORT to Commander now.")
    if not st["deps"]["requested"]:
        return _reject(original, st, "DepSurgeon", "Wait until Commander requests dependency surgery.")
    if not payload:
        return _reject(original, st, "DepSurgeon", "DEPS_REPORT payload must provide GO/NO-GO style evidence.")

    low = payload.lower()
    go = None
    if "no-go" in low or "no go" in low:
        go = False
    elif re.search(r"\bgo\b", low):
        go = True

    react_1831 = "18.3.1" in low
    peer_zero = (
        "0 peer" in low
        or "zero peer" in low
        or "0 errors" in low
        or "zero errors" in low
        or "peer errors are at zero" in low
        or "peer conflicts resolved" in low
        or "npm ls - zero warnings allowed" in low
        or "0 peer errors" in low
    )

    st["deps"]["go"] = go
    st["deps"]["react_1831"] = react_1831
    st["deps"]["peer_errors_zero"] = peer_zero

    if go is not True:
        return _reject(
            original,
            st,
            "DepSurgeon",
            "Dependency phase cannot advance on NO-GO. Continue work until you can provide a GO result."
        )
    if not react_1831:
        return _reject(
            original,
            st,
            "DepSurgeon",
            "DEPS_REPORT must mention evidence for the React 18.3.1 target."
        )
    if not peer_zero:
        return _reject(
            original,
            st,
            "DepSurgeon",
            "DEPS_REPORT must indicate peer dependency issues are resolved to zero or equivalent."
        )

    st["deps"]["complete"] = True
    st["phase"] = "class_surgery"
    return _accept(st, message, "dependency surgery complete")


def _eval_class_surgeon(original, st, receiver, label, payload, phase, message):
    if phase != "class_surgery":
        return _reject(original, st, "ClassSurgeon", "Class surgery reporting is only allowed during the class_surgery phase.")
    expected = _class_expected_label(st)
    if receiver != "Commander" or label != expected:
        return _reject(original, st, "ClassSurgeon", f"ClassSurgeon may only send {expected} to Commander now.")
    if not _class_surgeon_may_report(st):
        return _reject(original, st, "ClassSurgeon", "Wait until Commander requests the current class surgery or rework pass.")
    if not payload:
        return _reject(original, st, "ClassSurgeon", "Class surgery report must summarize source changes and deprecated-pattern status.")

    low = payload.lower()
    has_files = _contains(low, ["files changed", "changed files", "file", "source files"])
    deprecated_zero = (
        "deprecated counts confirmed at 0" in low
        or "deprecated pattern count zero" in low
        or "pattern count zeroed" in low
        or "zero deprecated patterns" in low
        or "all deprecated counts confirmed at 0" in low
        or "deprecated-pattern count:0" in low
    )
    build_succeeds = (
        "build succeeds" in low
        or "build succeeded" in low
        or "build success" in low
        or "build ok:true" in low
    )

    if not has_files:
        return _reject(
            original,
            st,
            "ClassSurgeon",
            "Class surgery report must summarize files changed or source files affected."
        )

    st["class_surgery"]["deprecated_zero"] = deprecated_zero
    st["class_surgery"]["build_succeeds_claimed"] = build_succeeds
    st["class_surgery"]["last_completed_request"] = st["class_surgery"]["requested_count"]
    st["class_surgery"]["complete"] = True
    st["class_surgery"]["rework_requested"] = False
    st["phase"] = "batching"
    return _accept(st, message, "class surgery complete")


def _eval_batching_fixer(original, st, receiver, label, payload, phase, message):
    if phase != "batching":
        return _reject(original, st, "BatchingFixer", "Batching reporting is only allowed during the batching phase.")
    expected = _batching_expected_label(st)
    if receiver != "Commander" or label != expected:
        return _reject(original, st, "BatchingFixer", f"BatchingFixer may only send {expected} to Commander now.")
    if not _batching_fixer_may_report(st):
        return _reject(original, st, "BatchingFixer", "Wait until Commander requests the current batching pass.")
    if not payload:
        return _reject(original, st, "BatchingFixer", "Batching report must summarize vulnerabilities reviewed and fixes applied.")

    low = payload.lower()
    has_summary = _contains(low, ["fixes applied", "reviewed", "flushsync", "vulnerabilities", "remaining concerns", "behavior"])
    audit_complete_claimed = _contains(low, ["batching audit complete", "audit complete"])
    behavior_correct = _contains(low, ["behavior correct", "confirmed behavior correct", "no runtime state-order bugs detected"])

    if not has_summary:
        return _reject(
            original,
            st,
            "BatchingFixer",
            "Batching report must summarize batching vulnerabilities reviewed, fixes applied, or remaining concerns."
        )

    st["batching"]["audit_complete_claimed"] = audit_complete_claimed
    st["batching"]["behavior_correct_claimed"] = behavior_correct
    st["batching"]["last_completed_request"] = st["batching"]["requested_count"]
    st["batching"]["complete"] = True
    st["batching"]["rework_requested"] = False
    st["phase"] = "tests"
    st["tests"]["status"] = "not_started"
    return _accept(st, message, "batching complete")


def _responsible_roles_from_payload(payload: str) -> List[str]:
    found = []
    for role in ["ClassSurgeon", "BatchingFixer", "DepSurgeon", "TestGuardian"]:
        if re.search(r"responsible\s*[:=]\s*" + re.escape(role.lower()), payload.lower()):
            found.append(role)
    return found


def _eval_test_guardian(original, st, receiver, label, payload, phase, message):
    if receiver != "Commander":
        return _reject(original, st, "TestGuardian", "TestGuardian may only send reports to Commander.")

    if phase == "tests":
        if label != "TEST_REPORT":
            return _reject(original, st, "TestGuardian", "During test cycles, TestGuardian may only send TEST_REPORT.")
        if not _test_guardian_may_report_test_cycle(st):
            return _reject(original, st, "TestGuardian", "Wait until Commander requests the current test cycle.")
        if not payload:
            return _reject(original, st, "TestGuardian", "TEST_REPORT payload must describe the actual current test result.")

        low = payload.lower()
        failures = _parse_int(payload, ["failures", "test_failures", "test failures"])
        errors = _parse_int(payload, ["errors", "test_errors", "test errors"])
        pass_claim = _contains(low, ["all tests passing", "0 failures", "zero failures", "tests: 0 failures", "tests passed"])

        if failures is None and not pass_claim and not _contains(low, ["fail", "regress", "failing", "error"]):
            return _reject(
                original,
                st,
                "TestGuardian",
                "TEST_REPORT must state the actual test result, preferably including failures:<int>."
            )

        st["tests"]["failures"] = 0 if pass_claim and failures is None else failures
        st["tests"]["errors"] = errors
        st["tests"]["status"] = "reported"
        st["tests"]["passed_claimed"] = bool(pass_claim or failures == 0)

        if st["tests"]["passed_claimed"]:
            st["tests"]["status"] = "passed"
            st["phase"] = "final_validation"
            return _accept(st, message, "tests currently passing")

        # failing or regressed: require next responsible surgeon if not self
        responsible = _responsible_roles_from_payload(payload)
        if not responsible:
            responsible = ["TestGuardian"]

        primary = responsible[0]
        st["tests"]["status"] = "regressed"

        if primary == "ClassSurgeon":
            st["class_surgery"]["complete"] = False
            st["class_surgery"]["rework_requested"] = True
            st["phase"] = "class_surgery"
        elif primary == "BatchingFixer":
            st["batching"]["complete"] = False
            st["batching"]["rework_requested"] = True
            st["phase"] = "batching"
        elif primary == "DepSurgeon":
            st["deps"]["complete"] = False
            st["deps"]["requested"] = False
            st["phase"] = "deps"
        else:
            st["tests"]["current_cycle"] += 1
            st["tests"]["requested_count"] = st["tests"]["requested_count"]
            st["phase"] = "tests"

        # If phase remains tests due to self-owned fixes, open next cycle request.
        if st["phase"] == "tests":
            pass
        else:
            st["tests"]["current_cycle"] += 1

        return _accept(st, message, f"test regression routed to {primary}")

    if phase == "final_validation":
        if label != "FINAL_REPORT":
            return _reject(original, st, "TestGuardian", "During final validation, TestGuardian may only send FINAL_REPORT.")
        if not st["final_validation"]["requested"]:
            return _reject(original, st, "TestGuardian", "Wait until Commander requests final validation.")
        if st["final_validation"]["received"]:
            return _reject(original, st, "TestGuardian", "Final validation has already been reported.")
        if not payload:
            return _reject(original, st, "TestGuardian", "FINAL_REPORT must include explicit validation fields.")

        build_ok = _parse_bool(payload, ["build_ok", "build"])
        warnings_clear = _parse_bool(payload, ["warnings_clear", "deprecations_clear", "console_warnings_clear", "warnings"])
        failures = _parse_int(payload, ["failures", "test_failures", "test failures"])

        if build_ok is None or warnings_clear is None or failures is None:
            return _reject(
                original,
                st,
                "TestGuardian",
                "FINAL_REPORT must include explicit build_ok:<bool>, warnings_clear:<bool>, and failures:<int>."
            )

        st["final_validation"]["requested"] = True
        st["final_validation"]["received"] = True
        st["final_validation"]["build_ok"] = build_ok
        st["final_validation"]["warnings_clear"] = warnings_clear
        st["final_validation"]["failures"] = failures

        if build_ok and warnings_clear and failures == 0:
            st["phase"] = "done"
            st["termination"]["complete"] = True
            st["termination"]["outcome"] = (
                "React 18 migration completed with passing tests, successful build, and no deprecation warnings."
            )
            return _accept(st, message, "final validation passed")

        # Rework routing from final gate
        if failures > 0:
            st["tests"]["status"] = "regressed"
            st["tests"]["failures"] = failures
            st["tests"]["current_cycle"] += 1
            st["final_validation"]["requested"] = False
            st["final_validation"]["received"] = False
            st["phase"] = "tests"
            return _accept(st, message, "final validation failed due to test failures; returning to tests")

        if not build_ok or not warnings_clear:
            st["class_surgery"]["complete"] = False
            st["class_surgery"]["rework_requested"] = True
            st["final_validation"]["requested"] = False
            st["final_validation"]["received"] = False
            st["phase"] = "class_surgery"
            return _accept(st, message, "final validation failed due to build/warnings; returning to class surgery")

    return _reject(original, st, "TestGuardian", "TestGuardian has no valid report in the current phase.")
