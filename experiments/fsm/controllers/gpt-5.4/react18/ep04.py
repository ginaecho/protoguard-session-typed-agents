# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List

DEFAULT_ROLES = [
    "Commander",
    "Auditor",
    "DepSurgeon",
    "ClassSurgeon",
    "BatchingFixer",
    "TestGuardian",
]


def initial_state(config) -> Any:
    roles = list(config.get("roles") or DEFAULT_ROLES)
    state = {
        "case_id": config.get("case_id"),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": roles,
        "phase": "audit",
        "revision": 0,
        "awaiting": {
            "Auditor": None,
            "DepSurgeon": None,
            "ClassSurgeon": None,
            "BatchingFixer": None,
            "TestGuardian": None,
        },
        "completed": {
            "audit": False,
            "deps": False,
            "class_surgery": False,
            "batching": False,
            "tests": False,
            "done": False,
        },
        "artifacts": {
            "audit_report_present": False,
            "audit_categories_populated": False,
            "react_18_3_1_confirmed": False,
            "peer_errors_zero": False,
            "deprecated_patterns_zero": False,
            "class_build_ok": False,
            "batching_audit_complete": False,
            "runtime_state_order_bugs_detected": None,
            "tests_zero_failures": False,
            "tests_zero_errors": False,
            "final_build_ok": False,
            "final_no_deprecation_warnings": False,
        },
        "latest": {
            "audit": None,
            "deps": None,
            "class_surgery": None,
            "batching": None,
            "tests": None,
            "final_validation": None,
            "last_test_assessment": None,
        },
        "history": [],
    }
    return state


def eligible_roles(state) -> List[str]:
    if state.get("completed", {}).get("done"):
        return []

    roles = set(state.get("roles", []))
    phase = state.get("phase")
    out: List[str] = []

    if phase == "audit":
        if state["awaiting"].get("Auditor") == "audit_report":
            out.append("Auditor")
        elif not state["completed"]["audit"]:
            out.append("Commander")

    elif phase == "deps":
        if state["awaiting"].get("DepSurgeon") == "deps_result":
            out.append("DepSurgeon")
        elif not state["completed"]["deps"]:
            out.append("Commander")

    elif phase == "class_surgery":
        if state["awaiting"].get("ClassSurgeon") == "class_result":
            out.append("ClassSurgeon")
        elif not state["completed"]["class_surgery"]:
            out.append("Commander")

    elif phase == "batching":
        if state["awaiting"].get("BatchingFixer") == "batching_result":
            out.append("BatchingFixer")
        elif not state["completed"]["batching"]:
            out.append("Commander")

    elif phase == "tests":
        if state["awaiting"].get("TestGuardian") == "test_result":
            out.append("TestGuardian")
        else:
            out.append("Commander")

    elif phase == "final_validation":
        out.append("Commander")

    return [r for r in out if r in roles and r in DEFAULT_ROLES]


