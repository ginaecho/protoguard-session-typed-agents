#!/bin/sh
# Finish E1 (rerun the failed run and the trials a provider fault ended), then run E2. One job at a time.
# Run from the repository root.
set -u
E=41594_supplementary_material/additional/experiment/defective_protocols
D=$E/approach
P=$D/protocols
R=$E/runs
SD=sdlc_release_gate_concurrent_withhold_v3
export PYTHONIOENCODING=utf-8
echo "== $(date +%H:%M:%S) rerun gpt-5.4 sdlc_valid_S4"
rm -rf $R/gpt-5.4/sdlc_valid_S4
python $D/run_protocol_as_text.py $SD $P/sdlc_valid.scr $R/gpt-5.4/sdlc_valid_S4 --trials 30 --model gpt-5.4 \
  --workers 6 --scenario S4 > $R/gpt-5.4/sdlc_valid_S4.log 2>&1 || echo "FAILED sdlc_valid_S4"
for M in gpt-5.4 gpt-5.6-sol; do
  for S in S1 S2 S4; do
    for N in valid bad_devops_not_told bad_reviewers_not_told; do
      T=$R/$M/sdlc_${N}_$S
      if grep -q '"stop": "provider error' $T/trial-*.json 2>/dev/null; then
        echo "== $(date +%H:%M:%S) redo provider faults in $M sdlc_${N}_$S"
        python $D/run_protocol_as_text.py $SD $P/sdlc_$N.scr $T --trials 30 --model $M --workers 4 --scenario $S \
          --redo-provider-errors >> $T.log 2>&1 || echo "FAILED redo $T"
      fi
    done
  done
done
echo "== $(date +%H:%M:%S) E1 complete"
python $D/tabulate.py > $R/tabulate.log 2>&1 || echo "FAILED tabulate"
for M in gpt-5.4 gpt-5.6-sol; do
  echo "== $(date +%H:%M:%S) E2 $M"
  python 41594_supplementary_material/additional/experiment/drafting_rounds/approach/draft_rounds.py --model $M --repeats 10 --rounds 8 --workers 3 \
    > 41594_supplementary_material/additional/experiment/drafting_rounds/runs/$M.log 2>&1 || echo "FAILED E2 $M"
done
echo "== $(date +%H:%M:%S) all done"
