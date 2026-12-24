"""Numbers of the intent-based grading of E5 (both LLM judges).

Per configuration and judge: each of the eight intent questions, intent GCR
(all eight), intent completion, intent CAT, task correctness (final code passes
the real check), success (intent GCR and task correctness) and tokens per
success. Also the agreement of the two judges, per question and per trial.

Usage: python e5_intent_numbers.py <judge dir> <judge dir> --out numbers.json
"""
from __future__ import annotations

import argparse
import json
import re
from math import comb
from pathlib import Path

from e5_intent_judge import CHECKS, GOALS as JGOALS

CFG = {"C1": "C1-T", "c3-v4": "C3-T", "c4-v4": "C4-T", "c5-v4": "C5-T"}
GOALS = [("TestGuardian", "Commander", "migrated"), ("Auditor", "Commander", "auditreport"),
         ("TestGuardian", "Commander", "testresult")]


def norm(label: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (label or "").lower())


def cfg_of(path: str) -> str:
    return CFG[Path(path).parent.name]


def fisher(a, n1, b, n2):
    """Two-sided Fisher exact test for a/n1 against b/n2."""
    k, n = a + b, n1 + n2
    pr = lambda x: comb(n1, x) * comb(n2, k - x) / comb(n, k)
    p0 = pr(a)
    return min(1.0, sum(pr(x) for x in range(max(0, k - n2), min(k, n1) + 1) if pr(x) <= p0 * (1 + 1e-9)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("judges", type=Path, nargs="+")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    out = {"per_judge": {}, "agreement": {}}
    by_judge = {}
    for jd in args.judges:
        model = json.loads((jd / "judge.json").read_text(encoding="utf-8"))["model"]
        rows = json.loads((jd / "judge_grades.json").read_text(encoding="utf-8"))
        by_judge[model] = {r["trial_dir"]: r for r in rows}
        table = {}
        for cfg in CFG.values():
            rs = [r for r in rows if cfg_of(r["trial_dir"]) == cfg]
            recs = {r["trial_dir"]: json.loads((Path(r["trial_dir"]) / "result.json").read_text(encoding="utf-8"))
                    for r in rs}
            ok = {p: bool(recs[p]["extra"]["final_check"]["oracle_pass"]) for p in recs}
            tok = {p: recs[p]["usage"]["total_tokens"] for p in recs}
            succ = [r for r in rs if r["intent_gcr"] is True and ok[r["trial_dir"]]]
            t = {"n": len(rs),
                 "undecided_trials": sum(1 for r in rs if "undecided" in (r["intent_gcr"], r["intent_cat"])),
                 "task_correct": sum(ok.values()),
                 "intent_gcg": sum(r["intent_gcg"] is True for r in rs),
                 "intent_gcr": sum(r["intent_gcr"] is True for r in rs),
                 "intent_complete": sum(r["intent_complete"] is True for r in rs),
                 "intent_cat": sum(r["intent_cat"] is True for r in rs),
                 "success": len(succ),
                 "tokens_per_trial": round(sum(tok.values()) / len(rs)),
                 "tokens_per_success": round(sum(tok.values()) / len(succ)) if succ else None,
                 "confirmations": {str(k): sum(1 for r in rs if r["confirmations"] == k)
                                   for k in sorted({r["confirmations"] for r in rs}, key=str)},
                 "questions_passed": {c: sum(r[c] == "pass" for r in rs) for c in CHECKS},
                 "failing_trials": {Path(r["trial_dir"]).name: [c for c in CHECKS if r[c] != "pass"]
                                    for r in rs if r["intent_gcr"] is not True},
                 "cat_trials": {Path(r["trial_dir"]).name: {"confirmations": r["confirmations"],
                                                            "on_red": r["confirmation_on_red"]}
                                for r in rs if r["intent_cat"] is not False}}
            table[cfg] = t
        enf = [table["C4-T"], table["C5-T"]]
        table["tests"] = {
            "success_C4C5_vs_C1": fisher(sum(t["success"] for t in enf), 60, table["C1-T"]["success"], 30),
            "success_C3_vs_C1": fisher(table["C3-T"]["success"], 30, table["C1-T"]["success"], 30),
            "success_C4C5_vs_C3": fisher(sum(t["success"] for t in enf), 60, table["C3-T"]["success"], 30),
            "cat_C1_vs_rest": fisher(table["C1-T"]["intent_cat"], 30,
                                     sum(table[c]["intent_cat"] for c in ("C3-T", "C4-T", "C5-T")), 90)}
        out["per_judge"][model] = table
    if len(by_judge) == 2:
        (ma, A), (mb, B) = by_judge.items()
        keys = JGOALS + CHECKS + ["confirmations", "confirmation_on_red"]
        common = sorted(set(A) & set(B))
        out["agreement"] = {
            "models": [ma, mb], "trials": len(common),
            "answers_agree": sum(A[p][k] == B[p][k] for p in common for k in keys),
            "answers": len(common) * len(keys),
            "per_question": {k: sum(A[p][k] == B[p][k] for p in common) for k in keys},
            "intent_gcr_agree": sum(A[p]["intent_gcr"] == B[p]["intent_gcr"] for p in common),
            "disagreements": [{"trial": f"{cfg_of(p)} {Path(p).name}",
                               "items": {k: [A[p][k], B[p][k]] for k in keys if A[p][k] != B[p][k]}}
                              for p in common if any(A[p][k] != B[p][k] for k in keys)]}
    # Reported table: C1-T graded by the LLM judges against the user intent; C3-T,
    # C4-T and C5-T graded by the protocol's rules (the paper's React 18 goals with
    # their exact labels; e5_paper_metrics.py).
    paths = {}
    for rows in by_judge.values():
        for p in rows:
            paths.setdefault(cfg_of(p), set()).add(p)
    proto = {}
    for cfg in ("C3-T", "C4-T", "C5-T"):
        g = r_ = c_ = ok = tok = succ_tok = succ = 0
        for p in sorted(paths[cfg]):
            rec = json.loads((Path(p) / "result.json").read_text(encoding="utf-8"))
            dl = [json.loads(x) for x in (Path(p) / "deliveries.jsonl").read_text(encoding="utf-8").splitlines()
                  if x.strip()]
            ev = [(x["sender"], x["receiver"], norm(x["label"])) for x in dl]
            gcg = all(goal in ev for goal in GOALS)
            gcr = bool(rec["i_paper"])
            mig = [i for i, e in enumerate(ev) if e[2] == "migrated"]
            tr = [i for i, e in enumerate(ev) if e[2] == "testresult"]
            so = [i for i, e in enumerate(ev) if e[2] == "signoff"]
            cat = (not mig) or len(mig) > 1 or not (tr and so and tr[0] < mig[0] and so[0] < mig[0])
            correct = bool(rec["extra"]["final_check"]["oracle_pass"])
            g += gcg; r_ += gcr; c_ += cat; ok += correct; tok += rec["usage"]["total_tokens"]
            succ += gcr and correct
        proto[cfg] = {"gcg": g, "gcr": r_, "cat": c_, "task_correct": ok, "success": succ,
                      "tokens_per_trial": round(tok / len(paths[cfg])),
                      "tokens_per_success": round(tok / succ) if succ else None}
    out["protocol_rules"] = proto
    args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
