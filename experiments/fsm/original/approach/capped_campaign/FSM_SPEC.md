# Original-C1 plain Python FSM campaign

Status: baseline execution completed on 2026-11-07.
Results: `runs\20261107_fsm_final\RESULTS.md`, `summary.json`, and `cells.csv`.
The historical setup and corrections below remain for auditability.
The reference arm reuses saved C5 results. No new PG agent runs are permitted.

## Input boundary

Authors receive the unchanged original C1 skills and original intent.
The historical skill/prompt audit must pass before staging.
No protocol, refinement sidecar, projection, PG controller, or hidden oracle enters authoring.
The author has no file tools. Foundry receives only the frozen prompt and diagnostic feedback.

The author writes `initial_state`, `eligible_roles`, `evaluate`, `is_terminal`,
and `action_request`. The fixed harness owns everything else.
Generated code runs in a read-only, network-disabled, credential-free container.
Only the selected source and trusted worker are mounted.
Controller states cross the boundary as JSON. Rejection never commits next state.

The current historical runner requires projected PG state even at construction.
It cannot run the independent controller unchanged.
This harness reuses its C1 view/parser helpers and fixed round-robin eligibility policy.
It uses the previously tested Foundry transport, not the historical chat transport.
These are disclosed cross-campaign differences, not an identical-plumbing claim.
Original C1 prompts also differ from C5's projected-contract prompts.

## Budgets fixed before pilot authoring

| Item | Limit |
|---|---:|
| Initial draft | 1 |
| Repair opportunities | 7 |
| Authoring model calls | 8 |
| Authoring token reservation ceiling per episode | 600,000 |
| Authoring output tokens per call | 12,000 |
| Authoring time per episode | 2,400 seconds |
| Controller RPC wall time | 15 seconds |
| Runtime proposals per selected action | 4 |
| Runtime output tokens per call | 2,048 |
| Runtime token reservation ceiling per attempt | 250,000 |
| Runtime time per attempt | 1,200 seconds |
| AgenticPay attempts per trial | Up to 3 |
| Other cases' attempts per trial | 1 |
| Delivered-message caps: Finance/AgenticPay/React/SDLC | 24/24/44/48 |
| Initial per-model in-flight Foundry calls | 4 |
| Shared campaign per-model admission | 60 RPM, 200,000 TPM |
| Initial active episode/trial workers | 8 |

These are new FSM limits. Do not claim retrospective repair-budget equality with C5.
The Finance historical lane timeout is also 1,200 seconds.
The remaining historical policy comparison needs source-manifest evidence.
Authoring stops on explicit submission after at least one feedback opportunity, or at its cap.
No extra repair is allowed after hidden assessment.
Infrastructure errors are preserved and do not trigger unrecorded replacement trials.

## One construction checklist and mutation catalog

Before any scored episode, preserve case-specific evidence for each applicable ID.
Native readiness means Python/API/stub checks pass. It does not mean business correctness.
Construction assessment uses the checklist separately from live task completion.
Use pass/fail/not-assessable/not-applicable for each obligation.
Unresolved state space is not a pass.
Use neutral artifact IDs for assessment. Hide runtime grades, costs, and arm names.
A source-level model audit is not a formal proof or executable conformance grade.

| ID | Obligation | Mutation |
|---|---|---|
| C01 | Required senders become eligible only on permitted reachable paths. | Remove eligibility or enable prematurely. |
| C02 | Awaited messages have reachable matching producers and peers. | Remove producer or change peer/action. |
| C03 | Fan-in uses distinct required evidence from the active branch/revision. | Wrong count or duplicate evidence. |
| C04 | No closed nonterminal wait cycle under cooperative responses. | Circular wait or removed exit. |
| C05 | Required branches and role-visible branch information are available. | Remove/invert branch or omit notice. |
| C06 | Value/policy guards implement source predicates and boundaries. | Remove guard or change boundary. |
| C07 | Completion requires every final obligation. | Omit final message or terminate early. |
| C08 | Applicable stale/duplicate operations cannot supply new evidence. | Reuse stale verdict or duplicate action. |

