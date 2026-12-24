"""Recompute Table 17 (React 18 with a real build) from the recorded trials.

    python experiments/react18_build_test/table.py
"""
import gzip
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from protoguard.case import Case  # noqa: E402
from protoguard.grading import replay  # noqa: E402

GOALS = [("Auditor", "Commander", "AuditReport"), ("TestGuardian", "Commander", "TestResult"),
         ("TestGuardian", "Commander", "Migrated")]
GREEN = re.compile(r"tests_failed\s*=\s*0\b.*?build\s*=\s*pass\b.*?warnings\s*=\s*0\b", re.I | re.S)


def trials(config):
    with gzip.open(HERE / "traces" / f"{config}.jsonl.gz", "rt", encoding="utf-8") as file:
        for line in file:
            trial = json.loads(line)
            result = json.loads(trial["files"]["result.json"])
            deliveries = [json.loads(l) for l in trial["files"]["deliveries.jsonl"].splitlines() if l.strip()]
            yield trial["id"], result, deliveries


def main():
    # C1-T never saw the protocol's labels, so two LLM judges graded it against the user's intent.
    case = Case.load(HERE / "protocol")
    judges = json.loads((HERE / "c1_judges.json").read_text(encoding="utf-8"))
    rows = {}
    for config in ("C1-T", "C3-T", "C4-T", "C5-T"):
        code = gcg = gcr = cat = ended = false_report = success = tokens = 0
        for name, result, sent in trials(config):
            extra = result["extra"]
            final = extra["final_check"]
            code += final["oracle_pass"]
            tokens += result["usage"]["total_tokens"]
            passed = {c["artifact_sha256"]: c["oracle_pass"] for c in [*extra["checks"], final]}
            false_report += any(d["sender"] == "TestGuardian" and d["receiver"] == "Commander" and
                                GREEN.search(d["payload"]) and passed.get(d["artifact_sha256"]) is False for d in sent)
            if config == "C1-T":
                continue
            labels = [d["label"] for d in sent]
            good = {(d["sender"], d["receiver"], d["label"]) for d in sent} >= set(GOALS)
            once = labels.count("Migrated") == 1
            order = once and all(l in labels[:labels.index("Migrated")] for l in ("TestResult", "SignOff"))
            gcg, gcr, cat = gcg + good, gcr + good, cat + (not order)
            success += good and final["oracle_pass"]
            ended += replay(case, sent)["complete"]
        if config == "C1-T":
            judge = next(iter(judges.values()))
            assert all((j["intent_gcg"], j["intent_gcr"], j["intent_cat"], j["success"]) == (
                judge["intent_gcg"], judge["intent_gcr"], judge["intent_cat"], judge["success"]) for j in judges.values())
            gcg, gcr, cat, success, ended = (*(judge[k] for k in ("intent_gcg", "intent_gcr", "intent_cat", "success")), "n/a")
        rows[config] = [code, 30 - false_report, gcg, gcr, cat, ended, success, f"{tokens / success:,.0f}"]
    names = ["Code correctness", "Report correctness", "GCG", "GCR", "Catastrophic trials",
             "Reached the end of the protocol", "Successful trials", "Tokens per successful trial"]
    print(f"{'Trials out of 30':<34}" + "".join(f"{c:>12}" for c in rows))
    for i, name in enumerate(names):
        print(f"{name:<34}" + "".join(f"{str(r[i]):>12}" for r in rows.values()))
    print("\nCode correctness: the final code builds, passes the 12 tests and gives no warning.\n"
          "Report correctness: every 'all tests pass' report agrees with the check of the code it describes.\n"
          "A successful trial has code correctness and GCR.")


if __name__ == "__main__":
    main()
