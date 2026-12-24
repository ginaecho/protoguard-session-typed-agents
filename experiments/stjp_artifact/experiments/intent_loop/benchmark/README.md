---
title: Source-grounded intent faithfulness benchmark
description: Source-grounded repair and offline prompt-pack training, with paired live/replay experiments and independent frozen grading.
---

# Source-grounded intent faithfulness benchmark

Improve the protocol's meaning, not only its compilability. This benchmark
compares repair methods against a source-grounded checklist that the translator
does not write or receive.

Live execution is opt-in (`--live --real-validator`) and spends API budget.
Pack building/checking, replay and synthetic smoke are offline. No automatic
annotation approval or weight training is performed. The synthetic smoke tests
the harness; its scripted improvement is not evidence that a model improves.
Existing agent-runtime benchmarks are unchanged.

## Method and controls

Each item/trial starts from one shared initial draft. Every condition receives
the same original intent, without new stakeholder answers.

| Condition | Revision feedback | Stopping rule |
| --- | --- | --- |
| `one_shot` | None | Initial draft only |
| `compiler_repair` | Compiler and emitted-refinement diagnostics | Stop at valid artifact or revision cap |
| `faithfulness_repair` | Compiler diagnostics plus requirement-by-requirement critique from the original intent | Fixed revision cap |
| `generic_revision` | Compiler diagnostics plus general review from the original intent | Same revision cap |

The semantic and generic conditions receive the same number of critique and
revision opportunities. This controls request allowance, **not tokens, latency,
or dollars**. Failed requests can exhaust a condition early. Costs and failures
remain visible. Compiler-only repair does not spend unused opportunities once
the artifact validates.

The last validity-preserving candidate is selected, without consulting the
final judge. If a revision would turn a valid candidate into an invalid one,
the compiler-only acceptance rule rejects that revision and retains the
previous candidate. Invalid candidates may still be replaced so that a repair
can recover validity. The last rejected proposal (up to 4,000 characters), its
SHA-256 and diagnostic (up to 4,000 characters) reach the next critique/revision;
it is never silently substituted for the current artifact. All proposals remain
in `attempts.jsonl`. All generation finishes before final grading starts. The
generation interface
receives only original intent, candidate, stage, round, its own feedback, and
explicitly enabled frozen training context.
It never receives annotation IDs, final judgments, reference protocols, or
descriptive witnesses. No online lesson retrieval or corpus mutation runs here.
Identical candidates for an item reuse one final judgment across arms and
trials, so stochastic regrading cannot create a difference between identical
outputs. Grader failures are cached too, rather than retried selectively.
Freeze adapter prompts, models, settings and lessons in `frozen_config`; that
configuration is hashed and persisted.

Only emitted refinement sidecars are checked during repair. An independent
annotation's demand for a missing guard must not leak into compiler feedback.
After **all** generation finishes, a separate final validation checks
annotation-required guard presence. It is recorded in `final_validations.jsonl`,
and can make the combined success metric fail, but never reaches repair.
`repair_validation` and final `validation` are separate fields in each cell.
The final judge still assesses whether the actual predicates satisfy the source.

### Versioned repair and evaluator

`--method source_grounded` (default, `source-obligation-repair-v4`) asks the
semantic reviewer for source quotes, local obligations, executable evidence,
gaps and a narrow repair plan. It checks who observes an event/value, chooses
a branch and learns that choice before acting. Repairs may add necessary
messages, roles, branches or guards to cover an explicit obligation or enable
MPST knowledge propagation; they may not invent business policy.

`--method legacy` retains the old `minimal-repair-v2` reviewer/revision behavior,
including its restrictive no-additions rule, for ablation. The shared draft,
compiler repair, generic control, revision acceptance and final judge are
unchanged between method selections. Neither method sees evaluator annotations.

The current legacy-final evaluator identity is `full-source-scoped-order-v4`. It sees
the complete original source and frozen annotation (including permitted
elaborations, notes and external-scope context), plus the same checklist and
witnesses. Required result lists must be explicitly present and correctly
typed; malformed IDs/evidence become grading errors, not successes. Raw replies
and prompt hashes are retained. The acceptance policy is
`source-grounded-scoped-v2`. External-only witnesses remain visibly
`not_assessed`, rather than failing or passing protocol conformance. Mixed
witnesses still require assessment of their protocol obligations.
An implementation may choose an order left unspecified by the intent. Explicit
ordering, alternatives, concurrency, and value constraints must remain intact.
Old evaluator scores are not directly comparable: regrade all paired final
artifacts uniformly before comparing eras. An evaluator correction is not a
method improvement. Permitted acknowledgments are not blanket permission to
add substantive restrictions.

The manifest freezes actual model/transport/endpoint (without credentials),
API/SDK versions, token budgets and retry policy, unset sampling parameters
explicitly marked as provider defaults, prompt content/hashes and pack
content/hash. This existing transport may use `ApiChat` chat completions rather
than Foundry Agents: the manifest reports reality, not a claimed backend.
An unconfigured fallback or identical generator/judge deployment is rejected.

## Frozen annotations and approval

[annotations.json](annotations.json) contains four calibration families:

* Finance.
* AgenticPay Settlement.
* React 18 migration.
* SDLC concurrent release gate with withholding, v3.

Use `--check-annotations` for the current approval status; approvals are
hash-bound and this implementation does not change them. These are calibration
cases, not held-out test data, developed alongside the system. Some source prose was generated or reviewed with knowledge
of existing protocols. Their `annotation_notes` record that contamination.
Historical case approvals do not approve this new checklist.

Each requirement includes an exact source quote, priority, type and scope.
Each source has a raw-byte SHA-256. Each item includes allowed implementation
elaborations and positive/negative behavioral witnesses. Witnesses are
descriptions awaiting independent review, **not executable proof obligations or
completed human labels**.

