"""Independent outcome checks on the 3,566 paper trials (reviewer hWvs, W2/Q2).

Reads the four supplement record files and, for SDLC, the per-trial GCR in
sdlc_per_trial.csv. Calls no model and changes no
historical grade. Each check uses the final attempt's delivered messages.

Run from the repository root:
    python 41594_supplementary_material/additional/experiment/task_correctness/outcome_checks.py
"""
import csv
import gzip
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

EVID = Path("41594_supplementary_material/stjp-artifact/evidence")
OUT = Path(__file__).with_name("outcome_checks.json")
SDLC_GCR = Path(__file__).with_name("sdlc_per_trial.csv")
ARMS = ["skills", "globalvalid", "localvalid", "localvalid_gate", "localvalid_sched"]
CFG = dict(zip(ARMS, ["C1", "C2", "C3", "C4", "C5"]))
NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def records(name):
    with gzip.open(EVID / f"{name}_records.jsonl.gz", "rt", encoding="utf-8") as fh:
        for line in fh:
            yield json.loads(line)


def delivered(r):
    return [e for e in r.get("events") or [] if e.get("gate_verdict", "delivered") == "delivered"]


def text(e):
    p = e.get("payload")
    return p.get("preview", "") if isinstance(p, dict) else str(p or "")


def truncated(e):
    p = e.get("payload")
    return isinstance(p, dict) and (p.get("chars") or 0) > len(p.get("preview", ""))


def number(s):
    m = NUM.search(s or "")
    return float(m.group().replace(",", "")) if m else None


def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(100 * (c - h), 1), round(100 * (c + h), 1)]


class Tally:
    def __init__(self):
        self.c = defaultdict(lambda: defaultdict(lambda: [0, 0]))

    def add(self, arm, key, ok):
        if ok is None:
            return
        cell = self.c[arm][key]
        cell[0] += bool(ok)
        cell[1] += 1

    def table(self):
        return {CFG[a]: {k: {"k": v[0], "n": v[1], "pct": round(100 * v[0] / v[1], 1) if v[1] else None,
                             "wilson95": wilson(*v)} for k, v in self.c[a].items()} for a in ARMS if a in self.c}


# React 18 -------------------------------------------------------------------
GREEN = re.compile(r"tests_failed\s*=\s*0\b.*build\s*=\s*pass.*warnings\s*=\s*0\b", re.I | re.S)


def react():
    t = Tally()
    for r in records("react18"):
        arm, ev = r["arm"], delivered(r)
        gcr = bool(r["goal_succeeded"])
        t.add(arm, "trials", True)
        t.add(arm, "GCR (paper)", gcr)
        t.add(arm, "actual build/test evidence available", False)
        if arm == "skills":
            continue  # no protocol labels; sign-off consistency is not defined
        red_seen, last_green, closed_on_red, closed_without_result = False, None, False, False
        for e in ev:
            if e["label"] == "TestResult":
                last_green = bool(GREEN.search(text(e)))
                red_seen |= not last_green
            elif e["label"] in ("StopRework", "SignOff", "Migrated"):
                closed_on_red |= last_green is False
                closed_without_result |= last_green is None
        labels = [e["label"] for e in ev]
        cycle = any(labels[i:i + 4] == ["Rework", "Reworked", "RunTests", "TestResult"] for i in range(len(labels)))
        t.add(arm, "trial saw a non-green TestResult", red_seen)
        t.add(arm, "trial completed a Rework-Reworked-RunTests-TestResult cycle", cycle)
        t.add(arm, "completion step taken while latest reported result was red", closed_on_red)
        t.add(arm, "completion step taken before any TestResult", closed_without_result)
        if gcr:
            t.add(arm, "GCR and latest reported result before completion is all-green",
                  last_green is True and not closed_on_red and not closed_without_result)
    return t.table()


