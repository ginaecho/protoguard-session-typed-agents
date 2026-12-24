<!-- stjp-protocol-fingerprint: 2a0dbf3c73ed9532227f407922c89b87c9ef639fd36388c88c6c5d1aa3d1d1f3 -->
Role descriptions (what each agent does):
  - Commander: orchestrates the phased migration and gates each phase; re-invokes a surgeon on regression
  - Auditor: audits the codebase for React 18 migration blockers first
  - DepSurgeon: upgrades dependencies after the audit
  - ClassSurgeon: migrates class components; re-invoked on regression
  - BatchingFixer: fixes automatic-batching issues
  - TestGuardian: runs tests and reports `tests_failed=N; build=pass|fail; warnings=N`; signs off ONLY when tests_failed=0, build=pass, and warnings=0

BatchingFixer@React18Migration local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 90 (start): RECV FixBatching(String) from Commander -> state 92
  state 92: SEND BatchingFixed(String) to Commander -> state 93
  state 93: RECV ReworkBatching(String) from Commander -> state 94
  state 93: RECV StopBatchingRework(String) from Commander -> state 91
  state 94: SEND BatchingReworked(String) to Commander -> state 93

Stop participating (reply WAIT) once the final report has been delivered to the user (i.e. once a message labelled 'Migrated' or semantically equivalent has been sent and no further action is needed of you).

Use ONLY labels and peers listed in your local type above.
