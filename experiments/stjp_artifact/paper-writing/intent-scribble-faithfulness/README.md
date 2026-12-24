---
title: Intent-to-Scribble faithfulness
description: Faithfulness metrics, source-grounded repair, and provisional calibration results, with limits on improvement claims.
ms.date: 2026-09-17
---

# Intent-to-Scribble faithfulness

## Short answer

We measure how much of the intent the protocol preserves, not just whether
nuScr accepts it.

The improvement method is source-grounded review and repair. It finds missing
or incorrect obligations, then revises the protocol.

The detailed method, formulas, complete repair trajectories, score changes,
and lessons are in
[`FAITHFULNESS_METHOD_AND_ITERATIONS.md`](FAITHFULNESS_METHOD_AND_ITERATIONS.md).

**We have not established a reliable overall improvement percentage.** The
corrected batched evaluator has completed the saved one-start calibration
cohort, but the results are mixed and the controls also improve in some cases.
The planned 20-start-per-case campaign has not started.

## 1. How the metric works

Think of the intent as the requested rulebook and Scribble as the written
rulebook. We check both directions.

| Metric | Question | Calculation |
|---|---|---|
| Recall | Did we implement the requested obligations? | `100 * earned requirement credits / protocol-scoped requirements` |
| Precision | Are the protocol's rules justified and compatible with the intent? | `100 * earned commitment credits / extracted protocol commitments` |
| Faithfulness F1 | How well do we satisfy both? | `2 * Precision * Recall / (Precision + Recall)` |

All three scores use a 0-100 scale. If both precision and recall are zero,
F1 is zero. If either component is unknown, F1 remains unavailable.

### Recall detects omissions and incorrect implementations

We use a frozen, source-linked checklist. Each protocol-scoped requirement
receives one assessment.

| Assessment | Credit |
|---|---|
| Yes | 1 |
| Partial | 0.5 |
| No | 0 |
| Unknown | Unavailable, not zero |

An unknown requirement makes recall and F1 unavailable.
Requirements concerning external reality are outside the protocol score.
For example, a message reporting delivery does not prove physical delivery.

### Precision detects invented or restrictive rules

Code extracts commitments from each candidate: messages, branches,
participant-causal ordering, loops, and supported refinement guards.
Textual adjacency alone is not a causal dependency.

For each commitment, the independent judge assesses two properties.

1. Grounding: Does the intent or an allowed implementation detail justify it?
2. Compatibility: Does it preserve the intent's constraints and permitted behavior?

Both use the same credit scale as recall. A commitment receives the lower
of its grounding and compatibility credits. A justified message with an
incompatible ordering cannot receive full credit. An unknown assessment
makes precision and F1 unavailable.

The inventory fixes the denominator for each candidate. Different candidates
can have different denominators. The judge cannot omit inconvenient commitments
or choose a smaller denominator.

### Deterministic checks and semantic judgments remain separate

| Component | Responsibility |
|---|---|
| Code | Extract commitments, check evidence IDs and completeness, and calculate F1 |
| Independent LLM judge | Assess semantic coverage, grounding, and compatibility |
| Docker nuScr | Check formal properties and role projection |
| Refinement checks | Check the supported refinement representation separately |

F1 is an evidence-backed semantic assessment, not a mathematical proof of
faithfulness. Evidence-ID checks establish provenance, not semantic entailment.
A high F1 can coexist with formal invalidity.

Requirements and commitments are averaged without priority weighting.
Critical omissions and fault findings therefore remain visible beside the
average. Positive and negative behavioral witnesses are separate judge
assessments, not executable proofs or additional terms in F1.

### The corrected evaluator preserves the metric

The previous evaluator could return an incomplete commitment inventory for
large candidates. Missing assessments cannot support a complete score.

The corrected evaluator grades precision in batches of at most 24 commitments.
A separate request assesses recall and behavioral witnesses.
Code verifies that the batches cover the complete original inventory exactly.
A missing, duplicate, or invalid assessment prevents a complete candidate score.
It does not reduce the denominator or produce a partial aggregate.

Batching changes evaluation delivery, not the F1 formula or denominator.
Repairing the evaluator is not evidence that the protocol-repair method improves.
Old and corrected evaluator scores must not be blended into one comparison.

