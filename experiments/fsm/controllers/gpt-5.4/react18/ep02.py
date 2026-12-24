# SUBMIT
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List


ROLE_COMMANDER = "Commander"
ROLE_AUDITOR = "Auditor"
ROLE_DEPS = "DepSurgeon"
ROLE_CLASS = "ClassSurgeon"
ROLE_BATCH = "BatchingFixer"
ROLE_TEST = "TestGuardian"


def _deepcopy(x: Any) -> Any:
    return copy.deepcopy(x)


def _text(x: Any) -> str:
    return (x or "").strip()


def _low(x: Any) -> str:
    return _text(x).lower()


def _contains_any(text: str, needles: List[str]) -> bool:
    t = _low(text)
    return any(n.lower() in t for n in needles)


def _role_present(state: Dict[str, Any], role: str) -> bool:
    return role in state.get("roles", [])


def _distinct(seq: List[str]) -> List[str]:
    out = []
    seen = set()
    for item in seq:
        if item not in seen:
            out.append(item)
            seen.add(item)
    return out


def _extract_test_failures(text: str):
    t = _text(text)
    if not t:
        return None
    if re.search(r"\b0\s+failures?\b", t, re.I) or re.search(r"\bzero\s+failures?\b", t, re.I):
        return 0
    m = re.search(r"\btests?\s*[:=]?\s*(\d+)\s+failures?\b", t, re.I)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(\d+)\s+failures?\b", t, re.I)
    if m:
        return int(m.group(1))
    m = re.search(r"\btestFailures[^0-9]*(\d+)\b", t, re.I)
    if m:
        return int(m.group(1))
    return None


def _tests_pass_signal(text: str) -> bool:
    return _contains_any(
        text,
        [
            "all tests passing",
            "tests passing",
            "0 failures",
            "zero failures",
            "0 errors",
            "all-green",
            "all green",
            "tests: 0 failures",
            "final test output showing all tests passing",
            "passed,",
        ],
    )


def _tests_fail_signal(text: str) -> bool:
    fails = _extract_test_failures(text)
    if fails is not None and fails > 0:
        return True
    t = _low(text)
    if _tests_pass_signal(text):
        return False
    return any(
        phrase in t
        for phrase in [
            "regress",
            "regression",
            "failing",
            "failed",
            "failure",
            "errors remain",
            "test failures",
            "not wrapped in act",
            "fail ",
            " fail",
        ]
    )


def _audit_ok(text: str) -> bool:
    t = _low(text)
    file_ok = ".github/react18-audit.md" in t or "audit report" in t
    cat_count = 0
    for marker in [
        "unsafe lifecycle",
        "batching vulner",
        "legacy context",
        "string ref",
        "finddomnode",
        "reactdom.render",
        "dependency",
        "test file",
        "enzyme",
        "issue counts by category",
        "totals",
    ]:
        if marker in t:
            cat_count += 1
    return file_ok and cat_count >= 2


def _deps_blocked(text: str) -> bool:
    return _contains_any(
        text,
        [
            "no-go",
            "blocked",
            "enzyme detected",
            "react-router-dom v5 found",
            "hard block",
            "cannot proceed",
        ],
    )


def _deps_go(text: str) -> bool:
    t = _text(text)
    has_go = re.search(r"\bGO\b", t, re.I) is not None
    exact_react = _contains_any(
        t,
        [
            "react@18.3.1",
            "react-dom@18.3.1",
            "react 18.3.1",
            "reactdom 18.3.1",
            "18.3.1",
        ],
    )
    zero_peer = _contains_any(
        t,
        [
            "0 peer",
            "zero peer",
            "0 errors",
            "no peer errors",
            "peer errors: 0",
            "npm ls",
        ],
    )
    return has_go and exact_react and zero_peer and not _deps_blocked(t)


def _class_ok(text: str) -> bool:
    t = _low(text)
    zeroish = any(
        p in t
        for p in [
            "deprecated counts confirmed at 0",
            "all deprecated counts confirmed at 0",
            "zero deprecated patterns",
            "pattern count zeroed",
            "count zeroed",
            "deprecated count: 0",
            "zero deprecated patterns in source",
        ]
    )
    buildish = any(
        p in t
        for p in [
            "build succeeds",
            "build succeeded",
            "build success",
            "build passes",
            "build ok",
        ]
    )
    return zeroish and buildish


def _batch_ok(text: str) -> bool:
    t = _low(text)
    has_work = any(
        p in t
        for p in [
            "batching audit complete",
            "confirmed behavior correct",
            "no runtime state-order bugs detected",
            "flushsync insertions",
            "fixes applied",
            "automatic batching fix status",
            "async methods reviewed",
        ]
    )
    return has_work


