"""Protocols with a planted fault: does nuScr reject them, and what happens if a team runs them?

    python experiments/defective_protocols/run.py check
        check every protocol in protocols/ with nuScr (offline)
    python experiments/defective_protocols/run.py table
        the recorded trials: how often did a team pass with the valid and with the faulty protocol?
    python experiments/defective_protocols/run.py run --protocol sdlc_bad_devops_not_told --scenario S2 --model gpt-5.4
        give one protocol to a team as text, with nothing enforced (see the main README for the API settings)
"""
import argparse
import csv
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from protoguard import compiler  # noqa: E402
from protoguard.case import Case  # noqa: E402
from protoguard.models import ChatModel  # noqa: E402
from protoguard.runtime import ReviewMaterial, build_view, parse_action  # noqa: E402

RULES = ('Reply with ONE JSON object only: {"send_to": "<role or null>", "label": "<label>", "payload": "<content>", '
         '"rationale": "<one line>", "waiting_for": {"role": "<role>", "label": "<label>"}}. '
         'Send one message per turn. If you cannot send yet, reply with send_to null and label "WAIT" '
         'and say in waiting_for what you are waiting for.')


def check() -> int:
    for path in sorted((HERE / "protocols").glob("*.scr")):
        try:
            compiler.project(path)
            print(f"{path.stem:<32}accepted")
        except compiler.InvalidProtocol as error:
            print(f"{path.stem:<32}REJECTED  {' '.join(str(error).split())[:110]}")
    return 0


def table() -> int:
    with open(HERE / "results.csv", encoding="utf-8") as file:
        rows = {(r["model"], r["run"]): r for r in csv.DictReader(file)}
    faults = {"valid": "valid protocol", "bad_devops_not_told": "DevOps not told", "bad_reviewers_not_told": "reviewers not told"}
    print(f"SDLC trials that pass (GCR), of 30\n{'':<26}" + "".join(f"{v:>20}" for v in faults.values()))
    for scenario in ("S1", "S2", "S4"):
        for model in ("gpt-5.4", "gpt-5.6-sol"):
            print(f"{scenario + ' ' + model:<26}" + "".join(f"{rows[model, f'sdlc_{f}_{scenario}']['GCR']:>20}" for f in faults))
    return 0


def run(protocol: str, model: str, scenario: str | None, trial: int) -> int:
    benchmark = protocol.split("_")[0]
    case, ask = Case.load(benchmark), ChatModel(model)
    tasks = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))[benchmark]
    text = (HERE / "protocols" / f"{protocol}.scr").read_text(encoding="utf-8").strip()
    material = ReviewMaterial(case.scenario(scenario)) if benchmark == "sdlc" else None
    hint = f"this scenario is a {('high', 'standard')[trial % 2]}-revenue case" if benchmark == "finance" else None
    system = {r: "\n\n".join([
        f"You are {r} in a team of agents: {', '.join(case.roles)}.", "Task:\n" + tasks["intent"],
        "Your role:\n" + tasks["briefs"].get(r, ""),
        "The protocol the team agreed to follow (all roles see this same text):\n" + text,
        "Use the message labels of the protocol exactly. " + RULES]) for r in case.roles}
    delivered, waits, turn, stopped = [], 0, 0, "message limit"
    while len(delivered) < case.meta["max_messages"]:
        role = case.roles[turn % len(case.roles)]
        turn += 1
        view = build_view(role, delivered, hint if not delivered and role == case.roles[0] else None)
        reply = ask(role, system[role], view + "\n\n" + (material.text_for(role) if material else ""))[0]
        try:
            action = parse_action(reply)
        except ValueError:
            action = {}
        if action.get("send_to") in case.roles and action.get("label") not in (None, "", "WAIT"):
            message = {"sender": role, "receiver": action["send_to"], "label": str(action["label"]),
                       "payload": str(action.get("payload", ""))}
            delivered.append(message)
            print(f"  {len(delivered):3d}  {role} -> {message['receiver']} : {message['label']}")
            waits = 0
            if material:
                material.observe(message)
            if message["label"] in case.terminal_labels:
                stopped = "final label delivered"
                break
        else:
            waits += 1
            if waits > 2 * len(case.roles):
                stopped = "too many waits in a row"
                break
    folder = Path("results") / "defective_protocols"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{protocol}-{scenario or 'all'}-{int(time.time())}.json"
    out.write_text(json.dumps({"stopped": stopped, "messages": delivered}, indent=1) + "\n", encoding="utf-8")
    print(f"stopped: {stopped}  ->  {out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("table")
    p = commands.add_parser("run")
    p.add_argument("--protocol", required=True, choices=sorted(f.stem for f in (HERE / "protocols").glob("*.scr")))
    p.add_argument("--model", required=True)
    p.add_argument("--scenario", choices=["S1", "S2", "S4"], help="SDLC only")
    p.add_argument("--trial", type=int, default=0)
    args = parser.parse_args()
    if args.command == "run":
        return run(args.protocol, args.model, args.scenario, args.trial)
    return check() if args.command == "check" else table()


if __name__ == "__main__":
    raise SystemExit(main())
