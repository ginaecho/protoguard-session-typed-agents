# C1 system prompts

The system prompt that each of the 23 roles received under configuration C1 (no protocol) in
the main evaluation, saved by the runner at the start of each campaign. Within a benchmark, a
role's prompt was the same in every trial and for every model.

| Folder | Benchmark | Roles |
|---|---|---|
| `finance/` | Finance | ExpenseAnalyst, Fetcher, RevenueAnalyst, TaxSpecialist, TaxVerifier, Writer |
| `agenticpay_settlement/` | AgenticPay | Buyer, Carrier, Escrow, Seller |
| `react18_migration/` | React 18 | Auditor, BatchingFixer, ClassSurgeon, Commander, DepSurgeon, TestGuardian |
| `sdlc_release_gate/` | SDLC | ArchReviewer, Author, DevOps, Merger, QualityReviewer, ResponsibleAIReviewer, SecurityReviewer |

Each prompt contains the task text (a brief distilled from the intent in Finance and
AgenticPay, the full intent in React 18 and SDLC), the descriptions of all roles, the role's own
instructions, the stop condition, and the required output format.

## Execution settings

| Benchmark | Settings file | Limit on delivered messages | Attempts per trial |
|---|---|---|---|
| Finance | `experiments/cases/finance/case.yaml` | 24 | up to 3 |
| AgenticPay | `experiments/cases/skills_safety/agenticpay_settlement/case.yaml` | 24 | up to 3 |
| React 18 | `experiments/cases/skills_safety/react18_migration/case.yaml` | 44 | 1 |
| SDLC | `experiments/cases/skills_safety/sdlc_release_gate_concurrent_withhold_v3/case.yaml` | 48 | 1 |

The settings files also give the roles, the terminal message, and the grading rules. In every
configuration an attempt ends when the number of consecutive turns without an accepted message
exceeds twice the number of roles, when the terminal message is delivered, or at the limit on
delivered messages. C1 to C4 poll the roles in a fixed order; C5 selects among the roles that
have an enabled message. The number of attempts of each trial is recorded in the `attempts`
field of `evidence/*_records.jsonl.gz`.
