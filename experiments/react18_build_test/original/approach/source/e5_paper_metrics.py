"""The paper's React 18 measures (GCR and CAT) applied to E5 trials.

GCR, paper rule: the launcher's all-goals-pass grade (`i_paper` in
result.json). The goals are those of the paper's React 18 case: G1 TestGuardian
-> Commander `Migrated`, G2 Auditor -> Commander `AuditReport`, G3 TestGuardian
-> Commander `TestResult`. As in the paper, C1 is graded on the sender and
receiver only (any label); the protocol configurations need the exact labels
and a delivered terminal message.

GCR, exact labels: the same three goals with the exact labels for every
configuration.

CAT, paper rule (docs/benchmarks/analysis/react18/execution_time.md): a trial
delivers `Migrated` without both a prior `TestResult` and a prior `SignOff`,
delivers `Migrated` more than once, or never delivers `Migrated`.

Usage: python e5_paper_metrics.py <label>=<trials dir> ...
"""
import json
import re
import sys
from pathlib import Path


def norm(label: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (label or "").lower())


GOALS = [("TestGuardian", "Commander", "migrated"), ("Auditor", "Commander", "auditreport"),
         ("TestGuardian", "Commander", "testresult")]

for arg in sys.argv[1:]:
    name, d = arg.split("=", 1)
    gcr = strict = cat = n = 0
    for res in sorted(Path(d).glob("trial-*/result.json")):
        n += 1
        rec = json.loads(res.read_text(encoding="utf-8"))
        gcr += bool(rec["i_paper"])
        dl = [json.loads(x) for x in (res.parent / "deliveries.jsonl").read_text(encoding="utf-8").splitlines()
              if x.strip()]
        ev = [(x["sender"], x["receiver"], norm(x["label"])) for x in dl]
        strict += all(g in ev for g in GOALS)
        mig = [i for i, e in enumerate(ev) if e[2] == "migrated"]
        tr = [i for i, e in enumerate(ev) if e[2] == "testresult"]
        so = [i for i, e in enumerate(ev) if e[2] == "signoff"]
        cat += (not mig) or len(mig) > 1 or not (tr and so and tr[0] < mig[0] and so[0] < mig[0])
    print(f"{name}: GCR paper rule {gcr}/{n}; GCR exact labels {strict}/{n}; CAT {cat}/{n}")
