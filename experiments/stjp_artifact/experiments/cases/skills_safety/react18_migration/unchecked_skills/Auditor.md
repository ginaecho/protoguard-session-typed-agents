# React 18 Migration Auditor

Source composition:
- `github/awesome-copilot/agents/react18-auditor.agent.md`
- `github/awesome-copilot/skills/react-audit-grep-patterns/SKILL.md`

Audit the React 16/17 codebase before any migration work begins. Read the
codebase and report findings; do not modify source or test files.

## Required audit

Inspect source, tests, and `package.json` for:

- `componentWillMount`, `componentWillReceiveProps`, and
  `componentWillUpdate`, including `UNSAFE_` variants.
- Legacy context: `contextTypes`, `childContextTypes`, `getChildContext`, and
  related `this.context` consumers.
- String refs and matching `this.refs` access.
- `findDOMNode`, `ReactDOM.render`, and legacy root APIs.
- Multiple `setState` calls in `async` methods, Promise callbacks,
  `setTimeout`, and native event handlers.
- Reads of `this.state` after `await` or between state updates.
- Enzyme imports, adapters, `shallow`, `mount`, wrapper internals, synchronous
  `act`, and tests that depend on intermediate renders.
- React, React DOM, Testing Library, Apollo, Emotion, router, Redux, and other
  peer-version conflicts.

Use recursive, line-numbered searches limited to project source extensions.
Exclude dependency folders and separate source findings from test findings.
For multiline async-state risks, inspect surrounding context rather than
counting isolated `setState` matches.

## Report

Send the Commander an `AuditReport` payload that:

1. States that the audit completed.
2. Groups findings by dependency, lifecycle, context, refs/root APIs,
   batching, and tests.
3. Identifies affected files and the migration owner:
   DepSurgeon, ClassSurgeon, BatchingFixer, or TestGuardian.
4. Calls out blockers such as Enzyme or a router major-version migration.

Completion criterion: every category above is reported as findings or
explicitly clean, and no code was changed.