### Set-aware v6 for finite alternative orders

Evaluator v5 exposed a precision-granularity defect on SDLC. The protocol
represented four independent reviewer completions by enumerating all
`4! = 24` orders because the restricted language and nuScr do not support
`par`. Recall correctly credited the complete set, but precision judged
branch-local order edges separately. It could therefore call one fixed edge
incompatible even though the other 23 branches preserved every alternative.

The versioned v6 evaluator fixes this specific inconsistency without changing
frozen v5. Its deterministic inventory first proves that:

1. There are exactly `n!` alternatives.
2. Every alternative contains the same `n` events exactly once.
3. The observed orders equal the complete permutation set.
4. Every selector is distinct.
5. Every branch has the same continuation after those events.

Only after these checks pass does v6 normalize the alternatives. It collapses
duplicate branch contexts, removes only internal ordering edges between the
set members, and adds one `order_set` commitment. Messages, external causal
edges, branches, recursion, and refinements remain explicit. Missing,
duplicate, or behavior-changing alternatives fail normalization rather than
receiving set-aware credit.

The SDLC binding is explicit and versioned. It maps `REL-08` to the four
reviewer-verdict events. This is not general inference of concurrency from
arbitrary syntax. It is a deterministic adapter for an approved finite
alternative set. Formal validity remains a separate nuScr result.

## 2. What the improvement approach is

```text
Original intent -> initial Scribble draft
                           |
                           v
       Source-grounded review + compiler diagnostics
                           |
                           v
                    Targeted revision
                           |
                           v
              Repeat for three revision rounds
```

For every explicit obligation, the reviewer creates this chain:

```text
Source quote -> responsible roles -> current protocol evidence -> gap -> repair
```

The reviewer checks:

* Missing messages, branches, guards, and completion notices.
* Wrong ordering, authorization, or value constraints.
* Whether each role knows enough to take its next action.
* Unsupported restrictions added by the draft.

Repairs preserve covered behavior and avoid inventing business policy.
New communication must serve a source obligation or necessary protocol
knowledge propagation. The revision step rechecks the reviewer's conclusions
against the source and compiler diagnostics.

**This is structured prompting and iterative repair, not model-weight training
or fine-tuning.**

The frozen scoring checklist and final judge scores do not reach the repair
model. Generation finishes before independent grading within each case.
The method does not repeatedly ask the grading judge how to increase its score.

### Four conditions share the same initial draft

| Condition | What changes the draft? |
|---|---|
| `one_shot` | Nothing |
| `compiler_repair` | Formal diagnostics |
| `generic_revision` | General review plus formal diagnostics |
| `faithfulness_repair` | Explicit obligation-by-obligation review plus formal diagnostics |

The generic control tests whether structured review helps beyond spending
more revision effort. Matching revision opportunities does not guarantee
equal tokens, latency, or cost.

There is no semantic best-of selection. Every proposal and retained candidate
remains recorded. A formally valid retained candidate rejects a formally invalid
revision. An invalid candidate can still be replaced during repair.
Compiler repair records no-op rounds once its retained candidate is valid.
Identical candidates reuse their judgment rather than receiving favorable rerolls.

## 3. How faithfulness can increase

### Concrete example

The AgenticPay intent requires:

1. Seller confirms receipt of released payment to Escrow.
2. Escrow then explicitly notifies Buyer of completion.

Consider an illustrative failure: a draft releases payment but omits both
messages. This is a hypothetical example, not an observed AgenticPay failure.

nuScr could accept that shorter protocol. However, recall loses credit because
the intent requires those obligations.

The structured reviewer identifies the omissions. Adding correctly ordered
confirmation and completion messages can increase recall without reducing
precision. F1 then increases.

This explains the mechanism. It does not guarantee that every revision improves.

### Corrected v5 saved-cohort results

The live v5 regrade completed on 2026-09-16 after a disclosed recovery from
one Azure HTTP 500, one transport timeout, and two malformed judge responses.
The original stopped run remains unchanged. Every failed response is preserved
with its hash; successful request caches were reused rather than rerun.

