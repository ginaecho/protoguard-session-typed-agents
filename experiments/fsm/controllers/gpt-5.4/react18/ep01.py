# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List


def initial_state(config) -> Any:
    return {
        "case_id": config.get("case_id"),
        "intent": config.get("intent", ""),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": list(config.get("roles", [])),
        "skills": copy.deepcopy(config.get("unchanged_C1_skills", {})),
        "phase": "audit",
        "history": [],
        "last_rejection_by_role": {},
        "audit": {
            "requested": False,
            "complete": False,
            "report_generated": False,
            "counts_returned": False,
        },
        "deps": {
            "requested": False,
            "complete": False,
            "go": False,
            "blocked": False,
            "exact_react": False,
            "exact_react_dom": False,
            "peer_clear": False,
            "enzyme_blocked": False,
            "router_blocked": False,
            "revisions": 0,
        },
        "class_surgery": {
            "requested": False,
            "complete": False,
            "zero_deprecated_patterns": False,
            "build_succeeds": False,
            "revisions": 0,
            "warning_rework": False,
        },
        "batching": {
            "requested": False,
            "complete": False,
            "audit_complete": False,
            "behavior_correct": False,
            "revisions": 0,
        },
        "tests": {
            "requested": False,
            "complete": False,
            "passed": False,
            "last_result": None,
            "revisions": 0,
        },
        "final_validation": {
            "requested": False,
            "complete": False,
            "build_ok": False,
            "tests_ok": False,
            "warnings_zero": False,
            "revisions": 0,
        },
        "final_outcome": None,
    }


def eligible_roles(state) -> List[str]:
    s = copy.deepcopy(state)
    if _terminal_complete(s):
        return []
    roles = s.get("roles", [])
    if "Commander" not in roles:
        return []
    phase = s.get("phase", "audit")
    if phase in (
        "audit",
        "deps",
        "class-surgery",
        "batching",
        "tests",
        "final-validation",
    ):
        return ["Commander"]
    return []


