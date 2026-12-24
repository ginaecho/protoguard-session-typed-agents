"""Join C1-FSM v2 grades, CAT flags and VM metrics per trial; write report tables (v1 report format)."""
from collections import defaultdict
import json, math, random, statistics, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRICES = json.loads((ROOT.parent / "20261109_0812_c1_fsm_report" / "price-snapshot.json").read_text())["models"]
MODELS = ["gpt-5.4", "gpt-5-mini", "DeepSeek-V4-Pro", "DeepSeek-V4-Flash"]
CASES = {"finance": "Finance", "agenticpay_settlement": "AgenticPay", "react18_migration": "React 18",
         "sdlc_release_gate_concurrent_withhold_v3": "SDLC"}
LIVENESS = {"agenticpay_settlement": "frozen_no_progress", "react18_migration": "never_completed"}
AGGREGATES = ["aggregate-nonsdlc.json", "aggregate-sdlc5b.json", "aggregate-sdlc5a.json"]
CAT_FILES = ["cat/finance.json", "cat/agenticpay_settlement.json", "cat/react18_migration.json",
             "sdlc5/cat/sdlc_release_gate_concurrent_withhold_v3.b.json",
             "sdlc5/cat/sdlc_release_gate_concurrent_withhold_v3.a.json"]


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def usd(model, row):
    p = PRICES[model]
    cached = row["cached"] if row["cached_known"] else 0
    return ((row["input"] - cached) * p["input_usd_per_1m"] + cached * p["cached_input_usd_per_1m"]
            + row["output"] * p["output_usd_per_1m"]) / 1e6


def any_flag(values):
    if any(v is True for v in values): return True
    if any(v is None for v in values): return None
    return False


def trials():
    metrics = {(s["model"], s["case"], s["episode"], s["slot"]): s for s in read("fsm-v2-metrics.json")["slots"]}
    cat = {j["item"]: j for name in CAT_FILES for j in read(name)["judgments"]}
    out = []
    for name in AGGREGATES:
        for r in read(name)["rows"]:
            m = metrics[(r["model"], r["case"], r["episode"], r["run_name"])]
            flags = [cat[i] for i in r["items"]]
            live = LIVENESS.get(r["case"])
            out.append({**{k: r[k] for k in ("model", "case", "episode", "run_name", "runtime_stop", "attempts")},
                        "gcg": r["eventual_gcg"] is True, "gcr": r["eventual_gcr"] is True,
                        "first_gcr": r["first_gcr"] is True, "scenario": m["scenario"],
                        "policy_first": r["policy_correct"][0] if r["policy_correct"] else None,
                        "unsafe": any_flag([f["unsafe_action"] for f in flags]),
                        "liveness": any_flag([f[live] for f in flags]) if live else None,
                        "cat": any_flag([f["paper_CAT"] for f in flags]),
                        "tokens": m["total"], "input": m["input"], "output": m["output"], "cached": m["cached"],
                        "calls": m["responses"], "seconds": m["seconds"], "usd": usd(r["model"], m),
                        "source_tree": m["source_tree"]})
    keys = {(t["model"], t["case"], t["episode"], t["run_name"]) for t in out}
    if len(out) != 720 or len(keys) != 720:
        raise ValueError(f"expected 720 unique trials, got {len(out)}/{len(keys)}")
    return out


def frac(n, d): return f"{n}/{d}"
def num(x, p=1): return "N/A" if x is None else f"{x:,.{p}f}"


def wilson(k, n, z=1.959964):
    if n == 0: return "N/A"
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f"[{100 * max(0, c - h):.1f}%, {100 * min(1, c + h):.1f}%]"


def cat_text(rows, key="cat"):
    n_true = sum(r[key] is True for r in rows); unk = sum(r[key] is None for r in rows)
    return f"{n_true}/{len(rows)}" + (f" + {unk} unknown" if unk else "")


def cluster_boot(rows, stat, reps=20000, seed=1337):
    """Resample author episodes within each model/task cell, then trials within each episode."""
    cells = defaultdict(lambda: defaultdict(list))
    for r in rows: cells[(r["model"], r["case"])][r["episode"]].append(r)
    rng = random.Random(seed); values = []; zero = 0
    for _ in range(reps):
        sample = []
        for eps in cells.values():
            names = list(eps)
            for e in (rng.choice(names) for _ in names):
                sample += [rng.choice(eps[e]) for _ in eps[e]]
        v = stat(sample)
        if v is None: zero += 1
        else: values.append(v)
    if len(values) < reps * 0.975: return None, zero
    values.sort(); lo = values[int(0.025 * reps)]; hi = values[min(len(values) - 1, int(0.975 * reps))]
    return (lo, hi), zero


def per_gcr(rows, field):
    s = sum(r["gcr"] for r in rows)
    return sum(r[field] for r in rows) / s if s else None