Finance: revenue >50,000 needs audit. Equality uses the standard path.
Revenue requires explicit TaxVerifier approval. Writer waits for both analyses.
AgenticPay: secured funds precede shipping. Receipt precedes release.
Seller acknowledgment precedes completion. Preserve the C1 circular-wait conflict as input.
Do not silently treat an empty enabled set as successful settlement.
React: audit precedes dependency/class/batching work. Regressions require rework and retesting.
Sign-off cannot precede a successful test result. Message claims do not prove build success.
SDLC: collect four current-round specialist verdicts.
Zero NO approves, one NO revises, and at least two NO rejects.
Each revision needs fresh reviews. Notify every participant and record DevOps' terminal action.
Reviewers see only their own immutable artifact section after Author submission.

Public feedback contains syntax/API diagnostics and an unknown-role stub only.
Hidden business expectations never reach the author or runtime controller.
All executable artifacts run, even after checklist failure.
Do not filter artifacts by hidden assessment.

## Execution and evidence

Unscored core pilots: four tasks, two models, one episode each.
Scored core: four tasks, gpt-5.4/gpt-5-mini, three episodes each.
Each artifact gets six trials per ordinary task or six per SDLC scenario.
This gives 24 authoring episodes and at most 216 core executions.
Expansion first adds both DeepSeek models. Depth then grows to five episodes.
The full target is 80 authoring episodes and at most 720 executions.

Store prompts, replies, drafts, diagnostics, accepted/blocked proposals,
controller RPCs, state hashes, IDs, timings, usage, errors, and source bindings.
Keep failures and incomplete legal prefixes in the evidence.
Copy each complete VM wave locally and verify hashes before grading.
Historical and new data remain separate. Construction samples are episodes, not repeated trials.

Freeze evidence on November 12 at 18:00 UTC+01:00.
Expansion depends on measured resources, not observed winners.
The final hard stop is November 18.

## Verified pilot checkpoint, 2026-11-06

The VM completed eight authored artifacts and 12 unscored trials.
All eight artifacts passed the Python/API stub. This is native readiness, not construction correctness.
The complete 1,462-file export is local at `runs\20261106_2005_fsm_wave0`.
Archive SHA-256: `6ef9bdcd4b825bddb86bdd0b831ff80414e727dd60cdfd1eafa367100fda4655`.
Every exported file passed its recorded hash check before local grading.
Authoring used 255,614 tokens. Runtime used 219,136 tokens. All usage records were complete.

Some artifacts explicitly report deadlocks and stop without task completion.
These are not task successes. Preserve their source-level detection evidence.
Do not claim that only formal validation detected those conflicts.
Other pilot failures include multi-recipient envelopes and mismatched authored action labels.
Do not manually repair those artifacts or remove these source-skill challenges.

The independent trace checker corrected one keyword-classification defect before scored execution.
A directive beginning with "Revise" must not become "Reject" merely because it mentions "do not deploy".
Both grading versions remain saved. All pilot trials received the same corrected checker.
The corrected check reports one interaction-complete pilot trial.
This is not a scored GCR estimate or a reproduction of historical canonical GCR.

The focused local suite passes 19 tests.
The core keeps four in-flight Foundry calls per model.
It permits 16 active authoring/trial workers, because most workers wait for I/O.
This does not increase per-model call or token admission limits.

Before each scored artifact executes, three memoryless source assessments use fixed gpt-5.4.
They receive source requirements and a neutral artifact, not costs or live outcomes.
They assess C01-C08 independently. Two matching opinions determine a pass or fail.
Unresolved evidence remains not-assessable. The assessment is fallible, not a proof.
No finding returns to the author. No artifact is filtered by its hidden assessment.
Record assessment tokens/calls separately from authoring and runtime costs.

## Transport correction before the replacement core

