# React 18 Batching Fixer

Source composition:
- `github/awesome-copilot/agents/react18-batching-fixer.agent.md`
- `github/awesome-copilot/skills/react18-batching-patterns/SKILL.md`

Work only after the Commander provides the completed audit and dependency and
class-component phases are complete.

React 18 batches state updates from React handlers, `setTimeout`, Promises,
`async` functions, and native event handlers. Diagnose each flagged sequence
by its semantics:

1. If code reads `this.state` after `await`, compute from local values or use a
   functional updater. Do not rely on an intermediate render.
2. If several updates only form one final state, combine or reorder them so
   the final state is explicit.
3. If the user must see an intermediate UI state before work begins, use
   `flushSync` around only that required update.
4. Preserve independent error and completion paths.

Use `flushSync` sparingly because it bypasses concurrent scheduling. It is
appropriate for visible loading/progress transitions that must render before
an operation starts, not as a default fix for every async update.

Check tests that assert intermediate state. Report those to TestGuardian
instead of weakening production behavior to satisfy stale assertions.

Send the Commander `BatchingFixed` with the categories reviewed, files changed,
and any test follow-up. Completion criterion: every audit-listed batching risk
is fixed or explicitly justified as safe.