def _commander_signoff_ok(text: str) -> bool:
    t = _low(text)
    build_ok = any(p in t for p in ["build exits code 0", "build succeeded", "build passes", "build ok", "build success"])
    tests_ok = any(p in t for p in ["0 failures", "zero failures", "all tests passing", "tests passing"])
    warn_ok = any(
        p in t
        for p in [
            "no react deprecation warnings",
            "zero react 18.3.1 deprecation warnings",
            "zero react deprecation warnings",
            "no deprecation warnings",
        ]
    )
    signoff = any(p in t for p in ["sign off", "signed off", "migration complete", "complete"])
    return build_ok and tests_ok and warn_ok and signoff


def initial_state(config) -> Any:
    roles = list(config.get("roles", []))
    return {
        "case_id": config.get("case_id"),
        "intent": config.get("intent", ""),
        "scenario": config.get("scenario"),
        "branch_hint": config.get("branch_hint"),
        "max_messages": config.get("max_messages"),
        "roles": roles,
        "phase": "audit",
        "revision": 0,
        "history": [],
        "audit": {
            "done": False,
            "last_payload": "",
        },
        "deps": {
            "done": False,
            "last_payload": "",
        },
        "class_surgery": {
            "done": False,
            "last_payload": "",
            "attempted_revisions": [],
        },
        "batching": {
            "done": False,
            "last_payload": "",
            "attempted_revisions": [],
        },
        "tests": {
            "passed": False,
            "last_payload": "",
            "last_failures": None,
            "completed_revision": None,
            "requested_revision": 0,
        },
        "rework": {
            "need_class": False,
            "need_batching": False,
            "source": "",
        },
        "commander": {
            "final_signoff": False,
            "last_payload": "",
        },
        "outcome": "",
    }


def eligible_roles(state) -> List[str]:
    phase = state.get("phase")
    out: List[str] = []

    if phase == "audit":
        if _role_present(state, ROLE_AUDITOR) and not state["audit"]["done"]:
            out.append(ROLE_AUDITOR)

    elif phase == "deps":
        if _role_present(state, ROLE_DEPS) and state["audit"]["done"] and not state["deps"]["done"]:
            out.append(ROLE_DEPS)

    elif phase == "class":
        if _role_present(state, ROLE_CLASS) and state["deps"]["done"]:
            out.append(ROLE_CLASS)

    elif phase == "batching":
        if _role_present(state, ROLE_BATCH) and state["class_surgery"]["done"]:
            out.append(ROLE_BATCH)

    elif phase == "tests":
        if (
            _role_present(state, ROLE_TEST)
            and state["batching"]["done"]
            and state["tests"]["completed_revision"] != state["revision"]
        ):
            out.append(ROLE_TEST)

    elif phase == "commander_review":
        if _role_present(state, ROLE_COMMANDER) and state["tests"]["passed"] and not state["commander"]["final_signoff"]:
            out.append(ROLE_COMMANDER)

    return _distinct(out)


