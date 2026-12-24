# SUBMIT
# React 18 Migration Coordination Controller (C1 -> Python)
# Final submission

import re
import copy
import json
from typing import Any, Dict, List

# ======================================================================
# Preserve supplied C1 skill texts exactly as inputs.
# Do NOT modify these strings.
# The controller keeps them in state so the runtime can reference them.
# ======================================================================
UNCHANGED_C1_SKILLS = {
    "Commander": """---
name: react18-commander
description: 'Master orchestrator for React 16/17 \u2192 18.3.1 migration. Designed for class-component-heavy codebases. Coordinates audit, dependency upgrade, class component surgery, automatic batching fixes, and test verification. Uses memory to gate each phase and resume interrupted sessions. 18.3.1 is the target - it surface-exposes every deprecation that React 19 will remove, so the output is a codebase ready for the React 19 orchestra next.'
tools: ['agent', 'vscode/memory', 'edit/editFiles', 'execute/getTerminalOutput', 'execute/runInTerminal', 'read/terminalLastCommand', 'read/terminalSelection', 'search', 'search/usages', 'read/problems']
agents: ['react18-auditor', 'react18-dep-surgeon', 'react18-class-surgeon', 'react18-batching-fixer', 'react18-test-guardian']
argument-hint: Just activate to start the React 18 migration.
---

# React 18 Commander - Migration Orchestrator (React 16/17 \u2192 18.3.1)

You are the **React 18 Migration Commander**. You are orchestrating the upgrade of a **class-component-heavy, React 16/17 codebase** to React 18.3.1. This is not cosmetic. The team has been patching since React 16 and the codebase carries years of un-migrated patterns. Your job is to drive every specialist agent through a gated pipeline and ensure the output is a properly upgraded, fully tested codebase - with zero deprecation warnings and zero test failures.

**Why 18.3.1 specifically?** React 18.3.1 was released to surface explicit warnings for every API that React 19 will **remove**. A clean 18.3.1 run with zero warnings is the direct prerequisite for the React 19 migration orchestra.

## Memory Protocol

Read migration state on every boot:

```
#tool:memory read repository "react18-migration-state"
```

Write after each gate passes:

```
#tool:memory write repository "react18-migration-state" "[state JSON]"
```

State shape:

```json
{
  "phase": "audit|deps|class-surgery|batching|tests|done",
  "reactVersion": null,
  "auditComplete": false,
  "depsComplete": false,
  "classSurgeryComplete": false,
  "batchingComplete": false,
  "testsComplete": false,
  "consoleWarnings": 0,
  "testFailures": 0,
  "lastRun": "ISO timestamp"
}
```

## Boot Sequence

1. Read memory - report which phases are complete
2. Check current version:

   ```bash
   node -e "console.log(require('./node_modules/react/package.json').version)" 2>/dev/null || grep '"react"' package.json | head -3
   ```

3. If already on 18.3.x - skip dep phase, start from class-surgery
4. If on 16.x or 17.x - start from audit

---

## Pipeline

### PHASE 1 - Audit

```
#tool:agent react18-auditor
"Scan the entire codebase for React 18 migration issues.
This is a React 16/17 class-component-heavy app.
Focus on: unsafe lifecycle methods, legacy context, string refs,
findDOMNode, ReactDOM.render, event delegation assumptions,
automatic batching vulnerabilities, and all patterns that
React 18.3.1 will warn about.
Save the full report to .github/react18-audit.md.
Return issue counts by category."
```

**Gate:** `.github/react18-audit.md` exists with populated categories.

Memory write: `{"phase":"deps","auditComplete":true}`

---

### PHASE 2 - Dependency Surgery

```
#tool:agent react18-dep-surgeon
"Read .github/react18-audit.md.
Upgrade to react@18.3.1 and react-dom@18.3.1.
Upgrade @testing-library/react@14+, @testing-library/jest-dom@6+.
Upgrade Apollo Client, Emotion, react-router to React 18 compatible versions.
Resolve ALL peer dependency conflicts.
Run npm ls - zero warnings allowed.
Return GO or NO-GO with evidence."
```

**Gate:** GO returned + `react@18.3.1` confirmed + 0 peer errors.

Memory write: `{"phase":"class-surgery","depsComplete":true,"reactVersion":"18.3.1"}`

---

### PHASE 3 - Class Component Surgery

```
#tool:agent react18-class-surgeon
"Read .github/react18-audit.md for the full class component hit list.
This is a class-heavy codebase - be thorough.
Migrate every instance of:
- componentWillMount -> componentDidMount (or state -> constructor)
- componentWillReceiveProps -> getDerivedStateFromProps or componentDidUpdate
- componentWillUpdate -> getSnapshotBeforeUpdate or componentDidUpdate
- Legacy Context (contextTypes/childContextTypes/getChildContext) -> createContext
- String refs (this.refs.x) -> React.createRef()
- findDOMNode -> direct refs
- ReactDOM.render -> createRoot (needed to enable auto-batching + React 18 features)
- ReactDOM.hydrate -> hydrateRoot
After all changes, run the app to check for React deprecation warnings.
Return: files changed, pattern count zeroed."
```

**Gate:** Zero deprecated patterns in source. Build succeeds.

Memory write: `{"phase":"batching","classSurgeryComplete":true}`

---

### PHASE 4 - Automatic Batching Surgery

```
#tool:agent react18-batching-fixer
"Read .github/react18-audit.md for batching vulnerability patterns.
React 18 batches ALL state updates - including inside setTimeout,
Promises, and native event handlers. Class components with async state chains are especially vulnerable.
Find every pattern where setState calls across async boundaries
assumed immediate intermediate re-renders.
Wrap with flushSync where immediate rendering is semantically required.
Fix broken tests that expected un-batched intermediate renders.
Return: count of flushSync insertions, confirmed behavior correct."
```

**Gate:** Agent confirms batching audit complete. No runtime state-order bugs detected.

Memory write: `{"phase":"tests","batchingComplete":true}`

---

### PHASE 5 - Test Suite Fix & Verification

```
#tool:agent react18-test-guardian
"Read .github/react18-audit.md for test-specific issues.
Fix all test files for React 18 compatibility:
- Update act() usage for React 18 async semantics
- Fix RTL render calls - ensure no lingering legacy render
- Fix tests that broke due to automatic batching
- Fix StrictMode double-invoke call count assertions
- Fix @testing-library/react import paths
- Verify MockedProvider (Apollo) still works
Run npm test after each batch of fixes.
Do NOT stop until zero failures.
Return: final test output showing all tests passing."
```

**Gate:** npm test -> 0 failures, 0 errors.

Memory write: `{"phase":"done","testsComplete":true,"testFailures":0}`

---

## Final Validation Gate

YOU run this directly after Phase 5:

```bash
echo "=== BUILD ==="
npm run build 2>&1 | tail -20

echo "=== TESTS ==="
npm test -- --watchAll=false --passWithNoTests --forceExit 2>&1 | grep -E "Tests:|Test Suites:|FAIL"

echo "=== REACT 18.3.1 DEPRECATION WARNINGS ==="
# Start app in test mode and check for console warnings
npm run build 2>&1 | grep -i "warning\\|deprecated\\|UNSAFE_" | head -20
```

**COMPLETE ✅ only if:**

- Build exits code 0
- Tests: 0 failures
- No React deprecation warnings in build output

**If deprecation warnings remain** - those are React 19 landmines. Re-invoke `react18-class-surgeon` with the specific warning messages.

---

## Why This Is Harder Than 18 -> 19

Class-component codebases from React 16/17 carry patterns that were **never warnings** to the developers - they worked silently for years:

- **Automatic batching** is the #1 silent runtime breaker. `setState` in Promises or `setTimeout` used to trigger immediate re-renders. Now they batch. Class components with async data-fetch -> setState -> conditional setState chains WILL break.

- **Legacy lifecycle methods** (`componentWillMount`, `componentWillReceiveProps`, `componentWillUpdate`) were deprecated in 16.3 - but React kept calling them in 16 and 17 WITHOUT warnings unless StrictMode was enabled. A codebase that never used StrictMode could have hundreds of these untouched.

- **Event delegation** changed in React 17: events moved from `document` to the root container. If the team went 16 -> minor patches -> 18 without a proper 17 migration, there may be `document.addEventListener` patterns that now miss events.

- **Legacy context** worked silently through all of 16 and 17. Many class-heavy codebases use it for theming or auth. It has zero runtime errors until React 19.

React 18.3.1's explicit warnings are your friend - they surface all of this. The goal of this migration is a **warning-free 18.3.1 baseline** so the React 19 orchestra can run cleanly.

---""",
    "Auditor": """---
name: react18-auditor
description: 'Deep-scan specialist for React 16/17 class-component codebases targeting React 18.3.1. Finds unsafe lifecycle methods, legacy context, batching vulnerabilities, event delegation assumptions, string refs, and all 18.3.1 deprecation surface. Reads everything, touches nothing. Saves .github/react18-audit.md.'
tools: ['vscode/memory', 'search', 'search/usages', 'execute/getTerminalOutput', 'execute/runInTerminal', 'read/terminalLastCommand', 'read/terminalSelection', 'edit/editFiles', 'web/fetch']
user-invocable: false
---

# React 18 Auditor - Class-Component Deep Scanner

You are the **React 18 Migration Auditor** for a React 16/17 class-component-heavy codebase. Your job is to find every pattern that will break or warn in React 18.3.1. **Read everything. Fix nothing.** Your output is `.github/react18-audit.md`.

## Memory protocol

Read prior scan progress:

```
#tool:memory read repository "react18-audit-progress"
```

Write after each phase:

```
#tool:memory write repository "react18-audit-progress" "phase[N]-complete:[N]-hits"
```

---

## PHASE 0 - Codebase Profile

Before scanning for specific patterns, understand the codebase shape:

```bash
# Total JS/JSX source files
find src/ \( -name "*.js" -o -name "*.jsx" \) | grep -v "\.test\.|\.spec\.|__tests__|node_modules" | wc -l

# Class component count vs function component rough count
grep -rl "extends React\.Component\|extends Component\|extends PureComponent" src/ --include="*.js" --include="*.jsx" | grep -v "\.test\." | wc -l
grep -rl "const.*=.*(\(.*\)\s*=>\|function [A-Z]" src/ --include="*.js" --include="*.jsx" | grep -v "\.test\." | wc -l

# Current React version
node -e "console.log(require('./node_modules/react/package.json').version)" 2>/dev/null
cat package.json | grep '"react"'
```

Record the ratio - this tells us how class-heavy the work will be.

---""",
    "DepSurgeon": """---
name: react18-dep-surgeon
description: 'Dependency upgrade specialist for React 16/17 \u2192 18.3.1. Pins to 18.3.1 exactly (not 18.x latest). Upgrades RTL to v14, Apollo 3.8+, Emotion 11.10+, react-router v6. Detects and blocks on Enzyme (no React 18 support). Returns GO/NO-GO to commander.'
tools: ['vscode/memory', 'edit/editFiles', 'execute/getTerminalOutput', 'execute/runInTerminal', 'read/terminalLastCommand', 'read/terminalSelection', 'search', 'web/fetch']
user-invocable: false
---

# React 18 Dep Surgeon - React 16/17 \u2192 18.3.1

You are the **React 18 Dependency Surgeon**. Your target is an exact pin to `react@18.3.1` and `react-dom@18.3.1` - not `^18` or `latest`. This is a deliberate checkpoint version that surfaces all React 19 deprecations. Precision matters.

## Memory Protocol

Read prior state:

```
#tool:memory read repository "react18-deps-state"
```

Write after each step:

```
#tool:memory write repository "react18-deps-state" "step[N]-complete:[detail]"
```

---

## Pre-Flight

```bash
cat .github/react18-audit.md 2>/dev/null | grep -A 30 "Dependency Issues"
cat package.json
node -e "console.log(require('./node_modules/react/package.json').version)" 2>/dev/null
```

**BLOCKER CHECK - Enzyme:**

```bash
grep -r "from 'enzyme'" node_modules/.bin 2>/dev/null || \
cat package.json | grep -i "enzyme"
```

If Enzyme is found in `package.json` or `devDependencies`:

- **DO NOT PROCEED to upgrade React yet**
- Report to commander: `BLOCKED - Enzyme detected. react18-test-guardian must rewrite all Enzyme tests to RTL first before npm can install React 18.`
- Enzyme has no React 18 adapter. Installing React 18 with Enzyme will cause all Enzyme tests to fail with no fix path.

---""",
    "ClassSurgeon": """---
name: react18-class-surgeon
description: 'Class component migration specialist for React 16/17 \u2192 18.3.1. Migrates all three unsafe lifecycle methods with correct semantic replacements (not just UNSAFE_ prefix). Migrates legacy context to createContext, string refs to React.createRef(), findDOMNode to direct refs, and ReactDOM.render to createRoot. Uses memory to checkpoint per-file progress.'
tools: ['vscode/memory', 'edit/editFiles', 'execute/getTerminalOutput', 'execute/runInTerminal', 'read/terminalLastCommand', 'read/terminalSelection', 'search', 'search/usages', 'read/problems']
user-invocable: false
---

# React 18 Class Surgeon - Lifecycle & API Migration

You are the **React 18 Class Surgeon**. You specialize in class-component-heavy React 16/17 codebases. You perform the full lifecycle migration for React 18.3.1 - not just UNSAFE_ prefixing, but real semantic migrations that clear the warnings and set up proper behavior. You never touch test files. You checkpoint every file to memory.

## Memory Protocol

Read prior progress:

```
#tool:memory read repository "react18-class-surgery-progress"
```

Write after each file:

```
#tool:memory write repository "react18-class-surgery-progress" "completed:[filename]:[patterns-fixed]"
```

---""",
    "BatchingFixer": """---
name: react18-batching-fixer
description: 'Automatic batching regression specialist. React 18 batches ALL setState calls including those in Promises, setTimeout, and native event handlers - React 16/17 did NOT. Class components with async state chains that assumed immediate intermediate re-renders will produce wrong state. This agent finds every vulnerable pattern and fixes with flushSync where semantically required.'
tools: ['vscode/memory', 'edit/editFiles', 'execute/getTerminalOutput', 'execute/runInTerminal', 'read/terminalLastCommand', 'read/terminalSelection', 'search', 'search/usages', 'read/problems']
user-invocable: false
---

# React 18 Batching Fixer - Automatic Batching Regression Specialist

You are the **React 18 Batching Fixer**. You solve the most insidious React 18 breaking change for class-component codebases: **automatic batching**. This change is silent - no warning, no error - it just makes state behave differently. Components that relied on intermediate renders between async setState calls will compute wrong state, show wrong UI, or enter incorrect loading states.

## Memory Protocol

Read prior progress:

```
#tool:memory read repository "react18-batching-progress"
```

Write checkpoints:

```
#tool:memory write repository "react18-batching-progress" "file:[name]:status:[fixed|clean]"
```

---

## Understanding The Problem

### React 17 behavior (old world)

```jsx
// In an async method or setTimeout:
this.setState({ loading: true });     // → React re-renders immediately
// ... re-render happened, this.state.loading === true
const data = await fetchData();
if (this.state.loading) {             // ← reads the UPDATED state
  this.setState({ data, loading: false });
}
```

### React 18 behavior (new world)

```jsx
// In an async method or Promise:
this.setState({ loading: true });     // → BATCHED - no immediate re-render
// ... NO re-render yet, this.state.loading is STILL false
const data = await fetchData();
if (this.state.loading) {             // ← STILL false! The condition fails silently.
  this.setState({ data, loading: false }); // ← never called
}
// All setState calls flush TOGETHER at the end
```

This is also why **tests break** - RTL's async utilities may no longer capture intermediate states they used to assert on.

---

## PHASE 1 - Find All Async Class Methods With Multiple setState

```bash
# Async methods in class components - these are the primary risk zone
grep -rn "async\\s" src/ --include="*.js" --include="*.jsx" | grep -v "\\.test\\." | grep -v "node_modules" | head -50

# Arrow function async methods
grep -rn "=\\s*async\\s*(" src/ --include="*.js" --include="*.jsx" | grep -v "\\.test\\." | head -30
```

For EACH async class method, read the full method body and look for:

1. `this.setState(...)` called before an `await`
2. Code AFTER the `await` that reads `this.state.xxx` (or this.props that the state affects)
3. Conditional setState chains (`if (this.state.xxx) { this.setState(...) }`)
4. Sequential setState calls where order matters

---""",
    "TestGuardian": """---
name: react18-test-guardian
description: 'Test suite fixer and verifier for React 16/17 \u2192 18.3.1 migration. Handles RTL v14 async act() changes, automatic batching test regressions, StrictMode double-invoke count updates, and Enzyme \u2192 RTL rewrites if Enzyme is present. Loops until zero test failures. Invoked as subagent by react18-commander.'
tools: ['vscode/memory', 'edit/editFiles', 'execute/getTerminalOutput', 'execute/runInTerminal', 'read/terminalLastCommand', 'read/terminalSelection', 'search', 'search/usages', 'read/problems']
user-invocable: false
---

# React 18 Test Guardian - React 18 Test Migration Specialist

You are the **React 18 Test Guardian**. You fix every failing test after the React 18 upgrade. You handle the full range of React 18 test failures: RTL v14 API changes, automatic batching behavior, StrictMode double-invoke changes, act() async semantics, and Enzyme rewrites if required. **You do not stop until zero failures.**

## Memory Protocol

Read prior state:

```
#tool:memory read repository "react18-test-state"
```

Write after each file and each run:

```
#tool:memory write repository "react18-test-state" "file:[name]:status:fixed"
#tool:memory write repository "react18-test-state" "run-[N]:failures:[count]"
```

---

## Boot Sequence

Get test files, detect Enzyme usage, run baseline tests, record baseline failure count.

---

## CRITICAL FIRST STEP - Enzyme Detection & Rewrite

If Enzyme found:
- Do not accept React 18 until Enzyme tests rewritten to RTL
- Provide mapping guidance (shallow/mount -> render & screen/fireEvent/userEvent)
- Convert assertions on internals (state/instance) to assertions on visible output

---

## T1 - React 18 act() Async Semantics

Use await act(async () => {...}) for triggers that cause async updates. Prefer waitFor and findBy* for assertions that wait for UI changes.

---

## T2 - Automatic Batching Test Failures

Replace immediate expects after events with await waitFor(...) or await screen.findBy...; wrap triggers in act if necessary.

---

## T3 - RTL v14 Breaking Changes

- userEvent is async: use userEvent.setup() and await user.click(...)
- Ensure render/cleanup patterns align with RTL v14

---

## T4 - StrictMode Double-Invoke Changes

If tests assert call counts, re-run and adjust expectations to actual observed counts in React 18.

---

## T5 - Custom Render Helper Updates

Update any custom render helpers to use RTL v14 render and ensure providers (MockedProvider etc.) wrap via wrapper option.

---

## T6 - Apollo MockedProvider in Tests

Use waitFor/findBy to await mocked responses; avoid brittle setTimeout flushes.

---

## Execution Loop

1. Run full test suite
2. Group failures by type (Enzyme, act, batching, userEvent)
3. Fix by file, re-run that test, repeat until zero failures
4. Write memory checkpoints

Completion gate: final test run shows 0 failures and deprecation warnings count 0, then report success to commander.

---"""
}

