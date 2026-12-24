# Claim-to-evidence map

Each row links a claim in the paper to the artifact files that support it and
states how far the artifact verifies it: **recompute** (derived from released
per-trial records by `analysis/recompute.py`), **replay** (independently
re-checked by `reference_runtime/replay.py`), **runnable** (the code that
produces it is included and executable), or **imported** (printed value
transcribed in `analysis/reported_results.json`; ingredients not released).

| Paper claim | Evidence | Verification |
|---|---|---|
| Protocol construction attains faithfulness F1 93.64-100 with full nuScr validity (App. construction) | `experiments/intent_loop/`, `experiments/seam_bench/`, `paper-writing/intent-scribble-faithfulness/`, per-case `protocols/llm_drafts/` | runnable (needs toolchain + model endpoint) |
| Validated protocols exist for all four benchmarks | `experiments/cases/*/protocols/v1.scr` (+ `.refn`, `mpst/` projections) | runnable (nuScr validation via `tools/`) |
| SDLC: gate/sched reach GCR 343/360 and 344/360 vs 17-196 unenforced (Tab. sdlc) | `evidence/sdlc_records.jsonl.gz` | GCR imported; denominators, tokens/success recompute |
| SDLC: gate blocked 3,908 proposals; sched reduced blocked attempts to 29; unenforced arms delivered 3,536/7,901 rule-breaking messages | `evidence/sdlc_records.jsonl.gz` (`n_blocked_attempts`, `violations`) | recompute (exact; one cell +/-1, see README) |
| SDLC: enforced arms have no delivered rule-breaking message | `evidence/sdlc_records.jsonl.gz` events | recompute + replay (718/718 structurally clean) |
| SDLC: scheduling cuts calls/run ~86 -> ~20 and tokens ~3x (Tab. permodel) | `evidence/sdlc_records.jsonl.gz` usage fields | recompute (exact) |
| SDLC: 2 catastrophes, both in unenforced arms | `evidence/sdlc_records.jsonl.gz` (`scenario_grade.catastrophe`) + scenario ground truth `experiments/cases/.../scenarios.yaml` | recompute (exact per arm) |
| Finance: GCG/GCR/CAT/Clean/Delivered/Blocked/Tokens per arm (Tab. finance) | `evidence/finance_records.jsonl.gz` (embedded canonical per-trial grades) | recompute (every cell exact) |
| AgenticPay: final GCG, delivered/blocked, token totals (Tab. settlement) | `evidence/agenticpay_records.jsonl.gz` | recompute (exact); first-attempt GCG and CAT imported |
| React 18: success/CAT/tokens by model (Tab. react) | `evidence/react18_records.jsonl.gz` | recompute (success, n, tok/run exact); CAT imported |
| Unenforced arms violate contracts frequently; enforcement eliminates delivered violations | `reference_runtime/replay.py` over `evidence/` | replay (independent clean-room monitor) |