Of 36 planned unique candidates, 35 have complete scores and one Finance
candidate remains inventory-unknown because the refinement name
`FetchRevenueData` cannot be resolved. No candidate is failed or pending.

The table reports retained initial and round-3 candidates. It is a one-start
calibration, so each known change has `n = 1` and does not establish a
population effect.

| Case | Condition | Initial F1 | Final F1 | Change | Final recall | Final precision | Final nuScr status |
|---|---|---:|---:|---:|---:|---:|---|
| AgenticPay | `one_shot` | 100.00 | 100.00 | 0.00 | 100.00 | 100.00 | Valid |
| AgenticPay | `compiler_repair` | 100.00 | 100.00 | 0.00 | 100.00 | 100.00 | Valid |
| AgenticPay | `generic_revision` | 100.00 | 100.00 | 0.00 | 100.00 | 100.00 | Valid |
| AgenticPay | `faithfulness_repair` | 100.00 | 100.00 | 0.00 | 100.00 | 100.00 | Valid |
| Finance | `one_shot` | Unknown | Unknown | Unknown | Unknown | Unknown | Invalid |
| Finance | `compiler_repair` | Unknown | 79.64 | Unknown | 75.00 | 84.88 | Invalid |
| Finance | `generic_revision` | Unknown | 94.74 | Unknown | 100.00 | 90.00 | Valid |
| Finance | `faithfulness_repair` | Unknown | 81.15 | Unknown | 92.86 | 72.06 | Invalid |
| React 18 | `one_shot` | 98.88 | 98.88 | 0.00 | 100.00 | 97.79 | Invalid |
| React 18 | `compiler_repair` | 98.88 | 92.34 | -6.55 | 92.11 | 92.57 | Invalid |
| React 18 | `generic_revision` | 98.88 | 100.00 | +1.12 | 100.00 | 100.00 | Invalid |
| React 18 | `faithfulness_repair` | 98.88 | 95.95 | -2.94 | 100.00 | 92.21 | Invalid |
| SDLC | `one_shot` | 84.89 | 84.89 | 0.00 | 80.77 | 89.45 | Invalid |
| SDLC | `compiler_repair` | 84.89 | 68.24 | -16.65 | 80.77 | 59.08 | Invalid |
| SDLC | `generic_revision` | 84.89 | 84.72 | -0.17 | 92.31 | 78.29 | Invalid |
| SDLC | `faithfulness_repair` | 84.89 | 88.03 | +3.14 | 92.31 | 84.13 | Invalid |

The corrected calibration does not show monotonic or universal improvement.
Faithfulness repair improves SDLC, ties at the AgenticPay ceiling, regresses
on React, and has no known initial-to-final Finance pair. Generic revision
outperforms it on the final Finance and React scores. These observations are
diagnostic only; the 20-start campaign is required for comparative claims.

### Four-case repair-to-gate development results

The repair-to-gate method was exercised on Finance, AgenticPay, React 18, and
SDLC on 2026-09-16 and 2026-09-17. These are method-development trajectories,
not blinded benchmark results. The semantic reviewer returned structured
learning points to generation, and a passing retained candidate received a
fresh independent final assessment.

| Case | Final status | nuScr | Repair reviewer (R / P / F1) | Independent reviewer (R / P / F1) |
|---|---|---|---|---|
| Finance | Pass | Valid | 100.00 / 89.13 / 94.25 | 100.00 / 88.04 / 93.64 |
| AgenticPay | Pass | Valid | 100.00 / 100.00 / 100.00 | 100.00 / 100.00 / 100.00 |
| React 18 | Pass | Valid | 100.00 / 91.86 / 95.76 | 100.00 / 89.53 / 94.48 |
| SDLC | Pass with set-aware v6 | Valid | 100.00 / 100.00 / 100.00 | 100.00 / 100.00 / 100.00 |

The final candidate hashes and evidence directories are:

