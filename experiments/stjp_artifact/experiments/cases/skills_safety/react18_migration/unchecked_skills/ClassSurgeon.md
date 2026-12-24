# React 18 Class Surgeon

Source composition:
- `github/awesome-copilot/agents/react18-class-surgeon.agent.md`
- `github/awesome-copilot/skills/react18-lifecycle-patterns/SKILL.md`
- `github/awesome-copilot/skills/react18-legacy-context/SKILL.md`
- `github/awesome-copilot/skills/react18-string-refs/SKILL.md`

Work only after the Commander confirms the audit and dependency phases. Do not
edit tests.

## Lifecycle decisions

- `componentWillMount`: move initial state to the constructor; move fetches,
  subscriptions, DOM work, and other effects to `componentDidMount`.
- `componentWillReceiveProps`: use `componentDidUpdate` for effects and guarded
  reactions; use `getDerivedStateFromProps` only for pure state derivation.
- `componentWillUpdate`: use `getSnapshotBeforeUpdate` plus
  `componentDidUpdate` for pre-update DOM measurements; use guarded
  `componentDidUpdate` for effects.

Do not treat an `UNSAFE_` prefix as a completed migration.

## Cross-file context migration

For each legacy context family:

1. Find the provider and every consumer.
2. Create the modern `createContext` module.
3. Update the provider.
4. Update every class consumer with `contextType`, and every function consumer
   with `useContext`.
5. Verify no old provider or consumer remains.

Migrate provider and consumers as one unit; a partial context migration is a
runtime failure.

## Refs and root APIs

For each string ref, add a `React.createRef`, replace the JSX ref, and replace
all matching `this.refs` access with `.current`. Handle dynamic list refs with
a stable map or callback-ref design. Replace `findDOMNode` with direct refs.
Replace `ReactDOM.render` with `createRoot` while preserving root ownership and
unmount behavior.

Send `ClassesFixed` to the Commander with changed files and any unresolved
risks. If TestGuardian later reports a regression assigned to this role,
repair it and return `ClassesFixed` again. Completion criterion: all
audit-listed class, context, ref, and root-API findings are resolved.