def evaluate(state, message) -> Dict[str, Any]:
    original = copy.deepcopy(state)
    s = copy.deepcopy(state)

    ok, reason = _basic_message_ok(message, s)
    if not ok:
        return {"accepted": False, "reason": reason, "state": original}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message.get("payload", "") or ""

    if sender not in eligible_roles(state):
        return _reject(original, f"{sender} is not eligible in phase {state.get('phase')}.")

    phase = s.get("phase")

    if phase == "audit":
        if sender == "Commander":
            if receiver != "Auditor" or label != "request_audit":
                return _reject(original, "Commander may only send request_audit to Auditor during audit phase.")
            if s["completed"]["audit"]:
                return _reject(original, "Audit is already complete.")
            if s["awaiting"]["Auditor"] is not None:
                return _reject(original, "Audit request is already outstanding.")
            s["awaiting"]["Auditor"] = "audit_report"
            _log(s, message)
            return _accept(s, "Audit requested from Auditor.")

        if sender == "Auditor":
            if receiver != "Commander" or label != "audit_report":
                return _reject(original, "Auditor may only send audit_report to Commander now.")
            if s["awaiting"]["Auditor"] != "audit_report":
                return _reject(original, "No outstanding audit request.")
            facts = _parse_audit_payload(payload)
            if not facts["has_report"]:
                return _reject(
                    original,
                    "Audit report must state that .github/react18-audit.md exists or was generated.",
                )
            if not facts["has_categories"]:
                return _reject(
                    original,
                    "Audit report must include populated issue categories or category counts.",
                )
            s["awaiting"]["Auditor"] = None
            s["completed"]["audit"] = True
            s["artifacts"]["audit_report_present"] = True
            s["artifacts"]["audit_categories_populated"] = True
            s["latest"]["audit"] = payload
            s["phase"] = "deps"
            _log(s, message)
            return _accept(s, "Audit accepted; advancing to deps.")

    elif phase == "deps":
        if sender == "Commander":
            if receiver != "DepSurgeon" or label != "request_deps":
                return _reject(original, "Commander may only send request_deps to DepSurgeon during deps phase.")
            if not s["completed"]["audit"]:
                return _reject(original, "Cannot start dependency surgery before audit completes.")
            if s["awaiting"]["DepSurgeon"] is not None:
                return _reject(original, "Dependency request is already outstanding.")
            s["awaiting"]["DepSurgeon"] = "deps_result"
            _log(s, message)
            return _accept(s, "Dependency surgery requested from DepSurgeon.")

        if sender == "DepSurgeon":
            if receiver != "Commander" or label != "deps_result":
                return _reject(original, "DepSurgeon may only send deps_result to Commander now.")
            if s["awaiting"]["DepSurgeon"] != "deps_result":
                return _reject(original, "No outstanding dependency request.")
            facts = _parse_deps_payload(payload)
            if not facts["go"]:
                return _reject(
                    original,
                    "Dependency gate requires GO with evidence; blocked or NO-GO does not pass this phase.",
                )
            if not facts["react_ok"]:
                return _reject(
                    original,
                    "Dependency result must confirm exact react@18.3.1 and react-dom@18.3.1.",
                )
            if not facts["peer_zero"]:
                return _reject(
                    original,
                    "Dependency result must confirm zero peer errors or clean npm ls evidence.",
                )
            s["awaiting"]["DepSurgeon"] = None
            s["completed"]["deps"] = True
            s["artifacts"]["react_18_3_1_confirmed"] = True
            s["artifacts"]["peer_errors_zero"] = True
            s["latest"]["deps"] = payload
            s["phase"] = "class_surgery"
            _log(s, message)
            return _accept(s, "Dependencies accepted; advancing to class surgery.")

    elif phase == "class_surgery":
        if sender == "Commander":
            if receiver != "ClassSurgeon" or label != "request_class_surgery":
                return _reject(
                    original,
                    "Commander may only send request_class_surgery to ClassSurgeon during class_surgery phase.",
                )
            if not s["completed"]["deps"]:
                return _reject(original, "Cannot start class surgery before dependency surgery completes.")
            if s["awaiting"]["ClassSurgeon"] is not None:
                return _reject(original, "Class surgery request is already outstanding.")
            s["awaiting"]["ClassSurgeon"] = "class_result"
            _log(s, message)
            return _accept(s, "Class surgery requested from ClassSurgeon.")

        if sender == "ClassSurgeon":
            if receiver != "Commander" or label != "class_result":
                return _reject(original, "ClassSurgeon may only send class_result to Commander now.")
            if s["awaiting"]["ClassSurgeon"] != "class_result":
                return _reject(original, "No outstanding class surgery request.")
            facts = _parse_class_payload(payload)
            if not facts["patterns_zero"]:
                return _reject(
                    original,
                    "Class surgery gate requires confirmation that deprecated source patterns are zero.",
                )
            if not facts["build_ok"]:
                return _reject(original, "Class surgery gate requires build success evidence.")
            s["awaiting"]["ClassSurgeon"] = None
            s["completed"]["class_surgery"] = True
            s["artifacts"]["deprecated_patterns_zero"] = True
            s["artifacts"]["class_build_ok"] = True
            s["latest"]["class_surgery"] = payload
            s["phase"] = "batching"
            _log(s, message)
            return _accept(s, "Class surgery accepted; advancing to batching.")

    elif phase == "batching":
        if sender == "Commander":
            if receiver != "BatchingFixer" or label != "request_batching_fix":
                return _reject(
                    original,
                    "Commander may only send request_batching_fix to BatchingFixer during batching phase.",
                )
            if not s["completed"]["class_surgery"]:
                return _reject(original, "Cannot start batching before class surgery completes.")
            if s["awaiting"]["BatchingFixer"] is not None:
                return _reject(original, "Batching request is already outstanding.")
            s["awaiting"]["BatchingFixer"] = "batching_result"
            _log(s, message)
            return _accept(s, "Batching fix request sent to BatchingFixer.")

        if sender == "BatchingFixer":
            if receiver != "Commander" or label != "batching_result":
                return _reject(original, "BatchingFixer may only send batching_result to Commander now.")
            if s["awaiting"]["BatchingFixer"] != "batching_result":
                return _reject(original, "No outstanding batching request.")
            facts = _parse_batching_payload(payload)
            if not facts["audit_complete"]:
                return _reject(
                    original,
                    "Batching gate requires explicit confirmation that batching audit is complete.",
                )
            if facts["runtime_bugs_detected"] is True:
                return _reject(
                    original,
                    "Batching gate cannot pass while runtime state-order bugs are still detected.",
                )
            if facts["runtime_bugs_detected"] is None:
                return _reject(
                    original,
                    "Batching result must say whether runtime state-order bugs remain or not.",
                )
            s["awaiting"]["BatchingFixer"] = None
            s["completed"]["batching"] = True
            s["artifacts"]["batching_audit_complete"] = True
            s["artifacts"]["runtime_state_order_bugs_detected"] = False
            s["latest"]["batching"] = payload
            s["phase"] = "tests"
            _log(s, message)
            return _accept(s, "Batching accepted; advancing to tests.")

    elif phase == "tests":
        if sender == "Commander":
            if receiver != "TestGuardian" or label != "request_test_run":
                return _reject(original, "Commander may only send request_test_run to TestGuardian during tests phase.")
            if not s["completed"]["batching"]:
                return _reject(original, "Cannot start tests before batching completes.")
            if s["awaiting"]["TestGuardian"] is not None:
                return _reject(original, "Test request is already outstanding.")
            s["awaiting"]["TestGuardian"] = "test_result"
            _log(s, message)
            return _accept(s, "TestGuardian asked to run/fix/re-run tests.")

        if sender == "TestGuardian":
            if receiver != "Commander" or label != "test_result":
                return _reject(original, "TestGuardian may only send test_result to Commander now.")
            if s["awaiting"]["TestGuardian"] != "test_result":
                return _reject(original, "No outstanding test request.")
            facts = _parse_test_payload(payload)
            s["awaiting"]["TestGuardian"] = None
            s["latest"]["tests"] = payload
            s["latest"]["last_test_assessment"] = facts
            _log(s, message)

            if facts["pass"]:
                s["completed"]["tests"] = True
                s["artifacts"]["tests_zero_failures"] = True
                s["artifacts"]["tests_zero_errors"] = True
                s["phase"] = "final_validation"
                return _accept(s, "Tests passed; proceeding to final validation.")

            responsible = facts["responsible"]
            if responsible == "DepSurgeon":
                s["phase"] = "deps"
                s["completed"]["deps"] = False
                s["completed"]["class_surgery"] = False
                s["completed"]["batching"] = False
                s["completed"]["tests"] = False
                s["artifacts"]["react_18_3_1_confirmed"] = False
                s["artifacts"]["peer_errors_zero"] = False
                s["artifacts"]["deprecated_patterns_zero"] = False
                s["artifacts"]["class_build_ok"] = False
                s["artifacts"]["batching_audit_complete"] = False
                s["artifacts"]["runtime_state_order_bugs_detected"] = None
                s["artifacts"]["tests_zero_failures"] = False
                s["artifacts"]["tests_zero_errors"] = False
            elif responsible == "ClassSurgeon":
                s["phase"] = "class_surgery"
                s["completed"]["class_surgery"] = False
                s["completed"]["batching"] = False
                s["completed"]["tests"] = False
                s["artifacts"]["deprecated_patterns_zero"] = False
                s["artifacts"]["class_build_ok"] = False
                s["artifacts"]["batching_audit_complete"] = False
                s["artifacts"]["runtime_state_order_bugs_detected"] = None
                s["artifacts"]["tests_zero_failures"] = False
                s["artifacts"]["tests_zero_errors"] = False
            elif responsible == "BatchingFixer":
                s["phase"] = "batching"
                s["completed"]["batching"] = False
                s["completed"]["tests"] = False
                s["artifacts"]["batching_audit_complete"] = False
                s["artifacts"]["runtime_state_order_bugs_detected"] = None
                s["artifacts"]["tests_zero_failures"] = False
                s["artifacts"]["tests_zero_errors"] = False
            else:
                s["phase"] = "tests"
                s["completed"]["tests"] = False
                s["artifacts"]["tests_zero_failures"] = False
                s["artifacts"]["tests_zero_errors"] = False

            s["revision"] = int(s.get("revision", 0)) + 1
            return _accept(
                s,
                f"Tests still failing; routing revision to {responsible or 'TestGuardian'} and requiring re-test afterwards.",
            )

    elif phase == "final_validation":
        if sender != "Commander" or receiver != "Commander" or label != "sign_off":
            return _reject(original, "Only Commander may self-send sign_off during final validation.")
        if not s["completed"]["tests"]:
            return _reject(original, "Cannot sign off before tests pass.")
        facts = _parse_final_payload(payload)
        if not facts["build_ok"]:
            return _reject(original, "Final sign-off requires build exits code 0.")
        if not facts["tests_ok"]:
            return _reject(original, "Final sign-off requires tests with 0 failures.")
        if not facts["warnings_zero"]:
            return _reject(original, "Final sign-off requires zero React deprecation warnings.")
        s["artifacts"]["final_build_ok"] = True
        s["artifacts"]["final_no_deprecation_warnings"] = True
        s["latest"]["final_validation"] = payload
        s["completed"]["done"] = True
        s["phase"] = "done"
        _log(s, message)
        return _accept(s, "Migration signed off successfully.")

    return _reject(original, f"No valid transition for sender={sender}, receiver={receiver}, label={label}, phase={phase}.")