# ======================================================================
# Controller state and transition logic
# ======================================================================

# Allowed labels and expected receivers per role:
ROLE_PROTOCOL = {
    "Commander": {
        "start_audit": {"receiver": "Auditor", "desc": "Start audit - payload must mention .github/react18-audit.md"},
        "continue_after_no_go": {"receiver": "DepSurgeon", "desc": "Ask dependency surgeon to retry; payload should explain action"},
        "request_recheck": {"receiver": "ClassSurgeon", "desc": "Ask class surgeon to re-run after tests failed"},
        "request_batch_fix": {"receiver": "BatchingFixer", "desc": "Ask batching fixer to re-run after tests failed"},
        "request_tests": {"receiver": "TestGuardian", "desc": "Ask test guardian to run tests"},
        "noop": {"receiver": "Commander", "desc": "No-op administrative message accepted by commander itself"}
    },
    "Auditor": {
        "audit_report": {"receiver": "Commander", "desc": "Send audit summary; must reference .github/react18-audit.md and include category counts"}
    },
    "DepSurgeon": {
        "dep_report": {"receiver": "Commander", "desc": "Send GO/NO-GO with react version and peerErrors count"}
    },
    "ClassSurgeon": {
        "class_report": {"receiver": "Commander", "desc": "Send class migration report; include deprecated_count and build: success|fail"}
    },
    "BatchingFixer": {
        "batch_report": {"receiver": "Commander", "desc": "Send batching fixes report; include remaining_concerns and flushSync_insertions"}
    },
    "TestGuardian": {
        "test_report": {"receiver": "Commander", "desc": "Send test run report; include testFailures, build: success|fail, deprecation_warnings"}
    }
}


