"""Launch the tool-backed React 18 configurations: C1, C1C, C3, C4 and C5.

Usage (from the repository root, with stjp_core/.venv):
    python -m experiments.rebuttal_bench.react_tool_campaign \
        --config C5 --trials 3 --start 0 --workers 3 --out <results dir>

Each trial is one attempt (as in the paper's React 18 runs). Results go to
<out>/<config>/trial-NNN/result.json plus events, checks and final files.
Existing result.json files are skipped, so the command can be resumed.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "experiments" / "scripts", ROOT / "experiments", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
socket.setdefaulttimeout(240)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / "stjp_core" / ".env")

from case_loader import Case  # noqa: E402
from stjp_core.compiler.efsm_parser import get_all_efsms  # noqa: E402
from stjp_core.compiler.refinement_checker import load_refinements_for_protocol  # noqa: E402
from stjp_core.evaluation.goal_elicitor import (  # noqa: E402
    has_nonvacuous_terminal_branch, verify_goals_against_trace)
from stjp_core.monitor.stjp_live_emitter import LiveEventEmitter  # noqa: E402

from experiments.rebuttal_bench.react_tool_runner import (  # noqa: E402
    ToolFoundryRunner, stored_prompt_builder)

CASE_DIR = ROOT / "experiments" / "rebuttal_bench" / "react18_tool_case"
PAPER_PROMPTS = (ROOT / "experiments" / "cases" / "skills_safety" / "react18_migration"
                 / "runs" / "20260810T161128-gpt-54-p26180-n30-dual" / "prompts")
CONFIGS = {
    # config: (paper arm whose prompts and switches are reused, gate, schedule)
    "C1": ("skills", False, "roundrobin"),
    "C1C": ("skills", False, "roundrobin"),
    "C3": ("localvalid", False, "roundrobin"),
    "C4": ("localvalid_gate", True, "roundrobin"),
    "C5": ("localvalid_sched", True, "efsm"),
}


def make_runner(config: str, out_root: Path, *, protocol_path: Path | None = None,
                prompts_dir: Path | None = None) -> ToolFoundryRunner:
    arm, gate, schedule = CONFIGS[config]
    case = Case.load(CASE_DIR)
    protocol = protocol_path or CASE_DIR / "protocols" / "llm_drafts" / "valid" / "v1.scr"
    goals = protocol.with_name("goals.yaml")
    kw = dict(out_root=out_root, commander_confirmed_ending=config == "C1C")
    if config not in ("C1", "C1C"):
        kw.update(protocol_path_override=protocol, goals_path_override=goals, gate=gate,
                  schedule=schedule, protocol_aware=True, uses_projection=True,
                  scheduler_execution="serial")
    return ToolFoundryRunner(case, f"{arm}_tool", f"{config}-T",
                             stored_prompt_builder(prompts_dir or PAPER_PROMPTS / arm, protocol), **kw)


def run_trial(runner: ToolFoundryRunner, config: str, trial: int, out_root: Path) -> dict:
    case = runner.case
    tdir = out_root / f"trial-{trial:03d}"
    tdir.mkdir(parents=True, exist_ok=True)
    branch = case.branch_hints[trial % len(case.branch_hints)] if case.branch_hints else None
    protocol = runner.active_protocol_path()
    efsms = get_all_efsms(protocol, case.protocol_name, case.roles)
    refinements = load_refinements_for_protocol(protocol)
    emitter = LiveEventEmitter(tdir / "events.jsonl", efsms, refinements)
    emitter.emit_marker("trial_start", trial=trial, branch=branch, scenario=runner.scenario_name)
    started = time.time()
    result = runner.run_attempt(trial, 1, branch, emitter)
    strict = config not in ("C1", "C1C")
    goal_set = runner.goal_set()
    goals = verify_goals_against_trace(goal_set, result.events, branch, match_labels=strict)
    i_paper = bool(goals) and all(ok for ok, _ in goals.values())
    if strict:
        i_paper = i_paper and has_nonvacuous_terminal_branch(
            goal_set, result.events, case.terminal_labels)
    monitor_final = emitter.finalize_attempt()
    emitter.emit_marker("trial_end", trial=trial, succeeded=i_paper, tokens=result.usage)
    emitter.close()
    extra = result.extra
    for name in ("proposals", "deliveries"):
        with open(tdir / f"{name}.jsonl", "w", encoding="utf-8") as fh:
            for row in extra.pop(name):
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    final_files = extra.pop("final_files")
    (tdir / "final_files.json").write_text(json.dumps(final_files, indent=1), encoding="utf-8")
    record = {
        "schema": "react18-tool-trial-v1", "config": config, "paper_arm": CONFIGS[config][0],
        "trial": trial, "branch": branch, "deployment": os.environ.get("AZURE_OPENAI_DEPLOYMENT"),
        "i_paper": i_paper, "success_rule": "strict" if strict else "role_pair",
        "goals": {k: bool(v[0]) for k, v in goals.items()},
        "events": [{"step": e.step, "sender": e.sender, "receiver": e.receiver,
                    "label": e.label, "payload": e.payload} for e in result.events],
        "usage": result.usage, "extra": extra, "monitor_final": monitor_final,
        "started": started, "finished": time.time(),
    }
    (tdir / "result.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
    return record


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", choices=sorted(CONFIGS), required=True)
    ap.add_argument("--trials", type=int, required=True)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    out_root = args.out / args.config
    out_root.mkdir(parents=True, exist_ok=True)
    runner = make_runner(args.config, out_root)
    runner.setup()
    pdir = out_root / "prompts"
    pdir.mkdir(exist_ok=True)
    for role, text in runner.installed_prompts().items():
        (pdir / f"{role}.installed.system.md").write_text(text, encoding="utf-8")
    todo = [t for t in range(args.start, args.start + args.trials)
            if not (out_root / f"trial-{t:03d}" / "result.json").exists()]
    print(f"{args.config}: {len(todo)} trials to run, workers={args.workers}", flush=True)

    def one(t: int):
        try:
            rec = run_trial(runner, args.config, t, out_root)
            fc = rec["extra"]["final_check"]
            return t, (f"i_paper={rec['i_paper']} oracle={fc['oracle_pass']} {fc['summary']} "
                       f"stop={rec['extra']['stop_reason']} tokens={rec['usage']['total_tokens']}")
        except Exception as exc:  # infrastructure failure: keep the record
            tdir = out_root / f"trial-{t:03d}"
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / "failure.json").write_text(json.dumps(
                {"trial": t, "error": repr(exc), "traceback": traceback.format_exc()}, indent=1),
                encoding="utf-8")
            return t, f"FAILED {exc!r}"

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for fut in as_completed([pool.submit(one, t) for t in todo]):
            t, msg = fut.result()
            print(f"== {args.config} trial {t}: {msg}", flush=True)


if __name__ == "__main__":
    main()