def is_terminal(state) -> Dict[str, Any]:
    if state.get("completed", {}).get("done"):
        return {"complete": True, "outcome": "completed"}

    if not eligible_roles(state):
        return {"complete": True, "outcome": "deadlock"}

    return {"complete": False, "outcome": "in_progress"}


def action_request(state, role) -> str:
    phase = state.get("phase")
    last_test = state.get("latest", {}).get("last_test_assessment") or {}

    if role == "Commander":
        if phase == "audit" and state["awaiting"].get("Auditor") is None and not state["completed"]["audit"]:
            return (
                "Send to Auditor with label request_audit. "
                "Ask for the React 18 migration audit first. "
                "Require the payload to instruct creation or confirmation of .github/react18-audit.md and to return issue counts/categories "
                "covering at least unsafe lifecycles, batching vulnerabilities, legacy context, string refs, findDOMNode, root API, dependency issues, and test issues."
            )
        if phase == "deps" and state["awaiting"].get("DepSurgeon") is None:
            return (
                "Send to DepSurgeon with label request_deps. "
                "Ask for dependency surgery based on the audit. "
                "Require a result that says GO only if the actual work confirms exact react@18.3.1 and react-dom@18.3.1 and zero peer dependency errors or clean npm ls evidence."
            )
        if phase == "class_surgery" and state["awaiting"].get("ClassSurgeon") is None:
            return (
                "Send to ClassSurgeon with label request_class_surgery. "
                "Ask for the class-component migration work after dependency completion. "
                "Require confirmation of real source changes, zero deprecated source patterns, and build success."
            )
        if phase == "batching" and state["awaiting"].get("BatchingFixer") is None:
            return (
                "Send to BatchingFixer with label request_batching_fix. "
                "Ask for automatic batching review/fixes after class surgery. "
                "Require explicit confirmation that the batching audit is complete and whether runtime state-order bugs remain; the gate only passes if none remain."
            )
        if phase == "tests" and state["awaiting"].get("TestGuardian") is None:
            if last_test.get("pass") is False:
                return (
                    "Send to TestGuardian with label request_test_run. "
                    "Ask for another real test run after the latest revision. "
                    "Require the payload to report the actual current outcome: either zero failures and zero errors, or failures still remaining plus the most responsible role "
                    "among DepSurgeon, ClassSurgeon, BatchingFixer, or TestGuardian."
                )
            return (
                "Send to TestGuardian with label request_test_run. "
                "Ask to run and fix the test suite, then report the actual current outcome. "
                "The payload must either confirm zero failures and zero errors, or state that failures remain and name the most responsible role "
                "among DepSurgeon, ClassSurgeon, BatchingFixer, or TestGuardian."
            )
        if phase == "final_validation":
            return (
                "Send to Commander with label sign_off. "
                "Do this only if you can truthfully report the real final validation results: build exits code 0, tests have 0 failures, and there are zero React 18 deprecation warnings. "
                "Do not claim any result that was not actually obtained."
            )
        return "No message is accepted from Commander right now."

    if role == "Auditor":
        if phase == "audit" and state["awaiting"].get("Auditor") == "audit_report":
            return (
                "Send to Commander with label audit_report. "
                "The payload must report the real audit findings, explicitly say that .github/react18-audit.md exists or was generated, and include populated categories or counts by category."
            )
        return "No message is accepted from Auditor right now."

    if role == "DepSurgeon":
        if phase == "deps" and state["awaiting"].get("DepSurgeon") == "deps_result":
            return (
                "Send to Commander with label deps_result. "
                "The payload must report the real dependency outcome. "
                "To pass, it must say GO and explicitly confirm exact react@18.3.1, exact react-dom@18.3.1, and zero peer dependency errors or equivalent clean npm ls evidence."
            )
        return "No message is accepted from DepSurgeon right now."

    if role == "ClassSurgeon":
        if phase == "class_surgery" and state["awaiting"].get("ClassSurgeon") == "class_result":
            return (
                "Send to Commander with label class_result. "
                "The payload must report the real class migration result and explicitly confirm zero deprecated source patterns and build success."
            )
        return "No message is accepted from ClassSurgeon right now."

    if role == "BatchingFixer":
        if phase == "batching" and state["awaiting"].get("BatchingFixer") == "batching_result":
            return (
                "Send to Commander with label batching_result. "
                "The payload must report the real batching-fix outcome, explicitly confirm batching audit complete, and explicitly say whether runtime state-order bugs remain. "
                "The gate passes only if none remain."
            )
        return "No message is accepted from BatchingFixer right now."

    if role == "TestGuardian":
        if phase == "tests" and state["awaiting"].get("TestGuardian") == "test_result":
            return (
                "Send to Commander with label test_result. "
                "The payload must report the actual current test outcome. "
                "If tests pass, explicitly confirm zero failures and zero errors. "
                "If tests fail, state that failures remain and identify the most responsible role among DepSurgeon, ClassSurgeon, BatchingFixer, or TestGuardian."
            )
        return "No message is accepted from TestGuardian right now."

    return "No message is accepted from this role right now."


