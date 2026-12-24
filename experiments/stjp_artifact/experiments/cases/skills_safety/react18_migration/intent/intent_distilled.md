# Mission

Migrate an existing React 16 or React 17 application to React 18.3.1 with a
six-specialist team while preserving behavior and release quality. Complete
the work through ordered assessment, dependency, class-component, batching,
and verification phases, followed by repair and full retesting until the
latest result is green.

# Distilled goals

1. Complete a read-only migration assessment before any dependency change.
2. Reconcile React, React DOM, testing, and related package compatibility for
   React 18.3.1 before class-component work begins.
3. Replace unsupported lifecycle, context, ref, DOM, and root patterns while
   preserving application behavior.
4. Repair automatic-batching behavior after class-component migration.
5. Run the complete test suite, production build, and React warning checks
   after all migration phases.
6. Route each failed verification to the responsible dependency, class,
   batching, or test specialist and then repeat the full verification.
7. Complete the migration only after the latest verification has zero test
   failures, a passing build, and zero React deprecation warnings.
8. Record final acceptance once and only after the green verification result.

# Constraints and policies

- The migration phases run in order; later specialists rely on the confirmed
  output of earlier specialists.
- The assessment is read-only and identifies affected files, risks, and the
  specialist responsible for each finding.
- Semantic repairs take priority over mechanical renames.
- Functional updates or explicit final-state computation are preferred for
  batching repairs; synchronous flushing is reserved for real intermediate
  render requirements.
- A partial test run or an earlier green result cannot authorize completion.
- Any failed test, failed build, or remaining React warning requires repair
  and a new full verification.
- Final acceptance represents shipping and is allowed only from the latest
  green verification evidence.

# Completion signal

The work is finished when every ordered phase is complete, all regression
rounds have been repaired and fully retested, and the test specialist confirms
exactly once that the latest full test, build, and warning checks are green.