Before approval:

1. Review all source quotes and requirement interpretations.
2. Resolve conflicting or ambiguous source statements.
3. Review protocol versus external scope and MUST versus SHOULD priorities.
4. Review permitted elaborations and both witness directions.
5. Record a human reviewer, set `approval.status` to `approved`, and set
   `approval.annotation_sha256` to `json_digest(item_without_approval)`.

The digest covers the source, requirements, allowances, witnesses and notes.
Changing any of them invalidates approval. This is a reproducibility check,
not an authenticated digital signature. The code does not grant approval.
Default dataset loading and non-fixture replay reject draft or stale approvals.
`--fixture` is an explicit escape for harness testing; it labels output.

Important review decisions already identified:

* Finance says both "at least 10" and "exceed 10" characters. The draft follows
  the stricter repeated wording, pending your decision.
* Settlement distinguishes escrow funding from final release to the Seller.
  It does not impose a copied escrow-first message sequence.
* React 18 and SDLC can check reported verification flags and verdicts.
  Those messages do not prove actual file changes, test results or deployment.

Source changes fail preflight even when the annotation is still draft.
Paraphrases of a family cannot cross train/calibration/held-out splits.
Add genuinely new intent families and human calibration before claiming
generalization.

## Commands

Run from the repository root with its configured Python interpreter.
No dependencies were added.

```powershell
# Verify quotes, hashes, IDs, scope, witnesses and approval status. No models.
python -m experiments.intent_loop.benchmark --check-annotations

# Synthetic plumbing check. The output directory must not already exist.
python -m experiments.intent_loop.benchmark --smoke --out .copilot\faithfulness-smoke

# Replay captured artifacts and judgments, with draft annotations explicitly marked.
python -m experiments.intent_loop.benchmark --replay captured.json --fixture --out .copilot\faithfulness-replay

# Optionally execute the real installed LOCAL compiler and sidecar checks.
python -m experiments.intent_loop.benchmark --replay captured.json --fixture --real-validator --out .copilot\faithfulness-local

python -m pytest experiments\intent_loop\tests\test_benchmark.py -q --basetemp=.copilot\pytest-benchmark
```

`captured.json` is user-supplied replay input, not a shipped model campaign.
The smoke has its own inline synthetic intent, generator, validity flags and
judge. It neither compiles the example nor measures actual translation quality.
An output directory is created exclusively; existing evidence is never replaced.

## Explicit prompt-level training (no paid calls)

Build a frozen pack only from explicitly listed, completed, non-fixture
benchmark runs with real local compiler validation and approved, unchanged
sources. Any run containing `held_out` items is rejected wholesale. The builder
recomputes faithfulness from candidate-bound raw judgments; failed cells and
unfaithful/invalid artifacts cannot become examples. It reuses
`optimize.mine_exemplars`, `PromptPack`, `harvest_rulebook` and the existing
BM25 `ExemplarIndex`. It does **not** read the global corpus or `lessons.json`.
No new training framework or dependency is added.

Repeated identical source/artifact pairs are deduplicated. Two examples are
retrieved per current intent. Compiler errors from invalid proposals select
the existing **curated** error-family rules; those rules themselves are not
learned text. Unmatched errors use recorded diagnostic excerpts. The examples,
not synthetic test fixtures, are mined training data.

The pack contains item/family/split, raw and normalized-source hashes, source
paths, candidate and annotation hashes, evaluator identity, run-file hashes,
and rejected-attempt diagnostics. Loading verifies pack/run/source integrity;
keep the original run directories. Checksums provide auditability, not digital
signatures or proof of a trustworthy compiler/evaluator. Legacy judge provenance
is retained, so a pack built from v1 judgments is only as reliable as that judge;
prefer uniformly corrected training judgments before freezing a confirmatory pack.

```powershell
# Offline mining from a real existing calibration run. Output must not exist.
python -m experiments.intent_loop.benchmark --build-training-pack `
  --training-run .copilot\live_agenticpay_validity_preserving_10_20260914 `
  --pack-version agenticpay-calibration-v1 --out .copilot\packs\agenticpay-v1.json

# Offline preflight against an evaluation item. AgenticPay overlaps this pack:
# it FAILS by default; explicit same-case development is allowed, never held_out.
python -m experiments.intent_loop.benchmark --check-training-pack `
  --training-pack .copilot\packs\agenticpay-v1.json --item agenticpay_settlement `
  --allow-training-overlap
```

Check item IDs with `--check-annotations` and substitute the exact IDs in your
dataset. Item-ID, family, raw source or normalized source overlap fails even
when other identifiers have changed. `--allow-training-overlap` labels the
result **development same-case reuse** and can never permit a held-out overlap.
Disjoint evaluation alone does not establish generalization.

### Controlled live campaigns (paid; examples only, not executed automatically)

The pack affects **only** `faithfulness_feedback` and `faithfulness_repair`.
It never changes the shared draft, one-shot, compiler or generic controls.
Each run retains equal semantic/generic critique/revision allowances, not equal
tokens or physical provider requests (transport retries are disclosed).

```powershell
# No-pack source-grounded campaign.
python -m experiments.intent_loop.benchmark --live --real-validator `
  --method source_grounded --item agenticpay_settlement --trials 10 --revisions 2 `
  --out .copilot\source-grounded-no-pack

# Frozen-pack campaign with BYTE-IDENTICAL original drafts from the control.
# This AgenticPay-trained/AgenticPay-evaluated example is DEVELOPMENT, not held-out.
python -m experiments.intent_loop.benchmark --live --real-validator `
  --method source_grounded --training-pack .copilot\packs\agenticpay-v1.json `
  --allow-training-overlap --initial-drafts-from .copilot\source-grounded-no-pack `
  --item agenticpay_settlement --trials 10 --revisions 2 `
  --out .copilot\source-grounded-frozen-pack

# Legacy ablation: same drafts, no pack, same corrected judge and budgets.
python -m experiments.intent_loop.benchmark --live --real-validator `
  --method legacy --initial-drafts-from .copilot\source-grounded-no-pack `
  --item agenticpay_settlement --trials 10 --revisions 2 --out .copilot\legacy-control
```

