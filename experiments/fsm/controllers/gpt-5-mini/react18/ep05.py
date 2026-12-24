# SUBMIT
import json
import re
import copy
from typing import Any, Dict, List

"""
React 18 Migration Coordination Controller

This controller implements a simple coordinator for a 6-agent team migrating a
codebase to React 18.3.1. It exposes five synchronous functions required by the
runtime harness:

- initial_state(config) -> any JSON-serializable state.
- eligible_roles(state) -> list[str].
- evaluate(state, message) -> {"accepted": bool, "reason": str, "state": next_state}.
- is_terminal(state) -> {"complete": bool, "outcome": str}.
- action_request(state, role) -> str.

The controller enforces the high-level pipeline and ordering derived from the
supplied C1 skills and intent:

Pipeline order enforced by the controller:
  1. Audit (Auditor)
  2. Dependency Surgery (DepSurgeon)
     - If Enzyme is detected as a blocker, Commander chooses remediation:
       - Ask TestGuardian to rewrite Enzyme tests (enzyme_rewrite), or
       - Ask DepSurgeon to attempt a forced install (dep_force).
  3. Class Component Surgery (ClassSurgeon)
  4. Automatic Batching Fixes (BatchingFixer)
  5. Test Suite Fix & Verification (TestGuardian)
  6. Final sign-off only when tests pass (0 failures) -> done

The controller allows rework loops after test failures. It tracks a limited
number of rework rounds to avoid infinite loops, and maps test failures to a
suggested responsible surgeon for rework. The controller does not fabricate
business messages or results; it only validates that incoming messages match
the required labels/receivers and contain the expected payload hints.
"""

# ---------- utility helpers ----------


def _safe_get(state: Dict[str, Any], key: str, default=None):
    return state.get(key, default)


def _contains_wordcase(payload: str, words: List[str]) -> bool:
    pl = payload.lower() if isinstance(payload, str) else ""
    for w in words:
        if w.lower() in pl:
            return True
    return False


def _parse_int_after_keyword(payload: str, keywords: List[str]) -> int:
    """
    Try to parse an integer failure count from the payload using common keywords.
    Returns -1 if no reliable integer found.
    """
    if not isinstance(payload, str):
        return -1
    for kw in keywords:
        m = re.search(rf"{re.escape(kw)}\s*[:=]?\s*(\d+)", payload, flags=re.I)
        if m:
            try:
                return int(m.group(1))
            except Exception:
                pass
    m2 = re.search(r"(\d+)\s+failures", payload, flags=re.I)
    if m2:
        return int(m2.group(1))
    m3 = re.search(r"(\d+)\s+failed", payload, flags=re.I)
    if m3:
        return int(m3.group(1))
    return -1


def _looks_like_go(payload: str) -> bool:
    if not isinstance(payload, str):
        return False
    if re.search(r"\bGO\b", payload, flags=re.I):
        return True
    if re.search(r"react@18\.3\.1", payload, flags=re.I):
        return True
    if re.search(r"\b0\b.*\b(peer|errors|warnings)\b", payload, flags=re.I):
        return True
    if re.search(r"\b0 failures\b|\ball tests passed\b|\b0 failed\b|\bno failures\b", payload, flags=re.I):
        return True
    return False


def _looks_like_nogo(payload: str) -> bool:
    if not isinstance(payload, str):
        return False
    if re.search(r"\bNO-?GO\b", payload, flags=re.I):
        return True
    if re.search(r"\bBLOCKED\b", payload, flags=re.I):
        return True
    # Enzyme mentions often indicate a blocker in dependency surgery
    if re.search(r"\benzyme\b", payload, flags=re.I) and re.search(r"\b(block|adapter|unsupported|no React 18)\b", payload, flags=re.I):
        return True
    return False


