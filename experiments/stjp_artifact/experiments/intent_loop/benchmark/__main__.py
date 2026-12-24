"""Offline preflight/training/replay/smoke, and explicitly authorized live runs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from experiments.intent_loop.benchmark.dataset import load_dataset
from experiments.intent_loop.benchmark.replay import Replay
from experiments.intent_loop.benchmark.runner import compiler_validator, run
from experiments.intent_loop.benchmark.smoke import run_smoke

ROOT = Path(__file__).resolve().parents[3]


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path,
                        default=Path(__file__).with_name("annotations.json"))
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--check-annotations", action="store_true")
    commands.add_argument("--smoke", action="store_true")
    commands.add_argument("--replay", type=Path)
    commands.add_argument("--live", action="store_true",
                          help="Real Foundry/Azure OpenAI models draft+judge (spends API budget)")
    commands.add_argument("--build-training-pack", action="store_true",
                          help="Offline mining from explicit completed training/calibration runs")
    commands.add_argument("--check-training-pack", action="store_true",
                          help="Offline pack integrity and train/eval exclusion checks")
    parser.add_argument("--training-run", type=Path, action="append")
    parser.add_argument("--pack-version")
    parser.add_argument("--training-pack", type=Path)
    parser.add_argument("--allow-training-overlap", action="store_true",
                        help="Development reuse only; NEVER held-out evaluation")
    parser.add_argument("--method", choices=("legacy", "source_grounded"),
                        default="source_grounded")
    parser.add_argument("--initial-drafts-from", type=Path,
                        help="Reuse shared drafts for controlled method/pack comparisons")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--fixture", action="store_true",
                        help="Allow draft annotations; label outputs non-empirical")
    parser.add_argument("--real-validator", action="store_true",
                        help="Run the installed local compiler instead of replaying validity")
    parser.add_argument("--item", action="append", dest="items",
                        help="Restrict to this item_id (repeatable); default is all items")
    parser.add_argument("--revisions", type=int, default=2)
    parser.add_argument("--trials", type=int, default=1)
    return parser


def main() -> int:
    parser = create_parser()
    args = parser.parse_args()
    if args.live and not args.real_validator:
        parser.error("--live requires --real-validator; unvalidated success flags are prohibited")
    if args.training_run or args.pack_version:
        if not args.build_training_pack:
            parser.error("--training-run/--pack-version require --build-training-pack")
    if (args.training_pack or args.allow_training_overlap) and not (
            args.live or args.check_training_pack):
        parser.error("--training-pack/--allow-training-overlap/--initial-drafts-from require --live")
    if args.initial_drafts_from and not args.live:
        parser.error("--initial-drafts-from requires --live")
    if args.allow_training_overlap and not args.training_pack:
        parser.error("--allow-training-overlap requires --training-pack")
    if args.build_training_pack:
        from experiments.intent_loop.benchmark.training import build_training_pack
        if not args.out or not args.training_run or not args.pack_version:
            parser.error("--build-training-pack requires --out, --training-run and --pack-version")
        pack = build_training_pack(args.training_run, args.out, args.repo_root,
                                   version=args.pack_version)
        print(json.dumps({k: v for k, v in pack.identity.items() if k != "provenance"}
                         | {"exemplars": len(pack.payload["exemplars"]),
                            "lessons": len(pack.payload["rulebook"])}, indent=2))
        return 0
    if args.check_training_pack:
        from experiments.intent_loop.benchmark.training import load_training_pack
        if not args.training_pack:
            parser.error("--check-training-pack requires --training-pack")
        items = load_dataset(args.annotations, args.repo_root, allow_draft=args.fixture)
        if args.items:
            wanted = set(args.items)
            items = tuple(i for i in items if i.item_id in wanted)
            if wanted - {i.item_id for i in items}:
                parser.error("Unknown evaluation item")
        pack = load_training_pack(args.training_pack, args.repo_root)
        print(json.dumps(pack.check_eval(items, allow_overlap=args.allow_training_overlap),
                         indent=2))
        return 0
    if args.real_validator and args.replay is None and not args.live:
        parser.error("--real-validator requires --replay or --live; "
                     "smoke uses synthetic validity flags")
    if args.check_annotations:
        items = load_dataset(args.annotations, args.repo_root, allow_draft=True)
        print(json.dumps({"items": len(items), "source_integrity": "verified",
                          "approval": {i.item_id: i.annotation["approval"]["status"]
                                       for i in items}}, indent=2))
        return 0
    if args.out is None:
        parser.error("--out is required for smoke, replay and live")
    if args.smoke:
        summary = run_smoke(args.out, revisions=args.revisions, trials=args.trials)
    elif args.live:
        from experiments.intent_loop.benchmark.live import build_live_adapters
        from experiments.intent_loop.benchmark.training import (
            load_initial_drafts, load_training_pack,
        )

        items = load_dataset(args.annotations, args.repo_root, allow_draft=args.fixture)
        if args.items:
            wanted = set(args.items)
            items = tuple(i for i in items if i.item_id in wanted)
            missing = wanted - {i.item_id for i in items}
            if missing:
                parser.error(f"Unknown item_id(s): {sorted(missing)}")
        pack = load_training_pack(args.training_pack, args.repo_root) if args.training_pack else None
        isolation = pack.check_eval(items, allow_overlap=args.allow_training_overlap) if pack else None
        drafts, draft_snapshot = (load_initial_drafts(args.initial_drafts_from, items, args.trials)
                                  if args.initial_drafts_from else (None, None))
        (generate, judge, generator_id, judge_id,
         gen_meter, jud_meter) = build_live_adapters(
             method=args.method, training_pack=pack, evaluation_items=items,
             allow_training_overlap=args.allow_training_overlap)
        summary = run(
            items, generate=generate, judge=judge,
            validate=compiler_validator,
            out=args.out, fixture=args.fixture, revisions=args.revisions,
            trials=args.trials, generator_id=generator_id, judge_id=judge_id,
            validator_id="local-scribble-and-refinement-checks",
            frozen_config={"mode": "live", "real_validator": True,
                           **generate.frozen_config,
                           "training_eval_isolation": isolation,
                           "initial_drafts_from": draft_snapshot},
            initial_drafts=drafts)
        summary["_meter"] = {"generator": gen_meter.to_dict(), "judge": jud_meter.to_dict()}
    else:
        items = load_dataset(args.annotations, args.repo_root, allow_draft=args.fixture)
        replay = Replay(args.replay)
        summary = run(
            items, generate=replay.generate, judge=replay.judge,
            validate=compiler_validator if args.real_validator else replay.validate,
            out=args.out, fixture=args.fixture, revisions=args.revisions,
            trials=args.trials, generator_id=replay.data["generator_id"],
            judge_id=replay.data["judge_id"],
            validator_id=("local-scribble-and-refinement-checks" if args.real_validator
                          else f"recorded:{replay.data['validator_id']}"),
            frozen_config={"replay_sha256": replay.sha256, "mode": "offline-replay"})
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