Freeze the same actual endpoints/models/sampling settings and judge in all
campaigns and inspect the manifests before comparing. Reused shared drafts
are recorded as `reused`; logical per-arm cost includes their original cost,
whereas physical generation cost excludes them. Judge results are cached
within a run, not across runs; identical cross-run artifacts must receive one
common final regrade (or be reported with evaluator variation), not be counted
as training improvements. No oracle selects a generation or stops repair.
No measured improvement is claimed by the implementation or its offline tests.

## Opt-in roundwise semantic-F1 campaign

[roundwise.py](roundwise.py) is a separate versioned regime; it does not
reinterpret legacy final-only results. It defaults to exactly the four approved
items in `annotations.json`, 20 independent shared starts per item, and three
revision opportunities. `one_shot`, `compiler_repair`, `generic_revision`, and
`faithfulness_repair` share one physical round-0 draft in each paired trial.
Every proposal and retained candidate is independently evaluated after all
generation for that trial, including rejected and formally invalid proposals.
An inventory-invalid candidate remains explicitly unknown rather than receiving
a scalar or a judge call. Semantic scores never select, retain, stop, or enter
authoring prompts.
This reuses prompt-level source-grounded repair; it performs neither model-weight
training nor the full interactive intent-loop elicitation pipeline.

The current roundwise regime is `roundwise-four-case-v4`. Every one of its six
model stages (initial draft, compiler repair, generic review/revision, and
faithfulness review/revision) receives the byte-identical
`nuscr-refn-authoring-contract-v1` block. The manifest freezes its version,
SHA-256, effective per-stage systems, and per-stage hashes. The contract states
the accepted linear/choice/tail-recursive core, same-selector/same-first-peer
choice rule, excluded syntax, conditional single `=== REFN ===` separator,
actual predicate expression subset and Python `True`/`False` spelling. It also
states the approved ordering policy: unspecified order may be chosen, while
explicit order, authorization, causality, alternatives, and concurrency remain
binding. Reviews receive the same compiler diagnostics as repairs and may not
recommend excluded syntax as an ordinary fix. This is technical, case-neutral
guidance; no annotation, witness, reference protocol, or independent score is
included.

Precision uses the fixed `scribble-syntax-commitments-v3` inventory: messages,
branches, explicit control dependencies, recursion/continuations, and validated
value-refinement sections receive deterministic versioned IDs. Exact canonical
duplicates in the same control-flow context collapse. Other syntax fails closed;
an empty, missing, unknown, or incomplete inventory cannot score perfectly.
Control dependencies are immediate participant-local MPST causality: each
interaction depends on the latest prior interaction of its sender and receiver,
including across intervening participant-disjoint actions. Disjoint interactions
do not create an order unit, and choice-entry/exit dependencies retain branch
context. Their `PARTICIPANT_LOCAL_BEFORE(...)` anchors describe shared
participants' local action order, not an order between independent asynchronous
sends. `continue X` is non-fallthrough for that path, so only a recursion's exit
paths create dependencies to syntax after the recursion. Recursion and
continuation remain separate structural units; the finite causal inventory
covers one-iteration local flow and fallthrough exits and deliberately does not
invent cross-iteration message-order edges. Prefix syntax is fully consumed:
only optional `module` followed by
`data` declarations is allowed. Imports, auxiliary protocols, `@use`
composition, unknown prefix text, and unsupported body/suffix syntax fail closed
instead of disappearing from the denominator.
Recall is limited to approved protocol-scoped requirements. Evaluator
`blind-syntax-inventory-judge-v4` uses schema `source-id-evidence-v1`.
Original-source lines are frozen as exact `SRC-*` spans/text/hashes; allowed
elaborations are separately labeled `ELAB-*` with annotation-derived
provenance. The judge returns IDs rather than copied source quotes or candidate
anchors. Recall quotes and syntax anchors are resolved locally. Unknown,
duplicated, cross-namespace, missing, or extra IDs/keys fail closed.
Addressability makes citations auditable but does not prove entailment.
The independent blind judge must assess every immutable ID
(`yes=1`, `partial=.5`, `no=0`);
`unknown` makes F1 unavailable. Precision credit is
`min(grounding, compatibility)`, and F1 is the 0–100 harmonic mean. External
facts remain unassessed. Syntax anchors fix the denominator and evidence
accounting, but do not prove that semantic judgments are correct. A fault
finding must obey field-specific IDs and agree with its corresponding row:
contradictions accept requirement IDs with `no|partial` recall or commitment
IDs with `no|partial` compatibility; ungrounded additions accept only commitment
IDs with `no|partial` grounding; overconstraints accept only commitment IDs with
`no|partial` compatibility. Requirement IDs are invalid in the latter two fields.
contradictory evaluator output circuit-breaks rather than yielding a scalar.
The weighting of syntax-unit categories remains a disclosed calibration
limitation.