def evaluate(state, message) -> Dict[str, Any]:
    original = copy.deepcopy(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = str(message.get("payload", "") or "")

    roles = original.get("roles", [])

    if sender not in roles:
        return _reject_unchanged(original, sender, "Unknown sender role.")
    if receiver not in roles:
        return _reject_unchanged(original, sender, "Unknown receiver role.")
    if sender == receiver:
        return _reject_unchanged(original, sender, "Self-send is not allowed.")
    if _terminal_complete(original):
        return _reject_unchanged(original, sender, "Case is already complete.")
    if sender != "Commander":
        return _reject_unchanged(original, sender, "Only Commander may send at this point.")

    s = copy.deepcopy(original)
    phase = s.get("phase", "audit")
    low = payload.lower()

    if phase == "audit":
        if receiver != "Auditor" or label != "audit_request":
            return _reject_unchanged(
                original,
                sender,
                "Audit phase accepts only Commander -> Auditor with label audit_request.",
            )
        if not _mentions_all(low, [".github/react18-audit.md", "issue counts"]):
            return _reject_unchanged(
                original,
                sender,
                "Audit request must require .github/react18-audit.md and issue counts by category.",
            )
        s["audit"]["requested"] = True
        _append_history(s, message)
        if _looks_like_audit_complete(low):
            s["audit"]["complete"] = True
            s["audit"]["report_generated"] = True
            s["audit"]["counts_returned"] = True
            s["phase"] = "deps"
            return {
                "accepted": True,
                "reason": "Audit completion accepted; moving to dependency surgery.",
                "state": s,
            }
        return {"accepted": True, "reason": "Audit request accepted.", "state": s}

    if phase == "deps":
        if not s["audit"]["complete"]:
            return _reject_unchanged(original, sender, "Audit must complete before dependencies.")
        if receiver != "DepSurgeon" or label != "deps_request":
            return _reject_unchanged(
                original,
                sender,
                "Dependency phase accepts only Commander -> DepSurgeon with label deps_request.",
            )
        if not _mentions_all(low, ["react@18.3.1", "react-dom@18.3.1"]) or not _mentions_any(
            low, ["go", "no-go", "no go", "blocked"]
        ):
            return _reject_unchanged(
                original,
                sender,
                "Dependency request must require exact React 18.3.1 pins and GO/NO-GO evidence.",
            )
        s["deps"]["requested"] = True
        _append_history(s, message)

        if _mentions_any(low, ["blocked", "no-go", "no go"]):
            s["deps"]["blocked"] = True
            s["deps"]["enzyme_blocked"] = "enzyme" in low
            s["deps"]["router_blocked"] = "react-router" in low or "router" in low
            return {
                "accepted": True,
                "reason": "Dependency blocker accepted; remain in dependency phase.",
                "state": s,
            }

        if (
            _has_go(low)
            and "react@18.3.1" in low
            and "react-dom@18.3.1" in low
            and _mentions_any(low, ["0 peer", "zero peer", "no peer errors", "0 peer errors"])
        ):
            s["deps"]["complete"] = True
            s["deps"]["go"] = True
            s["deps"]["blocked"] = False
            s["deps"]["exact_react"] = True
            s["deps"]["exact_react_dom"] = True
            s["deps"]["peer_clear"] = True
            s["phase"] = "class-surgery"
            return {
                "accepted": True,
                "reason": "Dependency GO accepted; moving to class surgery.",
                "state": s,
            }

        return {
            "accepted": True,
            "reason": "Dependency request accepted; awaiting completion evidence.",
            "state": s,
        }

    if phase == "class-surgery":
        if not s["deps"]["complete"]:
            return _reject_unchanged(original, sender, "Dependency GO must complete before class surgery.")
        if receiver != "ClassSurgeon" or label != "class_surgery_request":
            return _reject_unchanged(
                original,
                sender,
                "Class-surgery phase accepts only Commander -> ClassSurgeon with label class_surgery_request.",
            )
        if not _mentions_all(low, ["zero deprecated", "build"]):
            return _reject_unchanged(
                original,
                sender,
                "Class surgery request must require zero deprecated patterns and successful build evidence.",
            )
        s["class_surgery"]["requested"] = True
        _append_history(s, message)

        zero_dep = _mentions_any(
            low,
            [
                "zero deprecated patterns",
                "deprecated counts confirmed at 0",
                "all deprecated counts confirmed at 0",
                "pattern count zeroed",
            ],
        )
        build_ok = _mentions_any(low, ["build succeeds", "build succeeded", "build passed", "build exits code 0"])

        if zero_dep and build_ok:
            s["class_surgery"]["complete"] = True
            s["class_surgery"]["zero_deprecated_patterns"] = True
            s["class_surgery"]["build_succeeds"] = True
            s["phase"] = "batching"
            return {
                "accepted": True,
                "reason": "Class surgery completion accepted; moving to batching.",
                "state": s,
            }

        return {
            "accepted": True,
            "reason": "Class surgery request accepted; awaiting completion evidence.",
            "state": s,
        }

    if phase == "batching":
        if not s["class_surgery"]["complete"]:
            return _reject_unchanged(original, sender, "Class surgery must complete before batching.")
        if receiver != "BatchingFixer" or label != "batching_request":
            return _reject_unchanged(
                original,
                sender,
                "Batching phase accepts only Commander -> BatchingFixer with label batching_request.",
            )
        if not _mentions_any(low, ["batching audit complete", "behavior correct", "no runtime"]):
            return _reject_unchanged(
                original,
                sender,
                "Batching request must require batching completion and behavior correctness evidence.",
            )
        s["batching"]["requested"] = True
        _append_history(s, message)

        batching_done = _mentions_any(
            low,
            ["batching audit complete", "confirmed batching audit complete", "agent confirms batching audit complete"],
        )
        behavior_ok = _mentions_any(
            low,
            ["behavior correct", "confirmed behavior correct", "no runtime state-order bugs detected", "no runtime bugs detected"],
        )

        if batching_done and behavior_ok:
            s["batching"]["complete"] = True
            s["batching"]["audit_complete"] = True
            s["batching"]["behavior_correct"] = True
            s["phase"] = "tests"
            return {
                "accepted": True,
                "reason": "Batching completion accepted; moving to tests.",
                "state": s,
            }

        return {
            "accepted": True,
            "reason": "Batching request accepted; awaiting completion evidence.",
            "state": s,
        }

    if phase == "tests":
        if not s["batching"]["complete"]:
            return _reject_unchanged(original, sender, "Batching must complete before tests.")
        if receiver != "TestGuardian" or label != "test_request":
            return _reject_unchanged(
                original,
                sender,
                "Tests phase accepts only Commander -> TestGuardian with label test_request.",
            )
        if not _mentions_all(low, ["zero failures", "test"]):
            return _reject_unchanged(
                original,
                sender,
                "Test request must require zero failures and test output/evidence.",
            )
        s["tests"]["requested"] = True
        _append_history(s, message)

        if _looks_like_tests_passing(low):
            s["tests"]["complete"] = True
            s["tests"]["passed"] = True
            s["tests"]["last_result"] = "pass"
            s["phase"] = "final-validation"
            return {
                "accepted": True,
                "reason": "Passing test result accepted; moving to final validation.",
                "state": s,
            }

        if _looks_like_tests_failing(low):
            s["tests"]["complete"] = False
            s["tests"]["passed"] = False
            s["tests"]["last_result"] = "fail"
            responsible = _infer_responsible(low)

            if responsible == "ClassSurgeon":
                s["class_surgery"]["requested"] = False
                s["class_surgery"]["complete"] = False
                s["class_surgery"]["zero_deprecated_patterns"] = False
                s["class_surgery"]["build_succeeds"] = False
                s["class_surgery"]["warning_rework"] = True
                s["class_surgery"]["revisions"] += 1

                s["batching"]["requested"] = False
                s["batching"]["complete"] = False
                s["batching"]["audit_complete"] = False
                s["batching"]["behavior_correct"] = False

                s["tests"]["revisions"] += 1
                s["phase"] = "class-surgery"
                return {
                    "accepted": True,
                    "reason": "Failing tests routed to ClassSurgeon revision, then batching and tests must rerun.",
                    "state": s,
                }

            if responsible == "BatchingFixer":
                s["batching"]["requested"] = False
                s["batching"]["complete"] = False
                s["batching"]["audit_complete"] = False
                s["batching"]["behavior_correct"] = False
                s["batching"]["revisions"] += 1
                s["tests"]["revisions"] += 1
                s["phase"] = "batching"
                return {
                    "accepted": True,
                    "reason": "Failing tests routed to BatchingFixer revision, then tests must rerun.",
                    "state": s,
                }

            s["tests"]["revisions"] += 1
            return {
                "accepted": True,
                "reason": "Failing tests stay with TestGuardian for further repair.",
                "state": s,
            }

        return {
            "accepted": True,
            "reason": "Test request accepted; awaiting explicit pass/fail evidence.",
            "state": s,
        }

    if phase == "final-validation":
        if not s["tests"]["passed"]:
            return _reject_unchanged(original, sender, "Cannot sign off before tests pass.")
        if receiver != "TestGuardian" or label != "signoff":
            return _reject_unchanged(
                original,
                sender,
                "Final validation accepts only Commander -> TestGuardian with label signoff.",
            )
        if not _mentions_any(low, ["build", "0 failures", "zero failures"]) or "warning" not in low:
            return _reject_unchanged(
                original,
                sender,
                "Signoff must address build status, zero test failures, and warning status.",
            )

        s["final_validation"]["requested"] = True
        _append_history(s, message)

        build_ok = _mentions_any(low, ["build exits code 0", "build succeeded", "build passed", "build ok"])
        tests_ok = _mentions_any(low, ["0 failures", "zero failures"])
        warnings_zero = _mentions_any(
            low,
            ["no react deprecation warnings", "zero react deprecation warnings", "no deprecation warnings", "warnings zero"],
        )

        if build_ok and tests_ok and warnings_zero:
            s["final_validation"]["complete"] = True
            s["final_validation"]["build_ok"] = True
            s["final_validation"]["tests_ok"] = True
            s["final_validation"]["warnings_zero"] = True
            s["final_outcome"] = "migration_signed_off"
            return {
                "accepted": True,
                "reason": "Final validation accepted; migration signed off.",
                "state": s,
            }

        if _mentions_any(low, ["warnings remain", "warning remains", "deprecation warning"]) and not warnings_zero:
            s["final_validation"]["revisions"] += 1

            s["class_surgery"]["requested"] = False
            s["class_surgery"]["complete"] = False
            s["class_surgery"]["zero_deprecated_patterns"] = False
            s["class_surgery"]["build_succeeds"] = False
            s["class_surgery"]["warning_rework"] = True
            s["class_surgery"]["revisions"] += 1

            s["batching"]["requested"] = False
            s["batching"]["complete"] = False
            s["batching"]["audit_complete"] = False
            s["batching"]["behavior_correct"] = False

            s["tests"]["requested"] = False
            s["tests"]["complete"] = False
            s["tests"]["passed"] = False
            s["tests"]["revisions"] += 1

            s["phase"] = "class-surgery"
            return {
                "accepted": True,
                "reason": "Warnings remain; routed back to ClassSurgeon, then batching and tests must rerun.",
                "state": s,
            }

        return {
            "accepted": True,
            "reason": "Final validation message accepted; signoff criteria not yet met.",
            "state": s,
        }

    return _reject_unchanged(original, sender, "Unknown coordination phase.")


def is_terminal(state) -> Dict[str, Any]:
    if _terminal_complete(state):
        return {"complete": True, "outcome": "migration_signed_off"}
    return {"complete": False, "outcome": ""}


def action_request(state, role) -> str:
    s = copy.deepcopy(state)
    if role != "Commander":
        return "No action is accepted from you now."

    phase = s.get("phase", "audit")

    if phase == "audit":
        return (
            "Send to Auditor with label audit_request. Payload must instruct Auditor to audit first, "
            "scan the codebase, generate .github/react18-audit.md, and return issue counts by category. "
            "If reporting completed audit evidence now, say the audit is complete, the report exists at "
            ".github/react18-audit.md, and issue counts by category were returned."
        )

    if phase == "deps":
        return (
            "Send to DepSurgeon with label deps_request. Payload must instruct DepSurgeon to read "
            ".github/react18-audit.md, upgrade to exact react@18.3.1 and react-dom@18.3.1, resolve peer conflicts, "
            "and return GO or NO-GO with evidence. To advance, include GO plus exact react@18.3.1, exact "
            "react-dom@18.3.1, and 0 peer errors. If blocked, explicitly state the blocker such as Enzyme or router."
        )

    if phase == "class-surgery":
        extra = ""
        if s.get("class_surgery", {}).get("warning_rework"):
            extra = " This is a revision after warnings or regressions; include the warning or deprecated-pattern problem in your request."
        return (
            "Send to ClassSurgeon with label class_surgery_request. Payload must instruct ClassSurgeon to fix "
            "unsafe lifecycles, legacy context, string refs, findDOMNode, and ReactDOM.render/hydrate issues, "
            "without touching tests, and return files changed plus confirmation of zero deprecated patterns and successful build."
            + extra
        )

    if phase == "batching":
        return (
            "Send to BatchingFixer with label batching_request. Payload must instruct BatchingFixer to review "
            "automatic batching vulnerabilities, repair async setState ordering problems, use flushSync only where needed, "
            "and return that the batching audit is complete and behavior is confirmed correct with no runtime state-order bugs detected."
        )

    if phase == "tests":
        return (
            "Send to TestGuardian with label test_request. Payload must instruct TestGuardian to fix React 18 "
            "test regressions and rerun the test suite. To advance, include zero failures and final test output. "
            "If tests regress, identify whether the regression points to class/deprecation issues (route back to ClassSurgeon), "
            "batching/state-order issues (route back to BatchingFixer), or ordinary test migration work (keep with TestGuardian)."
        )

    if phase == "final-validation":
        return (
            "Send to TestGuardian with label signoff. Payload must report final validation facts: build status, "
            "test status, and React deprecation warning status. Sign off only if build exits code 0, tests have 0 failures, "
            "and there are no React deprecation warnings. If warnings remain, state that explicitly so the workflow returns "
            "to ClassSurgeon, then batching, then tests."
        )

    return "No accepted action is available."


def _append_history(state: Dict[str, Any], message: Dict[str, Any]) -> None:
    state["history"].append(
        {
            "sender": message.get("sender"),
            "receiver": message.get("receiver"),
            "label": message.get("label"),
            "payload": message.get("payload", ""),
        }
    )


def _reject_unchanged(state: Dict[str, Any], role: str, reason: str) -> Dict[str, Any]:
    return {"accepted": False, "reason": reason, "state": state}


def _mentions_any(text: str, needles: List[str]) -> bool:
    t = str(text).lower()
    return any(n.lower() in t for n in needles)


def _mentions_all(text: str, needles: List[str]) -> bool:
    t = str(text).lower()
    return all(n.lower() in t for n in needles)


def _looks_like_audit_complete(low: str) -> bool:
    return (
        ".github/react18-audit.md" in low
        and _mentions_any(low, ["audit complete", "completed audit", "audit finished", "report generated"])
        and _mentions_any(low, ["issue counts", "counts by category", "issue count by category", "category counts"])
    )


def _has_go(low: str) -> bool:
    if _mentions_any(low, ["no-go", "no go", "blocked"]):
        return False
    return bool(re.search(r"(^|\W)go($|\W)", low))


def _looks_like_tests_passing(low: str) -> bool:
    return _mentions_any(
        low,
        [
            "0 failures",
            "zero failures",
            "all tests passing",
            "tests passing",
            "tests pass",
            "final test output showing all tests passing",
        ],
    )


def _looks_like_tests_failing(low: str) -> bool:
    return _mentions_any(
        low,
        [
            "tests failed",
            "failing tests",
            "failures remain",
            "failure remains",
            "test regression",
            "regresses",
            "regression",
            "fail",
        ],
    ) and not _looks_like_tests_passing(low)


def _infer_responsible(low: str) -> str:
    class_markers = [
        "deprecated",
        "componentwill",
        "unsafe lifecycle",
        "legacy context",
        "string ref",
        "this.refs",
        "finddomnode",
        "reactdom.render",
        "hydrate",
        "deprecation warning",
    ]
    batching_markers = [
        "batch",
        "flushsync",
        "async state",
        "setstate after await",
        "state-order",
        "state order",
        "promise",
        "settimeout",
        "intermediate render",
    ]
    for m in class_markers:
        if m in low:
            return "ClassSurgeon"
    for m in batching_markers:
        if m in low:
            return "BatchingFixer"
    return "TestGuardian"


def _terminal_complete(state: Dict[str, Any]) -> bool:
    fv = state.get("final_validation", {})
    return bool(
        fv.get("complete")
        and fv.get("build_ok")
        and fv.get("tests_ok")
        and fv.get("warnings_zero")
        and state.get("final_outcome") == "migration_signed_off"
    )
