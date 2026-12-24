"""C1-T of E5: C1 on real code, ending as the paper's C1 (no "final" flag).

The shared output contract of react_tool_runner contains the line

    - TestGuardian only: when you declare the whole migration finished (the
      final sign-off), add "final":true to that message. The session ends when
      it is delivered.

This launcher removes that line and ignores a "final" key if a reply carries
one. A trial therefore ends as the paper's C1 does: when a delivered message
carries the terminal label `Migrated`, when more than 2|R| consecutive turns
deliver nothing, or at the 44-message limit. Everything else is the unchanged
C1 code path of react_tool_campaign / react_tool_runner (prompts, task text,
workspace view, checks, limits, grader).

Usage, from the repository root:
    python experiments/rebuttal_bench/results/c1n-20261116/c1n_campaign.py         --trials 30 --start 0 --workers N --out <results dir> [--cap TOKENS]

Results go to <out>/C1/trial-NNN/. Existing result.json files are skipped, so
the command can be resumed. --cap stops admitting new trials once the recorded
tokens plus a 2M reserve per running trial would pass the cap; running trials
are never interrupted. On a machine without the az command (the VM), the
Foundry client authenticates with the machine's managed identity.
"""
from __future__ import annotations

import argparse
import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import os
import sys

ROOT = Path(__file__).resolve().parents[4]
for p in (ROOT / "experiments" / "scripts", ROOT / "experiments", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

os.environ.setdefault("AZURE_AI_PROJECT_ENDPOINT",
                      "https://<resource>.services.ai.azure.com/api/projects/<project>")
os.environ.setdefault("AZURE_OPENAI_DEPLOYMENT", "gpt-5.4")
os.environ.setdefault("STJP_LLM_BACKEND", "foundry")

from experiments.rebuttal_bench import react_tool_campaign as rc  # noqa: E402
from experiments.rebuttal_bench import react_tool_runner as rr  # noqa: E402

FINAL_LINE = ('- TestGuardian only: when you declare the whole migration finished '
              '(the final sign-off), add "final":true to that message. The session '
              'ends when it is delivered.')
assert FINAL_LINE in rr.COMMON_CONTRACT, "shared contract changed; re-check C1-T before running"
C1N_CONTRACT = rr.COMMON_CONTRACT.replace(FINAL_LINE + "\n", "")
assert "final" not in C1N_CONTRACT

_orig_parse = rr.ex._parse_action


def _parse_without_final(text):
    action = _orig_parse(text)
    if isinstance(action, dict):
        action.pop("final", None)
    return action


def make_runner(out_root: Path):
    runner = rc.make_runner("C1", out_root)
    runner.output_contract = C1N_CONTRACT
    runner.scenario_name = "C1-T"
    return runner


def run_trial(runner, trial: int, out_root: Path) -> dict:
    rec = rc.run_trial(runner, "C1", trial, out_root)
    rec["config"] = "C1"
    rec["design"] = "C1-T, paper C1 ending: no final flag; TestGuardian cannot end the trial alone"
    (out_root / f"trial-{trial:03d}" / "result.json").write_text(
        json.dumps(rec, indent=1, default=str), encoding="utf-8")
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, required=True)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cap", type=int, default=0, help="campaign token cap; 0 = none")
    ap.add_argument("--no-admit-after", default="",
                    help="UTC time HH:MM after which no new trial is started (running trials finish)")
    ap.add_argument("--prompts-only", action="store_true",
                    help="install the agents, write the installed prompts and the contract, run nothing")
    args = ap.parse_args()

    rr.ex._parse_action = _parse_without_final
    import shutil
    if shutil.which("az") is None:  # on the VM: authenticate with its managed identity
        from azure.ai.agents import AgentsClient
        from azure.identity import ManagedIdentityCredential
        import baselines._foundry_client as factory
        factory._CLIENT = AgentsClient(endpoint=os.environ["AZURE_AI_PROJECT_ENDPOINT"],
                                       credential=ManagedIdentityCredential(),
                                       connection_timeout=30, read_timeout=180)
    out_root = args.out / "C1"
    out_root.mkdir(parents=True, exist_ok=True)
    runner = make_runner(out_root)
    runner.setup()
    pdir = out_root / "prompts"
    pdir.mkdir(exist_ok=True)
    for role, text in runner.installed_prompts().items():
        (pdir / f"{role}.installed.system.md").write_text(text, encoding="utf-8")
    (pdir / "per_turn_output_contract.txt").write_text(runner.output_contract, encoding="utf-8")
    if args.prompts_only:
        print("prompts written to", pdir)
        return

    todo = [t for t in range(args.start, args.start + args.trials)
            if not (out_root / f"trial-{t:03d}" / "result.json").exists()]
    print(f"C1-T: {len(todo)} trials to run, workers={args.workers}, cap={args.cap}", flush=True)
    lock = threading.Lock()
    spent = sum(json.loads((out_root / f"trial-{t:03d}" / "result.json").read_text("utf-8"))
                ["usage"]["total_tokens"]
                for t in range(args.start, args.start + args.trials)
                if (out_root / f"trial-{t:03d}" / "result.json").exists())
    state = {"spent": spent, "running": 0, "skipped": []}
    RESERVE = 2_000_000

    def one(t: int):
        with lock:
            if args.cap and state["spent"] + (state["running"] + 1) * RESERVE > args.cap:
                state["skipped"].append(t)
                return t, "NOT ADMITTED (cap)"
            if args.no_admit_after and time.strftime("%H:%M", time.gmtime()) >= args.no_admit_after:
                state["skipped"].append(t)
                return t, "NOT ADMITTED (time)"
            state["running"] += 1
        try:
            rec = run_trial(runner, t, out_root)
            fc = rec["extra"]["final_check"]
            with lock:
                state["spent"] += rec["usage"]["total_tokens"]
            return t, (f"oracle={fc['oracle_pass']} {fc['summary']} "
                       f"stop={rec['extra']['stop_reason']} tokens={rec['usage']['total_tokens']}")
        except Exception as exc:  # infrastructure failure: keep the record
            tdir = out_root / f"trial-{t:03d}"
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / "failure.json").write_text(json.dumps(
                {"trial": t, "error": repr(exc), "traceback": traceback.format_exc()}, indent=1),
                encoding="utf-8")
            return t, f"FAILED {exc!r}"
        finally:
            with lock:
                state["running"] -= 1

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for fut in as_completed([pool.submit(one, t) for t in todo]):
            t, msg = fut.result()
            print(f"== C1-T trial {t}: {msg}", flush=True)
    (out_root / "campaign-accounting.json").write_text(json.dumps(
        {"tokens": state["spent"], "not_admitted": state["skipped"], "workers": args.workers,
         "cap": args.cap, "seconds": round(time.time() - t0, 1)}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