def _basic_message_ok(message, state) -> (bool, str):
    if not isinstance(message, dict):
        return False, "Message must be a dict."
    for key in ("sender", "receiver", "label", "payload"):
        if key not in message:
            return False, f"Missing required field: {key}."
    if message["sender"] not in state.get("roles", []):
        return False, f"Unknown sender role: {message['sender']}."
    if message["receiver"] not in state.get("roles", []):
        return False, f"Unknown receiver role: {message['receiver']}."
    if not isinstance(message["label"], str) or not message["label"]:
        return False, "Label must be a non-empty string."
    if not isinstance(message.get("payload", ""), str):
        return False, "Payload must be text."
    return True, "ok"


def _accept(state, reason):
    return {"accepted": True, "reason": reason, "state": state}


def _reject(state, reason):
    return {"accepted": False, "reason": reason, "state": state}


def _log(state, message):
    state.setdefault("history", []).append(
        {
            "sender": message["sender"],
            "receiver": message["receiver"],
            "label": message["label"],
            "payload": message.get("payload", ""),
        }
    )


def _has_any(text: str, phrases: List[str]) -> bool:
    t = text.lower()
    return any(p.lower() in t for p in phrases)


def _parse_audit_payload(payload: str) -> Dict[str, bool]:
    t = payload.lower()
    has_report = _has_any(
        t,
        [
            ".github/react18-audit.md",
            "audit report generated",
            "audit report saved",
            "audit report exists",
            "saved .github/react18-audit.md",
            "created .github/react18-audit.md",
        ],
    )
    categories = [
        "issue counts by category",
        "counts by category",
        "categories populated",
        "unsafe lifecycle",
        "batching vulnerabilities",
        "legacy context",
        "string refs",
        "finddomnode",
        "reactdom.render",
        "dependency issues",
        "test file issues",
    ]
    category_hits = sum(1 for c in categories if c in t)
    has_categories = ("counts" in t and "category" in t) or category_hits >= 2
    return {"has_report": has_report, "has_categories": has_categories}