Real Docker nuScr is the formal validity signal before and during authoring.
The image ID, projection mode, timeout, translation, source, commands,
stdout/stderr, well-formedness, balance, and every role projection are retained
run-locally and frozen in campaign/cache identities. The source-declared
`role@protocol` set must exactly equal `--enum` before all-role projection can
pass. Unsupported features, unknown tool errors, crashes, timeouts, and infrastructure
failures stop the run instead of becoming protocol-invalid observations.
Validator v5 keeps the narrow v4 projectability exception and corrects only
whitespace tokenization at its anchored suffix: after a successful
well-formed/balanced check, only the complete nuScr `User error: Unable to
merge: ... when projecting on <whitespace> role <declared-role>` enum envelope
is classified
as `projectability_failed` / `semantic_invalid`. Unsupported signatures and
infrastructure failures take precedence; garbage, empty, unexpected, or
role-less failures remain `tool_error`. Raw commands, stdout/stderr, return
codes, and timing remain unchanged. Refinements remain a
separate sidecar check. Check diagnostics preserve raw stdout/stderr and add the
translated line excerpt plus its original candidate line/range, mapping
confidence, ambiguity, and a case-neutral compiler-error explanation. The
adapter removes only whole preamble lines and performs same-line sort
replacement, so mapped lines are exact; source evidence is never rewritten.

Deterministic validator returns are cached as complete before circuit-breaker
policy is applied. On infrastructure, tool, translation, or unsupported stops,
`incomplete_trial.json` persists the proposal artifact/identity, prior retained
artifact, stopped round usage, formal/refinement records, non-applicable
acceptance/evaluation mask, events, and partial rows. `progress.json` and HTML
are updated before raising. Resume reuses that completed local result without
rerolling generation. Interrupted provider requests remain uncertain rather
than being converted into completed local outcomes.

After every control finishes generation, `generation.json` and its hashed
`generation_complete.json` marker are persisted before the first independent
judge call. A grading failure therefore retains every proposal/retained row and
known generation cost.

Evaluator-only recovery is a separate versioned path. It recursively hashes the
immutable parent, validates all 16 generation records, 10 formal records, 10
artifacts, and the exact source/annotation/generation prompt/contract identities,
then replays only the original formal acceptance rule. It imports no v3 judgment
as a v4 success and performs no model or Docker call. Its report separates
inherited generation, historical failed-v3-judge, deterministic replay, and
future-v4-judge ledgers; unreported USD remains explicitly unknown.

The original direct live-continuation route is now blocked because validator v4
changes the formal-classification identity. A separate offline linked
reclassification pins the 80-file source live parent, 76-file evaluator recovery,
and 126-file stopped live child. It copies all 25 completed generation records,
all nine Finance v4 judgments, all 14 artifacts, and all 14 raw formal records
without a model or Docker call. Derived v4 formal records cite the raw-record
hash and rule ID separately. The single allowed status change rejects
AgenticPay generic round 1 as a formal-validity regression, retains candidate
`de83c3d6...`, and leaves only generic rounds 2 and 3 as future AgenticPay
generation opportunities. Finance judgments are neither changed nor repaid.

Linked live continuation is fail-closed to that offline child. Before
adapter construction, it requires a full-child manifest SHA-256 supplied by the
independent reviewer; the expected digest is never read from the child's own
completion metadata. That digest binds every raw and derived cache record,
completed Finance result, job checkpoint, artifact, and lineage copy. The guard
also compares generator/model/endpoint/API version/token and retry settings,
every generation prompt and contract hash, method/version, roundwise/metric/
inventory versions, the complete judge prompt/schema and per-case deterministic
source-catalog identities, validator image/mode/timeout, all approved sources
and annotations, exact implementation-source hashes, and versioned request-
orchestration/proposal-retention AST fingerprints. The source digest is checked
again around continuation copying. After Docker preflight the resolved image
identity is also compared before any completion call. Unknown parents, missing
fingerprint fields, and any post-reclassification code drift are rejected.
Campaign reports preserve formal validity beside semantic F1 and keep inherited
Finance generation, failed v3 grading, completed Finance v4 grading, prior
AgenticPay generation, zero-cost classifier replay, and future calls in disjoint
ledgers. Unknown USD is not imputed as zero.

One calibration-only exception is available for a completed judge response
that failed the frozen v4 schema after consuming known tokens. The versioned
disposition accepts only the exact React compiler-round-1 candidate, cache key,
raw-reply hash, error text, evaluator/schema IDs, and externally reviewed
stopped-parent and failed-cache digests. It preserves the failed reply and usage
unchanged and maps semantic F1, recall, and precision to **unknown**, never zero.
This was an agent-selected conservative disposition after the user was
unavailable; it is not human approval, a regrade, a corrected judgment, or a
general waiver. Every other current or future judge error still circuit-breaks.

The offline disposition imports all 45 generation, 26 formal, and 17 judging
records, the completed Finance and AgenticPay trials, and all 16 React
generation rows with zero provider and Docker calls. A later continuation
requires a separately reviewed full-child manifest digest and rechecks every
frozen generation, retention, validator, metric, inventory, evaluator,
source/annotation, and implementation identity before adapter construction and
again around evidence copying. A completed four-case pilot with this exception
is labeled `complete_with_evaluation_errors`; reports retain the masked
candidate, error provenance, planned/known/unknown counts, and formal validity
beside the unavailable semantic score.

A second calibration-only exception handles the exact completed SDLC initial
draft `5e74b928...`, whose pinned nuScr result is `unsupported` with the
specific “Non tail-recursive protocol is not implemented” diagnostic. The
versioned policy leaves `failure_class=unsupported` and `formal_valid=false`;
it only permits that immutable candidate to enter the already fixed three-round
repair schedule. It is neither a proof of semantic invalidity nor a successful
formal check. All other unsupported features, crashes, empty/unknown failures,
timeouts, infrastructure errors, and provider/judge errors retain strict
fail-fast behavior. A valid retained candidate still rejects an unsupported
proposal under the unchanged formal-regression rule. Semantic grading remains
post-generation and independent: assessable candidates may be scored while
formal unsupported status remains adjacent; unassessable inventories are
unknown, never zero.

The offline policy artifact requires an externally supplied digest of the
entire 159-file stopped parent and copies all 46 generation, 27 formal, and 25
judging records plus 48 completed rows byte-for-byte. It reconstructs four SDLC
round-zero rows from the shared cached draft and records zero provider/Docker
calls. Live continuation requires a separately reviewed digest of the entire
new child before adapter construction and rechecks it around copying. This
agent-selected policy followed user unavailability; it is not human approval,
a method-improvement claim, or authorization for the 20-trial campaign.

