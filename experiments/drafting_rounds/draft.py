"""An LLM drafts a protocol from the intent; nuScr's diagnostics guide its repairs.

    python experiments/drafting_rounds/draft.py table
        offline: count from the recorded drafts in which round nuScr first accepted one
    python experiments/drafting_rounds/draft.py run --benchmark finance --model gpt-5.4
        one new episode of at most eight rounds (see the main README for the API settings)
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parent)]
from protoguard import compiler  # noqa: E402
from protoguard.case import Case  # noqa: E402
from protoguard.models import ChatModel  # noqa: E402
from scribble_normalize import normalize  # noqa: E402

SYSTEM = """You write multiparty protocols in Scribble for a team of agents.
Return one complete Scribble file and nothing else.

Syntax:
  module workflow;
  data <java> "java.lang.String" from "rt.jar" as String;
  global protocol Name(role A, role B, role C) {
      Label(String) from A to B;
      choice at A {
          OptionOne(String) from A to B;
          ...
      } or {
          OptionTwo(String) from A to B;
          ...
      }
      rec Loop { ...; continue Loop; }
  }

Rules:
- Use exactly the roles you are given.
- In a choice, the first message of every branch is sent by the role that chooses, and the branches
  begin with different labels.
- Do not write anything after a choice or a rec block inside the same block.
- Every message has one sender and one receiver.
"""


def check(text: str) -> str:
    """'' if nuScr accepts the draft, else its diagnostic. Text after a choice is first moved into the branches."""
    path = HERE / ".draft.scr"
    try:
        path.write_text(normalize(text)[0], encoding="utf-8")
        compiler.project(path)
        return ""
    except compiler.InvalidProtocol as error:
        return str(error)
    except (ValueError, AttributeError, IndexError) as error:
        return f"The file could not be read as a Scribble global protocol: {error}"
    finally:
        path.unlink(missing_ok=True)


def run(benchmark: str, model: str) -> int:
    case, author = Case.load(benchmark), ChatModel(model, conversation=True)
    task = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))[benchmark]
    message = f"Task intent:\n{task}\n\nRoles: {', '.join(case.roles)}\n\nWrite the Scribble global protocol for this team."
    folder = Path("results") / "drafting_rounds" / model.replace("/", "_") / f"{benchmark}-{int(time.time())}"
    folder.mkdir(parents=True)
    for number in range(1, 9):
        reply = author("author", SYSTEM, message)[0]
        fenced = re.search(r"```[a-zA-Z]*\n(.*?)```", reply, re.S)
        draft = (fenced[1] if fenced else reply).strip() + "\n"
        (folder / f"round-{number}.scr").write_text(draft, encoding="utf-8")
        diagnostic = check(draft)
        print(f"round {number}: " + (f"rejected: {' '.join(diagnostic.split())[:150]}" if diagnostic else f"accepted  ->  {folder}"))
        if not diagnostic:
            return 0
        message = ("The protocol checker rejected this protocol:\n" + diagnostic[:900]
                   + "\n\nReturn the complete corrected Scribble file.")
    return 1


def table() -> int:
    print(f"{'Accepted within':<28}" + "".join(f"{f'{n} round' + 's' * (n > 1):>10}" for n in (1, 2, 3, 4, 8)))
    for model in ("gpt-5.4", "gpt-5.6-sol"):
        for benchmark in ("finance", "agenticpay", "react18", "sdlc"):
            episodes = [json.loads(p.read_text(encoding="utf-8"))["valid_at_round"]
                        for p in sorted((HERE / "drafts" / model / benchmark).glob("*/episode.json"))]
            print(f"{model + ' ' + benchmark:<28}" + "".join(
                f"{sum(bool(e) and e <= n for e in episodes):>7}/{len(episodes)}" for n in (1, 2, 3, 4, 8)))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("table")
    p = commands.add_parser("run")
    p.add_argument("--benchmark", required=True, choices=["finance", "agenticpay", "react18", "sdlc"])
    p.add_argument("--model", required=True)
    args = parser.parse_args()
    return table() if args.command == "table" else run(args.benchmark, args.model)


if __name__ == "__main__":
    raise SystemExit(main())
