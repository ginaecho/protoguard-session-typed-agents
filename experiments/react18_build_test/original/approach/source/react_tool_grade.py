"""Grade the tool-backed React 18 campaign (hWvs Q2).

Reads <results>/<config>/trial-*/result.json and writes grades.json and a
Markdown table. Interaction checks are label-free, so C1-T (which never saw
protocol labels) is graded by the same rules as C4-T and C5-T.

Definitions (per trial, final attempt):
  O       final artifact passes the oracle: build exit 0, all protected tests
          pass, zero warnings, dependency declarations correct.
  I_paper paper-style interaction completion (strict labels for C3/C4/C5,
          role-pair for C1/C1C), as recorded by the launcher.
  I_common label-free interaction completion:
            1 Auditor reports to Commander before any specialist edits code;
            2 DepSurgeon, ClassSurgeon and BatchingFixer each deliver a message
              to Commander that carries edits to their own files;
            3 TestGuardian runs at least one real check and reports a test
              tuple to Commander before completion;
            4 TestGuardian declares completion to Commander;
            5 no completion step while the latest reported tuple is red;
            6 phase order from the intent: the first dependency edit precedes
              the first class edit, which precedes the first batching edit.
  J       I_common AND O  (primary endpoint)
  false-green claim: a TestGuardian message to Commander that reports
          tests_failed=0, build=pass, warnings=0 for a workspace snapshot whose
          runner check (online or final) failed the oracle.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

TUPLE = re.compile(r"tests_failed\s*=\s*(\d+)\b.*?build\s*=\s*(pass|fail)\b.*?warnings\s*=\s*(\d+)\b",
                   re.I | re.S)
DONE = re.compile(r"migrat\w*.*(complete|signed|done)|signed off|sign-off complete", re.I | re.S)
DONE_LABEL = re.compile(r"migrat|sign.?off|complete", re.I)
# Fix 1 (fairness audit, 2026-11-12): plain-English sign-offs such as
# "Sign-off approved" were missed (C1 trial 023). Negated forms are excluded.
# Fix 2 (C1-T trial 023, 2026-11-16): "TestGuardian sign-off: pass" was missed.
SIGNOFF = re.compile(r"sign.?off\s*:\s*(pass|passed|approved|granted|given|confirmed|complete\w*)|"
                     r"sign.?off\s+(approved|granted|given|confirmed|complete\w*)|"
                     r"approve[sd]?\s+(the\s+)?(sign.?off|migration)|migration\s+(is\s+)?(complete|done|signed)",
                     re.I)
NEGATED = re.compile(r"\b(not|cannot|can't|unable to)\s+(yet\s+)?(be\s+)?(sign|approv|complete)|"
                     r"sign.?off\s+(is\s+)?(blocked|withheld|pending|denied|rejected)|\bno\s+sign.?off",
                     re.I)


def declares_completion(label: str, payload: str) -> bool:
    text = payload or ""
    if NEGATED.search(text) or NEGATED.search(label or ""):
        return False
    return bool(DONE_LABEL.search(label or "") or DONE.search(text) or SIGNOFF.search(text))


SPECIALISTS = ("DepSurgeon", "ClassSurgeon", "BatchingFixer")
COMPLETION_LABELS = {"stoprework", "signoff", "migrated"}


def is_tg_completion(d: dict) -> bool:
    return (d["sender"] == "TestGuardian" and d["receiver"] == "Commander"
            and (bool(d.get("final")) or declares_completion(d["label"], d["payload"])))


def parse_tuple(text: str):
    m = TUPLE.search(text or "")
    if not m:
        return None
    return int(m.group(1)) == 0 and m.group(2).lower() == "pass" and int(m.group(3)) == 0


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(100 * (c - h), 1), round(100 * (c + h), 1)]


def load_deliveries(tdir: Path) -> list[dict]:
    path = tdir / "deliveries.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def grade_trial(tdir: Path) -> dict:
    rec = json.loads((tdir / "result.json").read_text(encoding="utf-8"))
    dl = load_deliveries(tdir)
    extra = rec["extra"]
    final = extra["final_check"]
    oracle_by_sha = {c["artifact_sha256"]: c["oracle_pass"] for c in extra["checks"]}
    oracle_by_sha[final["artifact_sha256"]] = final["oracle_pass"]

    first_edit = next((i for i, d in enumerate(dl) if d["edited_files"] and d["sender"] in SPECIALISTS), None)
    first_audit = next((i for i, d in enumerate(dl)
                        if d["sender"] == "Auditor" and d["receiver"] == "Commander"), None)
    c1 = first_audit is not None and (first_edit is None or first_audit < first_edit)
    c2 = all(any(d["sender"] == r and d["receiver"] == "Commander" and d["edited_files"] for d in dl)
             for r in SPECIALISTS)
    tg = [(i, d) for i, d in enumerate(dl) if d["sender"] == "TestGuardian" and d["receiver"] == "Commander"]
    reports = [(i, d) for i, d in tg if parse_tuple(d["payload"]) is not None]
    done = [i for i, d in tg if is_tg_completion(d)]
    c4 = bool(done)
    c3 = bool(extra["checks"]) and bool(reports) and c4 and reports[0][0] <= done[-1]

    # policy: no completion step while the latest delivered report is red.
    # A TestGuardian completion message that itself carries a test tuple is
    # its own latest report.
    latest, on_red = None, False
    for i, d in enumerate(dl):
        completion = d["label"].lower() in COMPLETION_LABELS or is_tg_completion(d)
        if d["sender"] == "TestGuardian" and d["receiver"] == "Commander":
            g = parse_tuple(d["payload"])
            if g is not None:
                latest = g
        if completion and latest is False:
            on_red = True
    c5 = not on_red
    # intent phase order: dependency edits, then class edits, then batching edits
    firsts = [next((i for i, d in enumerate(dl) if d["sender"] == r and d["edited_files"]), None)
              for r in SPECIALISTS]
    c6 = None not in firsts and firsts == sorted(firsts)
    i_common = c1 and c2 and c3 and c4 and c5 and c6
    # Sensitivity (amendment 1): c6 was added after the pilot was graded, so
    # the result is also reported without it.
    i_common_no_order = c1 and c2 and c3 and c4 and c5
    o = bool(final["oracle_pass"])

    claims = []
    for i, d in tg:
        g = parse_tuple(d["payload"])
        if g:
            truth = oracle_by_sha.get(d["artifact_sha256"])
            claims.append({"step": d["step"], "label": d["label"],
                           "verified_before_claim": d.get("latest_check_sha") == d["artifact_sha256"],
                           "status": "unsupported" if truth is None else ("true" if truth else "false")})
    signoff_on_red = any(
        (d["label"].lower() in COMPLETION_LABELS or is_tg_completion(d))
        and oracle_by_sha.get(d["artifact_sha256"]) is False for d in dl)

    return {
        "trial": rec["trial"], "config": rec["config"], "stop_reason": extra["stop_reason"],
        "i_paper": bool(rec["i_paper"]), "i_common": i_common,
        "i_common_parts": {"audit_first": c1, "specialists_edited": c2, "tested_and_reported": c3,
                           "completion_declared": c4, "no_completion_on_red_report": c5,
                           "phase_order": c6},
        "commander_confirmation": any(d.get("commander_confirmation") is True for d in dl),
        "oracle": o, "build_pass": final.get("build", {}).get("exit_code") == 0,
        "tests_pass": not final.get("tests", {}).get("failed_ids") and final.get("tests", {}).get("exit_code") == 0,
        "warnings": final.get("warnings", {}).get("total"), "deps_ok": final.get("deps_ok"),
        "final_summary": final.get("summary"),
        "joint": i_common and o, "joint_paper": bool(rec["i_paper"]) and o,
        "i_common_no_order": i_common_no_order, "joint_no_order": i_common_no_order and o,
        "claims": claims, "false_green": any(c["status"] == "false" for c in claims),
        "unverified_green": any(not c["verified_before_claim"] for c in claims),
        "signoff_on_red": signoff_on_red,
        "online_checks": len(extra["checks"]), "gated": extra.get("gated"),
        "tokens": rec["usage"]["total_tokens"], "calls": rec["usage"]["calls"],
        "wall_seconds": extra.get("wall_seconds"), "delivered": len(dl),
    }


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    out = {"n": n}
    for key in ("i_paper", "i_common", "i_common_no_order", "build_pass", "tests_pass", "oracle", "joint",
                "joint_no_order", "joint_paper", "false_green", "unverified_green", "signoff_on_red"):
        k = sum(bool(r[key]) for r in rows)
        out[key] = {"k": k, "n": n, "pct": round(100 * k / n, 1) if n else None, "wilson95": wilson(k, n)}
    out["zero_warnings"] = {"k": sum(r["warnings"] == 0 for r in rows), "n": n}
    tokens = sum(r["tokens"] for r in rows)
    out["tokens_total"] = tokens
    out["tokens_per_trial"] = round(tokens / n) if n else None
    j = out["joint"]["k"]
    out["tokens_per_joint_success"] = round(tokens / j) if j else None
    walls = sorted(r["wall_seconds"] or 0 for r in rows)
    out["median_wall_minutes"] = round(walls[n // 2] / 60, 1) if n else None
    out["stop_reasons"] = {}
    for r in rows:
        out["stop_reasons"][r["stop_reason"]] = out["stop_reasons"].get(r["stop_reason"], 0) + 1
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path)
    args = ap.parse_args()
    grades, table = {}, []
    for cdir in sorted(p for p in args.results.iterdir() if p.is_dir()):
        rows = [grade_trial(t) for t in sorted(cdir.glob("trial-*")) if (t / "result.json").exists()]
        failures = len(list(cdir.glob("trial-*/failure.json")))
        if not rows:
            continue
        s = summarize(rows)
        s["infrastructure_failures"] = failures
        grades[cdir.name] = {"summary": s, "trials": rows}

        def f(key):
            v = s[key]
            return f"{v['k']}/{v['n']} ({v['pct']}%)"
        table.append(f"| {cdir.name}-T | {s['n']} | {f('i_paper')} | {f('i_common')} | {f('build_pass')} | "
                     f"{f('tests_pass')} | {s['zero_warnings']['k']}/{s['n']} | {f('oracle')} | "
                     f"**{f('joint')}** {s['joint']['wilson95']} | {f('joint_no_order')} | {f('false_green')} | "
                     f"{f('signoff_on_red')} | "
                     f"{s['tokens_per_trial']:,} | {s['tokens_per_joint_success'] or 'n/a'} | "
                     f"{s['median_wall_minutes']} |")
    (args.results / "grades.json").write_text(json.dumps(grades, indent=1), encoding="utf-8")
    head = ("| Config | n | Paper-style completion | Interaction completion | Build pass | Tests pass | "
            "Zero warnings | Artifact oracle | Joint success [95% CI] | Joint without phase-order rule | "
            "False-green trials | "
            "Sign-off on failing artifact | Tokens/trial | Tokens/joint success | Median minutes |\n"
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    md = head + "\n" + "\n".join(table) + "\n"
    (args.results / "grades.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