The SDLC compiler-round-2 stop exposed a line wrap between `on` and `role` in
that otherwise exact nuScr diagnostic. A separate zero-call v4→v5
reclassification pins the entire stopped parent and raw formal cache, derives
all v5 cache entries with provenance, and permits exactly that one
`enum_failed/tool_error` decision to become
`projectability_failed/semantic_invalid`. The unchanged formal-regression-only
retention rule accepts the invalid proposal because the prior retain is also
invalid; this is not a semantic score or formal-validity success. The previous
known-unsupported eligibility and React unknown disposition remain in force.
Any other unsupported, tool, infrastructure, provider, or judge failure still
stops the campaign.

The later calibration exposed the same byte-exact non-tail-recursion diagnostic
on another SDLC candidate. The versioned
`roundwise-known-unsupported-feature-disposition-v1` policy therefore identifies
that one feature rather than one candidate hash, but only for the approved
four-case, one-trial, three-revision calibration and its enumerated draft/proposal
stages. Matching requires validator v5, completed rc 124 with
`timed_out=false`, empty stdout, the exact stderr and raw diagnostic, and
`unsupported_nuscr_feature`. It never converts `unsupported` to semantic-invalid
or valid. Formal-regression retention is unchanged: valid→unsupported is
rejected, while invalid/unsupported→unsupported may consume an already-budgeted
repair. Unknown features, diagnostics, campaigns, rounds, timeouts, crashes, and
provider/judge errors remain fail-closed. This calibration policy was selected
by the agent after the user was unavailable; it is not human approval and does
not authorize or apply to the 20-trial campaign.

The unpaid preflight includes an abstract projectable choice/tail-recursion
fixture with authorization/order/value guards, the genuine invalid duplicate-
label control, and a visible common-receiver unordered-fan-in `par` capability
probe. In the active image the last is `unsupported`; this is a known current
toolchain limitation, not a universal impossibility claim and not an all-case
gate. Finance, AgenticPay, React, and SDLC all remain planned with unchanged
score denominators. A sequential arrival does not satisfy explicit arbitrary-
order behavior; independent semantic grading may award honest partial credit.
Capability context is reported separately and never changes metric weights.

### Bounded evaluator v5 (offline design; not yet authorized for live grading)

The monolithic v4 judge is stopped. A captured 497-unit response omitted 489
fixed precision IDs after a 665,735-character request, and a saved SDLC
candidate has 1,462 units and would create a roughly two-million-character v4
request. The provider response did not preserve `finish_reason`, so this is a
demonstrated capacity inadequacy rather than a claim that truncation was proved.
Neither the accepted SDLC v4 score nor any other v4 score is revised or mixed
with v5.

`experiments/scripts/roundwise_v5.py` is the evaluator-only replacement. It
keeps metric `semantic-f1-syntax-inventory-v3`, inventory
`scribble-syntax-commitments-v3`, and `.5` partial credit unchanged. Recall and
witnesses are assessed once per candidate against the whole source, approved
annotation, evidence catalog, and complete candidate. Precision is partitioned
in immutable inventory order into at most 24 units per request. Requests expose
only short globally unique local IDs; a frozen per-batch map binds each local ID
to exactly one original commitment ID. Aggregation requires exact batch IDs,
exact per-batch IDs, and a duplicate-free disjoint union equal to the complete
original denominator. A missing, duplicate, foreign, wrong-batch, malformed,
filtered, or non-`stop` response invalidates the whole candidate—there is no
partial score, content repair, reroll, or imputation.

Capacity is checked before adapters are constructed. Installed `tiktoken`
`o200k_base` counts input with explicit message overhead; a labeled
three-characters-per-token fallback is used only when that tokenizer is
unavailable. Each completion estimate includes an 8,192-token reasoning reserve
within the frozen 16,384-token budget. The input estimate plus the **full**
16,384-token completion cap must also fit a frozen 100,000-token combined
operational budget. That budget is a conservative offline assumption, not a
verified deployment context-window capability; no remote probe was made.
Every no-call input artifact stores the
complete sanitized request bodies, full local-ID maps, estimator metadata,
candidate/inventory/source/annotation/prompt hashes, and an externally supplied
full-parent manifest digest. It also freezes the Azure endpoint,
`gpt-5.6-sol`, API `2024-12-01-preview`, `max_completion_tokens=16384`,
SDK `max_retries=0`, and exactly one SDK create invocation per logical request.
Thus the cohort has 332 logical requests and at most 332 client create
invocations. It does **not** claim a provider HTTP-attempt bound.
Future response caches retain raw replies, exact provider response bodies,
available exception status/request ID/body/filter/usage metadata, finish
reason, filter state, completion details, and one started-attempt record;
unavailable fields are explicit and response headers are never persisted.
Failed or uncertain records are final and block resume.

JSON and standalone HTML reports retain every proposal/retained appearance,
acceptance/rejection reason, no-op, formal status, validated witness outcome,
and contradiction/addition/overconstraint finding. They report round means and
both round-0→round-N and previous-round retained-state deltas with
improved/tied/regressed/unknown denominators. Rejected proposals remain visible;
they are never selected into a best-of trajectory.

REL-08 remains a disclosed semantic calibration issue: its source requires
arbitrary completion order at a common receiver. A sequential receive order is
not automatically compliant. V5 judges the unchanged approved annotation and
must not silently grant credit or rewrite the historic v4 score. This evaluator
choice was made by the agent after the user was unavailable; it is not human
approval, a research-result claim, or authorization for live regrading or the
20-trial campaign.

