# STJP — Artifact for "Protocol-Governed LLM Agent Coordination"

Anonymous artifact accompanying the ICLR 2027 submission. It contains the
static plane of the system (intent-to-protocol construction, Scribble/nuScr
validation, projection, refinement-sidecar checking), the benchmark
definitions, the sanitized per-trial evidence behind every reported table,
scripts that recompute those tables from the evidence, and a reference
runtime that independently re-checks every released trace against the
projected contracts.

**What is not included.** The evaluated runtime enforcement implementation
(the production monitor/gate/scheduler and its regrading pipeline) is withheld
because of intellectual-property restrictions. The artifact therefore supports
the documented offline analyses — recomputing all reported aggregates and
independently replaying every released trace — but not fresh end-to-end
execution of the full evaluated system. Values that only the withheld
regrading pipeline produces (SDLC GCR/GCG and AgenticPay first-attempt grades)
ship as per-table imported constants, clearly labelled `(I)` by the analysis
scripts; everything else is recomputed from the released records and labelled
`(R)`.

## Layout

| Path | Contents |
|---|---|
| `stjp_core/` | Static core: Scribble/nuScr compiler front end (parse, validate, project, EFSM), refinement-sidecar checker, protocol path critic, LLM transport. |
| `experiments/intent_loop/` | The intent -> Scribble construction loop (drafting, repair, faithfulness benchmark) and its test suite. |
| `experiments/seam_bench/` | Draft/validate/repair harness, static verifier adapters, faithfulness judge panel. |
| `experiments/cases/` | Benchmark definitions: intents, role briefs, protocols (`.scr`), refinement sidecars (`.refn`), grading policies, unchecked skill texts. No runtime code. |
| `evidence/` | Sanitized per-trial records (gzip JSONL), one line per configured trial, including the full delivered/blocked event sequence of every trial; `evidence/c1_prompts/` holds the system prompt of each of the 23 roles under C1 and points to each benchmark's execution settings. |
| `analysis/` | `recompute.py` re-derives the paper's tables from `evidence/`; `reported_results.json` holds the paper's printed values for comparison; `CLAIMS.md` maps each reported claim to its evidence. |
| `reference_runtime/` | A clean-room reference implementation of the projected-contract semantics described in the paper (local-type parser + trace replayer). Replays every released trace deterministically. |
| `tools/` | nuScr Docker build and Scribble toolchain setup. |
| `docs/` | Static-plane design documentation. |

## Verifying the paper's numbers

    pip install -r requirements.txt          # analysis needs only stdlib
    python analysis/recompute.py all

Every recomputable cell of the four benchmark tables (SDLC, Finance,
AgenticPay, React 18) is derived from `evidence/` and compared against the
printed value; the script prints OK / DIFF per cell. In the released version
every recomputed cell matches (two cells match within +/-1 from table
rounding, marked `OK~`).

## Independently re-checking the traces

    python -m reference_runtime.replay evidence/sdlc_records.jsonl.gz \
        experiments/cases/skills_safety/sdlc_release_gate_concurrent_withhold_v3/protocols/mpst \
        localvalid_gate,localvalid_sched

The reference replayer walks every released trace through the projected local
contracts (with the paper's asynchronous-reordering semantics). Expected
outcome: all gate/sched trials across SDLC, Finance, and AgenticPay replay
structurally clean (e.g. SDLC 718/718), while the unenforced arms show the
violation counts reported in the paper (e.g. SDLC globalvalid+localvalid:
526/718 nonconformant). This lets a reviewer confirm that enforcement, not
grading, separates the arms.

## Record schema (evidence/*.jsonl.gz)

One JSON object per configured trial: benchmark, scenario, model, arm, trial,
status, stored goal grade, scenario-grade verdicts (success, outcome
correctness, catastrophe against the scenario ground truth in
`scenarios.yaml`), violation list (step/sender/receiver/label/disposition),
usage (prompt/completion/cached/total tokens, calls), and the event list. Each event carries step, sender, receiver, label, gate verdict
(delivered/blocked), and the payload as sha256 + a 400-character preview.
Trials that produced no result (5 of 1,800 in SDLC) appear as explicit
failure rows and stay in every denominator. Finance records additionally embed
the per-trial grades from the campaign's canonical grading table. React 18
records contain the trials with a recorded end, matching the table's
denominators.

Sanitization: prompts, model outputs, scheduler logs, enforcement diagnostics,
cloud/run identifiers, and timestamps are not included.

## Running the construction pipeline

The intent -> protocol construction loop and its benchmarks are fully
included and runnable. Static validation requires the Scribble/nuScr
toolchain: build it with `tools/setup_scribble_cloud.sh` or the Docker file
under `tools/nuscr/` (public repository links are placeholder-anonymized for
review; the Docker build is self-contained). Model-calling steps read
endpoint configuration from environment variables; no credentials ship with
the artifact.

Tests:

    python -m pytest experiments/seam_bench/t0 -q     # all pass, no toolchain needed
    python -m pytest experiments/intent_loop -q       # offline subset passes

Known state: toolchain-dependent validity tests fail loudly with
`ToolchainMissing` until the Scribble/nuScr jars are built (by design — the
pipeline never falls back to a weaker checker). One inventory test
(`test_benchmark_inventory.py`) fails due to a dataset-hash freshness check
inherited from the source tree; it checks annotation bookkeeping, not any
reported result.

## Known limitations

* React 18 records cover the 566 trials in the paper's table (four models,
  five configurations). Success counts, trial counts, and mean tokens per run
  are recomputed from them; the task-specific catastrophe column is imported
  (`(I)`). These traces come from a separate runtime campaign whose protocol
  is shipped as `experiments/cases/skills_safety/react18_migration/protocols/runtime/v1.scr`;
  the `mpst/` projections in that case folder belong to the construction
  lineage, so the reference replayer is not applied to React 18.
* SDLC GCR/GCG and AgenticPay first-attempt columns are imported verdicts
  from the withheld regrading pipeline (labelled `(I)`); the released event
  traces are sufficient for a reviewer to audit them qualitatively, and
  structural conformance is independently checkable with the reference
  replayer.

For anonymous review, example Azure resource/project names and recorded
telemetry endpoints are redacted. Replace `your-resource` and `your-project`
placeholders with your own configuration before any live model calls.
ZIP/gzip timestamps and gzip original-filename metadata are normalized;
decompressed evidence records and third-party attribution are unchanged.
