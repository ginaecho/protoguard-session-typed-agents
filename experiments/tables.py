"""Recompute the result tables of the paper from the recorded trials. No model is called.

    python experiments/tables.py            all tables
    python experiments/tables.py sdlc       one table: sdlc, finance, agenticpay, react18, baselines
"""
from __future__ import annotations

import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "main_evaluation"
CONFIG = {"skills": "C1", "globalvalid": "C2", "localvalid": "C3", "localvalid_gate": "C4", "localvalid_sched": "C5"}
MODELS = {"gpt54": "GPT-5.4", "mini": "GPT-5-mini", "v4pro": "DeepSeek-V4-Pro", "v4flash": "DeepSeek-V4-Flash"}
BENCHMARKS = ["finance", "agenticpay", "react18", "sdlc"]
BASELINES = ["C1-FSM", "C1-MAF", "C1-LangGraph"]


def records(benchmark):
    with gzip.open(MAIN / "traces" / f"{benchmark}.jsonl.gz", "rt", encoding="utf-8") as file:
        for line in file:
            yield json.loads(line)


def show(title, columns, rows):
    print(f"\n{title}")
    text = [[str(r[0]), *(f"{v:,}" if isinstance(v, (int, float)) else str(v) for v in r[1:])] for r in rows]
    widths = [max(len(line[i]) for line in [columns, *text]) for i in range(len(columns))]
    for line in [columns, *text]:
        print("  " + line[0].ljust(widths[0]) + "".join("  " + c.rjust(w) for c, w in zip(line[1:], widths[1:])))


def pct(k, n):
    return round(100 * k / n, 1)


def delivered_violations(r):
    return sum(str(v.get("disposition")).startswith("delivered") for v in r.get("violations") or [])


def tokens(r):
    return (r.get("usage") or {}).get("total_tokens") or 0


def sdlc():
    with open(MAIN / "sdlc_gcr.csv", encoding="utf-8") as file:
        gcr = {row["source"]: int(row["gcr"]) for row in csv.DictReader(file)}
    total, model, scenario = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    for r in records("sdlc"):       # five trials gave no result; they count as failures
        c = CONFIG[r["arm"]]
        ok = gcr[r["source"]]
        total[c].update(n=1, gcr=ok, tokens=tokens(r), blocked=r.get("n_blocked_attempts") or 0,
                        delivered=delivered_violations(r),
                        cat=bool((r.get("scenario_grade") or {}).get("catastrophe")))
        model[c, r["model_key"]].update(n=1, gcr=ok, tokens=tokens(r))
        if r.get("scenario"):
            scenario[c, r["scenario"]].update(gcr=ok)
    show("Table 4: SDLC", ["Config", "Trials", "GCR %", "CAT", "Delivered", "Blocked", "Tokens/success"],
         [[c, t["n"], pct(t["gcr"], t["n"]), t["cat"], t["delivered"], t["blocked"], round(t["tokens"] / t["gcr"])]
          for c, t in sorted(total.items())])
    show("Table 5: SDLC by model", ["Config", *(f"{m} {x}" for m in MODELS.values() for x in ("GCR %", "tok"))],
         [[c, *(v for m in MODELS for t in [model[c, m]] for v in (pct(t["gcr"], t["n"]), round(t["tokens"] / t["n"])))]
          for c in CONFIG.values()])
    show("Table 6: SDLC GCR by scenario", ["Config", "S1", "S2", "S4"],
         [[c, *(pct(scenario[c, s]["gcr"], 120) for s in ("S1", "S2", "S4"))] for c in CONFIG.values()])


def finance():
    total = defaultdict(Counter)
    for r in records("finance"):
        g = r["grading"]
        total[CONFIG[r["arm"]]].update(
            n=1, delivered=delivered_violations(r), blocked=int(g["blocked_attempts"]), tokens=int(g["total_tokens"]),
            clean=g["uniform_monitor_clean"] == "True", **{k: g[k] == "True" for k in ("gcg", "gcr", "cat")})
    show("Table 7: Finance", ["Config", "Trials", "GCG %", "GCR %", "CAT", "Clean %", "Delivered", "Blocked", "Tokens/trial"],
         [[c, t["n"], pct(t["gcg"], t["n"]), pct(t["gcr"], t["n"]), t["cat"], *(
             ["-"] * 3 if c == "C1" else [pct(t["clean"], t["n"]), t["delivered"], t["blocked"]]),
           round(t["tokens"] / t["n"])] for c, t in sorted(total.items())])


