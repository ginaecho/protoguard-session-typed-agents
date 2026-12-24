"""An LLM drafts a protocol from the intent; nuScr's diagnostics guide its repairs.

    python experiments/drafting_rounds/draft.py table
        offline: count from the recorded drafts in which round nuScr first accepted one
    python experiments/drafting_rounds/draft.py run --benchmark finance --model gpt-5.4
        one new episode of at most eight rounds (see the main README for the API settings)
"""
import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from protoguard import drafting  # noqa: E402
from protoguard.case import Case  # noqa: E402
from protoguard.models import ChatModel  # noqa: E402
sys.path.insert(0, str(HERE))
from intent_rules import rules_failed  # noqa: E402

def run(benchmark: str, model: str) -> int:
    case = Case.load(benchmark)
    task = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))[benchmark]
    folder = Path("results") / "drafting_rounds" / model.replace("/", "_") / f"{benchmark}-{int(time.time())}"
    folder.mkdir(parents=True)
    protocol, history = drafting.draft(task, case.roles, ChatModel(model, conversation=True))
    for r in history:
        (folder / f"round-{r['round']}.scr").write_text(r["protocol"], encoding="utf-8")
    print(f"drafts in {folder}")
    return 0 if protocol else 1


def table() -> int:
    print(f"{'Accepted within':<28}" + "".join(f"{f'{n} round' + 's' * (n > 1):>10}" for n in (1, 2, 3, 4, 8))
          + "   meets the intent rules")
    accepted = checked = kept = 0
    for model in ("gpt-5.4", "gpt-5.6-sol"):
        for benchmark in ("finance", "agenticpay", "react18", "sdlc"):
            folders = sorted((HERE / "drafts" / model / benchmark).glob("*/episode.json"))
            episodes = [json.loads(p.read_text(encoding="utf-8"))["valid_at_round"] for p in folders]
            accepted += sum(bool(e) for e in episodes)
            intent = "not checked"
            if benchmark in ("finance", "sdlc"):
                good = [not rules_failed(benchmark, (p.parent / f"round-{e}.scr").read_text(encoding="utf-8"))
                        for p, e in zip(folders, episodes) if e]
                checked, kept, intent = checked + len(good), kept + sum(good), f"{sum(good)} of {len(good)} accepted"
            print(f"{model + ' ' + benchmark:<28}" + "".join(
                f"{sum(bool(e) and e <= n for e in episodes):>7}/{len(episodes)}" for n in (1, 2, 3, 4, 8)) + f"   {intent}")
    print(f"\nnuScr accepted a draft in {accepted} of 80 episodes. Of the {checked} accepted Finance and SDLC protocols, "
          f"{kept} meet every rule read from the intent (intent_rules.py).")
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