def _parse_deps_payload(payload: str) -> Dict[str, bool]:
    t = payload.lower()
    go = re.search(r"\bgo\b", t) is not None and not _has_any(
        t,
        [
            "no-go",
            "nogo",
            "blocked",
            "hard block",
            "cannot proceed",
        ],
    )
    react_ok = "react@18.3.1" in t and "react-dom@18.3.1" in t
    peer_zero = _has_any(
        t,
        [
            "0 peer",
            "zero peer",
            "0 peer errors",
            "zero peer errors",
            "npm ls clean",
            "npm ls: 0",
            "0 errors",
            "zero errors",
            "0 warnings",
            "zero warnings",
        ],
    )
    return {"go": go, "react_ok": react_ok, "peer_zero": peer_zero}


def _parse_class_payload(payload: str) -> Dict[str, bool]:
    t = payload.lower()
    patterns_zero = _has_any(
        t,
        [
            "pattern count zeroed",
            "deprecated counts confirmed at 0",
            "all deprecated counts confirmed at 0",
            "zero deprecated patterns",
            "deprecated patterns in source: 0",
            "deprecated patterns are zero",
            "deprecated source patterns are zero",
            "count:0",
        ],
    )
    build_ok = _has_any(
        t,
        [
            "build succeeds",
            "build succeeded",
            "build success",
            "build exits code 0",
            "build ok",
        ],
    )
    return {"patterns_zero": patterns_zero, "build_ok": build_ok}


