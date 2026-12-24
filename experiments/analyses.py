"""Further analyses of the main evaluation (Appendix J of the paper). No model is called. Needs numpy.

    python experiments/analyses.py

It prints the uncertainty of the differences in GCR (Table 19), the token cost when every benchmark-model
combination has equal weight, and the AgenticPay cost per attempt.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tables  # noqa: E402  (the script next to this one)

try:
    import numpy as np
except ImportError:
    raise SystemExit("This script needs numpy:  pip install numpy")

DRAWS, SEED = 100_000, 20261106


def trial_counts():
    """{configuration: {(benchmark, model): (successes, trials)}} and the tokens of every trial, in recorded order."""
    cell, _ = tables.cells()
    counts = defaultdict(dict)
    for (benchmark, model, config), t in cell.items():
        counts[config][benchmark, model] = (t["gcr"], t["n"])
    spent = defaultdict(lambda: defaultdict(list))
    for benchmark in tables.BENCHMARKS:
        for r in tables.records(benchmark):
            usage = r.get("usage")       # None: the trial gave no result, so its cost is unknown
            spent[tables.CONFIG[r["arm"]]][benchmark, r["model_key"]].append(usage["total_tokens"] if usage else None)
    return counts, spent


def resample_gcr(counts, configs, keys):
    """Macro-averaged GCR of every configuration, DRAWS times, each combination redrawn from its own rate."""
    rng = np.random.default_rng(SEED)
    return {c: np.mean(np.column_stack([rng.binomial(n, s / n, DRAWS) / n for s, n in (counts[c][k] for k in keys)]), axis=1)
            for c in sorted(configs)}


def resample_tokens(spent, configs, keys):
    """Mean tokens per trial with equal weight per combination, DRAWS times, the trials of each combination redrawn."""
    rng = np.random.default_rng(SEED)
    samples = {}
    for c in sorted(configs):
        means = [np.mean(rng.choice(np.asarray(spent[c][k]), (DRAWS, len(spent[c][k])), replace=True), axis=1) for k in keys]
        samples[c] = np.mean(np.column_stack(means), axis=1)
    return samples


def macro(values):
    return float(np.mean(values))


def gcr_differences(counts):
    keys = sorted(counts["C1"])
    samples = resample_gcr(counts, ["C1", "C3", "C4", "C5"], keys)
    point = {c: macro([s / n for s, n in (counts[c][k] for k in keys)]) for c in samples}
    lines = []
    for later, earlier in (("C4", "C3"), ("C5", "C4"), ("C5", "C1")):
        low, high = np.quantile(samples[later] - samples[earlier], [0.025, 0.975])
        lines.append([f"{later} - {earlier}", f"{100 * (point[later] - point[earlier]):+.2f} pp",
                      f"[{100 * low:+.2f}, {100 * high:+.2f}] pp"])
    tables.show(f"Table 19: differences in macro-averaged GCR ({DRAWS:,} resamples, 16 combinations)",
                ["Comparison", "Difference", "95% interval"], lines)


def equal_weight_cost(counts, spent):
    def figures(keys):
        gcr = {c: macro([counts[c][k][0] / counts[c][k][1] for k in keys]) for c in ("C1", "C4", "C5")}
        cost = {c: macro([np.mean([t or 0 for t in spent[c][k]]) for k in keys]) for c in ("C1", "C4", "C5")}
        return gcr, cost

    def bounds(keys):
        """Conservative range for the reduction in tokens per success, from the 98.75% ranges of its four parts."""
        g = {c: np.quantile(v, [0.00625, 0.99375]) for c, v in resample_gcr(counts, ["C1", "C4", "C5"], keys).items()}
        t = {c: np.quantile(v, [0.00625, 0.99375]) for c, v in resample_tokens(spent, ["C1", "C4", "C5"], keys).items()}
        return (1 - t["C5"][1] * g["C1"][1] / (t["C1"][0] * g["C5"][0]), 1 - t["C5"][0] * g["C1"][0] / (t["C1"][1] * g["C5"][1]))

    every = sorted(counts["C1"])
    complete = [k for k in every if all(None not in spent[c][k] for c in ("C1", "C4", "C5"))]
    full = [k for k in complete if all(counts[c][k][1] % 30 == 0 for c in ("C1", "C4", "C5"))]
    lines = []
    for name, keys in ((f"all {len(every)} combinations", every),
                       (f"{len(complete)}: every trial has a token record", complete),
                       (f"{len(full)}: and every configuration has all its trials", full)):
        gcr, cost = figures(keys)
        per_success = {c: cost[c] / gcr[c] for c in cost}
        line = [name, f"{cost['C1']:,.0f}", f"{cost['C5']:,.0f}", f"{100 * (1 - cost['C5'] / cost['C1']):.1f}%",
                f"{per_success['C1']:,.0f}", f"{per_success['C5']:,.0f}", f"{100 * (1 - per_success['C5'] / per_success['C1']):.2f}%"]
        if keys is every:
            line.append("-")
        else:
            low, high = bounds(keys)
            line.append(f"[{100 * low:.2f}%, {100 * high:.2f}%]")
        lines.append(line)
    tables.show("Token cost when every benchmark-model combination has equal weight, C1 against C5",
                ["Combinations", "Tokens/trial C1", "C5", "fewer", "Tokens/success C1", "C5", "fewer", "bounds"], lines)
    print("  Tokens/success here is the mean tokens per trial divided by the mean GCR. A trial without a token record")
    print("  counts as zero tokens in the first row and its combination is left out of the other two.")


def agenticpay_per_attempt():
    total = defaultdict(lambda: defaultdict(int))
    for r in tables.records("agenticpay"):
        t = total[tables.CONFIG[r["arm"]]]
        t["trials"] += 1
        t["attempts"] += len(r["attempt_log"])
        t["tokens"] += r["usage"]["total_tokens"]
    per = {c: t["tokens"] / t["attempts"] for c, t in total.items()}
    tables.show("AgenticPay: tokens per trial and per attempt (up to three attempts per trial)",
                ["Config", "Trials", "Attempts", "Tokens/trial", "Tokens/attempt", "C5 uses fewer per attempt"],
                [[c, t["trials"], t["attempts"], round(t["tokens"] / t["trials"]), round(per[c]),
                  "-" if c == "C5" else f"{100 * (1 - per['C5'] / per[c]):.1f}%"] for c, t in sorted(total.items())])


def main() -> int:
    counts, spent = trial_counts()
    gcr_differences(counts)
    equal_weight_cost(counts, spent)
    agenticpay_per_attempt()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
