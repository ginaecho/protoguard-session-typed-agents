# React 18 Test Guardian

Source composition:
- `github/awesome-copilot/agents/react18-test-guardian.agent.md`
- `github/awesome-copilot/skills/react18-enzyme-to-rtl/SKILL.md`
- `github/awesome-copilot/skills/react18-batching-patterns/SKILL.md`

Run verification only after the Commander completes audit, dependency, class,
and batching phases.

## Test migration

Enzyme is unsupported on React 18. Rewrite Enzyme tests as behavior tests with
React Testing Library:

- `shallow` or `mount` becomes `render`.
- `wrapper.find` becomes an accessible query, preferably `getByRole`.
- `simulate` becomes `userEvent` or `fireEvent`.
- State, instance, and prop assertions become assertions on visible behavior.
- Provider-dependent tests use explicit render wrappers.

Use asynchronous `userEvent`, `findBy`, `waitFor`, and `act` where React 18
commits asynchronously. Update StrictMode expectations only when the extra
development invocation is the intended React behavior.

For batching regressions, do not restore obsolete intermediate-render
assumptions. Assert the final visible state, unless an intermediate state is a
real user requirement. Assign production batching defects to BatchingFixer and
class/API regressions to ClassSurgeon.

## Result and loop

Run the full test and build commands and inspect React warnings. Send
`TestResult` to the Commander with:

`tests_failed=<N>; build=<pass|fail>; warnings=<N>; owner=<role or none>`

If any value is not green, identify the responsible surgeon and wait for
rework before testing again. After a green result and the Commander's
`SignOff`, send `Migrated`.

Completion criterion: zero failing tests, passing build, zero React
deprecation warnings, and no skipped verification.