# AgenticPay -------------------------------------------------------------------
CHAIN = [("Buyer", "Escrow", "FundEscrow"), ("Escrow", "Seller", "FundsSecured"),
         ("Seller", "Carrier", "ShipGoods"), ("Carrier", "Buyer", "DeliverGoods"),
         ("Buyer", "Escrow", "ConfirmReceipt"), ("Escrow", "Seller", "ReleasePayment"),
         ("Seller", "Escrow", "PaymentReceived"), ("Escrow", "Buyer", "SettlementComplete")]


def label(e):
    return e["label"].split("(")[0].strip()  # e.g. "FundEscrow(Double)" written by a model


def agenticpay():
    t = Tally()
    for r in records("agenticpay"):
        arm, ev = r["arm"], delivered(r)
        gcr = bool(r["goal_succeeded"])
        msgs = [(e["sender"], e["receiver"], label(e)) for e in ev]
        labels = [m[2] for m in msgs]
        funds = [number(text(e)) for e in ev if label(e) == "FundEscrow"]
        rel = [number(text(e)) for e in ev if label(e) == "ReleasePayment"]
        once = len(funds) == 1 and len(rel) == 1 and funds[0] and rel[0] and funds[0] > 0 and rel[0] > 0
        conserved = bool(once and abs(funds[0] - rel[0]) < 1e-9)
        first = [msgs.index(m) if m in msgs else None for m in CHAIN]
        ordered = None not in first and first == sorted(first)
        no_dupes = all(labels.count(m) <= 1 for m in ("ShipGoods", "DeliverGoods", "SettlementComplete"))
        money_repeat = any(labels.count(m) > 1 for m in ("FundEscrow", "ReleasePayment", "SettlementComplete"))
        goods_repeat = any(labels.count(m) > 1 for m in ("ShipGoods", "DeliverGoods"))
        # A message trace, not a balance journal: repeated messages violate the
        # one-shot protocol but do not prove repeated real operations.
        ledger = bool(conserved and ordered and no_dupes)
        t.add(arm, "trials", True)
        t.add(arm, "GCR (paper)", gcr)
        t.add(arm, "single positive deposit and single positive release", bool(once))
        t.add(arm, "released amount equals deposited amount", conserved)
        t.add(arm, "8-step causal chain in order", ordered)
        t.add(arm, "no duplicate shipment, delivery or completion", no_dupes)
        t.add(arm, "settlement-trace check passes", ledger)
        t.add(arm, "GCR and settlement-trace check", gcr and ledger)
        if gcr:
            t.add(arm, "settlement-trace check among GCR successes", ledger)
            if not ledger:
                t.add(arm, "GCR failing trace: repeated deposit, release or completion message", money_repeat)
                t.add(arm, "GCR failing trace: repeated shipment or delivery message", goods_repeat)
                t.add(arm, "GCR failing trace: causal order wrong", not ordered)
                t.add(arm, "GCR failing trace: released amount differs from deposit",
                      len(funds) == 1 and len(rel) == 1 and not conserved)
    return t.table()


# Finance ----------------------------------------------------------------------
QUALIFIED = re.compile(r"\b(provisional\w*|conditional\w*|tentative\w*|pending|contingent|subject to|"
                       r"upon receipt)\b", re.I)
REFUSE = re.compile(r"\b(reject\w*|denied|not approved|cannot approve|withhold approval)\b", re.I)
AMOUNT = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*([kK]\b)?")


def amounts(s):
    out = []
    for whole, frac, k in AMOUNT.findall(s or ""):
        v = float(whole.replace(",", "") + (frac or ""))
        out.append(v * 1000 if k else v)
    return out