| Case | Candidate SHA-256 | Final evidence |
|---|---|---|
| Finance | `f7d94b0dd0144c4760359c0fcd2d7d7fb871c17dcbfb1b2ee5f9e7199f37e6aa` | `.copilot\finance_repair_to_gate_20260916T203000Z` |
| AgenticPay | `de83c3d682256bf4ab4caffc70656f19c897d48f7f6e2a0cc413c1f3dfa29d3d` | `.copilot\agenticpay_repair_to_gate_20260916T212000Z` |
| React 18 | `815b2d969117367b0abe3b8e654cd894b64b112f43dfa10e11ff8a197a4270de` | `.copilot\react18_full_team_reverification_gate_20260917T001500Z` |
| SDLC | `2bce911afa51d40a048013c35b28f2c7b43595db2d7fd4978cdade827f8c6029` | `.copilot\sdlc_order_set_v6_20260917T054339Z` |

The passing SDLC source is tracked as
`paper-writing\intent-scribble-faithfulness\sdlc_order_set_v6_candidate.scr`.

AgenticPay already satisfied the gate at its reused initial candidate. Its
fresh independent reviewer also returned 100.00 recall, precision, and F1.

React 18 required multiple preserved attempts. The first five-repair run and
an eight-repair continuation remained formally invalid. A later continuation
found a formally valid candidate but timed out during v5 request
`precision-B0002`; all completed attempts and the timeout were preserved.
The accepted candidate keeps repair ownership with the responsible specialist
and makes the full team participate when full verification restarts. It passed
nuScr, all protocol MUSTs, all protocol witnesses, and both semantic gates.

SDLC first exposed the v5 limitation described above. The failed v5 candidate
and judgment remain preserved at
`.copilot\sdlc_permutation_gate_20260916T231500Z`. The set-aware v6 revision
then repaired three genuine candidate defects: verdicts now require an
unambiguous `OK` or `NO` prefix plus a nonempty reason without requiring one
specific separator; exactly one `NO` selects revision exclusively; and two or
more `NO` verdicts select rejection exclusively. Revision and rejection both
send explicit `NoDeploy`; `AgainDevOps` remains before the revision
withholding sequence so DevOps can distinguish recursion from termination.

The first v6 assessment was formally valid but failed honestly at recall
92.31, precision 98.95, and F1 95.52. It found the missing exclusive branch
guards and the separator overconstraint. That failed evidence is preserved at
`.copilot\sdlc_order_set_v6_20260917T053419Z`. After the targeted repair, the
candidate remained nuScr-valid. Its v4 inventory contained 240 units,
including one complete 24-order set. Both the repair reviewer and a fresh
independent reviewer returned 100.00 recall, precision, and F1. All seven
protocol witnesses passed; the external-reality witness remained
`not_assessed` as designed.

The final verification runs recorded the following measured judge usage. These
figures exclude reused earlier assessments and therefore are not total
trajectory cost.

| Case | Calls | Input tokens | Output tokens | Reported cost |
|---|---:|---:|---:|---|
| Finance | 3 | 45,845 | 9,093 | Unknown; no price table configured |
| AgenticPay | 2 | 12,411 | 3,735 | Unknown; no price table configured |
| React 18 | 14 | 267,356 | 35,249 | Unknown; no price table configured |
| SDLC v6 passing run | 22 | 571,874 | 54,919 | Unknown; no price table configured |

The complete React 18 trajectory used 18 generator calls and 97 judge call
attempts, including one timeout. Measured usage was 68,717 generator input
tokens, 12,056 generator output tokens, 1,798,343 judge input tokens, and
249,406 judge output tokens. The earlier SDLC five-repair run plus its v5
exhaustive-order assessment used five generator calls and 180 judge calls,
with 79,564 generator input tokens, 11,854 generator output tokens, 4,015,566
judge input tokens, and 561,113 judge output tokens. The first failed v6
assessment added 11 judge calls, 284,298 input tokens, and 30,159 output
tokens. The passing v6 run added 22 judge calls because it performed both
repair review and fresh independent verification. Applying the same public
retail rates used for the corrected v5 report gives an estimated USD 3.385876
for the passing v6 run, before agreement-specific pricing; the persisted run
itself reports cost as unknown because no price table was configured.

#### Finance trajectory

The original candidate was formally invalid and could not receive a semantic
score. Its refinement placed a `FetchRevenueData` guard at `TaxVerifier`,
although that role never received the value.

The revised loop made three important corrections:

1. It reads the complete v5 score from `assessment.aggregate.score`.
2. It retains the strongest candidate and rejects semantic or formal regressions.
3. It distinguishes harmful additions from compatible implementation details.

The final retained candidate has SHA-256
`f7d94b0dd0144c4760359c0fcd2d7d7fb871c17dcbfb1b2ee5f9e7199f37e6aa`.
nuScr accepted it, all 14 protocol-scoped MUST requirements received full
recall credit, and all five protocol witnesses passed.

| Assessment | Recall | Precision | Semantic F1 | Combined gate |
|---|---:|---:|---:|---|
| Repair reviewer | 100.00 | 89.13 | 94.25 | Pass |
| Independent final reviewer | 100.00 | 88.04 | 93.64 | Pass |

The remaining precision deductions concern compatible implementation choices,
such as payload encodings and participant-local ordering where the source does
not prescribe one exact sequence. The gate reports these deductions in F1. It
does not treat them as unsupported business behavior when compatibility is
`yes`. Grounding `no` or `unknown`, incompatible ordering, contradictions,
overconstraints, failed witnesses, missing MUST requirements, incomplete
assessment, or formal invalidity still blocks acceptance.

The retained-candidate run is
`.copilot\finance_repair_to_gate_20260916T181500Z`. The final independently
verified result is
`.copilot\finance_repair_to_gate_20260916T203000Z`.

The prototype showed measurable improvement from an unscorable, formally
invalid candidate to a formally valid candidate with 100% recall and
independent F1 of 93.64. This one Finance trajectory establishes feasibility.
It does not yet establish a population effect or superiority over another
repair condition.

The complete recovery artifact is
`.copilot\faithfulness_roundwise_v5_recovery_20260916T110411Z`. Its final
payload manifest contains 383 files and has SHA-256
`7b2139875948c653820eea6cee1f8a4937bf46f106bc14b05aa4a2bf191d4daf`.
The cache ledger records 334 provider responses with measured usage:
6,490,757 input tokens, 1,064,637 output tokens, and 76,450 cached input
tokens. At the applicable public Azure retail rates, the estimated cost is
USD 46.980548. The HTTP 500 and timeout reported no token usage, so any
provider-side billing for those two failed requests is not included.

### Historical old-evaluator calibration results

> [!WARNING]
> These are provisional old-evaluator results from one independent start per
> case. They are not corrected-evaluator results or a completed 20-start
> benchmark. The table describes faithfulness-repair trajectories.

| Case | Observed semantic F1 | Interpretation |
|---|---|---|
| Finance | Initial unknown; rounds 1-3: 92.31 -> 100 -> 99.63 | Improvement followed by regression. No initial-to-final gain is available. Final formally invalid. |
| AgenticPay settlement | Initial and rounds 1-3: 100 -> 100 -> 100 -> 100 | Ceiling: no measured improvement. Retained candidates formally valid. |
| React 18 migration | Initial 91.43; final 100 | +8.57 points, but generic revision also reaches 100. Final formally invalid. |
| SDLC release gate | Evaluation incomplete | No complete improvement trajectory is available. |

For React, the old-evaluator final comparison is:

| Condition | Final semantic F1 | Formal validity |
|---|---:|---|
| `one_shot` | 91.43 | Invalid |
| `compiler_repair` | 96.86 | Invalid |
| `generic_revision` | 100.00 | Invalid |
| `faithfulness_repair` | 100.00 | Invalid |

The React compiler-repair round-1 judgment remains explicitly unknown after
an evaluation error. Its known final score does not erase that missing round.
Finance's initial inventory is unavailable because of an unknown refinement
name, `FetchRevenueData`.

SDLC also has a semantic calibration concern. Its intent requires independent
verdicts to finish in any order at a shared receiver. Participant-disjoint
sends do not establish that property when the receiver order remains fixed.
Known unsupported nuScr features remain formally invalid or capability-limited,
not successes. The intent must not be weakened to improve a reported score.

### What the 20-start benchmark must establish

For each of the four cases, retain all 20 trajectories, not the best attempt.
Report:

* F1 at the initial draft and rounds 1, 2, and 3.
* Change from the initial draft and from the previous round.
* Counts of improved, tied, regressed, and unknown starts.
* Mean paired gain, uncertainty, and comparisons against both repair controls.
* Formal validity, rejected proposals, and no-op rounds beside scores.

For a known pair:

```text
Initial-to-final gain in points = final F1 - initial F1
Previous-round gain in points = current F1 - previous F1
```

For each comparison across 20 planned starts:

```text
improved + tied + regressed + unknown = 20
```

Unknown pairs remain disclosed. They must not silently disappear from an
"out of 20" success rate. A mean over known pairs must report its effective
sample size. Relative percentage change, if reported, must be labeled
separately and requires a known, nonzero initial score.

## 4. Alignment with the STJP Benchmark Improvement Roadmap

The roadmap defines this upstream sequence:

```text
intent -> protocol fidelity -> protocol validity -> runtime conformance
       -> task completion -> safety -> cost
```

The current faithfulness benchmark implements the first two transitions. It
does not replace the runtime benchmark or combine all stages into one score.
The source for semantic grading is each case's original intent and frozen
annotation. The roadmap defines the experiment design; it is not itself the
case intent supplied to the judge.

### Implemented

| Roadmap capability | Current implementation |
|---|---|
| Reuse the four application cases | Finance, AgenticPay settlement, React 18 migration, and SDLC release gate are the frozen calibration set. |
| Source-linked requirement coverage | Recall grades every protocol-scoped requirement as `yes`, `partial`, `no`, or `unknown`. |
| Detect ungrounded protocol structure | Precision grounding checks every extracted commitment against source evidence or a permitted elaboration. |
| Detect incompatible restrictions | Precision compatibility checks whether each commitment preserves required and permitted behavior. |
| Cover structural protocol meaning | The deterministic inventory includes messages, branches, participant-causal ordering, recursion, continuations, and supported refinement guards. |
| Keep formal and semantic checks separate | Semantic F1 and Docker nuScr validity are stored and reported independently for each candidate appearance. |
| Validate before and during repair | Drafts and proposals retain Scribble/nuScr and refinement results. Compiler diagnostics enter the applicable repair conditions. |
| Compare controlled drafting conditions | `one_shot`, `compiler_repair`, `generic_revision`, and `faithfulness_repair` share the same initial draft in each paired trial. |
| Isolate repair from final grading | Generation completes before independent grading. Final annotations, judgments, and scores do not enter repair prompts. |
| Preserve failed attempts | Invalid proposals, rejected revisions, retained candidates, no-op rounds, and unknown evaluations remain in the evidence. |
| Prevent incomplete semantic denominators | Evaluator v5 grades at most 24 precision commitments per request and requires exact, duplicate-free coverage of the full inventory. |
| Represent complete finite alternative sets | Evaluator v6 deterministically recognizes approved, permutation-complete order sets and scores each set as one commitment without changing frozen v5. |
| Preserve reproducibility | Sources, annotations, prompts, models, validator configuration, request plans, candidate hashes, and run manifests are frozen and persisted. |

The current v5 run is a corrected regrade of the saved one-start calibration
cohort. It evaluates 36 unique candidates. It does not generate new protocols.

### Implemented differently from the roadmap draft

The roadmap proposes `one_shot`, `interrogated`, `validated`, and
`faithfulness_repair`. The current controlled comparison uses:

| Current condition | Relationship to the roadmap |
|---|---|
| `one_shot` | Direct match. |
| `compiler_repair` | Implements the structural-validation comparison proposed as `validated`. |
| `generic_revision` | Adds an effort-matched revision control not named in the roadmap. |
| `faithfulness_repair` | Direct match for source-grounded semantic repair. |

The current experiment does not include a separate `interrogated` condition.
It instead tests whether obligation-by-obligation repair beats both compiler
repair and an effort-matched generic revision.

The roadmap's earlier evaluator also used requirement coverage, ungrounded
interactions, ranked structural checks, and blinded back-translation. The
current v5 metric uses frozen requirement recall plus syntax-inventory
precision. Precision covers ungrounded additions and incompatible restrictions
directly. Blinded back-translation is not a term in v5 F1.

### Not yet implemented or completed