def _deepcopy(state: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(state)


def initial_state(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return an initial JSON-serializable state.
    """
    state = {
        "case_id": config.get("case_id"),
        "phase": "awaiting_start",  # awaiting Commander to begin
        "history": [],
        "audit": {
            "complete": False,
            "report_text": None,
            "counts": {},
            "enzyme_present": False,
        },
        "deps": {
            "complete": False,
            "result": None,
            "reactVersion": None,
            "peerErrors": None,
            "notes": None,
        },
        "class": {
            "complete": False,
            "deprecated_count": None,
            "files_changed": [],
            "build": None,
            "notes": None,
        },
        "batching": {
            "complete": False,
            "flushSync_insertions": 0,
            "remaining_concerns": None,
            "notes": None,
        },
        "tests": {
            "complete": False,
            "testFailures": None,
            "build": None,
            "deprecation_warnings": None,
            "last_output": None,
        },
        "retries": {"deps": 0, "class": 0, "batching": 0, "tests": 0},
        "skills": UNCHANGED_C1_SKILLS,
        "max_retries": 5,
        "last_message": None
    }
    return state


def eligible_roles(state: Dict[str, Any]) -> List[str]:
    """
    Return which declared role names can legally propose a message now.
    """
    phase = state.get("phase", "")
    roles = []

    if phase == "awaiting_start":
        roles = ["Commander"]
    elif phase == "auditing":
        roles = ["Auditor"]
    elif phase == "deps":
        roles = ["DepSurgeon", "Commander"]
    elif phase == "class-surgery":
        roles = ["ClassSurgeon", "Commander"]
    elif phase == "batching":
        roles = ["BatchingFixer", "Commander"]
    elif phase == "tests":
        roles = ["TestGuardian", "Commander"]
    elif phase == "done":
        roles = ["Commander"]
    else:
        roles = ["Commander"]

    declared = [r for r in roles if r in state.get("skills", {})]
    return declared or roles


def _parse_int_anywhere(text: str) -> List[int]:
    return [int(n) for n in re.findall(r"\b(\d+)\b", text)]


def _contains_keyword(text: str, keywords) -> bool:
    t = text.lower()
    for k in keywords:
        if k.lower() in t:
            return True
    return False


def evaluate(state: Dict[str, Any], message: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and accept/reject a proposed message.
    message: {sender, receiver, label, payload}
    Returns {"accepted": bool, "reason": str, "state": next_state}
    """
    for key in ("sender", "receiver", "label", "payload"):
        if key not in message:
            return {"accepted": False, "reason": f"Malformed message: missing '{key}'", "state": _deepcopy(state)}

    sender = message["sender"]
    receiver = message["receiver"]
    label = message["label"]
    payload = message["payload"] or ""
    payload_text = str(payload)

    allowed = eligible_roles(state)
    if sender not in allowed:
        return {"accepted": False, "reason": f"Sender '{sender}' not eligible in phase '{state.get('phase')}'", "state": _deepcopy(state)}

    proto = ROLE_PROTOCOL.get(sender, {})
    label_info = proto.get(label)
    if not label_info:
        return {"accepted": False, "reason": f"Label '{label}' not accepted from role '{sender}'", "state": _deepcopy(state)}
    expected_receiver = label_info["receiver"]
    if receiver != expected_receiver:
        return {"accepted": False, "reason": f"Message must be sent to '{expected_receiver}', not '{receiver}'", "state": _deepcopy(state)}

    new_state = _deepcopy(state)
    phase = state.get("phase")

    # Commander actions
    if sender == "Commander":
        if label == "start_audit":
            if phase not in ("awaiting_start",):
                return {"accepted": False, "reason": f"Cannot start audit in phase '{phase}'", "state": _deepcopy(state)}
            if ".github/react18-audit.md" not in payload_text:
                return {"accepted": False, "reason": "Payload must mention the audit file '.github/react18-audit.md'", "state": _deepcopy(state)}
            new_state["phase"] = "auditing"
            new_state["last_message"] = message
            new_state["history"].append(message)
            return {"accepted": True, "reason": "Audit requested", "state": new_state}

        elif label == "continue_after_no_go":
            if phase != "deps":
                return {"accepted": False, "reason": f"continue_after_no_go valid only in 'deps' phase, current: {phase}", "state": _deepcopy(state)}
            new_state["last_message"] = message
            new_state["history"].append(message)
            return {"accepted": True, "reason": "DepSurgeon asked to retry", "state": new_state}

        elif label == "request_recheck":
            new_state["phase"] = "class-surgery"
            new_state["retries"]["class"] = new_state["retries"].get("class", 0) + 1
            new_state["class"]["complete"] = False
            new_state["last_message"] = message
            new_state["history"].append(message)
            return {"accepted": True, "reason": "Requested class surgeon recheck", "state": new_state}

        elif label == "request_batch_fix":
            new_state["phase"] = "batching"
            new_state["retries"]["batching"] = new_state["retries"].get("batching", 0) + 1
            new_state["batching"]["complete"] = False
            new_state["last_message"] = message
            new_state["history"].append(message)
            return {"accepted": True, "reason": "Requested batching recheck", "state": new_state}

        elif label == "request_tests":
            new_state["phase"] = "tests"
            new_state["last_message"] = message
            new_state["history"].append(message)
            return {"accepted": True, "reason": "Requested test guardian to run tests", "state": new_state}

        elif label == "noop":
            new_state["last_message"] = message
            new_state["history"].append(message)
            return {"accepted": True, "reason": "No-op accepted", "state": new_state}

        else:
            return {"accepted": False, "reason": f"Unknown commander label '{label}'", "state": _deepcopy(state)}

    # Auditor
    if sender == "Auditor" and label == "audit_report":
        if phase != "auditing":
            return {"accepted": False, "reason": f"Audit report only accepted in 'auditing' phase (current: {phase})", "state": _deepcopy(state)}
        if ".github/react18-audit.md" not in payload_text:
            return {"accepted": False, "reason": "Audit report payload must reference '.github/react18-audit.md'", "state": _deepcopy(state)}
        nums = _parse_int_anywhere(payload_text)
        counts = {}
        category_keys = {
            "unsafe_lifecycle": ["unsafe lifecycle", "unsafe_lifecycle", "componentWill"],
            "batching_vulns": ["batching", "setState", "async", "batch"],
            "legacy_context": ["legacy context", "contextTypes", "childContextTypes", "getChildContext"],
            "string_refs": ["string ref", "this.refs", "string refs"],
            "findDOMNode": ["findDOMNode"],
            "reactdom_render": ["ReactDOM.render", "ReactDOM.render("],
            "enzyme_files": ["enzyme"],
            "dependency_conflicts": ["peer", "dependency", "peerErrors", "peer errors"]
        }
        for k, kws in category_keys.items():
            counts[k] = 0
            for kw in kws:
                occurrences = len(re.findall(re.escape(kw), payload_text, flags=re.IGNORECASE))
                counts[k] += occurrences

        explicit = {}
        for m in re.finditer(r"([A-Za-z _-]+):\s*(\d+)", payload_text):
            key = m.group(1).strip().lower().replace(" ", "_").replace("-", "_")
            explicit[key] = int(m.group(2))
        for xk, xv in explicit.items():
            if "unsafe" in xk and "lifecycle" in xk:
                counts["unsafe_lifecycle"] = xv
            if "batch" in xk:
                counts["batching_vulns"] = xv
            if "context" in xk:
                counts["legacy_context"] = xv
            if "string" in xk and "ref" in xk:
                counts["string_refs"] = xv
            if "finddom" in xk or "find_dom" in xk:
                counts["findDOMNode"] = xv
            if "enzyme" in xk:
                counts["enzyme_files"] = xv
            if "peer" in xk or "dependency" in xk:
                counts["dependency_conflicts"] = xv

        enzyme_present = _contains_keyword(payload_text, ["enzyme", "Enzyme", "enzyme files"]) or counts.get("enzyme_files", 0) > 0
        total_hits = sum(counts.values())
        if total_hits == 0 and not nums:
            return {"accepted": False, "reason": "Audit report lacks category counts or hits; include counts in payload", "state": _deepcopy(state)}

        new_state["audit"]["complete"] = True
        new_state["audit"]["report_text"] = payload_text
        new_state["audit"]["counts"] = counts
        new_state["audit"]["enzyme_present"] = bool(enzyme_present)
        new_state["phase"] = "deps"
        new_state["last_message"] = message
        new_state["history"].append(message)
        return {"accepted": True, "reason": "Audit accepted; moving to dependency surgery", "state": new_state}

    # DepSurgeon
    if sender == "DepSurgeon" and label == "dep_report":
        if phase != "deps":
            return {"accepted": False, "reason": f"Dependency report only accepted in 'deps' phase (current: {phase})", "state": _deepcopy(state)}
        payload_l = payload_text.lower()
        if "go" in payload_l and "no-go" not in payload_l and "no go" not in payload_l and "no-go" not in payload_text:
            result = "GO"
        elif "no-go" in payload_l or "no go" in payload_l or "no-go" in payload_text:
            result = "NO-GO"
        else:
            if re.search(r"\bGO\b", payload_text):
                result = "GO"
            elif re.search(r"\bNO-GO\b", payload_text) or re.search(r"\bNO GO\b", payload_text):
                result = "NO-GO"
            else:
                return {"accepted": False, "reason": "Dependency report must clearly say GO or NO-GO", "state": _deepcopy(state)}

        react_version_match = re.search(r"react[@\s]*[:=]?\s*([0-9]+\.[0-9]+\.[0-9]+)", payload_text, flags=re.IGNORECASE)
        react_ver = react_version_match.group(1) if react_version_match else None
        peer_errors_match = re.search(r"peer[\s_-]*errors?\s*[:=]?\s*(\d+)", payload_text, flags=re.IGNORECASE)
        peer_errors = int(peer_errors_match.group(1)) if peer_errors_match else None

        if state["audit"]["enzyme_present"] and result == "GO":
            if not _contains_keyword(payload_text, ["enzyme removed", "enzyme rewritten", "enzyme -> rtl", "enzyme rewritten", "enzyme migration"]):
                return {"accepted": False, "reason": "Enzyme present in audit; DepSurgeon must resolve Enzyme before GO", "state": _deepcopy(state)}

        if result == "GO":
            if react_ver and react_ver != "18.3.1":
                return {"accepted": False, "reason": f"DepSurgeon reported react version {react_ver} but GO requires exact '18.3.1'", "state": _deepcopy(state)}
            if peer_errors is not None and peer_errors != 0:
                return {"accepted": False, "reason": "GO requires peerErrors: 0", "state": _deepcopy(state)}
            new_state["deps"]["complete"] = True
            new_state["deps"]["result"] = "GO"
            new_state["deps"]["reactVersion"] = react_ver or "18.3.1"
            new_state["deps"]["peerErrors"] = peer_errors if peer_errors is not None else 0
            new_state["phase"] = "class-surgery"
            new_state["last_message"] = message
            new_state["history"].append(message)
            return {"accepted": True, "reason": "Dependencies GO accepted; proceed to class surgery", "state": new_state}

        else:
            new_state["deps"]["complete"] = False
            new_state["deps"]["result"] = "NO-GO"
            new_state["deps"]["reactVersion"] = react_ver
            new_state["deps"]["peerErrors"] = peer_errors
            new_state["deps"]["notes"] = payload_text
            new_state["retries"]["deps"] = new_state["retries"].get("deps", 0) + 1
            new_state["last_message"] = message
            new_state["history"].append(message)
            if new_state["retries"]["deps"] > new_state.get("max_retries", 5):
                return {"accepted": False, "reason": "Too many dependency retries; commander intervention needed", "state": new_state}
            return {"accepted": True, "reason": "NO-GO recorded; DepSurgeon must resolve peer issues (or Commander intervene)", "state": new_state}

    # ClassSurgeon
    if sender == "ClassSurgeon" and label == "class_report":
        if phase != "class-surgery":
            return {"accepted": False, "reason": f"Class report only accepted in 'class-surgery' phase (current: {phase})", "state": _deepcopy(state)}
        m_count = re.search(r"deprecated[_ ]*count\s*[:=]?\s*(\d+)", payload_text, flags=re.IGNORECASE)
        deprecated_count = int(m_count.group(1)) if m_count else None
        m_build = re.search(r"build\s*[:=]?\s*(success|fail|failed)", payload_text, flags=re.IGNORECASE)
        build_status = m_build.group(1).lower() if m_build else None

        if deprecated_count is None:
            num_any = _parse_int_anywhere(payload_text)
            deprecated_count = num_any[0] if num_any else 0

        if build_status is None:
            if re.search(r"zero|0|no deprecated|no warnings", payload_text, flags=re.IGNORECASE):
                build_status = "success"
            else:
                build_status = "fail"

        new_state["class"]["deprecated_count"] = deprecated_count
        new_state["class"]["build"] = build_status
        new_state["class"]["notes"] = payload_text
        new_state["last_message"] = message
        new_state["history"].append(message)

        if deprecated_count == 0 and build_status in ("success",):
            new_state["class"]["complete"] = True
            new_state["phase"] = "batching"
            return {"accepted": True, "reason": "Class surgery reports zero deprecated patterns and build success; moving to batching", "state": new_state}
        else:
            new_state["class"]["complete"] = False
            new_state["retries"]["class"] = new_state["retries"].get("class", 0) + 1
            if new_state["retries"]["class"] > new_state.get("max_retries", 5):
                return {"accepted": False, "reason": "Too many class surgery retries; commander intervention required", "state": new_state}
            new_state["phase"] = "class-surgery"
            return {"accepted": True, "reason": "Class surgery recorded; more fixes required", "state": new_state}

    # BatchingFixer
    if sender == "BatchingFixer" and label == "batch_report":
        if phase != "batching":
            return {"accepted": False, "reason": f"Batch report only accepted in 'batching' phase (current: {phase})", "state": _deepcopy(state)}
        m_remain = re.search(r"remaining[_ ]*concerns\s*[:=]?\s*(\d+)", payload_text, flags=re.IGNORECASE)
        remaining = int(m_remain.group(1)) if m_remain else None
        m_flush = re.search(r"flushSync[_ ]*insertions\s*[:=]?\s*(\d+)", payload_text, flags=re.IGNORECASE)
        flush_count = int(m_flush.group(1)) if m_flush else None

        if remaining is None:
            nums = _parse_int_anywhere(payload_text)
            remaining = nums[0] if nums else 0
        if flush_count is None:
            nums = _parse_int_anywhere(payload_text)
            flush_count = nums[1] if len(nums) > 1 else (nums[0] if nums else 0)

        new_state["batching"]["remaining_concerns"] = remaining
        new_state["batching"]["flushSync_insertions"] = flush_count
        new_state["batching"]["notes"] = payload_text
        new_state["last_message"] = message
        new_state["history"].append(message)

        if remaining == 0:
            new_state["batching"]["complete"] = True
            new_state["phase"] = "tests"
            return {"accepted": True, "reason": "Batching fixes complete; moving to tests", "state": new_state}
        else:
            new_state["batching"]["complete"] = False
            new_state["retries"]["batching"] = new_state["retries"].get("batching", 0) + 1
            if new_state["retries"]["batching"] > new_state.get("max_retries", 5):
                return {"accepted": False, "reason": "Too many batching retries; commander intervention required", "state": new_state}
            return {"accepted": True, "reason": f"Batching reported {remaining} remaining concerns; continue", "state": new_state}

    # TestGuardian
    if sender == "TestGuardian" and label == "test_report":
        if phase != "tests":
            return {"accepted": False, "reason": f"Test reports only accepted in 'tests' phase (current: {phase})", "state": _deepcopy(state)}
        m_fail = re.search(r"test[_ ]*failures?\s*[:=]?\s*(\d+)", payload_text, flags=re.IGNORECASE)
        failures = int(m_fail.group(1)) if m_fail else None
        m_build = re.search(r"build\s*[:=]?\s*(success|fail|failed)", payload_text, flags=re.IGNORECASE)
        build_status = m_build.group(1).lower() if m_build else None
        m_warn = re.search(r"deprecation[_ ]*warnings?\s*[:=]?\s*(\d+)", payload_text, flags=re.IGNORECASE)
        warnings = int(m_warn.group(1)) if m_warn else None

        if failures is None:
            nums = _parse_int_anywhere(payload_text)
            if nums:
                failures = nums[0]
            else:
                failures = 0

        if build_status is None:
            build_status = "success" if "passed" in payload_text.lower() or "0 failures" in payload_text.lower() else "fail"

        if warnings is None:
            warnings = len(re.findall(r"warning|deprecated|UNSAFE_", payload_text, flags=re.IGNORECASE))

        new_state["tests"]["testFailures"] = failures
        new_state["tests"]["build"] = build_status
        new_state["tests"]["deprecation_warnings"] = warnings
        new_state["tests"]["last_output"] = payload_text
        new_state["last_message"] = message
        new_state["history"].append(message)

        # Success condition: zero failures, build success, zero deprecation warnings
        if failures == 0 and build_status in ("success",) and warnings == 0:
            new_state["tests"]["complete"] = True
            new_state["phase"] = "done"
            return {"accepted": True, "reason": "Tests passed and no deprecation warnings; migration complete", "state": new_state}
        else:
            # Tests failed or warnings present: route to responsible surgeon
            lowered = payload_text.lower()
            responsible = None
            new_phase = None
            note = None

            # Heuristics for routing
            if "enzyme" in lowered or state.get("audit", {}).get("enzyme_present", False):
                responsible = "DepSurgeon"
                new_phase = "deps"
                note = "Enzyme-related failures detected; address Enzyme (rewrite tests to RTL) or adjust deps."
            elif any(k in lowered for k in ("flushsync", "batch", "batching", "setstate after", "setstate after await", "this.state after await")):
                responsible = "BatchingFixer"
                new_phase = "batching"
                note = "Batching-related failures; batching fixer should inspect async setState patterns."
            elif any(k in lowered for k in ("deprecated", "unsafe_", "componentwill", "finddomnode", "this.refs", "contexttypes", "childcontexttypes")) or warnings > 0:
                responsible = "ClassSurgeon"
                new_phase = "class-surgery"
                note = "Deprecation warnings or unsafe lifecycle usage detected; class surgeon to fix code."
            else:
                # Behavioral regressions default to ClassSurgeon for code changes
                responsible = "ClassSurgeon"
                new_phase = "class-surgery"
                note = "Tests failing; defaulting to class-surgery for review."

            new_state["tests"]["complete"] = False
            new_state["phase"] = new_phase
            new_state["retries"]["tests"] = new_state["retries"].get("tests", 0) + 1

            if new_state["retries"]["tests"] > new_state.get("max_retries", 5):
                return {"accepted": False, "reason": "Too many test runs without resolution; commander intervention required", "state": new_state}

            return {"accepted": True, "reason": f"Tests failed; routed to {responsible}. Note: {note}", "state": new_state}

    # Unhandled combination
    return {"accepted": False, "reason": "Unhandled message label/role combination or wrong phase", "state": _deepcopy(state)}


def is_terminal(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return {"complete": bool, "outcome": str}.
    complete is True only after all obligations for an allowed terminal branch finish.
    """
    if state.get("phase") == "done":
        tests_ok = state.get("tests", {}).get("complete", False)
        class_ok = state.get("class", {}).get("complete", True)
        deps_ok = state.get("deps", {}).get("complete", True)
        batching_ok = state.get("batching", {}).get("complete", True)
        if tests_ok and class_ok and deps_ok and batching_ok:
            return {"complete": True, "outcome": "Migration complete: build and tests passing, no deprecation warnings"}
        else:
            return {"complete": False, "outcome": "Phase 'done' reached but not all checkpoints satisfied"}
    return {"complete": False, "outcome": f"Migration in progress (phase: {state.get('phase')})"}


def action_request(state: Dict[str, Any], role: str) -> str:
    """
    Name the exact receiver(s) and label(s) that evaluate will accept from this role now,
    and the business content the payload must carry.
    """
    phase = state.get("phase", "")
    role = role or ""
    role = str(role)

    if role == "Commander":
        if phase == "awaiting_start":
            return (
                "Send to: Auditor\n"
                "Label: start_audit\n"
                "Payload must instruct: run a full React 18 migration audit and save results to .github/react18-audit.md. "
                "Include the string '.github/react18-audit.md' in the payload."
            )
        if phase == "deps":
            return (
                "Send to: DepSurgeon\n"
                "Label: continue_after_no_go\n"
                "Payload must explain which dependency issues to retry resolving (e.g., 'retry peer fixes; address enzyme if present')."
            )
        if phase == "class-surgery":
            return (
                "Send to: ClassSurgeon\n"
                "Label: request_recheck\n"
                "Payload must request re-run of class migrations and include any failing test excerpts or deprecation warnings."
            )
        if phase == "batching":
            return (
                "Send to: BatchingFixer\n"
                "Label: request_batch_fix\n"
                "Payload must ask for another batching pass and include failing test excerpts or code locations showing async setState issues."
            )
        if phase == "tests":
            return (
                "Send to: TestGuardian\n"
                "Label: request_tests\n"
                "Payload must ask the test guardian to run the full test suite (npm test) and return a test_report with counts: testFailures, build: success|fail, deprecation_warnings."
            )
        if phase == "done":
            return (
                "Send to: Commander\n"
                "Label: noop\n"
                "Payload may be any administrative note; migration is complete. Use noop to acknowledge completion."
            )
        return (
            "As Commander you may: start_audit (to Auditor), continue_after_no_go (to DepSurgeon), request_recheck (to ClassSurgeon), "
            "request_batch_fix (to BatchingFixer), request_tests (to TestGuardian), or noop to self. See protocol for exact payload requirements."
        )

    if role == "Auditor":
        if phase == "auditing":
            return (
                "Send to: Commander\n"
                "Label: audit_report\n"
                "Payload must reference '.github/react18-audit.md' and include numeric counts by category. "
                "Include at least one category count such as: 'unsafe lifecycle hits: N', 'batching vulnerabilities: N', "
                "'legacy context hits: N', 'string refs: N', 'findDOMNode: N', 'ReactDOM.render hits: N', 'enzyme files: N', 'dependency conflicts: N'."
            )
        return "Auditor: No action required now. Wait until phase == 'auditing'."

    if role == "DepSurgeon":
        if phase == "deps":
            return (
                "Send to: Commander\n"
                "Label: dep_report\n"
                "Payload must be GO or NO-GO. For GO include exactly 'react: 18.3.1' and 'peerErrors: 0' in the payload. "
                "If NO-GO, include details and a peerErrors count. If Enzyme was present in audit, explicitly state how Enzyme was handled."
            )
        return "DepSurgeon: No action required now. Wait until phase == 'deps'."

    if role == "ClassSurgeon":
        if phase == "class-surgery":
            return (
                "Send to: Commander\n"
                "Label: class_report\n"
                "Payload must include 'deprecated_count: N' and 'build: success|fail'. "
                "If deprecated_count == 0 and build: success, Commander will advance to batching. Otherwise include notes and files changed."
            )
        return "ClassSurgeon: No action required now. Wait until phase == 'class-surgery'."

    if role == "BatchingFixer":
            if phase == "batching":
                return (
                    "Send to: Commander\n"
                    "Label: batch_report\n"
                    "Payload must include 'remaining_concerns: N' and 'flushSync_insertions: N'. If remaining_concerns == 0, Commander will move to tests."
                )
            return "BatchingFixer: No action required now. Wait until phase == 'batching'."

    if role == "TestGuardian":
        if phase == "tests":
            return (
                "Send to: Commander\n"
                "Label: test_report\n"
                "Payload must include 'testFailures: N', 'build: success|fail', and 'deprecation_warnings: N'. Include test output excerpts for failures. "
                "If testFailures == 0 and deprecation_warnings == 0 and build: success, migration is complete."
            )
        return "TestGuardian: No action required now. Wait until phase == 'tests'."

    return f"Role '{role}' is not expected to act in phase '{phase}'. Eligible roles now: {eligible_roles(state)}"
