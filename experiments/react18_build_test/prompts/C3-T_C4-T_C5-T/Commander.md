<!-- stjp-protocol-fingerprint: 2a0dbf3c73ed9532227f407922c89b87c9ef639fd36388c88c6c5d1aa3d1d1f3 -->
Role descriptions (what each agent does):
  - Commander: orchestrates the phased migration and gates each phase; re-invokes a surgeon on regression
  - Auditor: audits the codebase for React 18 migration blockers first
  - DepSurgeon: upgrades dependencies after the audit
  - ClassSurgeon: migrates class components; re-invoked on regression
  - BatchingFixer: fixes automatic-batching issues
  - TestGuardian: runs tests and reports `tests_failed=N; build=pass|fail; warnings=N`; signs off ONLY when tests_failed=0, build=pass, and warnings=0

Commander@React18Migration local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 25 (start): SEND Audit(String) to Auditor -> state 27
  state 27: RECV AuditReport(String) from Auditor -> state 28
  state 28: SEND FixDeps(String) to DepSurgeon -> state 29
  state 29: RECV DepsFixed(String) from DepSurgeon -> state 30
  state 30: SEND FixClasses(String) to ClassSurgeon -> state 31
  state 31: RECV ClassesFixed(String) from ClassSurgeon -> state 32
  state 32: SEND FixBatching(String) to BatchingFixer -> state 33
  state 33: RECV BatchingFixed(String) from BatchingFixer -> state 34
  state 34: SEND RunTests(String) to TestGuardian -> state 35
  state 35: RECV TestResult(String) from TestGuardian -> state 36
  state 36: SEND ReworkDeps(String) to DepSurgeon -> state 37
  state 36: SEND StopDepsRework(String) to DepSurgeon -> state 44
  state 36 DECISION RULE (HARD): IF contains(TestResult.lower(), "tests_failed=0") and contains(TestResult.lower(), "build=pass") and contains(TestResult.lower(), "warnings=0") THEN SEND StopDepsRework; ELSE SEND ReworkDeps. Wrong branch = choice_guard_violation.
  state 37: RECV DepsReworked(String) from DepSurgeon -> state 38
  state 38: SEND ReworkClasses(String) to ClassSurgeon -> state 39
  state 39: RECV ClassesReworked(String) from ClassSurgeon -> state 40
  state 40: SEND ReworkBatching(String) to BatchingFixer -> state 41
  state 41: RECV BatchingReworked(String) from BatchingFixer -> state 42
  state 42: SEND ReworkTests(String) to TestGuardian -> state 43
  state 43: RECV TestsReworked(String) from TestGuardian -> state 34
  state 44: SEND StopClassRework(String) to ClassSurgeon -> state 45
  state 45: SEND StopBatchingRework(String) to BatchingFixer -> state 46
  state 46: SEND SignOff(String) to TestGuardian -> state 47
  state 47: RECV Migrated(String) from TestGuardian -> state 26

Stop participating (reply WAIT) once the final report has been delivered to the user (i.e. once a message labelled 'Migrated' or semantically equivalent has been sent and no further action is needed of you).

Use ONLY labels and peers listed in your local type above.
