"""E1 run-time part: one table from the runs/<model>/<run>/trial-*.json files.

Run from the repository root:  python <this file>
Writes runs/runtime-results.csv and REPORT.md in the experiment folder.

For each run it counts trials that ended on the task's final label, trials that stalled (too many
waits in a row), trials that hit the message limit, and trials a provider fault ended. SDLC and Finance
trials are also graded with the rules used for the paper's no-protocol trials
(maf_langraph/approach/grading/paper_rules.py), because those rules do not depend on which labels a
protocol kept or dropped.
"""
import csv
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPERIMENT = HERE.parent
sys.path.insert(0, str(EXPERIMENT.parent / "maf_langraph" / "approach" / "grading"))
import paper_rules as P  # noqa: E402

VERDICT = json.loads((EXPERIMENT / "runs" / "nuscr-verdicts.json").read_text(encoding="utf-8"))
RUNS = [("Finance", "finance", "finance_valid", "finance_valid.scr", None),
        ("Finance", "finance", "finance_llm_draft_rejected", "finance_llm_draft_rejected_inlined.scr", None),
        ("Finance", "finance", "finance_bad", "finance_bad.scr", None),
        ("AgenticPay", "agenticpay_settlement", "agenticpay_valid", "agenticpay_c1_langgraph_order.scr", None),
        ("React 18", "react18_migration", "react18_valid", "react18_valid.scr", None),
        ("React 18", "react18_migration", "react18_bad", "react18_bad.scr", None)]
SD = "sdlc_release_gate_concurrent_withhold_v3"
for scenario in ("S1", "S2", "S4"):
    for name in ("valid", "bad_devops_not_told", "bad_reviewers_not_told"):
        RUNS.append((f"SDLC {scenario}", SD, f"sdlc_{name}_{scenario}", f"sdlc_{name}.scr", scenario))
rows = []
for model in ("gpt-5.4", "gpt-5.6-sol"):
    for use_case, case, run, protocol, scenario in RUNS:
        files = sorted((EXPERIMENT / "runs" / model / run).glob("trial-*.json"))
        if not files:
            continue
        trials = [json.loads(f.read_text(encoding="utf-8")) for f in files]
        usable = [t for t in trials if not str(t["stop"]).startswith("provider error")]
        row = {"model": model, "use_case": use_case, "run": run, "nuscr_accepts": VERDICT[protocol]["accepted"],
               "trials": len(trials), "provider_fault": len(trials) - len(usable),
               "final_label": sum(t["stop"] == "final label delivered" for t in usable),
               "stalled": sum(t["stop"] == "too many waits in a row" for t in usable),
               "message_limit": sum(t["stop"] == "message limit" for t in usable),
               "median_messages": statistics.median(len(t["messages"]) for t in usable) if usable else "",
               "tokens": sum(t["tokens"] for t in trials), "GCG": "", "GCR": "", "CAT": ""}
        if case in ("finance", SD) and usable:
            grades = [P.grade(case, t["messages"], scenario) for t in usable]
            row.update(GCG=sum(g["GCG"] for g in grades), GCR=sum(g["GCR"] for g in grades), CAT=sum(g["CAT"] for g in grades))
        rows.append(row)
with open(EXPERIMENT / "runs" / "runtime-results.csv", "w", encoding="utf-8", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
L = ["# Run-time results: the whole protocol given to the team as text, no enforcement\n",
     "Each row is one protocol with one model. Counts are trials. GCG, GCR and CAT use the rules "
     "of the paper's no-protocol trials and are given for Finance and SDLC.\n",
     "|Model|Use case|Protocol|nuScr|Trials|Ended on final label|Stalled|Message limit|Provider fault|GCR|CAT|Tokens|",
     "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
for r in rows:
    L.append(f"|{r['model']}|{r['use_case']}|{r['run']}|{'accepted' if r['nuscr_accepts'] else 'rejected'}|{r['trials']}|"
             f"{r['final_label']}|{r['stalled']}|{r['message_limit']}|{r['provider_fault']}|{r['GCR']}|{r['CAT']}|{r['tokens']:,}|")
(EXPERIMENT / "REPORT.md").write_text("\n".join(L) + "\n", encoding="utf-8")
print("\n".join(L))