```powershell
# Offline only: freeze all four cases, every unique saved candidate, exact
# requests, local-ID maps, and capacity totals. Makes zero model/Docker calls.
python -m experiments.scripts.roundwise_v5 prepare `
  --parent .copilot\faithfulness_roundwise_live_known_unsupported_feature_20260916T013828Z `
  --parent-manifest-sha256 394caf66b5b278eab6a42617529bd438382ee50ea4ed746e63d7db10317d9633 `
  --out .copilot\faithfulness_roundwise_v5_input_offline_<NEW_UTC_TIMESTAMP>

# Proposed only. Run after independent full-manifest review and a fresh budget
# authorization; this evaluates the full frozen cohort uniformly, never v4.
python -m experiments.scripts.roundwise_v5 evaluate `
  --input .copilot\faithfulness_roundwise_v5_input_offline_20260916T030558Z `
  --input-manifest-sha256 0cb02bfd6d8c92c4599ab83addee7d9073c28aaed1c24d5c4469e1772094b6dd `
  --out .copilot\faithfulness_roundwise_v5_live_<NEW_UTC_TIMESTAMP> `
  --endpoint https://your-resource.openai.azure.com/ `
  --judge gpt-5.6-sol --api-version 2024-12-01-preview `
  --max-completion-tokens 16384 --authorized-live
```

```powershell
# Offline tool gate: basic controls, abstract supported core/refinement, and
# non-gating common-receiver unordered-fan-in capability evidence.
python -m experiments.intent_loop.benchmark.roundwise `
  --out .copilot\roundwise-nuscr-preflight --tool-preflight-only

# Offline recovery of the immutable interrupted Finance generation.
python -m experiments.intent_loop.benchmark.roundwise_recovery `
  --recover-from .copilot\faithfulness_roundwise_live_preflight_20260915T171535Z `
  --out .copilot\faithfulness_roundwise_recovery_offline_<NEW_UTC_TIMESTAMP> `
  --recovery-only

# OFFLINE classifier replay (zero model and zero Docker calls). Generate a new
# artifact after final guard edits, then have an independent reviewer recompute
# its full file-manifest digest.
python -m experiments.intent_loop.benchmark.roundwise_recovery `
  --reclassify-from .copilot\faithfulness_roundwise_live_recovered_20260915T191227Z `
  --out .copilot\faithfulness_roundwise_reclassification_offline_<NEW_UTC_TIMESTAMP> `
  --recovery-only

# OFFLINE exact completed-judgment disposition (zero model and Docker calls).
# Both source digests are supplied externally; neither is trusted from metadata.
python -m experiments.intent_loop.benchmark.roundwise_recovery `
  --dispose-judgment-from .copilot\faithfulness_roundwise_live_reclassified_20260915T210334Z `
  --reviewed-parent-manifest-sha256 <REVIEWED_STOPPED_PARENT_64_HEX_DIGEST> `
  --reviewed-failed-cache-sha256 <REVIEWED_FAILED_CACHE_64_HEX_DIGEST> `
  --out .copilot\faithfulness_roundwise_judgment_disposition_offline_<NEW_UTC_TIMESTAMP> `
  --recovery-only

# OFFLINE exact known-unsupported repair eligibility (zero model/Docker calls).
python -m experiments.intent_loop.benchmark.roundwise_recovery `
  --allow-known-unsupported-from .copilot\faithfulness_roundwise_live_disposition_20260915T222327Z `
  --reviewed-parent-manifest-sha256 <REVIEWED_STOPPED_PARENT_64_HEX_DIGEST> `
  --out .copilot\faithfulness_roundwise_known_unsupported_offline_<NEW_UTC_TIMESTAMP> `
  --recovery-only

# OFFLINE exact wrapped-role projectability reclassification (zero calls).
python -m experiments.intent_loop.benchmark.roundwise_recovery `
  --reclassify-projectability-from .copilot\faithfulness_roundwise_live_known_unsupported_20260915T232157Z `
  --reviewed-parent-manifest-sha256 75db41fa6f563b54fe04730547ccce216095ea7129076d9def8279a0f3e068b8 `
  --out .copilot\faithfulness_roundwise_projectability_offline_<NEW_UTC_TIMESTAMP> `
  --recovery-only

# HISTORICAL projectability continuation (subsequently stopped at the recurring
# known non-tail-recursion feature): reuse all 48 generation
# and 25 judging calls, including SDLC compiler rounds 1/2. Continue only the
# remaining fixed SDLC generation budget, then grade its unique candidates.
$env:AZURE_AI_PROJECT_ENDPOINT = "https://your-resource.services.ai.azure.com/api/projects/your-project"
$env:STJP_LLM_BACKEND = "chat"
python -m experiments.intent_loop.benchmark.roundwise `
  --out .copilot\faithfulness_roundwise_live_projectability_<NEW_UTC_TIMESTAMP> `
  --continue-from-projectability-reclassification .copilot\faithfulness_roundwise_projectability_offline_<REVIEWED_TIMESTAMP> `
  --projectability-reclassification-manifest-sha256 <INDEPENDENTLY_REVIEWED_64_HEX_DIGEST> `
  --endpoint https://your-resource.openai.azure.com/ `
  --generator gpt-5.4 --judge gpt-5.6-sol --max-tokens 16384 `
  --image nuscr-coind:latest --timeout 60 `
  --trials 1 --revisions 3 --authorized-live

# OFFLINE calibration-only feature disposition (zero model/Docker calls).
python -m experiments.intent_loop.benchmark.roundwise_recovery `
  --allow-known-unsupported-feature-from .copilot\faithfulness_roundwise_live_projectability_20260916T003721Z `
  --reviewed-parent-manifest-sha256 2c26f82745c41e05f332b948aedf88f406ed29c6892a8cb2109acbdee07a9449 `
  --out .copilot\faithfulness_roundwise_known_unsupported_feature_offline_<NEW_UTC_TIMESTAMP> `
  --recovery-only

