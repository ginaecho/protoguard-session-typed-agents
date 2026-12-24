"""Audit campaign trials for provider-side run failures (rate limits, server errors).

The original runner counted a failed Foundry run as agent "no progress". This
script lists every run in every role thread of every trial and records runs
that failed for infrastructure reasons. A trial with any such failure is an
infrastructure-affected slot: it is rerun with the fixed runner and the
original is kept under ``superseded_infra/``.

Usage: python -m experiments.rebuttal_bench.react_tool_infra_audit <results dir>
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "experiments" / "scripts", ROOT / "experiments", ROOT):
    sys.path.insert(0, str(p))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / "stjp_core" / ".env")
from baselines._foundry_client import get_foundry_client  # noqa: E402

INFRA = {"rate_limit_exceeded", "server_error", "internal_error"}


def _code(run) -> str:
    err = getattr(run, "last_error", None)
    if not err:
        return ""
    return (err.get("code") if hasattr(err, "get") else getattr(err, "code", "")) or ""


def audit_trial(client, result_path: Path) -> dict:
    rec = json.loads(result_path.read_text(encoding="utf-8"))
    failures = []
    for role, tid in rec["extra"]["threads"].items():
        for run in client.runs.list(thread_id=tid):
            status = str(run.status).split(".")[-1].lower()
            if status != "completed":
                failures.append({"role": role, "status": status, "code": _code(run)})
    infra = [f for f in failures if f["code"] in INFRA]
    return {"config": rec["config"], "trial": rec["trial"], "stop_reason": rec["extra"]["stop_reason"],
            "failed_runs": len(failures), "infra_failed_runs": len(infra),
            "infra_retries_recorded": rec["extra"].get("infra_retries"),
            "codes": sorted({f["code"] for f in failures})}


def main() -> None:
    results = Path(sys.argv[1])
    client = get_foundry_client()
    paths = sorted(results.glob("C*/trial-*/result.json"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda p: audit_trial(client, p), paths))
    (results / "infra_audit.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    for cfg in sorted({r["config"] for r in rows}):
        sub = [r for r in rows if r["config"] == cfg]
        hit = [r["trial"] for r in sub if r["infra_failed_runs"]]
        print(f"{cfg}: {len(sub)} trials, infra-affected {len(hit)}: {hit}")


if __name__ == "__main__":
    main()
