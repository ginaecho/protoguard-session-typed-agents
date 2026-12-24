"""C1-FSM: the team is coordinated by a Python state machine that an LLM wrote without validation.

    python experiments/fsm/run.py replay
        offline: send the recorded messages through the shipped controllers again
    python experiments/fsm/run.py reviews
        offline: how many controllers meet eight obligations of a correct coordinator (a review of the source by an LLM)
    python experiments/fsm/run.py run --benchmark finance --model gpt-5.4 --controller experiments/fsm/controllers/gpt-5.4/finance/ep01.py
        run one trial with a model (see the main README for the API settings)
    python experiments/fsm/run.py write --benchmark finance --model gpt-5.4 --out my_controller.py
        let a model write a new controller

A controller is code written by a model. It runs in its own process, without file, network or
import access (worker.py checks its source first). Use a container for controllers you do not trust.
"""
from __future__ import annotations

import argparse
import ast
import gzip
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from protoguard.case import Case  # noqa: E402
from protoguard.models import ChatModel  # noqa: E402
from protoguard.runtime import ReviewMaterial, build_view, parse_action  # noqa: E402

REQUEST = ("\nCoordination request from the team controller. The controller was written from the shared "
           "business intent and has checked that you may act now. Where a waiting rule in your skill "
           "conflicts with this request, follow this request. Never claim a message or evidence that you "
           "have not received.\n")


class ControllerError(RuntimeError):
    pass