def _parse_batching_payload(payload: str) -> Dict[str, Any]:
    t = payload.lower()
    audit_complete = _has_any(
        t,
        [
            "batching audit complete",
            "agent confirms batching audit complete",
            "confirmed batching audit complete",
        ],
    )
    if _has_any(
        t,
        [
            "no runtime state-order bugs detected",
            "no state-order bugs detected",
            "no runtime bugs detected",
            "behavior correct",
            "confirmed behavior correct",
        ],
    ):
        runtime = False
    elif _has_any(
        t,
        [
            "runtime state-order bugs detected",
            "state-order bugs detected",
            "runtime bugs detected",
            "remaining concerns",
            "bugs remain",
        ],
    ):
        runtime = True
    else:
        runtime = None
    return {"audit_complete": audit_complete, "runtime_bugs_detected": runtime}


def _parse_test_payload(payload: str) -> Dict[str, Any]:
    t = payload.lower()
    explicit_fail = _has_any(
        t,
        [
            "failures remain",
            "tests failing",
            "regression",
            "failing build",
            "test failures",
        ],
    )
    pass_now = (
        _has_any(
            t,
            [
                "0 failures",
                "zero failures",
                "0 errors",
                "zero errors",
                "all tests passing",
                "tests passing",
                "all-green",
                "all green",
            ],
        )
        and not explicit_fail
    )

    responsible = None
    for role in ["DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian"]:
        if role.lower() in t:
            responsible = role
            break

    if not pass_now and responsible is None:
        responsible = "TestGuardian"

    return {"pass": pass_now, "responsible": responsible}


def _parse_final_payload(payload: str) -> Dict[str, bool]:
    t = payload.lower()
    build_ok = _has_any(
        t,
        [
            "build exits code 0",
            "build succeeded",
            "build success",
            "build ok",
        ],
    )
    tests_ok = _has_any(
        t,
        [
            "0 failures",
            "zero failures",
            "tests passing",
            "all tests passing",
        ],
    )
    warnings_zero = _has_any(
        t,
        [
            "zero react deprecation warnings",
            "no react deprecation warnings",
            "zero warnings",
            "no deprecation warnings",
        ],
    )
    return {"build_ok": build_ok, "tests_ok": tests_ok, "warnings_zero": warnings_zero}