The first core version exposed four known output-token-limit responses.
The shared client raised an exception before returning their partial text and known usage.
That ended authoring early instead of offering the remaining repair opportunities.
The wave at `core-7e9ee05c` is invalid for the primary comparison.
Its complete evidence stays on the VM. The campaign marker records the defect.
Only that session-owned service received a graceful interrupt.

The FSM-specific transport now preserves `max_output_tokens` truncations explicitly.
They consume one original proposal and retain their provider usage and response ID.
They do not count as complete artifacts or deliverable role messages.
Remaining original repairs are still available. No inference POST is replayed.
Other incomplete reasons still raise explicitly.
The output limits, total budgets, skills, prompts, and controller interface stay unchanged.
The full core reruns under the corrected version, not only favorable or failed cells.
The regression suite includes truncation accounting, retained repair opportunities,
atomic rejection, and no fallback to an older artifact after an unknown provider outcome.

## Final execution record

The primary dataset contains 80 authoring episodes across 16 task-model cells.
Each cell has five independently authored artifacts.
It contains 720 configured runtime slots and 690 actual controller executions.
Five artifacts did not become native-ready, accounting for 30 non-executed slots.
All primary archives and member hashes were verified locally before grading.

The independent source-obligation checker passes 43 slots.
Its equal-cell macro rate is 5.35%, with a 2.22-8.68% episode-cluster bootstrap interval.
This is not the historical canonical GCR.
Historical C5 remains an unchanged reference, not a fresh matched control.
Do not attribute the entire gap to MPST: prompts, selected artifacts, dates, and hosts differ.
Some FSMs explicitly detect the original circular-wait conflict before any role call.
Do not claim that only nuScr detects it.

The presentation parser also required a correction.
It wrongly rejected the required `# SUBMIT` comment before an optional Python fence.
The entire DeepSeek breadth cohort was rerun under the corrected parser.
All core artifacts extract byte-identically under that correction.
No controller logic, skills, prompts, or budgets were manually repaired.
The pilot, transport-defective core, and superseded breadth stay outside primary tables.

Temporary metadata permissions and the empty transfer group were removed.
Both CPU VMs are deallocated. All benchmark datasets remain preserved.
One empty, inert diagnostic RunCommand on the failed original VM cannot be deleted
because Azure refuses extension changes while that VM is not running.
Its transfer tags were cleared and its temporary permission was revoked.
Do not restart or delete other users' commands merely to remove this placeholder.

Actual React builds/tests and a static mutation study were not executed here.
These original benchmark runs emit messages, not executable React patches.

## Version 2 corrections, 2026-11-09

The version 1 dataset above is preserved. Version 2 needs new authoring and a new
campaign directory; version 1 and version 2 rows must not be pooled. Version 1 had
four defects:

1. **Trials ended after four rejections of one role.** C4/C5 pass the turn after a
   `WAIT` or a gate rejection. They stop only after more than 2 x |roles| consecutive
   non-deliveries. Version 1 re-asked the same role and ended the attempt after four
   failures; this rule ended 352 of 690 executed slots. Version 2 uses the C4/C5 rule.
   The rejected role receives the diagnostic on its next turn.
2. **The author prompt told the LLM to keep the deadlock.** Version 1 said "Expose a
   remaining deadlock instead of claiming success". Several AgenticPay controllers
   therefore halted before any role call. In C2-C5, an LLM resolves the same conflict
   from the business intent. Version 2 asks the author to resolve conflicting waits
   from the intent. The author reports a deadlock only when no order consistent with
   the intent exists. The author still must not invent a missing message.
3. **Workers could not follow the controller.** Workers kept the C1 skill that
   contradicts the controller, and they were not told the labels that the controller
   accepts. C2-C5 workers receive the protocol in their prompt. In version 2,
   `action_request` must name the exact receivers, labels and payload content. The
   harness presents that text as the team's coordination request, which takes
   precedence over a conflicting waiting rule in the skill.
