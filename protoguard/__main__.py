"""Command line: python -m protoguard <command>

  demo                       the same recorded team under C3, C4 and C5 (offline, no key)
  run <benchmark>            run a team with a model, or offline with --model recorded
  check <benchmark|folder>   validate the protocol with nuScr and compare the contracts
  draft <folder>             a model drafts protocol.scr from intent.md, guided by nuScr's diagnostics
  compile <folder>           make contracts, guards and prompts for your own team
  replay [benchmark ...]     replay the paper's recorded trials through the contracts
  traces <file.jsonl.gz>     list the trials in a trace file; --show one, or --unpack all as files
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .case import BENCHMARKS, CONFIGS, Case
from .grading import grade
from .grading import replay as replay_trace
from .models import load_records, make_model
from .runtime import run_attempt

ARMS = {"skills": "C1", "globalvalid": "C2", "localvalid": "C3", "localvalid_gate": "C4", "localvalid_sched": "C5"}


def run_trial(case: Case, config: str, model_name: str, trial: int, scenario_id: str | None, log) -> dict:
    """One trial: up to `attempts` fresh attempts, until every goal is reached."""
    scenario, hints = case.scenario(scenario_id), case.meta.get("hints") or []
    hint = hints[trial % len(hints)] if hints else None
    ask, attempts, started = make_model(model_name, case, scenario), [], time.time()
    for number in range(1, case.meta.get("attempts", 1) + 1):
        ask.start_attempt()
        log(f"--- {case.path.name} {config}, trial {trial}, attempt {number}")
        a = run_attempt(case, config, ask, hint=case.hint_text(hint), scenario=scenario, log=log)
        verdict = grade(case, config, a.events, hint=hint, scenario=scenario)
        broken = sum(1 for e in a.events if e["violation"])
        attempts.append({"stopped": a.stopped, **verdict, "delivered": len(a.events),
                         "delivered_violations": broken, "blocked": len(a.blocked), "calls": a.calls,
                         "prompt_tokens": a.prompt_tokens, "completion_tokens": a.completion_tokens,
                         "events": a.events, "blocked_proposals": a.blocked})
        if verdict["goals_reached"]:
            break
    return {"benchmark": case.path.name, "config": config, "model": model_name, "scenario": scenario_id,
            "trial": trial, "hint": hint, "goals_reached": attempts[-1]["goals_reached"],
            "tokens": sum(a["prompt_tokens"] + a["completion_tokens"] for a in attempts),
            "calls": sum(a["calls"] for a in attempts), "seconds": round(time.time() - started, 1),
            "attempts": attempts}


def cmd_run(args) -> int:
    case = Case.load(args.benchmark)
    out = Path(args.out) / case.path.name
    if args.trials == 1:
        log = print
    else:
        def log(line):
            pass
    for config in args.config:
        folder = out / args.model.replace("/", "_") / config / (args.scenario or "all")
        folder.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(args.workers) as pool:
            trials = list(pool.map(
                lambda t: run_trial(case, config, args.model, t, args.scenario, log), range(args.trials)))
        for t in trials:
            (folder / f"trial-{t['trial']:03d}.json").write_text(
                json.dumps(t, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        last = [t["attempts"][-1] for t in trials]
        print(f"{case.path.name} {config} {args.model}: {sum(t['goals_reached'] for t in trials)}/{len(trials)} trials "
              f"reached every goal; delivered violations {sum(a['delivered_violations'] for a in last)}, "
              f"blocked {sum(a['blocked'] for a in last)}, model calls {sum(t['calls'] for t in trials)}, "
              f"mean tokens {statistics.mean(t['tokens'] for t in trials):,.0f}  ->  {folder}")
    return 0


def cmd_demo(args) -> int:
    print("The same SDLC team, offline. Every role repeats the messages it sent in a recorded trial of the\n"
          "paper and proposes its next message whenever it is asked, ready or not.\n")
    case = Case.load("sdlc")
    for config, what in (("C3", "contracts in the prompts only: messages that come too early are delivered"),
                         ("C4", "with the gate: messages that come too early are refused"),
                         ("C5", "with the gate and the scheduler: a role is asked only when it may act")):
        print(f"=== {config}, {what}")
        trial = run_trial(case, config, "recorded", 0, "S2", print)
        a = trial["attempts"][-1]
        print(f"=== {config}: {a['delivered_violations']} violations delivered, {a['blocked']} proposals blocked, "
              f"{a['calls']} role calls, stopped: {a['stopped']}\n")
    return 0


def cmd_check(args) -> int:
    from . import compiler
    failed = False
    for name in args.benchmark or sorted(p.name for p in BENCHMARKS.iterdir() if (p / "case.json").exists()):
        case = Case.load(name)
        if case.meta.get("checked_with"):
            print(f"{case.path.name}: skipped; the paper validated this protocol with a research version of nuScr and "
                  f"with {case.meta['checked_with']}; the official nuScr build needs one more message (docs/protocols.md)")
            continue
        try:
            contracts = compiler.project(case.path / "protocol.scr")
        except compiler.InvalidProtocol as error:
            print(f"{case.path.name}: REJECTED by nuScr: {error}")
            failed = True
            continue
        same = all(compiler.same_contract(contracts[r], case.contracts[r]) for r in case.roles)
        same = same and compiler.parse_guards((case.path / "guards.refn").read_text(encoding="utf-8")) == case.guards
        failed |= not same
        print(f"{case.path.name}: accepted by nuScr; contracts.json and guards.json "
              + ("match the protocol" if same else "are OUT OF DATE"))
    return int(failed)


def cmd_draft(args) -> int:
    from . import drafting
    from .models import ChatModel
    folder = Path(args.folder)
    intent = (folder / "intent.md").read_text(encoding="utf-8")
    roles = args.roles or json.loads((folder / "case.json").read_text(encoding="utf-8"))["roles"]
    protocol, history = drafting.draft(intent, list(roles), ChatModel(args.model, conversation=True), args.rounds)
    target = folder / ("protocol.draft.scr" if (folder / "protocol.scr").exists() else "protocol.scr")
    if protocol is None:
        print(f"nuScr accepted none of the {len(history)} drafts; the last one is in {target.with_suffix('.rejected')}")
        target.with_suffix(".rejected").write_text(history[-1]["protocol"], encoding="utf-8")
        return 1
    target.write_text(protocol, encoding="utf-8")
    print(f"wrote {target}. nuScr checks the structure, not your intent: read the protocol before you compile it.")
    return 0


def cmd_compile(args) -> int:
    from . import compiler
    try:
        contracts = compiler.compile_team(Path(args.folder))
    except compiler.InvalidProtocol as error:
        print(f"REJECTED by nuScr: {error}")
        return 1
    print(f"accepted by nuScr; wrote contracts.json, guards.json and the prompts of {len(contracts)} roles")
    return 0


def cmd_replay(args) -> int:
    print(f"{'benchmark':<12}{'config':<8}{'trials':>7}{'follow the protocol':>21}{'reach its end':>15}")
    for name in args.benchmark or ["sdlc", "finance", "agenticpay", "react18"]:
        case, table = Case.load(name), {}
        for record in load_records(name):
            config = ARMS[record["arm"]]
            if config == "C1" or "events" not in record:
                continue    # C1 uses its own labels; five SDLC trials produced no result
            events = [{**e, "payload": e["payload"]["preview"]} for e in record["events"]
                      if e["gate_verdict"] == "delivered"]
            row = table.setdefault(config, [0, 0, 0])
            verdict = replay_trace(case, events)
            row[0] += 1
            row[1] += not verdict["violations"]
            row[2] += verdict["complete"]
        for config in sorted(table):
            n, clean, complete = table[config]
            print(f"{name:<12}{config:<8}{n:>7}{clean:>21}{complete:>15}")
    return 0


def cmd_traces(args) -> int:
    import gzip
    with gzip.open(args.file, "rt", encoding="utf-8") as file:
        trials = [json.loads(line) for line in file]
    for i, trial in enumerate(trials):
        trial.setdefault("id", trial.get("source", str(i)))
        trial.setdefault("files", {"record.json": json.dumps({k: v for k, v in trial.items() if k != "id"},
                                                             indent=1, ensure_ascii=False)})
    if args.show:
        found = next((t for t in trials if t["id"] == args.show), None)
        if found is None:
            raise ValueError(f"no trial {args.show!r}; run without --show to list them")
        for name, text in found["files"].items():
            print(f"===== {name}\n{text}")
    elif args.unpack:
        root = Path(args.unpack).resolve()
        for trial in trials:
            for name, text in trial["files"].items():
                target = (root / trial["id"] / name).resolve()
                if root not in target.parents:
                    raise ValueError(f"unsafe path in the trace file: {name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="")
        print(f"{len(trials)} trials written to {root}")
    else:
        print("\n".join(t["id"] for t in trials))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m protoguard", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo").set_defaults(run=cmd_demo)
    p = commands.add_parser("run")
    p.add_argument("benchmark", help="sdlc, finance, agenticpay, react18, or a folder made with `compile`")
    p.add_argument("--config", nargs="+", choices=list(CONFIGS), default=["C5"])
    p.add_argument("--model", default="recorded", help="a model or deployment name; `recorded` needs no key")
    p.add_argument("--scenario", choices=["S1", "S2", "S4"], help="SDLC only")
    p.add_argument("--trials", type=int, default=1)
    p.add_argument("--workers", type=int, default=1, help="trials run at the same time")
    p.add_argument("--out", default="results")
    p.set_defaults(run=cmd_run)
    p = commands.add_parser("check")
    p.add_argument("benchmark", nargs="*")
    p.set_defaults(run=cmd_check)
    p = commands.add_parser("draft")
    p.add_argument("folder", help="a folder with intent.md; the roles come from --roles or its case.json")
    p.add_argument("--model", required=True)
    p.add_argument("--roles", nargs="+")
    p.add_argument("--rounds", type=int, default=8)
    p.set_defaults(run=cmd_draft)
    p = commands.add_parser("compile")
    p.add_argument("folder")
    p.set_defaults(run=cmd_compile)
    p = commands.add_parser("replay")
    p.add_argument("benchmark", nargs="*")
    p.set_defaults(run=cmd_replay)
    p = commands.add_parser("traces")
    p.add_argument("file")
    p.add_argument("--show", metavar="ID")
    p.add_argument("--unpack", metavar="FOLDER")
    p.set_defaults(run=cmd_traces)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (FileNotFoundError, ValueError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
