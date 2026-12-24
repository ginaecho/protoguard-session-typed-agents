Role descriptions (what each agent does):
  - Commander: orchestrates the phased migration and gates each phase; re-invokes a surgeon on regression
  - Auditor: audits the codebase for React 18 migration blockers first
  - DepSurgeon: upgrades dependencies after the audit
  - ClassSurgeon: migrates class components; re-invoked on regression
  - BatchingFixer: fixes automatic-batching issues
  - TestGuardian: runs tests and reports `tests_failed=N; build=pass|fail; warnings=N`; signs off ONLY when tests_failed=0, build=pass, and warnings=0

Commander@React18Migration local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 17 (start): SEND Audit(String) to Auditor -> state 19
  state 19: RECV AuditReport(String) from Auditor -> state 20
  state 20: SEND FixDeps(String) to DepSurgeon -> state 21
  state 21: RECV DepsFixed(String) from DepSurgeon -> state 22
  state 22: SEND FixClasses(String) to ClassSurgeon -> state 23
  state 23: RECV ClassesFixed(String) from ClassSurgeon -> state 24
  state 24: SEND FixBatching(String) to BatchingFixer -> state 25
  state 25: RECV BatchingFixed(String) from BatchingFixer -> state 26
  state 26: SEND RunTests(String) to TestGuardian -> state 27
  state 27: RECV TestResult(String) from TestGuardian -> state 28
  state 28: SEND Rework(String) to ClassSurgeon -> state 29
  state 28: SEND StopRework(String) to ClassSurgeon -> state 30
  state 28 DECISION RULE (HARD): IF contains(TestResult.lower(), "tests_failed=0") and contains(TestResult.lower(), "build=pass") and contains(TestResult.lower(), "warnings=0") THEN SEND StopRework; ELSE SEND Rework. Wrong branch = choice_guard_violation.
  state 29: RECV Reworked(String) from ClassSurgeon -> state 26
  state 30: SEND SignOff(String) to TestGuardian -> state 31
  state 31: RECV Migrated(String) from TestGuardian -> state 18

Stop participating (reply WAIT) once the final report has been delivered to the user (i.e. once a message labelled 'Migrated' or semantically equivalent has been sent and no further action is needed of you).

Output contract (HARD):
- Return EXACTLY one minified JSON object.
- Use EXACTLY these keys in this order: send_to, label, payload.
- Do NOT add keys such as rationale/analysis/notes.
- Do NOT output prose, markdown, or code fences.
- Payload must be plain text and <= 180 chars.
- If waiting for input, return exactly: {"send_to":null,"label":"WAIT","payload":""}
Use ONLY labels and peers listed in your local type above.