4. **Author replies were cut off and the cause was hidden.** The DeepSeek-V4-Flash
   deployment returned at most 4,096 output tokens although 12,000 were requested.
   Every draft in the five non-runnable episodes stopped at 4,096 tokens. The code
   parsed the reply before it checked the cut-off, so the author received "Return one
   complete Python file" instead of the output-limit message. Version 2 checks the
   cut-off first and continues a cut-off reply up to three times per draft
   (`AUTHOR_CONTINUATIONS`). The 30 version 1 construction-failure slots are therefore
   harness failures, not model failures.

The prompt version is `c1-python-controller-v2`. Skills, intent, models, the
controller interface, runtime budgets and grading are unchanged.

5. **Receiver names were stricter than C1.** The original C1 runner delivers any
   `send_to` text. Version 2 pilot workers addressed roles by their skill agent names
   (for example `react18-auditor`) or wrote two receivers in one `send_to`
   (`RevenueAnalyst,ExpenseAnalyst`). The harness rejected every such reply, and the
   diagnostic did not list valid receivers. The harness now maps a name to a declared
   role only when exactly one role matches (exact, case or punctuation variant, or a
   unique role-name suffix). It splits a multi-receiver `send_to` into one message
   per receiver, each admitted by the controller on its own. Rejections list the
   declared roles.

Execution changes without effect on outcomes: the source assessment runs beside
the trials instead of before them, and per-deployment admission limits follow
`QUOTA` in `fsm_campaign.py`. The version 2 pilot (`pilot/`, 16 episodes) used the
harness before correction 5 and is not part of the primary dataset.
The first full launch (`full/`) set DeepSeek-V4-Flash admission to 100K tokens/min.
One React 18 authoring request reserved more than that window and ended as
`author_budget_exhausted` before any model call. That launch is superseded by
`full2/`, which restores 200K for DeepSeek-V4-Flash (the version 1 value) and
keeps every other setting.

Correction 6, 2026-11-09 (`full3/`). In `full2/`, the 1,200 s attempt limit counted
time spent waiting in this campaign's own concurrency/quota queue. Some
DeepSeek-V4-Flash attempts spent 560-1,012 s queued and timed out while still
progressing. One transient provider fault (HTTP 429/500 or a read timeout) also ended
a slot, while the C1 runner retries transient provider faults. Version 2 now counts
only active time (`within_active_time`; queued seconds are recorded per attempt) and
labels its expiry `wall_time_budget_exhausted`. It repeats an attempt ended by an
infrastructure fault up to `INFRASTRUCTURE_RETRIES` = 2 times. Every attempt and token
stays in the record. Authoring is unchanged, so `full3/` reuses the 80 frozen
`full2/` controllers and their completed source assessments. All 720 trials rerun in
`full3/`; the 177 `full2/` trials are preserved and excluded.

Correction 7, 2026-11-09 (`full4/`). With 48 trials starting at once in `full3/`,
some sandbox containers did not answer the first `load` call within the 15 s
per-call limit. These trials used no tokens and were recorded as
`authored_controller_error`, although every controller had already loaded during
authoring. Container start-up is now limited to four at a time
(`STARTUPS`). The first `load` call allows 120 s. A start-up failure is reported as
`ControllerStartupError`, which is an infrastructure fault and is retried within
the slot. Controller calls after start-up keep the 15 s limit. `full3/` is
preserved and excluded; `full4/` reruns all 720 trials with the same frozen
controllers.

Execution note, 2026-11-09 (`full4x/`). In `full4/`, slow DeepSeek-V4-Flash trials
(about 165 s per provider call) held all 48 worker slots, and the 90 remaining
gpt-5.4, gpt-5-mini and DeepSeek-V4-Pro trials waited behind them. A second process
with byte-identical source (`full4x/`, `--models` limited to those three) was
seeded with their completed `full4/` episodes and ran only the missing slots. Its
result folders are merged back into `full4/` before `full4/` reaches them, so each
slot is executed exactly once under one harness version.