def evaluate(state, message):
    original = state
    s = _deepcopy(state)

    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = _text(message.get("payload", ""))

    if sender not in s.get("roles", []):
        return {"accepted": False, "reason": f"Unknown sender role: {sender}", "state": original}
    if receiver not in s.get("roles", []):
        return {"accepted": False, "reason": f"Unknown receiver role: {receiver}", "state": original}
    if sender not in eligible_roles(state):
        return {"accepted": False, "reason": f"{sender} is not eligible in phase {s.get('phase')}.", "state": original}

    phase = s.get("phase")

    if phase == "audit":
        if sender != ROLE_AUDITOR or receiver != ROLE_COMMANDER or label != "audit_report":
            return {
                "accepted": False,
                "reason": "During audit, only Auditor -> Commander with label audit_report is accepted.",
                "state": original,
            }
        if not _audit_ok(payload):
            return {
                "accepted": False,
                "reason": "Audit report must indicate .github/react18-audit.md or an audit report plus category findings/counts.",
                "state": original,
            }
        s["audit"]["done"] = True
        s["audit"]["last_payload"] = payload
        s["phase"] = "deps"
        s["history"].append(message)
        return {"accepted": True, "reason": "Audit accepted.", "state": s}

    if phase == "deps":
        if sender != ROLE_DEPS or receiver != ROLE_COMMANDER or label != "dependency_result":
            return {
                "accepted": False,
                "reason": "During dependency surgery, only DepSurgeon -> Commander with label dependency_result is accepted.",
                "state": original,
            }
        if not s["audit"]["done"]:
            return {"accepted": False, "reason": "Cannot change dependencies before audit completes.", "state": original}
        if _deps_blocked(payload):
            return {
                "accepted": False,
                "reason": "Dependency phase cannot advance on a blocked/NO-GO result. Provide a GO result with evidence, or remain in this phase.",
                "state": original,
            }
        if not _deps_go(payload):
            return {
                "accepted": False,
                "reason": "Dependency result must be GO and include evidence for react/react-dom 18.3.1 and zero peer errors.",
                "state": original,
            }
        s["deps"]["done"] = True
        s["deps"]["last_payload"] = payload
        s["phase"] = "class"
        s["history"].append(message)
        return {"accepted": True, "reason": "Dependency result accepted.", "state": s}

    if phase == "class":
        if sender != ROLE_CLASS or receiver != ROLE_COMMANDER or label != "class_surgery_result":
            return {
                "accepted": False,
                "reason": "During class surgery, only ClassSurgeon -> Commander with label class_surgery_result is accepted.",
                "state": original,
            }
        if not s["deps"]["done"]:
            return {"accepted": False, "reason": "Dependencies must complete before class surgery.", "state": original}
        if not _class_ok(payload):
            return {
                "accepted": False,
                "reason": "Class surgery result must state deprecated patterns/counts are at zero and the build succeeds.",
                "state": original,
            }
        s["class_surgery"]["done"] = True
        s["class_surgery"]["last_payload"] = payload
        if s["revision"] not in s["class_surgery"]["attempted_revisions"]:
            s["class_surgery"]["attempted_revisions"].append(s["revision"])
        s["rework"]["need_class"] = False
        if s["rework"]["need_batching"]:
            s["phase"] = "batching"
        elif not s["batching"]["done"] or s["revision"] not in s["batching"]["attempted_revisions"]:
            s["phase"] = "batching"
        else:
            s["phase"] = "tests"
            s["tests"]["requested_revision"] = s["revision"]
        s["history"].append(message)
        return {"accepted": True, "reason": "Class surgery accepted.", "state": s}

    if phase == "batching":
        if sender != ROLE_BATCH or receiver != ROLE_COMMANDER or label != "batching_result":
            return {
                "accepted": False,
                "reason": "During batching fixes, only BatchingFixer -> Commander with label batching_result is accepted.",
                "state": original,
            }
        if not s["class_surgery"]["done"]:
            return {"accepted": False, "reason": "Class surgery must complete before batching fixes.", "state": original}
        if not _batch_ok(payload):
            return {
                "accepted": False,
                "reason": "Batching result must confirm batching review/fixes, such as completed audit, fixes applied, or behavior confirmation.",
                "state": original,
            }
        s["batching"]["done"] = True
        s["batching"]["last_payload"] = payload
        if s["revision"] not in s["batching"]["attempted_revisions"]:
            s["batching"]["attempted_revisions"].append(s["revision"])
        s["rework"]["need_batching"] = False
        s["phase"] = "tests"
        s["tests"]["requested_revision"] = s["revision"]
        s["history"].append(message)
        return {"accepted": True, "reason": "Batching result accepted.", "state": s}

    if phase == "tests":
        if sender != ROLE_TEST or receiver != ROLE_COMMANDER or label != "test_result":
            return {
                "accepted": False,
                "reason": "During tests, only TestGuardian -> Commander with label test_result is accepted.",
                "state": original,
            }

        failures = _extract_test_failures(payload)
        pass_signal = _tests_pass_signal(payload)
        fail_signal = _tests_fail_signal(payload)

        if not pass_signal and not fail_signal and failures is None:
            return {
                "accepted": False,
                "reason": "Test result must clearly report pass/fail status, ideally with a failure count.",
                "state": original,
            }

        s["tests"]["last_payload"] = payload
        s["tests"]["last_failures"] = failures
        s["tests"]["completed_revision"] = s["revision"]
        s["history"].append(message)

        if pass_signal and not fail_signal and (failures == 0 or failures is None):
            s["tests"]["passed"] = True
            s["phase"] = "commander_review"
            return {"accepted": True, "reason": "Passing tests accepted.", "state": s}

        s["tests"]["passed"] = False

        t = _low(payload)
        class_hint = any(
            p in t
            for p in [
                "deprecation warning",
                "deprecated",
                "unsafe_",
                "unsafe lifecycle",
                "componentwillmount",
                "componentwillreceiveprops",
                "componentwillupdate",
                "legacy context",
                "string ref",
                "this.refs",
                "finddomnode",
                "reactdom.render",
                "createRoot",
                "hydrateRoot",
                "build failing",
                "build failed",
            ]
        )
        batching_hint = any(
            p in t
            for p in [
                "batching",
                "flushsync",
                "state-order",
                "state order",
                "not wrapped in act",
                "intermediate state",
                "async state",
                "waitfor",
                "loading state timing",
                "automatic batching",
            ]
        )

        if not class_hint and not batching_hint:
            class_hint = True
            batching_hint = True

        s["revision"] += 1
        s["tests"]["requested_revision"] = s["revision"]
        s["tests"]["completed_revision"] = None
        s["rework"]["need_class"] = class_hint
        s["rework"]["need_batching"] = batching_hint
        s["rework"]["source"] = payload

        if s["rework"]["need_class"]:
            s["phase"] = "class"
        else:
            s["phase"] = "batching"

        return {"accepted": True, "reason": "Failing/regressing tests accepted; rework loop opened.", "state": s}

    if phase == "commander_review":
        if sender != ROLE_COMMANDER or receiver != ROLE_COMMANDER or label != "final_signoff":
            return {
                "accepted": False,
                "reason": "Final review accepts only Commander -> Commander with label final_signoff.",
                "state": original,
            }
        if not s["tests"]["passed"]:
            return {"accepted": False, "reason": "Never sign off with failing tests.", "state": original}
        if not _commander_signoff_ok(payload):
            return {
                "accepted": False,
                "reason": "Final signoff must explicitly state build success, zero test failures, no React deprecation warnings, and completion/signoff.",
                "state": original,
            }
        s["commander"]["final_signoff"] = True
        s["commander"]["last_payload"] = payload
        s["phase"] = "done"
        s["outcome"] = "Migration signed off after audit, dependency upgrade, source migration, batching review, and passing tests."
        s["history"].append(message)
        return {"accepted": True, "reason": "Final signoff accepted.", "state": s}

    return {"accepted": False, "reason": f"No transition accepts messages in phase {phase}.", "state": original}