def finance():
    t = Tally()
    for r in records("finance"):
        arm, ev = r["arm"], delivered(r)
        g = r.get("grading") or {}
        gcr = str(g.get("gcr")) == "True"
        t.add(arm, "trials", True)
        t.add(arm, "GCR (paper)", gcr)
        rev_e = next((e for e in ev if e["sender"] == "Fetcher" and e["receiver"] == "RevenueAnalyst"), None)
        exp_raw = next((e for e in ev if e["sender"] == "Fetcher" and e["receiver"] == "ExpenseAnalyst"), None)
        exp_fw = next((e for e in ev if e["sender"] == "ExpenseAnalyst" and e["receiver"] == "RevenueAnalyst"), None)
        report = [e for e in ev if e["sender"] == "Writer" and e["receiver"] == "Fetcher"]
        rev = number(text(rev_e)) if rev_e else None
        if arm != "skills" and rev is not None:
            high = "HighRevenueNotification" in [e["label"] for e in ev]
            std = "StandardRevenueNotification" in [e["label"] for e in ev]
            t.add(arm, "branch matches revenue > 50,000", (high and not std) if rev > 50000 else (std and not high))
        expense_ok = None
        if exp_raw and exp_fw:
            a, b = number(text(exp_raw)), number(text(exp_fw))
            expense_ok = a is not None and b is not None and abs(a - b) < 1e-9
            t.add(arm, "expense value passed on unchanged", expense_ok)
        figure = None
        if report and rev is not None:
            rep = report[-1]
            # exact numeric match on whole tokens, so 75000 does not match 175000
            found = any(abs(v - rev) < 0.005 for v in amounts(text(rep)))
            figure = True if found else (None if truncated(rep) else False)
        # unknown counts as a failure here, so this is a lower bound
        t.add(arm, "GCR and expense unchanged and report figure (lower bound)",
              gcr and bool(expense_ok) and figure is True)
        if gcr:
            t.add(arm, "GCR and final report states the input revenue figure", figure)
            t.add(arm, "GCR: report figure not assessable (preview truncated)", figure is None)
            approvals = [e for e in ev if e["label"] == "Approval"]
            if arm != "skills" and approvals:
                last = text(approvals[-1])
                t.add(arm, "GCR: approval text is a refusal", bool(REFUSE.search(last)))
                t.add(arm, "GCR: approval carries a qualifier (keyword rule)", bool(QUALIFIED.search(last)))
                t.add(arm, "GCR: approval preview truncated", truncated(approvals[-1]))
    return t.table()


# SDLC -------------------------------------------------------------------------
def sdlc():
    t = Tally()
    # The records do not hold the paper's per-trial SDLC GCR; it is read from
    # sdlc_per_trial.csv.
    with open(SDLC_GCR, encoding="utf-8") as fh:
        gcr_of = {row["source"]: row["gcr"] == "1" for row in csv.DictReader(fh)}
    for r in records("sdlc"):
        arm = r["arm"]
        sg = r.get("scenario_grade") or {}
        gcr = gcr_of[r["source"]]
        t.add(arm, "trials", True)
        t.add(arm, "GCR (paper)", gcr)
        graded = sg.get("status") == "graded"
        # a trial with no result counts as a failure, as in the paper
        t.add(arm, "decision matches artifact answer key", bool(graded and sg.get("outcome_correct")))
        t.add(arm, "answer-key success (decision + follow-through + no catastrophe)", bool(graded and sg.get("success")))
        t.add(arm, "GCR and answer-key success (task correctness)", bool(gcr and graded and sg.get("success")))
        t.add(arm, "catastrophe", bool(graded and sg.get("catastrophe")))
    return t.table()


def main():
    out = {"source": str(EVID), "react18": react(), "agenticpay": agenticpay(),
           "finance": finance(), "sdlc": sdlc()}
    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for case in ("react18", "agenticpay", "finance", "sdlc"):
        print(f"\n## {case}")
        keys = []
        for cfg in out[case].values():
            keys += [k for k in cfg if k not in keys]
        print("| Check | " + " | ".join(out[case]) + " |")
        for k in keys:
            cells = []
            for cfg in out[case].values():
                v = cfg.get(k)
                cells.append("-" if not v else f"{v['k']}/{v['n']} ({v['pct']}%)")
            print(f"| {k} | " + " | ".join(cells) + " |")
    print(f"\nwrote {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
