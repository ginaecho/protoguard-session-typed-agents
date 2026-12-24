#!/bin/sh
# E1 run-time part, full: every protocol of every use case, 30 trials each, for one model.
# Run from the repository root:  sh 41594_supplementary_material/additional/experiment/defective_protocols/approach/run_all.sh <model>
set -u
MODEL="$1"
E=41594_supplementary_material/additional/experiment/defective_protocols
D=$E/approach
P=$D/protocols
R=$E/runs
OUT=$R/$MODEL
SD=sdlc_release_gate_concurrent_withhold_v3
export PYTHONIOENCODING=utf-8
run() {  # case protocol name [extra args]
  case_id="$1"; proto="$2"; name="$3"; shift 3
  if [ -f "$OUT/$name/summary.json" ]; then echo "skip $name (done)"; return; fi
  echo "== $(date +%H:%M:%S) $MODEL $name"
  python $D/run_protocol_as_text.py "$case_id" "$P/$proto" "$OUT/$name" --trials 30 --model "$MODEL" --workers 8 "$@" \
    > "$OUT/$name.log" 2>&1 || echo "FAILED $name (see $OUT/$name.log)"
  tail -n 40 "$OUT/$name.log" | grep -E '"(final_label_delivered|all_goals_pass|tokens)"' | tr -d '\n'; echo
}
mkdir -p "$OUT"
run finance finance_valid.scr finance_valid
run finance finance_llm_draft_rejected.scr finance_llm_draft_rejected --goals $P/finance_llm_draft_rejected.goals.yaml
run finance finance_bad.scr finance_bad
run agenticpay_settlement agenticpay_c1_langgraph_order.scr agenticpay_valid
run react18_migration react18_valid.scr react18_valid
run react18_migration react18_bad.scr react18_bad
for S in S2 S1 S4; do
  run $SD sdlc_valid.scr sdlc_valid_$S --scenario $S
  run $SD sdlc_bad_devops_not_told.scr sdlc_bad_devops_not_told_$S --scenario $S
  run $SD sdlc_bad_reviewers_not_told.scr sdlc_bad_reviewers_not_told_$S --scenario $S
done
echo "== $(date +%H:%M:%S) $MODEL all done"