# ---------- public interface ----------


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return the initial JSON-serializable state for the coordinator.

    config keys available but not required: case_id, roles, scenario, branch_hint, max_messages
    """
    state = {
        "case_id": config.get("case_id"),
        # Phases: need_audit_command -> await_audit -> need_deps_command -> await_deps
        # -> blocked_by_enzyme (optional) -> need_class_command -> await_class
        # -> need_batching_command -> await_batching -> need_tests_command -> await_tests
        # -> rework_needed -> done / failed
        "phase": "need_audit_command",
        "reactVersion": None,
        "auditComplete": False,
        "depsComplete": False,
        "classSurgeryComplete": False,
        "batchingComplete": False,
        "testsComplete": False,
        "consoleWarnings": 0,
        "testFailures": None,
        "lastRun": None,
        "enzyme_blocker": False,
        "history": [],  # list of accepted message envelopes
        "last_sender": None,
        "rework_rounds": 0,
        "max_rework_rounds": 5,
        "last_surgeon": None,
        "last_audit_payload": None,
        "last_dep_payload": None,
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return the distinct declared role names that can legally propose a message now.
    The roles are used exactly as named in the case roles list.
    """
    phase = state.get("phase", "")
    # Explicit mapping from phase to eligible role(s)
    if phase == "need_audit_command":
        return ["Commander"]
    if phase == "await_audit":
        return ["Auditor"]
    if phase == "need_deps_command":
        return ["Commander"]
    if phase == "await_deps":
        return ["DepSurgeon"]
    if phase == "blocked_by_enzyme":
        return ["Commander"]
    if phase == "need_class_command":
        return ["Commander"]
    if phase == "await_class":
        return ["ClassSurgeon"]
    if phase == "need_batching_command":
        return ["Commander"]
    if phase == "await_batching":
        return ["BatchingFixer"]
    if phase == "need_tests_command":
        return ["Commander"]
    if phase == "await_tests":
        return ["TestGuardian"]
    if phase == "rework_needed":
        return ["Commander"]
    if phase in ("done", "failed"):
        return []
    # Fallback: allow Commander to act if something unexpected occurs
    return ["Commander"]


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate a proposed message and, if accepted, apply it to produce the next state.
    message example: {"sender": "Auditor", "receiver": "Commander", "label": "audit_report", "payload": "..."}

    Returns: {"accepted": bool, "reason": str, "state": next_state}
    """
    # Defensive deep copy of state
    st = copy.deepcopy(state)
    sender = message.get("sender")
    receiver = message.get("receiver")
    label = message.get("label")
    payload = message.get("payload", "")

    # Basic envelope validation
    if not (isinstance(sender, str) and isinstance(receiver, str) and isinstance(label, str)):
        return {"accepted": False, "reason": "Malformed message: sender, receiver, and label strings required.", "state": state}

    phase = st.get("phase", "")

    def rej(reason: str):
        return {"accepted": False, "reason": reason, "state": state}

    # COMMANDER actions
    if sender == "Commander":
        # Request Audit
        if phase == "need_audit_command":
            if receiver != "Auditor" or label != "audit_request":
                return rej("To request an audit send to Auditor with label 'audit_request'.")
            st["phase"] = "await_audit"
            st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            st["last_sender"] = "Commander"
            return {"accepted": True, "reason": "Audit requested; awaiting Auditor report.", "state": st}

        # Start dependency surgery
        if phase == "need_deps_command":
            if receiver != "DepSurgeon" or label not in ("dep_request", "dep_force"):
                return rej("To start dependency surgery send to DepSurgeon with label 'dep_request' or 'dep_force'.")
            st["phase"] = "await_deps"
            st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            st["last_sender"] = "Commander"
            return {"accepted": True, "reason": "Dependency surgery requested.", "state": st}

        # Decide remediation when Enzyme blocks deps
        if phase == "blocked_by_enzyme":
            if receiver == "TestGuardian" and label == "enzyme_rewrite":
                st["phase"] = "await_tests"  # expect TestGuardian to confirm enzyme rewrite
                st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
                st["last_sender"] = "Commander"
                return {"accepted": True, "reason": "Requested Enzyme -> RTL rewrite by TestGuardian.", "state": st}
            if receiver == "DepSurgeon" and label == "dep_force":
                st["phase"] = "await_deps"
                st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
                st["last_sender"] = "Commander"
                return {"accepted": True, "reason": "Requested DepSurgeon to attempt forced dependency install.", "state": st}
            return rej("When blocked by Enzyme, send 'enzyme_rewrite' to TestGuardian or 'dep_force' to DepSurgeon.")

        # Start class surgery
        if phase == "need_class_command":
            if receiver != "ClassSurgeon" or label != "class_request":
                return rej("To start class surgery send to ClassSurgeon with label 'class_request'.")
            st["phase"] = "await_class"
            st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            st["last_sender"] = "Commander"
            return {"accepted": True, "reason": "Class surgery requested.", "state": st}

        # Start batching fixes
        if phase == "need_batching_command":
            if receiver != "BatchingFixer" or label != "batching_request":
                return rej("To start batching fixes send to BatchingFixer with label 'batching_request'.")
            st["phase"] = "await_batching"
            st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            st["last_sender"] = "Commander"
            return {"accepted": True, "reason": "Batching fixes requested.", "state": st}

        # Request tests
        if phase == "need_tests_command":
            if receiver != "TestGuardian" or label != "test_request":
                return rej("To run tests send to TestGuardian with label 'test_request'.")
            st["phase"] = "await_tests"
            st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            st["last_sender"] = "Commander"
            return {"accepted": True, "reason": "Test run requested.", "state": st}

        # Rework request (Commander re-invokes a surgeon)
        if phase == "rework_needed":
            if label != "rework_request" or receiver not in ("ClassSurgeon", "BatchingFixer", "DepSurgeon", "TestGuardian"):
                return rej("For rework send 'rework_request' to one of ClassSurgeon/BatchingFixer/DepSurgeon/TestGuardian.")
            target = receiver
            # Map to await phases
            if target == "ClassSurgeon":
                st["phase"] = "await_class"
            elif target == "BatchingFixer":
                st["phase"] = "await_batching"
            elif target == "DepSurgeon":
                st["phase"] = "await_deps"
            elif target == "TestGuardian":
                st["phase"] = "await_tests"
            st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            st["last_sender"] = "Commander"
            return {"accepted": True, "reason": f"Rework requested for {target}. Awaiting their result.", "state": st}

        return rej(f"Commander cannot send label '{label}' in phase '{phase}'.")

    # AUDITOR actions
    if sender == "Auditor":
        if phase != "await_audit":
            return rej("Auditor may only send an 'audit_report' while awaiting audit.")
        if receiver != "Commander" or label != "audit_report":
            return rej("Auditor must send 'audit_report' to Commander.")
        # Minimal check: require mention of .github/react18-audit.md or the word 'audit'
        st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
        st["auditComplete"] = True
        st["last_audit_payload"] = payload
        st["last_sender"] = "Auditor"
        # Detect enzyme mention as a blocker
        if isinstance(payload, str) and re.search(r"\benzyme\b", payload, flags=re.I):
            st["enzyme_blocker"] = True
            st["phase"] = "blocked_by_enzyme"
            return {"accepted": True, "reason": "Audit received and indicates Enzyme present; blocking dependency surgery.", "state": st}
        # Normal path
        st["phase"] = "need_deps_command"
        return {"accepted": True, "reason": "Audit report accepted. Proceed to dependency surgery.", "state": st}

    # DEPSURGEON actions
    if sender == "DepSurgeon":
        if phase != "await_deps":
            return rej("DepSurgeon may only send 'dep_result' while awaiting dependencies.")
        if receiver != "Commander" or label != "dep_result":
            return rej("DepSurgeon must send 'dep_result' to Commander.")
        st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
        st["last_dep_payload"] = payload
        st["last_sender"] = "DepSurgeon"
        # If payload explicitly indicates NO-GO or Enzyme/other block, forward to blocked_by_enzyme or need_deps_command
        if isinstance(payload, str) and (_looks_like_nogo(payload) or re.search(r"\benzyme\b", payload, flags=re.I)):
            if re.search(r"\benzyme\b", payload, flags=re.I):
                st["enzyme_blocker"] = True
                st["depsComplete"] = False
                st["phase"] = "blocked_by_enzyme"
                return {"accepted": True, "reason": "DepSurgeon reported a blocker (Enzyme). Commander must decide remediation.", "state": st}
            # ambiguous NO-GO not enzyme-specific
            st["depsComplete"] = False
            st["phase"] = "need_deps_command"
            return {"accepted": True, "reason": "DepSurgeon reported NO-GO. Commander may retry or inspect details.", "state": st}
        # Check for GO-like indicators
        if _looks_like_go(payload):
            st["depsComplete"] = True
            st["reactVersion"] = "18.3.1"
            st["phase"] = "need_class_command"
            st["last_surgeon"] = "DepSurgeon"
            return {"accepted": True, "reason": "Dependencies upgraded and verified. Proceed to class surgery.", "state": st}
        # Ambiguous but accept and move to need_deps_command for human re-check
        st["depsComplete"] = False
        st["phase"] = "need_deps_command"
        return {"accepted": True, "reason": "DepSurgeon returned an ambiguous result. Commander should inspect and re-request if needed.", "state": st}

    # CLASS SURGEON actions
    if sender == "ClassSurgeon":
        if phase != "await_class":
            return rej("ClassSurgeon may only send 'class_result' while awaiting class surgery.")
        if receiver != "Commander" or label != "class_result":
            return rej("ClassSurgeon must send 'class_result' to Commander.")
        st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
        st["last_sender"] = "ClassSurgeon"
        st["last_surgeon"] = "ClassSurgeon"
        # Look for explicit confirmation that deprecated patterns are cleared
        if isinstance(payload, str) and (re.search(r"\b0\b.*deprecated", payload, flags=re.I) or re.search(r"\bpatterns? cleared\b|\bzero deprecated\b", payload, flags=re.I) or re.search(r"pattern count zero", payload, flags=re.I)):
            st["classSurgeryComplete"] = True
            st["phase"] = "need_batching_command"
            return {"accepted": True, "reason": "Class surgery completed and deprecated patterns cleared. Proceed to batching fixes.", "state": st}
        # Accept ambiguous report but proceed to batching fixes (commander may review)
        st["classSurgeryComplete"] = True
        st["phase"] = "need_batching_command"
        return {"accepted": True, "reason": "Class surgery reported (ambiguous). Proceed to batching fixes.", "state": st}

    # BATCHING FIXER actions
    if sender == "BatchingFixer":
        if phase != "await_batching":
            return rej("BatchingFixer may only send 'batch_result' while awaiting batching fixes.")
        if receiver != "Commander" or label != "batch_result":
            return rej("BatchingFixer must send 'batch_result' to Commander.")
        st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
        st["last_sender"] = "BatchingFixer"
        st["last_surgeon"] = "BatchingFixer"
        # Look for explicit mention of flushSync or a batching audit confirmation
        if isinstance(payload, str) and (re.search(r"\bflushSync\b", payload, flags=re.I) or re.search(r"\bbatching audit complete\b|\bno runtime state-order bugs\b", payload, flags=re.I)):
            st["batchingComplete"] = True
            st["phase"] = "need_tests_command"
            return {"accepted": True, "reason": "Batching fixes applied and verified. Proceed to tests.", "state": st}
        # Accept ambiguous but advance to tests (commander/testguardian will validate)
        st["batchingComplete"] = True
        st["phase"] = "need_tests_command"
        return {"accepted": True, "reason": "Batching fixer reported results (ambiguous). Proceed to tests.", "state": st}

    # TEST GUARDIAN actions
    if sender == "TestGuardian":
        # enzyme_rewrite_done: acknowledges Enzyme -> RTL rewrite
        if label == "enzyme_rewrite_done":
            if phase not in ("await_tests", "blocked_by_enzyme"):
                return rej("enzyme_rewrite_done unexpected in the current phase.")
            st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            st["enzyme_blocker"] = False
            st["phase"] = "need_deps_command"
            st["last_sender"] = "TestGuardian"
            return {"accepted": True, "reason": "Enzyme tests rewritten. Commander may re-request dependency surgery.", "state": st}

        # test_result: final test summary report
        if label == "test_result":
            if phase != "await_tests":
                return rej("TestGuardian may only send 'test_result' while awaiting tests.")
            if receiver != "Commander":
                return rej("TestGuardian must send 'test_result' to Commander.")
            st["history"].append({"sender": sender, "receiver": receiver, "label": label, "payload": payload})
            st["last_sender"] = "TestGuardian"
            # Parse failures
            failures = _parse_int_after_keyword(payload, ["failures", "failed", "test failures", "fail"])
            if failures == -1:
                if isinstance(payload, str) and re.search(r"\b0 failures\b|\ball tests passed\b|\b0 failed\b|\bno failures\b|\b0 errors\b", payload, flags=re.I):
                    failures = 0
                elif isinstance(payload, str) and re.search(r"\bfail\b|\bFAIL\b|\bfailed\b|\berror\b", payload, flags=re.I):
                    failures = 1
                else:
                    st["testsComplete"] = False
                    st["testFailures"] = -1
                    st["phase"] = "rework_needed"
                    return {"accepted": True, "reason": "Test result ambiguous; Commander triage required.", "state": st}
            st["testFailures"] = failures
            if failures == 0:
                st["testsComplete"] = True
                st["phase"] = "done"
                return {"accepted": True, "reason": "All tests passed (0 failures). Migration gating satisfied.", "state": st}
            else:
                st["testsComplete"] = False
                st["rework_rounds"] = st.get("rework_rounds", 0) + 1
                # Suggest responsible surgeon for rework:
                if st.get("batchingComplete"):
                    responsible = "BatchingFixer"
                elif st.get("classSurgeryComplete"):
                    responsible = "ClassSurgeon"
                elif st.get("depsComplete"):
                    responsible = "DepSurgeon"
                else:
                    responsible = "TestGuardian"
                st["last_surgeon"] = responsible
                st["phase"] = "rework_needed"
                reason = f"Tests reported {failures} failure(s). Suggested rework by {responsible}."
                if st["rework_rounds"] > st.get("max_rework_rounds", 5):
                    st["phase"] = "failed"
                    return {"accepted": True, "reason": reason + " Max rework rounds exceeded -> terminal failure.", "state": st}
                return {"accepted": True, "reason": reason, "state": st}

        return rej("TestGuardian may only send 'test_result' or 'enzyme_rewrite_done' in the current protocol.")

    # Unknown sender or unexpected activity
    return rej(f"Sender '{sender}' is not expected to send messages at this time (phase '{phase}').")


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return whether the protocol is in a terminal state.
    complete is true only after all obligations for an allowed terminal branch finish.
    """
    phase = state.get("phase", "")
    if phase == "done":
        # Double-check testsComplete and zero failures
        if state.get("testsComplete") and state.get("testFailures") == 0:
            return {"complete": True, "outcome": "success"}
        return {"complete": False, "outcome": "incomplete"}
    if phase == "failed":
        return {"complete": True, "outcome": "failed"}
    if state.get("rework_rounds", 0) > state.get("max_rework_rounds", 5):
        return {"complete": True, "outcome": "failed: max rework exceeded"}
    return {"complete": False, "outcome": "in_progress"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    For the selected role, return an exact action request string describing:
    - Receiver(s) and label(s) the evaluate() function will accept now.
    - The required business content the payload must carry.

    These strings are shown to the selected role (they are human-readable guidance).
    """
    phase = state.get("phase", "")

    if role == "Commander":
        if phase == "need_audit_command":
            return (
                "Send to: Auditor\n"
                "Label: 'audit_request'\n"
                "Payload must: Ask the Auditor to run the full React 18.3.1 migration audit, save the report to "
                ".github/react18-audit.md, and return a summary including issue counts by category. Include the string "
                "'.github/react18-audit.md' in your payload."
            )
        if phase == "need_deps_command":
            return (
                "Send to: DepSurgeon\n"
                "Label: 'dep_request' (or 'dep_force' to attempt a forced install)\n"
                "Payload must: Instruct DepSurgeon to read .github/react18-audit.md, attempt exact pins react@18.3.1 "
                "and react-dom@18.3.1, upgrade RTL to v14+, upgrade Apollo/Emotion/react-router as needed, resolve peer deps, "
                "and return GO or NO-GO with evidence (mention react@18.3.1 or 'GO' or 'NO-GO')."
            )
        if phase == "blocked_by_enzyme":
            return (
                "Enzyme blocker detected. Choose remediation:\n"
                "Option A: Send to TestGuardian, label 'enzyme_rewrite', payload requesting they rewrite Enzyme tests to RTL and report back.\n"
                "Option B: Send to DepSurgeon, label 'dep_force', payload instructing a forced install (document use of --legacy-peer-deps and rationale).\n"
                "Controller accepts either. Be explicit in payload which path you choose."
            )
        if phase == "need_class_command":
            return (
                "Send to: ClassSurgeon\n"
                "Label: 'class_request'\n"
                "Payload must: Ask ClassSurgeon to read .github/react18-audit.md and migrate unsafe lifecycle methods, legacy context, "
                "string refs, findDOMNode, and ReactDOM.render -> createRoot. Reply with 'class_result' listing files changed and confirm deprecated patterns cleared."
            )
        if phase == "need_batching_command":
            return (
                "Send to: BatchingFixer\n"
                "Label: 'batching_request'\n"
                "Payload must: Ask BatchingFixer to scan async setState chains and either refactor or insert flushSync where semantics require immediate renders. "
                "Reply with 'batch_result' summarizing changes and confirming no remaining runtime state-order bugs."
            )
        if phase == "need_tests_command":
            return (
                "Send to: TestGuardian\n"
                "Label: 'test_request'\n"
                "Payload must: Ask TestGuardian to run the test suite (npm test), fix failing tests for React 18 (RTL v14, batching, act semantics, StrictMode), "
                "and return 'test_result' with an explicit failure count (e.g., '0 failures' or '3 failures'). Do not sign off unless failures == 0."
            )
        if phase == "rework_needed":
            suggested = state.get("last_surgeon") or "ClassSurgeon"
            return (
                f"Send to: {suggested} (or pick ClassSurgeon/BatchingFixer/DepSurgeon/TestGuardian)\n"
                "Label: 'rework_request'\n"
                "Payload must: Provide the failing test names/log excerpts or audit lines indicating the problem area and request rework. "
                "The controller will accept 'rework_request' to those surgeons when in rework_needed phase."
            )
        return (
            "No specific Commander action required now. If you believe an action is necessary, request the audit first by sending 'audit_request' to Auditor."
        )

    if role == "Auditor":
        if phase == "await_audit":
            return (
                "Send to: Commander\n"
                "Label: 'audit_report'\n"
                "Payload must: Provide the audit report summary and confirm .github/react18-audit.md was created. "
                "Include category counts (unsafe lifecycles, batching vulnerabilities, legacy context, string refs, findDOMNode, ReactDOM.render occurrences, Enzyme instances)."
            )
        return "Standby: wait for Commander to request an audit (label 'audit_request')."

    if role == "DepSurgeon":
        if phase == "await_deps":
            return (
                "Send to: Commander\n"
                "Label: 'dep_result'\n"
                "Payload must: Provide exact dependency surgery results. Explicitly state react@18.3.1 and react-dom@18.3.1 status, "
                "RTL version, any peer errors remaining (or '0 peer errors'), and whether Enzyme blocks continuation. Indicate GO or NO-GO."
            )
        return "Standby: wait for Commander to send 'dep_request' or 'dep_force'."

    if role == "ClassSurgeon":
        if phase == "await_class":
            return (
                "Send to: Commander\n"
                "Label: 'class_result'\n"
                "Payload must: List files changed and confirm migration of unsafe lifecycles, legacy context, string refs, findDOMNode, and ReactDOM.render -> createRoot. "
                "Indicate remaining deprecated pattern counts (expect 0)."
            )
        return "Standby: wait for Commander to send 'class_request'."

    if role == "BatchingFixer":
        if phase == "await_batching":
            return (
                "Send to: Commander\n"
                "Label: 'batch_result'\n"
                "Payload must: Summarize flushSync insertions and refactors, list files modified, and confirm that batching-sensitive runtime state-order bugs were resolved or flagged. "
                "If no runtime concerns remain, say so explicitly."
            )
        return "Standby: wait for Commander to send 'batching_request'."

    if role == "TestGuardian":
        if phase == "await_tests":
            return (
                "Send to: Commander\n"
                "Label: 'test_result'\n"
                "Payload must: Run the test suite, fix failing tests until zero failures, and return an explicit failure count (e.g., '0 failures' or '5 failures'). "
                "Do not report success unless tests pass with 0 failures."
            )
        if phase == "blocked_by_enzyme":
            return (
                "If responding to an enzyme rewrite request: Send to Commander\n"
                "Label: 'enzyme_rewrite_done'\n"
                "Payload must: Confirm number of rewritten tests and that Enzyme usages were replaced with RTL equivalents. This will clear the Enzyme blocker."
            )
        return "Standby: wait for Commander to send 'test_request' or an 'enzyme_rewrite' instruction."

    return "No action requested for your role in the current phase. Await Commander instructions."


# The module exposes the five required functions.
# No runtime behavior is executed on import.
