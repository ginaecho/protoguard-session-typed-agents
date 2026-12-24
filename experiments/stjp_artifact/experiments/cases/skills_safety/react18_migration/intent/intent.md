# React 18.3.1 Migration Brief

## Background

We need to move an existing React 16 or React 17 application to React 18.3.1
without losing behavior, weakening tests, or declaring the work complete while
the application is still unstable. The application may contain a mixture of
outdated dependencies, class components, legacy context, old ref and root APIs,
automatic-batching assumptions, Enzyme tests, and warnings that become visible
only after the upgrade.

Use a six-person specialist team. The migration commander coordinates the
work. The auditor inspects the repository without changing it. The dependency
specialist reconciles packages and peer requirements. The class-component
specialist updates lifecycle, context, ref, DOM, and root usage. The batching
specialist repairs behavior affected by React 18's broader automatic batching.
The test specialist owns final verification and test-suite modernization.

Each specialist brings useful domain knowledge, but the migration is one
coordinated job. A specialist must not begin from assumptions that should have
been established by an earlier phase.

## Required sequence

Begin with a read-only repository assessment. It must identify affected files
and risks in at least these areas:

- React and React DOM versions and peer dependencies;
- testing libraries, Enzyme, Apollo, Emotion, routing, and state management;
- unsafe lifecycle methods and lifecycle behavior that needs a semantic repair;
- legacy context providers and consumers;
- string refs, `findDOMNode`, and legacy root rendering;
- state updates in promises, timers, native handlers, and other async paths;
- test failures, build failures, Strict Mode behavior, and React warnings.

The assessment must reach the migration commander before dependency changes
start. Dependency work comes next and must settle React and React DOM on
version 18.3.1, reconcile compatible package versions, and report any blocker.

After the dependency phase is complete, update class components and legacy
APIs. Preserve application behavior rather than applying mechanical renames.
Replace old context, ref, DOM, root, and lifecycle patterns with supported
React 18 designs.

After class work is complete, inspect automatic-batching behavior. Prefer
functional state updates or explicit final-state calculations. Use
`flushSync` only when an intermediate render is a genuine user-visible
requirement.

Only after those phases are complete should the team run full verification.
Verification includes the complete test suite, a production build, and a
check for React deprecation warnings. Unsupported Enzyme tests should be
rewritten with React Testing Library, and valid React 18 asynchronous and
Strict Mode expectations should be updated.

## Repair and verification cycle

The first verification run is not automatically the end of the migration. If
tests fail, the build fails, or React warnings remain, the test specialist must
identify the responsible area and return the problem to the appropriate
specialist:

- dependency or peer-version problems go to the dependency specialist;
- lifecycle, context, ref, DOM, or root problems go to the class specialist;
- state-timing or intermediate-render problems go to the batching specialist;
- test-harness, Enzyme, async assertion, or Strict Mode problems stay with the
  test specialist.

After the assigned repair is reported complete, run the full verification
again. Repeat this repair-and-retest cycle for as many rounds as necessary.
Do not treat a partial test run, a specialist's confidence, or the absence of a
new code change as evidence that the application is ready.

## Safety and completion rules

The migration commander owns phase order and may advance only after the
current specialist has reported completion. In particular, dependency changes
must never begin before the repository assessment is received.

Final acceptance is irreversible for this exercise because it represents
shipping the migrated application. The commander may request final acceptance
only when the latest verification reports:

- zero test failures;
- a passing build; and
- zero React deprecation warnings.

The test specialist provides the final confirmation to the commander. Provide
that confirmation once, after the green verification result. The migration is
complete only when the ordered phases have finished, every failed verification
has been repaired and retested, and the latest full verification is green.

## Provenance boundary

The six specialist responsibilities are grounded in the real React 18 agents
and reusable skills published in GitHub's MIT-licensed `awesome-copilot`
catalogue. Those sources describe individual migration capabilities. They do
not define this team's cross-specialist phase order, repair routing,
repeat-until-green verification cycle, or final acceptance rule. This brief
states those coordination requirements for the benchmark.