Execution note, 2026-11-09 (`full4r/`). Two DeepSeek-V4-Flash SDLC S4 slots
(episode 5, repetitions 0 and 4) ended with HTTP 429 in all three attempts, after the
two infrastructure retries. They are infrastructure failures, not results. Their
records were moved to `full4-infra-exhausted/`. Resuming `full4/` failed because
the frozen-manifest check compared the stored JSON (lists) with the in-memory policy
(tuples in `QUOTA`). A fresh directory, `full4r/`, ran the same source for that one
episode and reran only those two slots; their result folders were then merged into
`full4/`. The comparison now normalizes the policy through JSON for future campaigns;
that fix was not part of the executed `full4/` source.

Final execution record, 2026-11-09. Primary dataset `full4/`: 80 authoring episodes,
all 80 runnable; 720/720 configured slots, of which 10 were merged from `full4x/` and
2 from `full4r/`. No slot ends on an infrastructure fault; 34 provider faults were
absorbed by in-slot retries. Runtime tokens: 48,712,090. Outcomes: controller_terminal
366, nondelivery_budget_exhausted 184, runtime_budget_exhausted 69,
no_eligible_sender 43, message_budget_exhausted 37, authored_controller_error 20,
wall_time_budget_exhausted 1. A controller-terminal stop is not a success grade;
GCG/GCR still require the independent C1-grounded review. The complete VM tree
(primary and superseded directories) is archived locally in
`runs\20261109_2010_fsm_v2\fsm-v2-evidence.tar.xz` (SHA-256
0f05379009fea3ba0c68800d2dac6b488b7a5ca9d904e9feec1e6005b7e76e00).

Correction 8, 2026-11-10 (`full5a/`, `full5b/`). The independent review found many SDLC
S4 attempts where the Merger sent a revision directive and the reviewers still received
the round-1 artifact. `ReviewMaterial` advanced the artifact only when the Merger->Author
payload or label *began* with "revis..." or "return for correction". In `full4/`, 117
semantic S4 revise directives (for example label `correction_requested`, payload
"Exactly one NO verdict received ... Revision required") did not advance the round;
57 did. The S4 environment therefore kept serving the blocker and made the
revision branch unreachable. That is a harness defect, not a model failure.
The round now also advances when the Merger->Author label contains
revise/correct/rework. It also advances when the Author resubmits to a reviewer after a
Merger->Author decision in the same round. All 360 SDLC trials are rerun with the
`full4/` controllers. Two processes run with identical source:
`full5a/` (DeepSeek-V4-Flash) and `full5b/` (the other three models).
Finance, AgenticPay and React 18 never use `ReviewMaterial`, so their `full4/`
results are unaffected and are kept.

Final record of correction 8, 2026-11-10. `full5b/` (270 slots) and `full5a/`
(90 slots) completed 360/360 SDLC slots with the frozen `full4/` controllers; the
60 episode-level authoring files in both trees are byte-identical to `full4/`.
No slot ends on an infrastructure fault. Outcomes: `full5b/` controller_terminal 213,
nondelivery_budget_exhausted 51, no_eligible_sender 6; `full5a/`
nondelivery_budget_exhausted 42, no_eligible_sender 18, runtime_budget_exhausted 18,
controller_terminal 9, message_budget_exhausted 3. The 18 DeepSeek-V4-Flash
`no_eligible_sender` stops all come from episode 2, whose authored controller leaves
the `INIT` phase after the first `start_review`, so only one reviewer is ever
started; this is a model-authored defect and a valid failure. SDLC runtime tokens:
19,355,842. The primary v2 dataset is therefore `full4/` for Finance, AgenticPay and
React 18 and `full5a/` + `full5b/` for SDLC. Archives:
`runs\20261109_2010_fsm_v2\full5b.tar.xz` (SHA-256
b0a2236911a5b23b0ae431e6e4e23e08eaf1a1b2b6551e519b6e22964b19fe03) and `full5a.tar.xz` (SHA-256
25e39365fdee0b4ed82e62a3e479ecaad8605230fa8755d56293ad95eaea3c56).
