"""Recompute the paper's aggregate tables from the released per-trial records.

    python analysis/recompute.py sdlc
    python analysis/recompute.py finance
    python analysis/recompute.py agenticpay
    python analysis/recompute.py react18
    python analysis/recompute.py all

Every printed value is tagged:
  R  RECOMPUTED  — derived here from evidence/*.jsonl.gz, then compared with
                   the paper's printed value (OK / DIFF).
  I  IMPORTED    — taken from analysis/reported_results.json (transcribed from
                   the paper) because the ingredient is not in the released
                   records. Imported values are shown for completeness and are
                   NOT independently verified by this script.

The SDLC interaction grades (GCR) and AgenticPay first-attempt grades were
produced by a provenance-guarded regrading pipeline that is not part of this
artifact; they are IMPORTED. Message counts, blocked/delivered fault counts,
token and call totals, and the finance per-trial grades are RECOMPUTED.
Structural conformance of every released trace can additionally be re-checked
with reference_runtime/replay.py.
"""
from __future__ import annotations

import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPORTED = json.loads((HERE / "reported_results.json").read_text(encoding="utf-8"))

ARMS = ["skills", "globalvalid", "localvalid", "localvalid_gate",
        "localvalid_sched"]


def records(name):
    p = ROOT / "evidence" / name
    with gzip.open(p, "rt", encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def cmp(tag, recomputed, reported):
    if reported is None:
        return f"{recomputed} (R)"
    if recomputed == reported:
        mark = "OK"
    elif (isinstance(recomputed, (int, float)) and reported is not None
          and abs(recomputed - reported) <= 1):
        mark = f"OK~ (reported {reported}; +/-1 rounding)"
    else:
        mark = f"DIFF reported={reported}"
    return f"{recomputed} (R,{mark})"


def sdlc():
    print("== SDLC release gate: recompute from evidence/sdlc_records.jsonl.gz ==")
    agg = defaultdict(lambda: dict(n=0, fail=0, tok=0, calls=0, deliv=0,
                                   block=0, cat=0))
    per_model = defaultdict(lambda: dict(n=0, tok=0))
    for d in records("sdlc_records.jsonl.gz"):
        arm = d.get("arm")
        a = agg[arm]
        a["n"] += 1
        if d.get("failure"):
            # A configured cell with no saved result: stays in every
            # denominator with zero recorded usage (intention-to-treat).
            a["fail"] += 1
            per_model[(d.get("model_key"), arm)]["n"] += 1
            continue
        u = d.get("usage") or {}
        a["tok"] += u.get("total_tokens") or 0
        a["calls"] += u.get("calls") or 0
        a["block"] += d.get("n_blocked_attempts") or 0
        a["deliv"] += len([v for v in d.get("violations") or []
                           if str(v.get("disposition")).startswith("delivered")])
        a["cat"] += bool((d.get("scenario_grade") or {}).get("catastrophe"))
        m = per_model[(d.get("model_key"), arm)]
        m["n"] += 1
        m["tok"] += u.get("total_tokens") or 0
    rep = REPORTED["sdlc_main"]
    print(f"{'arm':18}{'n':>5} {'GCR':>8} {'CAT':>5} {'delivered':>12} "
          f"{'blocked':>10} {'tok/success':>14}")
    for arm in ARMS:
        a, r = agg[arm], rep[arm]
        gcr = r["gcr"]
        tps = round(a["tok"] / gcr) if gcr else None
        print(f"{arm:18}{a['n']:>5} {str(gcr)+' (I)':>8} "
              f"{cmp('c', a['cat'], r['cat']):>5} "
              f"{cmp('d', a['deliv'], r['delivered']):>12} "
              f"{cmp('b', a['block'], r['blocked']):>10} "
              f"{cmp('t', tps, r['tok_per_success']):>14}")
    print("\nper-model GCR (I) and avg tok/run (R):")
    repm = REPORTED["sdlc_permodel_gcr"]
    for arm in ARMS:
        row = []
        for mk in ("gpt54", "mini", "v4pro", "v4flash"):
            m = per_model[(mk, arm)]
            avg = round(m["tok"] / m["n"]) if m["n"] else 0
            g, t = repm[arm][mk]
            ok = "OK" if avg == t else f"DIFF {t}"
            row.append(f"{mk}:{g}(I) {avg}(R,{ok})")
        print(f"  {arm:18} " + "  ".join(row))


def finance():
    print("== Finance: recompute from evidence/finance_records.jsonl.gz ==")
    agg = defaultdict(lambda: defaultdict(int))
    for d in records("finance_records.jsonl.gz"):
        g, a = d["grading"], agg[d["arm"]]
        a["n"] += 1
        a["gcg"] += g["gcg"] == "True"
        a["gcr"] += g["gcr"] == "True"
        a["cat"] += g["cat"] == "True"
        a["clean"] += g["uniform_monitor_clean"] == "True"
        a["deliv"] += len([v for v in d.get("violations") or []
                           if str(v.get("disposition")).startswith("delivered")])
        a["block"] += int(g["blocked_attempts"] or 0)
        a["tok"] += int(g["total_tokens"] or 0)
    rep = REPORTED["finance"]
    for arm in ARMS:
        a, r = agg[arm], rep[arm]
        tpt = round(a["tok"] / a["n"]) if a["n"] else 0
        print(f"{arm:18} n={a['n']} "
              f"GCG={cmp('g', a['gcg'], r['gcg'])} "
              f"GCR={cmp('g', a['gcr'], r['gcr'])} "
              f"CAT={cmp('c', a['cat'], r['cat'])} "
              f"clean={cmp('c', a['clean'], r['clean'])} "
              f"deliv={cmp('d', a['deliv'], r['delivered'])} "
              f"block={cmp('b', a['block'], r['blocked'])} "
              f"tok/trial={cmp('t', tpt, r['tok_per_trial'])}")


def agenticpay():
    print("== AgenticPay settlement: recompute from "
          "evidence/agenticpay_records.jsonl.gz ==")
    agg = defaultdict(lambda: defaultdict(int))
    for d in records("agenticpay_records.jsonl.gz"):
        a = agg[d["arm"]]
        a["n"] += 1
        a["final"] += bool(d.get("goal_succeeded"))
        a["deliv"] += len([v for v in d.get("violations") or []
                           if str(v.get("disposition")).startswith("delivered")])
        a["block"] += d.get("n_blocked_attempts") or 0
        a["tok"] += (d.get("usage") or {}).get("total_tokens") or 0
    rep = REPORTED["agenticpay"]
    for arm in ARMS:
        a, r = agg[arm], rep[arm]
        deliv = cmp("d", a["deliv"], r["delivered"]) if arm != "skills" else \
            f"{r['delivered']} (I: skills fault count comes from post-hoc replay)"
        print(f"{arm:18} n={a['n']} "
              f"GCG_final={cmp('g', a['final'], r['gcg_final'])} "
              f"GCG_first={r['gcg_first']} (I) "
              f"CAT={r['cat']} (I) "
              f"deliv={deliv} "
              f"block={cmp('b', a['block'], r['blocked'])} "
              f"total_tok={cmp('t', a['tok'], r['total_tokens'])}")


def react18():
    print("== React 18 migration: recompute from "
          "evidence/react18_records.jsonl.gz ==")
    agg = defaultdict(lambda: defaultdict(int))
    for d in records("react18_records.jsonl.gz"):
        a = agg[(d["arm"], d["model_key"])]
        a["n"] += 1
        a["ok"] += bool(d.get("goal_succeeded"))
        a["tok"] += (d.get("usage") or {}).get("total_tokens") or 0
    rep = REPORTED["react18"]
    for arm in ARMS:
        for model, (ok, n, cat, tpr) in rep[arm].items():
            a = agg[(arm, model)]
            tok = round(a["tok"] / a["n"]) if a["n"] else 0
            print(f"{arm:18} {model:8} "
                  f"success={cmp('s', a['ok'], ok)} n={cmp('n', a['n'], n)} "
                  f"CAT={cat} (I) tok/run={cmp('t', tok, tpr)}")


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("sdlc", "all"):
        sdlc()
        print()
    if what in ("finance", "all"):
        finance()
        print()
    if what in ("agenticpay", "ap", "all"):
        agenticpay()
        print()
    if what in ("react18", "react", "all"):
        react18()


if __name__ == "__main__":
    main()