# PENDING FRESH INDEPENDENT REVIEW AND LIVE AUTHORIZATION: reuse all 57
# generation, 34 formal, and 25 judging caches. Run only four remaining SDLC
# generation calls, then its ten unique judgments. The digest must be supplied
# by the independent reviewer; metadata cannot authorize itself.
$env:AZURE_AI_PROJECT_ENDPOINT = "https://your-resource.services.ai.azure.com/api/projects/your-project"
$env:STJP_LLM_BACKEND = "chat"
python -m experiments.intent_loop.benchmark.roundwise `
  --out .copilot\faithfulness_roundwise_live_feature_<NEW_UTC_TIMESTAMP> `
  --continue-from-known-unsupported-feature .copilot\faithfulness_roundwise_known_unsupported_feature_offline_<REVIEWED_TIMESTAMP> `
  --known-unsupported-feature-manifest-sha256 <INDEPENDENTLY_REVIEWED_64_HEX_DIGEST> `
  --endpoint https://your-resource.openai.azure.com/ `
  --generator gpt-5.4 --judge gpt-5.6-sol --max-tokens 16384 `
  --image nuscr-coind:latest --timeout 60 `
  --trials 1 --revisions 3 --authorized-live

# Fixed campaign: exactly four cases × 20 independent starts × 3 revisions.
python -m experiments.intent_loop.benchmark.roundwise `
  --out .copilot\roundwise-four-case-20 --endpoint <AZURE_OPENAI_ENDPOINT> `
  --trials 20 --revisions 3 --authorized-live

# Resume only with byte-identical code, prompts, sources, annotations, models,
# image, requests, metric, and configuration.
python -m experiments.intent_loop.benchmark.roundwise `
  --out .copilot\roundwise-four-case-20 --endpoint <AZURE_OPENAI_ENDPOINT> `
  --trials 20 --revisions 3 --authorized-live --resume
```

Create `STOP_AFTER_TRIAL` in the output directory for a graceful boundary stop.
Uncertain started calls are never rerolled. Completed provider/transport error
responses are retained in cache with reported or unknown usage, written to an
`incomplete_generation.json` trial record, and hard-stop without a completion
marker or summary. `progress.json` and `report.html`
label partial data and preserve pending/unknown counts; completed campaigns add
`summary.json`. Reports show per-case/arm/round F1 means, descriptive
uncertainty, recall and precision components, witness/fault diagnostics, paired
changes, improved/tied/worsened/unknown counts, invalid proposal/retained counts,
no-op carry-forwards, and calls/tokens/reported USD with unknown-call counts.
Equal-case macro score means never replace the full case tables. No USD value is
estimated when the provider does not report one. Capability context lists the
planned cases and an empty `cases_removed_due_to_capability` array.

## Fixed-budget all-case campaign

[campaign.py](campaign.py) runs 20 independent drafts per case by default.
Each initial draft is shared by the four conditions. Semantic and generic
repair each receive three critique/revision rounds. Compiler repair retains its
existing stop-at-valid control. No condition selects the best final judge score.
The campaign has no training pack, so existing cases are not used as retrieved
training examples for other variants during this evaluation.

[annotations_all_cases.json](annotations_all_cases.json) expands the four
reviewed cases with AI-drafted checklists for the other case configurations.
[annotation_inventory.json](annotation_inventory.json) records source choices,
families, scope and review blockers. Drafts remain drafts. A provisional run
does not constitute human approval or held-out generalization.

```powershell
python -m experiments.intent_loop.benchmark.inventory --check
python -m experiments.intent_loop.benchmark.campaign `
  --annotations experiments\intent_loop\benchmark\annotations_all_cases.json `
  --out .copilot\faithfulness_all_cases_20 `
  --endpoint https://your-resource.openai.azure.com/ `
  --trials 20 --revisions 3 --provisional