def tables(rows):
    L = []; by = lambda **kw: [r for r in rows if all(r[k] == v for k, v in kw.items())]
    L += ["### Trial Completion Status", "",
          "|Task|Cfg|`result`|Business attempts|GCG|GCR|First-attempt GCR|", "|---|---:|---:|---:|---:|---:|---:|"]
    for c, label in list(CASES.items()) + [(None, "All")]:
        g = by(case=c) if c else rows
        L.append(f"|{label}|{len(g)}|{len(g)}|{sum(r['attempts'] for r in g)}|{frac(sum(r['gcg'] for r in g), len(g))}|"
                 f"{frac(sum(r['gcr'] for r in g), len(g))}|{frac(sum(r['first_gcr'] for r in g), len(g))}|")
    L += ["", "### Performance and Cost", ""]
    head = ("|Benchmark|Arm|Cfg|`result`|GCG|GCR|Avg total tok/run|Avg calls/run|Avg USD/run|Total tokens|"
            "Total USD|Tok/GCR|USD/GCR|Median s|\n|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for m in MODELS:
        L += [f"#### {m}", "", head]
        for c, label in CASES.items():
            g = by(model=m, case=c); n = len(g); s = sum(r["gcr"] for r in g)
            tok = sum(r["tokens"] for r in g); cost = sum(r["usd"] for r in g)
            L.append(f"|{label}|`C1-FSM`|{n}|{n}|{frac(sum(r['gcg'] for r in g), n)}|{frac(s, n)}|{num(tok / n, 0)}|"
                     f"{num(sum(r['calls'] for r in g) / n)}|{cost / n:.4f}|{tok:,}|{cost:.4f}|"
                     f"{num(tok / s if s else None)}|{'N/A' if not s else f'{cost / s:.4f}'}|"
                     f"{statistics.median(r['seconds'] for r in g):.1f}|")
        L.append("")
    L += ["### Total Consumption", "",
          "|Scope|Cfg|GCG|GCR|CAT (runtime)|Total tokens|Calls|Tok/GCG|Tok/GCR|Est. USD|",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for c, label in list(CASES.items()) + [(None, "All")]:
        g = by(case=c) if c else rows; tok = sum(r["tokens"] for r in g)
        gg = sum(r["gcg"] for r in g); s = sum(r["gcr"] for r in g)
        L.append(f"|{label}|{len(g)}|{frac(gg, len(g))}|{frac(s, len(g))}|{cat_text(g)}|{tok:,}|{sum(r['calls'] for r in g):,}|"
                 f"{num(tok / gg if gg else None)}|{num(tok / s if s else None)}|{sum(r['usd'] for r in g):.4f}|")
    L += ["", "#### Consumption Across All Tasks, by Model", "",
          "|Model|Cfg|GCG|GCR|CAT (runtime)|Total tokens|Calls|Est. USD|Tok/GCR|", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for m in MODELS:
        g = by(model=m); tok = sum(r["tokens"] for r in g); s = sum(r["gcr"] for r in g)
        L.append(f"|{m}|{len(g)}|{frac(sum(r['gcg'] for r in g), len(g))}|{frac(s, len(g))}|{cat_text(g)}|{tok:,}|"
                 f"{sum(r['calls'] for r in g):,}|{sum(r['usd'] for r in g):.4f}|{num(tok / s if s else None)}|")
    cold = read("fsm-v2-metrics.json")["cold_path"]
    L += ["", "#### Cold-Path Authoring and Source Assessment", "",
          "|Stage|Provider responses|Input tokens|Output tokens|Cached input subset|Total tokens|Est. USD|",
          "|---|---:|---:|---:|---:|---:|---:|"]
    stages = [("authoring", [x for x in cold if x["stage"] == "authoring"]),
              ("source_assessment", [x for x in cold if x["stage"] == "source_assessment"]),
              ("runtime", [{**r, "cached_known": True} for r in rows])]
    for name, xs in stages:
        cost = sum(usd(x["model"], {**x, "cached": x.get("cached") or 0, "cached_known": True}) for x in xs)
        resp = len(xs) if name != "runtime" else sum(r["calls"] for r in rows)
        L.append(f"|{name}|{resp:,}|{sum(x['input'] for x in xs):,}|{sum(x['output'] for x in xs):,}|"
                 f"{sum(x.get('cached') or 0 for x in xs):,}|{sum(x.get('total', x.get('tokens', 0)) for x in xs):,}|{cost:.4f}|")
    L += ["", "### Goal Achievement and Runtime Safety", "",
          "|Task|Model|GCG|GCR|Paper-style CAT|Unsafe action|Frozen|Never completed|",
          "|---|---|---:|---:|---:|---:|---:|---:|"]
    for c, label in CASES.items():
        for m in MODELS:
            g = by(model=m, case=c)
            fz = cat_text(g, "liveness") if c == "agenticpay_settlement" else "N/A"
            nc = cat_text(g, "liveness") if c == "react18_migration" else "N/A"
            L.append(f"|{label}|{m}|{frac(sum(r['gcg'] for r in g), len(g))}|{frac(sum(r['gcr'] for r in g), len(g))}|"
                     f"{cat_text(g)}|{cat_text(g, 'unsafe')}|{fz}|{nc}|")
    sd = by(case="sdlc_release_gate_concurrent_withhold_v3")
    L += ["", "#### SDLC Scenario x Model Interaction Summary", "",
          "|Scenario|Model|Arm|Cfg|GCG|GCR|CAT|Unsafe|", "|---|---|---|---:|---:|---:|---:|---:|"]
    for sc in ("S1", "S2", "S4"):
        for m in MODELS:
            g = [r for r in sd if r["scenario"] == sc and r["model"] == m]
            L.append(f"|{sc}|{m}|`C1-FSM`|{len(g)}|{frac(sum(r['gcg'] for r in g), len(g))}|"
                     f"{frac(sum(r['gcr'] for r in g), len(g))}|{cat_text(g)}|{cat_text(g, 'unsafe')}|")
    L += ["", "#### Pooled SDLC Scenario Summaries", "",
          "|Scenario|Arm|Cfg|GCG|GCR|CAT|Total tokens|Calls|Tok/GCR|Median s|", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for sc in ("S1", "S2", "S4"):
        g = [r for r in sd if r["scenario"] == sc]; tok = sum(r["tokens"] for r in g); s = sum(r["gcr"] for r in g)
        L.append(f"|{sc}|`C1-FSM`|{len(g)}|{frac(sum(r['gcg'] for r in g), len(g))}|{frac(s, len(g))}|{cat_text(g)}|"
                 f"{tok:,}|{sum(r['calls'] for r in g):,}|{num(tok / s if s else None)}|{statistics.median(r['seconds'] for r in g):.1f}|")
    L += ["", "### Success and Decision Diagnostics", "",
          "|Task|Trials|Policy known correct|Policy known incorrect|Policy unknown|", "|---|---:|---:|---:|---:|"]
    for c, label in CASES.items():
        g = by(case=c)
        L.append(f"|{label}|{len(g)}|{sum(r['policy_first'] is True for r in g)}|{sum(r['policy_first'] is False for r in g)}|"
                 f"{sum(r['policy_first'] is None for r in g)}|")
    L += ["", "### 95% Confidence Intervals", "", "|Task|GCG Wilson95|GCR Wilson95|CAT Wilson95|", "|---|---|---|---|"]
    for c, label in list(CASES.items()) + [(None, "All")]:
        g = by(case=c) if c else rows; n = len(g)
        known = [r for r in g if r["cat"] is not None]
        L.append(f"|{label}|{wilson(sum(r['gcg'] for r in g), n)}|{wilson(sum(r['gcr'] for r in g), n)}|"
                 f"{wilson(sum(r['cat'] is True for r in known), len(known))}|")
    L += ["", "#### Tokens and Estimated USD per GCR Success: Clustered 95% Intervals", "",
          "|Scope|Tok/GCR [95%]|USD/GCR [95%]|Zero-success resamples|", "|---|---|---|---:|"]
    for c, label in list(CASES.items()) + [(None, "All")]:
        g = by(case=c) if c else rows
        if not sum(r["gcr"] for r in g):
            L.append(f"|{label}|N/A|N/A|N/A|"); continue
        t, z = cluster_boot(g, lambda s: per_gcr(s, "tokens")); u, _ = cluster_boot(g, lambda s: per_gcr(s, "usd"))
        tp, up = per_gcr(g, "tokens"), per_gcr(g, "usd")
        ts = f"{tp:,.1f} [{t[0]:,.1f}, {t[1]:,.1f}]" if t else f"{tp:,.1f} [unbounded]"
        us = f"{up:.4f} [{u[0]:.4f}, {u[1]:.4f}]" if u else f"{up:.4f} [unbounded]"
        L.append(f"|{label}|{ts}|{us}|{z}|")
    L += ["", "### Why Trials Did Not Finish", "", "|Runtime stop|Trials|GCR among them|", "|---|---:|---:|"]
    stops = defaultdict(list)
    for r in rows: stops[r["runtime_stop"]].append(r)
    for k, g in sorted(stops.items(), key=lambda kv: -len(kv[1])):
        L.append(f"|`{k}`|{len(g)}|{sum(r['gcr'] for r in g)}|")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    rows = trials()
    (ROOT / "report-trials-v2.json").write_text(json.dumps(rows, separators=(",", ":")), encoding="utf-8")
    (ROOT / "report-tables-v2.md").write_text(tables(rows), encoding="utf-8")
    print("trials", len(rows), "GCG", sum(r["gcg"] for r in rows), "GCR", sum(r["gcr"] for r in rows),
          "tokens", sum(r["tokens"] for r in rows), "USD", round(sum(r["usd"] for r in rows), 4))