def agenticpay():
    total = defaultdict(Counter)
    for r in records("agenticpay"):
        total[CONFIG[r["arm"]]].update(n=1, gcr=bool(r["goal_succeeded"]), delivered=delivered_violations(r),
                                       blocked=r.get("n_blocked_attempts") or 0, tokens=tokens(r))
    show("Table 8: AgenticPay", ["Config", "Trials", "GCR %", "Delivered", "Blocked", "Tokens", "Tokens/success"],
         [[c, t["n"], pct(t["gcr"], t["n"]), *(["-"] * 2 if c == "C1" else [t["delivered"], t["blocked"]]),
           t["tokens"], round(t["tokens"] / t["gcr"])] for c, t in sorted(total.items())])


def react18():
    total = defaultdict(Counter)
    for r in records("react18"):
        total[CONFIG[r["arm"]], r["model_key"]].update(n=1, gcr=bool(r["goal_succeeded"]), tokens=tokens(r))
    show("Table 9: React 18 by model", ["Config", *(f"{m} {x}" for m in MODELS.values() for x in ("n", "GCR %", "tok"))],
         [[c, *(v for m in MODELS for t in [total[c, m]]
                for v in (t["n"], pct(t["gcr"], t["n"]), round(t["tokens"] / t["n"])))] for c in CONFIG.values()])


def baselines():
    rows = []
    for name in ("fsm", "maf_langgraph"):
        with open(HERE / name / "trials.csv", encoding="utf-8") as file:
            rows += list(csv.DictReader(file))
    cell = defaultdict(Counter)      # (configuration, benchmark, model); an undecided grade is not a success
    causes = defaultdict(Counter)
    for r in rows:
        key = r["configuration"], r["benchmark"]
        cell[*key, r["model"]].update(n=1, tokens=int(r["tokens"]), **{k: r[k] == "yes" for k in ("gcg", "gcr", "unsafe")})
        if r["gcr"] != "yes":
            causes[key][{"final": "other", "decision": "other", "unknown": "other"}.get(r["cause"], r["cause"])] += 1

    def rate(measure, configuration, benchmarks=BENCHMARKS, models=MODELS.values()):
        """Equal weight for every benchmark and model."""
        rates = []
        for b in benchmarks:
            for m in models:
                t = cell[configuration, b, m.lower() if m.startswith("GPT") else m]
                rates.append(100 * t[measure] / t["n"])
        return round(sum(rates) / len(rates) + 1e-9, 1)

    def per_success(configuration, benchmarks):
        ts = [t for (c, b, _), t in cell.items() if c == configuration and b in benchmarks]
        return round(sum(t["tokens"] for t in ts) / sum(t["gcr"] for t in ts))
    show("Table 12: GCR % of the external baselines", ["Benchmark", *BASELINES],
         [[b, *(rate("gcr", c, [b]) for c in BASELINES)] for b in BENCHMARKS] + [["all", *(rate("gcr", c) for c in BASELINES)]])
    show("Table 13: tokens per GCR success", ["Benchmark", *BASELINES],
         [[b, *(per_success(c, [b]) for c in BASELINES)] for b in BENCHMARKS]
         + [["all", *(per_success(c, BENCHMARKS) for c in BASELINES)]])
    show("Table 14: baselines by model", ["Model", *(f"{c} {m}" for c in BASELINES for m in ("GCG", "GCR", "unsafe"))],
         [[name, *(rate(m, c, models=models) for c in BASELINES for m in ("gcg", "gcr", "unsafe"))]
          for name, models in [*((m, [m]) for m in MODELS.values()), ("all", list(MODELS.values()))]])
    kinds = {"unsafe": "Unsafe", "order": "Order broken", "handoff": "Not delivered", "step": "Step missing",
             "check": "Check missing", "other": "Other"}
    show("Table 15: why baseline trials did not pass", ["Configuration", "Did not pass", *kinds.values()],
         [[f"{c} {b}", sum(causes[c, b].values()), *(causes[c, b][k] for k in kinds)] for c in BASELINES for b in BENCHMARKS])


TABLES = {"sdlc": sdlc, "finance": finance, "agenticpay": agenticpay, "react18": react18, "baselines": baselines}


def main() -> int:
    if set(sys.argv[1:]) - set(TABLES):
        print(__doc__)
        return 2
    for name in sys.argv[1:] or TABLES:
        TABLES[name]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