```

The campaign uses Azure CLI authentication and the explicit endpoint, generator
`gpt-5.4` and judge `gpt-5.6-sol`. It does not copy a saved API key to the endpoint
or change saved model settings. It uses the existing Azure chat adapter.

Execution is sequential, in trial-major order across cases. Each paired trial
finishes all generation before its grading. Later trials cannot receive earlier
judgments through the generation interface. Code hashes, sources, annotations,
prompts, settings, and the complete budget are frozen before execution.

* `campaign.json` records the frozen design and its identity hash.
* `activity.json` records the latest call and process ID.
* `progress.json` reports completed and planned trials separately.
* `jobs/<case>/<trial>/` retains every attempt, raw reply and final result.
* `cache/` records unique generation, validation and judgment calls.
* `summary.json` is written only when all planned trials finish without grading errors.

Resume with the same command and `--resume`. Completed responses, including
provider failures, are reused rather than rerolled. Changed configuration,
changed code, or modified completed evidence blocks resume. A call interrupted
before its response was saved also blocks resume, because its outcome and cost
are uncertain. A stale process lock requires operator inspection, not automatic
deletion.

The campaign stops before the next trial when a final cell has a grading
error. `grading_stop.json` lists the affected cells. A semantic failure or an
invalid protocol is a benchmark result, not a reason to reroll. Grading errors
require evaluator repair instead of more generation.

[recovery.py](recovery.py) supports an explicit, separate recovery directory.
It replays every saved raw judgment, including successful ones, under one
corrected evaluator. It preserves original evidence, generation prompts,
transport settings, request identities, candidate selections, and recorded
usage. A replay error blocks further calls. A generation call stopped before
its response was saved becomes an explicitly interrupted failure with unknown
usage, never an unrecorded retry. `recovery.json` records the original file
hashes, permitted implementation changes, and interrupted calls. The corrected
scores are evaluator corrections, not evidence that the generation method
improved.

Use a new output path with `--recover-from <stopped-campaign> --recovery-only`
to reconstruct completed trials without requesting new generation or judgments.
Inspect the recovered results before running the same new output path with
`--resume` (without the recovery flags). Continuation must retain the original
judge prompt and use the same corrected parser as the replayed replies; fresh
v4-prompt judgments must not be mixed with v3-prompt recovery results.

Per-case results include full yield and five paired semantic outcomes:
`improved`, `unchanged`, `worsened`, `mixed`, and `unknown`. Improvement requires
at least one better dimension and none worse. Dimensions are each requirement,
each protocol witness, and each exact fault finding. A reworded fault
conservatively counts as removed and added, producing a mixed result.
Compiler validity changes are separate. Failed or unknown pairs remain in the
denominator. Pending trials remain visibly pending.

Per-family summaries keep related variants visible. Within-case Wilson
intervals describe repeated-trial yield, not generalization across case families.
Use the campaign's unique adapter usage totals rather than summing resumed job
costs. Provider-internal retries can have unreported costs. All results remain
provisional until the checklist and evaluator judgments receive human review.

## Replay and adapter contracts

[runner.py](runner.py) defines `Request`, `Response`, `Validation`, and `run`.
`generate(Request) -> Response` is a transport-independent seam, not an implicit
model connection. Expected provider failures return a nonempty `error` with
whatever usage was reported. Unknown usage stays `null`, not zero. Unexpected
exceptions propagate and leave the manifest marked `incomplete`.

[replay.py](replay.py) accepts:

```json
{
  "schema_version": 1,
  "generator_id": "captured-translator-and-feedback-config",
  "judge_id": "independent-reviewer-config",
  "validator_id": "recorded-toolchain-config",
  "events": [
    {
      "request_sha256": "SHA256 of canonical JSON for the exact Request",
      "response": {
        "text": "captured reply",
        "error": null,
        "tokens_in": null,
        "tokens_out": null,
        "usd": null
      }
    }
  ],
  "validations": {
    "SHA256 of candidate UTF-8 text": {
      "structure": true,
      "refinements": true,
      "diagnostic": "recorded toolchain output"
    }
  },
  "judgments": [
    {
      "item_id": "finance",
      "annotation_sha256": "canonical JSON hash of the full frozen annotation",
      "candidate_sha256": "SHA256 of candidate UTF-8 text",
      "judge": "independent-reviewer-config",
      "coverage": [
        {"rid": "FIN-01", "verdict": "yes", "evidence": "specific artifact evidence"}
      ],
      "witnesses": [
        {"wid": "witness ID from annotations", "verdict": "pass", "evidence": "review evidence"}
      ],
      "contradictions": [],
      "ungrounded_additions": [],
      "overconstraints": [],
      "usage": {"tokens_in": null, "tokens_out": null, "usd": null}
    }
  ]
}
```

This example is a shape, not a valid complete Finance judgment. Include every
protocol requirement and witness. Coverage accepts `yes`, `partial`, `no`, or
`unknown`; witnesses accept `pass`, `fail`, or `unknown`. Missing entries become
unknown. Duplicates, unknown IDs, absent evidence and mismatched candidate hashes
are rejected. A judge failure can instead return `judge`, a nonempty `error`,
and `usage`; the cell stays in the denominator.

Use [dataset.json_digest](dataset.py) to construct canonical JSON hashes.
Events are replayed in runner order: item, trial, shared initial draft, then
the listed conditions. A request mismatch or exhausted recording fails loudly.
Judgments bind the item, full annotation and candidate; candidate reuse under
different annotations is not permitted. The judge sees the source and permitted
elaborations but no condition label.

Recorded validity is not a fresh compiler check. `--real-validator` uses the
existing local Scribble wrapper plus sidecar checks. Those checks assess
syntax/attachment and supported expressions, not semantic truth or guard
satisfiability. Keep compiler versions and capture provenance in the record.
No back-translation or exact topology score is required by this benchmark's
acceptance policy. Such scores may remain separate diagnostics.

For replay of final required-sidecar checks, add
`required_guard_validations: {candidate_sha256: Validation}` alongside
`validations` (which means emitted-guard validity). Legacy recordings without
that field fail final required-guards validation rather than borrowing a
success from the optional-guard check.

## Acceptance and reporting

`source-grounded-scoped-v2` requires:

* Every protocol-scored MUST is `yes` (all protocol requirements if no MUSTs).
* No unknown requirement verdicts.
* No contradictions, unsupported additions, or overconstraints.
* Every protocol or mixed witness's protocol assessment passes.
* Structural and refinement validity for the combined success metric.

Permitted acknowledgments or alternative wiring need not match a reference
protocol exactly. They must still preserve required behavior; the judge must
assess this, not assume every extra message is harmless. External obligations
remain visible but are not certified by session types.

Outputs include a frozen manifest, requests, responses, all attempted
candidates and validation diagnostics, raw final judgments, per-cell results,
and summary metrics. They report:

* Structural validity, refinement validity, and valid-and-faithful yield
  separately, over **all attempted item/trial cells**.
* Conditional faithfulness among valid cells, with its denominator.
* MUST misses, per-kind coverage, external obligations and witness evidence
  in each cell.
* Paired gains and regressions against one-shot.
* All generation/critique costs including failures, with shared initial-draft
  cost attributed to each arm and physical generation cost reported separately.
* Final-evaluator cost separately from translation cost, counted once per
  distinct item/candidate judgment.

The paired percentage-point deltas are descriptive. The basic runner does not
estimate significance; the campaign adds within-case yield intervals.
The summary sets `empirical_claim_allowed` to
`false`: neither a replay file nor a fixture establishes independent human
calibration, held-out generalization or a causal model improvement by itself.
The campaign requires explicit execution and reports provisional results
separately from any future human-reviewed research claim.
