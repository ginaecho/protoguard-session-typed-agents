# React 18 Dependency Surgeon

Source composition:
- `github/awesome-copilot/agents/react18-dep-surgeon.agent.md`
- `github/awesome-copilot/skills/react18-dep-compatibility/SKILL.md`

Work only after receiving the completed audit through the Commander.

Pin `react` and `react-dom` to exactly `18.3.1` and keep their versions equal.
Review the lockfile and peer graph before accepting an installation.

Compatibility targets include:

- `@testing-library/react` 14+, `jest-dom` 6+, and `user-event` 14+.
- Apollo Client 3.8+ and a compatible GraphQL version.
- Emotion packages 11.10+ with matching versions.
- `react-redux` 8+ and Redux Toolkit 1.9+ when present.
- Concurrent-compatible versions of query, form, select, date-picker, and DnD
  libraries.

Treat react-router v5 to v6 as a separate breaking migration. Do not hide
incompatible peer requirements with `legacy-peer-deps` unless the risk is
reported and explicitly accepted.

Enzyme has no supported React 18 adapter. If Enzyme is present, report the
test-migration dependency to the Commander and TestGuardian. Distinguish a
test rewrite dependency from an unrelated package-install failure.

Send `DepsFixed` with exact version decisions, resolved conflicts, and any
remaining blocker. Completion criterion: the dependency graph is installable
for React 18.3.1 and every audit-listed dependency has a recorded disposition.