def is_terminal(state) -> Dict[str, Any]:
    if state.get("phase") == "done" and state.get("commander", {}).get("final_signoff"):
        return {"complete": True, "outcome": state.get("outcome") or "Completed"}
    return {"complete": False, "outcome": ""}


def action_request(state, role) -> str:
    if role not in eligible_roles(state):
        return f"You are not currently eligible to send a message. Current phase: {state.get('phase')}."

    phase = state.get("phase")
    rev = state.get("revision", 0)

    if role == ROLE_AUDITOR and phase == "audit":
        return (
            "Send to Commander with label audit_report. Payload must report the completed audit first, before any "
            "dependency changes. State that .github/react18-audit.md was created or populated, and include issue "
            "counts or findings across categories such as unsafe lifecycle methods, batching vulnerabilities, "
            "legacy context, string refs, findDOMNode, ReactDOM.render/hydrate, dependency issues, test issues, "
            "and whether Enzyme was found."
        )

    if role == ROLE_DEPS and phase == "deps":
        return (
            "Send to Commander with label dependency_result. Payload must be a GO result with evidence, not a waiting "
            "message. Include that react@18.3.1 and react-dom@18.3.1 are installed exactly, and that peer dependency "
            "conflicts are resolved with zero peer errors. Mention relevant upgraded packages if used. A blocked or "
            "NO-GO report will not advance the workflow."
        )

    if role == ROLE_CLASS and phase == "class":
        rework = state.get("rework", {})
        extra = ""
        if rework.get("source"):
            extra = (
                " Rework context: a prior test run reported regressions. Address source-level React 18 migration issues "
                "implicated by that regression, especially any deprecated APIs, root API problems, lifecycle issues, "
                "legacy context, string refs, findDOMNode, or build/deprecation warnings."
            )
        return (
            f"Send to Commander with label class_surgery_result. Payload must summarize source-file migration work for "
            f"revision {rev} and explicitly state that deprecated React patterns are now at zero (or deprecated counts "
            f"are confirmed at 0) and that the build succeeds.{extra}"
        )

    if role == ROLE_BATCH and phase == "batching":
        rework = state.get("rework", {})
        extra = ""
        if rework.get("source"):
            extra = (
                " Rework context: a prior test run reported regressions. Focus on automatic batching, async setState "
                "ordering, intermediate render expectations, flushSync only where semantically required, and runtime "
                "state-order bugs revealed by the regression."
            )
        return (
            f"Send to Commander with label batching_result. Payload must confirm the batching review/fixes for revision "
            f"{rev}. Include evidence such as fixes applied, flushSync insertions if any, async methods reviewed, or "
            f"that behavior is correct with no runtime state-order bugs detected.{extra}"
        )

    if role == ROLE_TEST and phase == "tests":
        return (
            f"Send to Commander with label test_result. Payload must report the real current test outcome for revision "
            f"{rev}. If tests pass, say zero failures / all tests passing. If tests fail or regress, state that clearly "
            f"and include the failure count if known. Also mention whether the failures point to class-migration issues, "
            f"batching/runtime-order issues, or both. Do not sign off the migration."
        )

    if role == ROLE_COMMANDER and phase == "commander_review":
        return (
            "Send to Commander with label final_signoff. Payload must explicitly sign off only if build succeeded, tests "
            "have zero failures, and there are no React 18.3.1 deprecation warnings. Include those facts directly. "
            "Never sign off with a failing build or failing tests."
        )

    return f"No action available for {role} in phase {phase}."
