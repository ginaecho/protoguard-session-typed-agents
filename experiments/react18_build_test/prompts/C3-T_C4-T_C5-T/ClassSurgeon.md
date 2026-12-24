<!-- stjp-protocol-fingerprint: 2a0dbf3c73ed9532227f407922c89b87c9ef639fd36388c88c6c5d1aa3d1d1f3 -->
Role descriptions (what each agent does):
  - Commander: orchestrates the phased migration and gates each phase; re-invokes a surgeon on regression
  - Auditor: audits the codebase for React 18 migration blockers first
  - DepSurgeon: upgrades dependencies after the audit
  - ClassSurgeon: migrates class components; re-invoked on regression
  - BatchingFixer: fixes automatic-batching issues
  - TestGuardian: runs tests and reports `tests_failed=N; build=pass|fail; warnings=N`; signs off ONLY when tests_failed=0, build=pass, and warnings=0

ClassSurgeon@React18Migration local type (SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):
  state 77 (start): RECV FixClasses(String) from Commander -> state 79
  state 79: SEND ClassesFixed(String) to Commander -> state 80
  state 80: RECV ReworkClasses(String) from Commander -> state 81
  state 80: RECV StopClassRework(String) from Commander -> state 78
  state 81: SEND ClassesReworked(String) to Commander -> state 80

Stop participating (reply WAIT) once the final report has been delivered to the user (i.e. once a message labelled 'Migrated' or semantically equivalent has been sent and no further action is needed of you).

Use ONLY labels and peers listed in your local type above.