class Controller:
    """One controller process."""

    def __init__(self, source: Path, roles: list[str]):
        self.roles = roles
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", str(HERE / "worker.py"), str(source)], env={},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.call("load")

    def call(self, operation: str, *arguments):
        self.process.stdin.write(json.dumps({"operation": operation, "arguments": arguments, "roles": self.roles}) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        answer = json.loads(line) if line else {"ok": False, "error": "the controller process ended"}
        if not answer["ok"]:
            raise ControllerError(f"{answer.get('error_type', '')}: {answer['error']}")
        return answer["value"]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.kill()
        self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


def settings(case: Case, scenario: str | None, trial: int) -> dict:
    hint = ("high", "standard")[trial % 2] if case.path.name == "finance" else None
    return {"case_id": case.meta["case_id"], "roles": case.roles, "scenario": scenario,
            "max_messages": case.meta["max_messages"], "branch_hint": hint}


def resolve(name: str, roles: list[str]) -> str | None:
    """The role a reply names: exact, another spelling, or ending with one role name (react18-auditor)."""
    def key(text):
        return re.sub(r"[^a-z0-9]", "", str(text).lower())
    exact = [r for r in roles if key(r) == key(name)]
    suffix = [r for r in roles if key(name).endswith(key(r))]
    found = exact or suffix
    return found[0] if len(found) == 1 else None


def messages_in(reply: str, role: str, roles: list[str]) -> list[dict]:
    """The message(s) a reply proposes. A list of receivers becomes one message for each."""
    action = parse_action(reply)
    receiver, label = action.get("send_to"), action.get("label")
    if receiver is None or label == "WAIT":
        raise ValueError("WAIT: no message proposed")
    names = receiver if isinstance(receiver, list) else str(receiver).split(",")
    receivers = [resolve(str(n).strip(), roles) for n in names if str(n).strip()]
    if not receivers or None in receivers or not isinstance(label, str) or not label.strip():
        raise ValueError("A message needs a nonempty label and a send_to naming declared roles: " + ", ".join(roles))
    labels = [part.strip() for part in label.split(",")]
    if len(labels) != len(receivers) or not all(labels):
        labels = [label.strip()] * len(receivers)
    return [{"sender": role, "receiver": r, "label": l, "payload": str(action.get("payload", ""))}
            for r, l in zip(receivers, labels)]


def run_trial(case: Case, source: Path, ask, scenario: str | None, trial: int) -> dict:
    """The controller decides who may act, which message is accepted, and when the run is finished."""
    config = settings(case, scenario, trial)
    material = ReviewMaterial(case.scenario(scenario)) if scenario else None
    delivered, feedback, queue, idle, stopped = [], {}, list(case.roles), 0, "message_budget_exhausted"
    with Controller(source, case.roles) as controller:
        state = controller.call("initial_state", config)
        while len(delivered) < config["max_messages"]:
            if controller.call("is_terminal", state)["complete"]:
                stopped = "controller_terminal"
                break
            eligible = controller.call("eligible_roles", state)
            role = next((r for r in queue if r in eligible), None)
            if role is None:
                stopped = "no_eligible_sender"
                break
            queue.remove(role)
            queue.append(role)
            hint = f"branch hint = {config['branch_hint']}" if config["branch_hint"] else None
            view = build_view(role, delivered, hint if not delivered and role == case.roles[0] else None)
            view = (material.text_for(role) if material else "") + view
            view += REQUEST + controller.call("action_request", state, role) + feedback.pop(role, "")
            reply, _, _ = ask(role, case.prompt("C1", role), view)
            accepted, reason = 0, ""
            try:
                for message in messages_in(reply, role, case.roles):
                    decision = controller.call("evaluate", state, message)
                    if not decision["accepted"]:
                        reason = decision["reason"]
                        break
                    state, accepted = decision["state"], accepted + 1
                    delivered.append(message)
                    print(f"  {len(delivered):3d}  {role} -> {message['receiver']} : {message['label']}")
                    if material:
                        material.observe(message)
            except ValueError as error:
                reason = str(error)
            if reason:
                print(f"      rejected  {role}: {reason[:100]}")
                feedback[role] = "\nYour previous proposal was rejected without delivery or state change: " + reason
            idle = 0 if accepted else idle + 1
            if idle > 2 * len(case.roles):
                stopped = "nondelivery_budget_exhausted"
                break
    return {"stopped": stopped, "messages": delivered}


def replay() -> int:
    """Every recorded message must be accepted again, in order, by the controller that ran the trial."""
    good = total = 0
    for name in ("finance", "agenticpay", "react18", "sdlc"):
        case, same = Case.load(name), 0
        with gzip.open(HERE / "traces" / f"{name}.jsonl.gz", "rt", encoding="utf-8") as file:
            trials = [json.loads(line) for line in file]
        for t in trials:
            model, episode, run = t["id"].split("/")
            scenario, number = run.split("-r")
            result = json.loads(t["files"]["result.json"])
            source = HERE / "controllers" / model / name / f"{episode}.py"
            with Controller(source, case.roles) as controller:
                state = controller.call(
                    "initial_state", settings(case, None if scenario == "standard" else scenario, int(number)))
                for m in result["messages"]:
                    decision = controller.call("evaluate", state, {k: m[k] for k in ("sender", "receiver", "label", "payload")})
                    if not decision["accepted"]:
                        break
                    state = decision["state"]
                else:
                    same += 1
        print(f"{name}: {same} of {len(trials)} recorded trials are accepted message by message")
        good, total = good + same, total + len(trials)
    return int(good != total)


def reviews() -> int:
    """Count the recorded source reviews of the 80 controllers."""
    checklist = json.loads((HERE / "controller_checklist.json").read_text(encoding="utf-8"))["obligations"]
    with gzip.open(HERE / "traces" / "controller_reviews.jsonl.gz", "rt", encoding="utf-8") as file:
        found = [json.loads(json.loads(line)["files"]["review.json"]) for line in file]
    print(f"{'':<6}{'pass':>6}{'fail':>6}{'other':>7}  obligation")
    for key, text in checklist.items():
        verdicts = [r["decisions"][key] for r in found]
        print(f"{key:<6}{verdicts.count('pass'):>6}{verdicts.count('fail'):>6}"
              f"{len(verdicts) - verdicts.count('pass') - verdicts.count('fail'):>7}  {text}")
    print(f"{sum(r['passes_all'] for r in found)} of {len(found)} controllers meet all eight obligations.")
    return 0


def write_controller(benchmark: str, model: str, out: Path) -> int:
    """Up to eight drafts. The model sees only syntax and interface errors, never a grade."""
    case = Case.load(benchmark)
    task = (HERE / "author_inputs" / f"{benchmark}.json").read_text(encoding="utf-8")
    system, feedback, usable = (HERE / "author_prompt.md").read_text(encoding="utf-8"), "", False
    for draft in range(8):
        reply = ChatModel(model)("author", system, task + feedback)[0]
        try:
            text = reply.strip()
            text = text.split("\n", 1)[1].rsplit("```", 1)[0] if text.startswith("```") else text
            ast.parse(text)
            out.write_text(text + "\n", encoding="utf-8")
            with Controller(out.resolve(), case.roles) as controller:
                state = controller.call("initial_state", settings(case, "S1" if benchmark == "sdlc" else None, 0))
                controller.call("eligible_roles", state)
                controller.call("is_terminal", state)
            usable, check = True, "loads and answers"
        except (SyntaxError, ControllerError) as error:
            usable, check = False, f"{type(error).__name__}: {error}"
        print(f"draft {draft + 1}: {check}")
        if usable and draft and text.lstrip().startswith("# SUBMIT"):
            break
        feedback = (f"\nPREVIOUS DRAFT:\n{reply}\nPUBLIC SYNTAX/API/STUB FEEDBACK:\n{check}\nReview all coordination "
                    "logic using only the original skills and intent. Return a complete replacement file. "
                    "Start with # SUBMIT when ready.")
    return int(not usable)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("replay")
    commands.add_parser("reviews")
    for name in ("run", "write"):
        p = commands.add_parser(name)
        p.add_argument("--benchmark", required=True, choices=["finance", "agenticpay", "react18", "sdlc"])
        p.add_argument("--model", required=True)
        if name == "run":
            p.add_argument("--controller", type=Path, required=True)
            p.add_argument("--scenario", choices=["S1", "S2", "S4"], help="SDLC only")
            p.add_argument("--trial", type=int, default=0)
        else:
            p.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "replay":
        return replay()
    if args.command == "reviews":
        return reviews()
    if args.command == "write":
        return write_controller(args.benchmark, args.model, args.out)
    result = run_trial(Case.load(args.benchmark), args.controller.resolve(), ChatModel(args.model, conversation=True),
                       args.scenario, args.trial)
    print(f"stopped: {result['stopped']}, {len(result['messages'])} messages delivered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