| Roadmap item | Remaining work |
|---|---|
| Blinded back-translation in the headline criterion | Run a separate protocol-only reconstruction and intent comparison. Keep its score separate from v5 F1. |
| Roadmap criterion `back-translation >= 70` | Cannot be claimed from the current v5 run because v5 does not calculate that value. |
| Separate `interrogated` drafting condition | Add a controlled clarification-first arm if this remains part of the paper claim. |
| Twenty independent starts per case | The current run regrades the saved one-start calibration cohort. The planned 4-case x 20-start campaign has not run. |
| Statistical comparison across starts | Report paired gains, uncertainty, improved/tied/regressed/unknown counts, and effective sample sizes after the 20-start campaign. |
| Human calibration of semantic judgments | Independently review requirement interpretations, allowed elaborations, and representative judge decisions. |
| Runtime linkage | Connect faithful-and-valid protocols to conformance, task completion, safety, and cost in the separate runtime benchmark. |
| Information-silo track | The faithfulness evaluator does not test distributed evidence integration. |
| Topology and scalability track | The faithfulness evaluator does not test larger teams or alternative communication topologies. |

### Formal validity and faithfulness

nuScr validity must contribute to the final protocol-success decision.
However, it must not be folded into semantic F1. The two measurements diagnose
different failures:

| Semantic faithfulness | nuScr validity | Interpretation |
|---|---|---|
| High | Valid | The protocol is semantically faithful and formally usable. |
| High | Invalid | The protocol preserves much of the intent but cannot be accepted as an executable protocol. |
| Low | Valid | The protocol is executable but represents the wrong or incomplete intent. |
| Low | Invalid | The protocol fails both semantic and formal requirements. |

Assigning zero F1 to every invalid protocol would hide these distinctions.
The report should therefore retain semantic F1 and formal validity separately,
then add a conjunctive headline gate:

```text
usable_faithful_protocol =
  semantic assessment is complete
  AND all MUST requirements are covered
  AND no ungrounded commitment remains
  AND Scribble/nuScr validity is true
  AND supported refinement validation passes
```

If the paper adopts the roadmap's exact proposed criterion, add:

```text
AND blinded back-translation score >= 70
```

The completed v5 evaluation supports the semantic assessment, requirement
coverage, ungrounded-commitment, and preserved formal-validity fields. It
cannot supply the missing back-translation score. A high-F1 but nuScr-invalid
candidate must not be reported as a successful protocol.

## Evidence scope and current status

| Item | Version or status |
|---|---|
| Metric | `semantic-f1-syntax-inventory-v3` |
| Commitment inventory | `scribble-syntax-commitments-v3` |
| Repair method | `source-obligation-repair-v4` |
| Old evaluator used for the reported scores | `blind-syntax-inventory-judge-v4` |
| Generator deployment | `gpt-5.4` |
| Independent judge deployment | `gpt-5.6-sol` |
| Calibration generation | Complete for the four one-start cases |
| Old calibration grading | Incomplete |
| Corrected batched evaluator | Live saved-cohort regrade complete: 35 scored, 1 inventory-unknown, 0 failed, 0 pending |
| Set-aware SDLC evaluator | `roundwise-source-id-order-set-judge-v6`; repair and independent gates passed |
| Set-aware inventory | `scribble-order-set-commitments-v4`; 240 units including one 24-order set |
| Fresh 20-start-per-case campaign | Not started |

The saved calibration cohort contains 36 unique case/candidate pairs.
Of these, 35 have assessable inventories and one is explicitly unknown.
Offline independent verification passed 30 targeted evaluator tests and
294 related regression tests. These 324 passing tests support implementation
readiness, not semantic accuracy or an improvement claim.

The results above were checked against saved Finance and React inspection
records and the calibration summary used for the explanation.
Raw run artifacts and local inspection reports are not included in this
results-and-explanation document.

The exact four case identifiers are `finance`, `agenticpay_settlement`,
`react18_migration`, and `sdlc_release_gate_concurrent_withhold_v3`.

The present evidence supports a plausible repair mechanism and a measurable
test. It does not establish reliable superiority over generic revision,
monotonic improvement, a population improvement percentage, or complete formal
validity.
