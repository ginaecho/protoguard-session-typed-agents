"""Run a frozen, checkpointed all-case campaign with no best-of selection.

Invoke with ``python -m experiments.intent_loop.benchmark.campaign --help``.
Draft annotations require explicit ``--provisional`` authorization. Resume
reuses recorded responses, including failures, and never rerolls a trial.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import time
from typing import Callable

from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest, load_dataset
from experiments.intent_loop.benchmark.runner import (
    CONDITIONS, Request, Response, Validation, compiler_validator, run, summarize,
)
from experiments.scripts.stats import wilson

ROOT = Path(__file__).resolve().parents[3]
CAMPAIGN_VERSION = "fixed-budget-all-cases-v2"
LOGGER = logging.getLogger(__name__)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> None:
    """Replace a checkpoint atomically on the same filesystem."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    for attempt in range(6):
        try:
            temporary.replace(path)
            break
        except PermissionError as error:
            if getattr(error, "winerror", None) not in {5, 32, 33} or attempt == 5:
                raise
            LOGGER.warning("Windows temporarily blocked checkpoint replacement: %s", path)
            time.sleep(0.1 * 2**attempt)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DiskMemo:
    """Cache completed calls, and stop rather than repeat an uncertain call."""

    def __init__(self, root: Path):
        self.root = root
        self.totals = {
            category: {"calls_started": 0, "calls_completed": 0, "uncertain_calls": 0,
                       "interrupted_calls": 0,
                       **{name: {"known_subtotal": 0, "unknown_calls": 0}
                          for name in ("tokens_in", "tokens_out", "usd")}}
            for category in ("generation", "judging")}
        for category in self.totals:
            for path in (root / category).glob("*.json"):
                record = read_json(path)
                self._started(category)
                if record["status"] == "complete":
                    self._completed(category, record["value"])
                    if record.get("recovery_action") == "interrupted_response_not_retried":
                        self.totals[category]["calls_completed"] -= 1
                        self.totals[category]["interrupted_calls"] += 1

    def _started(self, category: str) -> None:
        if category in self.totals:
            self.totals[category]["calls_started"] += 1
            self.totals[category]["uncertain_calls"] += 1

    def _completed(self, category: str, value: dict) -> None:
        if category not in self.totals:
            return
        totals = self.totals[category]
        totals["calls_completed"] += 1
        totals["uncertain_calls"] -= 1
        usage = value if category == "generation" else value.get("usage", {})
        for name in ("tokens_in", "tokens_out", "usd"):
            if usage.get(name) is None:
                totals[name]["unknown_calls"] += 1
            else:
                totals[name]["known_subtotal"] += usage[name]

    def call(self, category: str, key: object, invoke: Callable[[], dict]) -> dict:
        path = self.root / category / f"{json_digest(key)}.json"
        if path.exists():
            record = read_json(path)
            if record["key"] != key:
                raise ValueError(f"Cache identity mismatch: {path}")
            if record["status"] != "complete":
                raise RuntimeError(
                    f"Uncertain prior call; refusing to reroll or hide its cost: {path}")
            return record["value"]
        record = {"key": key, "status": "started", "started": now()}
        write_json(path, record)
        self._started(category)
        write_json(self.root.parent / "activity.json", {
            "updated": now(), "category": category, "status": "started",
            "call": str(path), "pid": os.getpid()})
        value = invoke()
        write_json(path, {**record, "status": "complete", "finished": now(),
                          "value": value})
        self._completed(category, value)
        write_json(self.root.parent / "activity.json", {
            "updated": now(), "category": category, "status": "complete",
            "call": str(path), "pid": os.getpid()})
        return value

    def usage(self) -> dict:
        return deepcopy(self.totals)


def source_hashes(root: Path) -> dict[str, str]:
    """Freeze Python inputs used by translation and validation, not secret settings."""
    folders = ("experiments\\intent_loop", "experiments\\seam_bench",
               "stjp_core\\compiler", "stjp_core\\foundry")
    paths = {p for folder in folders for p in (root / folder).rglob("*.py")
             if "tests" not in p.parts and ".venv" not in p.parts}
    paths.add(root / "stjp_core" / "config.py")
    stats = root / "experiments" / "scripts" / "stats.py"
    if stats.exists():
        paths.add(stats)
    return {str(p.relative_to(root)): digest(p.read_bytes()) for p in sorted(paths)}


def completed_cells(out: Path, item: Item, trial: int) -> list[dict] | None:
    marker = out / "jobs" / item.item_id / f"{trial:03}" / "complete.json"
    if not marker.exists():
        return None
    completion = read_json(marker)
    directory = marker.parent / completion["run"]
    for name, sha in completion["sha256"].items():
        if digest((directory / name).read_bytes()) != sha:
            raise ValueError(f"Completed evidence changed: {directory / name}")
    manifest = read_json(directory / "manifest.json")
    if manifest["status"] != "complete":
        raise ValueError(f"Incomplete evidence: {directory}")
    rows = [json.loads(line) for line in
            (directory / "cells.jsonl").read_text(encoding="utf-8").splitlines()]
    if (len(rows) != len(CONDITIONS)
            or {r["condition"] for r in rows} != set(CONDITIONS)
            or any(r["item_id"] != item.item_id or r["trial"] != 1 for r in rows)):
        raise ValueError(f"Invalid paired cells: {directory}")
    return [{**r, "trial": trial, "campaign_evidence": str(directory)} for r in rows]


def report(out: Path, items: tuple[Item, ...], trials: int, memo: DiskMemo,
           *, active: str | None = None, verified_cells: list[dict] | None = None) -> dict:
    rows = []
    per_case = {}
    for item in items:
        if verified_cells is None:
            case_rows = []
            for trial in range(1, trials + 1):
                case_rows.extend(completed_cells(out, item, trial) or [])
        else:
            case_rows = [r for r in verified_cells if r["item_id"] == item.item_id]
        rows.extend(case_rows)
        per_case[item.item_id] = {
            "family": item.family,
            "annotation_status": item.annotation["approval"]["status"],
            "trials_planned": trials, "trials_completed": len(case_rows) // len(CONDITIONS),
            "results": summarize(case_rows) if case_rows else None,
            "yield_wilson95": {
                arm: wilson(sum(r["valid_and_faithful"] for r in case_rows
                                if r["condition"] == arm), len(case_rows) // len(CONDITIONS))
                for arm in CONDITIONS} if case_rows else None,
        }
    families = {}
    for family in sorted({i.family for i in items}):
        cases = [i.item_id for i in items if i.family == family]
        family_rows = [r for r in rows if r["item_id"] in cases]
        families[family] = {"cases": cases,
                            "results": summarize(family_rows) if family_rows else None}
    completed = len(rows) // len(CONDITIONS)
    grading_errors = sum(r["grading_error"] is not None for r in rows)
    summary = {
        "campaign_version": CAMPAIGN_VERSION, "updated": now(),
        "status": ("interrupted" if grading_errors else
                   "complete" if completed == len(items) * trials else "running"),
        "grading_errors": grading_errors,
        "active": active, "trials_planned": len(items) * trials,
        "trials_completed": completed, "final_cells_planned": len(items) * trials * len(CONDITIONS),
        "final_cells_completed": len(rows), "empirical_claim_allowed": False,
        "per_case": per_case, "per_family": families,
        "physical_adapter_usage": memo.usage(),
        "results": summarize(rows) if rows else None,
        "denominator_note": "Partial results use completed trials, including failed cells. Pending trials are not successes or failures.",
        "usage_note": "Unique adapter calls, excluding cache reuse. Interrupted calls have no saved response and unknown usage; they are not completed calls. Provider-internal retries may add unreported usage.",
        "uncertainty_note": "Within-case Wilson intervals describe repeated trials, not generalization across independent case families.",
    }
    write_json(out / "progress.json", summary)
    if summary["status"] == "complete":
        write_json(out / "summary.json", summary)
    return summary


def check_grading_health(out: Path, rows: list[dict]) -> None:
    failures = [{"item_id": r["item_id"], "trial": r["trial"],
                 "condition": r["condition"], "error": r["grading_error"]}
                for r in rows if r["grading_error"] is not None]
    if failures:
        write_json(out / "grading_stop.json", {
            "stopped": now(), "failures": failures,
            "action": "Repair evaluator and uniformly replay saved evidence before continuing."})
        raise RuntimeError(
            f"Grading error circuit breaker: {len(failures)} cells; see {out / 'grading_stop.json'}")


def execute(items: tuple[Item, ...], *, out: Path, root: Path,
            trials: int, revisions: int, provisional: bool,
            generate, judge, generator_id: str, judge_id: str,
            frozen_config: dict, validate=compiler_validator,
            validator_id: str = "local-scribble-and-refinement-checks",
            resume: bool = False, recover_from: Path | None = None,
            replay_judgment=None, recovery_only: bool = False,
            nuscr_validate=None,
            nuscr_validator_id: str | None = None) -> dict:
    if trials < 1 or revisions < 0:
        raise ValueError("Trials must be positive and revisions nonnegative")
    if recover_from is not None and (resume or replay_judgment is None):
        raise ValueError("Recovery requires a replay adapter and cannot combine with resume")
    if recovery_only and recover_from is None:
        raise ValueError("Recovery-only mode requires a source campaign")
    identity = {
        "campaign_version": CAMPAIGN_VERSION, "trials": trials, "revision_cap": revisions,
        "conditions": list(CONDITIONS), "provisional": provisional,
        "annotations": [i.annotation for i in items],
        "sources": {i.item_id: i.intent for i in items},
        "generator": generator_id, "judge": judge_id, "validator": validator_id,
        "nuscr_validator": nuscr_validator_id,
        "frozen_config": frozen_config,
        "source_hashes": source_hashes(root),
        "schedule": "trial-major, then sorted item_id; sequential execution",
        "selection": "last validity-preserving candidate; no final-judge selection",
        "training": "none; source-grounded repair method frozen across all cases",
        "oracle_boundary": "All four conditions finish generation before judging each paired trial; no judgment enters later generation requests.",
        "research_claims": "Provisional, existing case families; human review required.",
    }
    manifest_path = out / "campaign.json"
    if resume:
        manifest = read_json(manifest_path)
        if manifest["identity"] != identity or manifest["identity_sha256"] != json_digest(identity):
            raise ValueError("Cannot resume with changed code, sources, annotations or configuration")
    elif recover_from is not None:
        from experiments.intent_loop.benchmark.recovery import prepare_recovery

        prepare_recovery(recover_from, out, identity, items, replay_judgment)
    else:
        out.mkdir(parents=True, exist_ok=False)
        write_json(manifest_path, {"created": now(), "identity": identity,
                                  "identity_sha256": json_digest(identity)})
    memo = DiskMemo(out / "cache")
    if (out / "recovery.json").exists() and not (out / "recovery_ready.json").exists():
        raise RuntimeError("Recovery cache import incomplete; do not start model calls")
    recovery = read_json(out / "recovery.json") if (out / "recovery.json").exists() else {}
    recovered_requests = {
        (r["item"], r["trial"], r["ordinal"]): r["sha256"]
        for r in recovery.get("generation_request_keys", [])}
    recovered_trials = {
        (r["item_id"], r["trial"]) for r in recovery.get("expected_completed_cells", [])}
    lock = out / "campaign.lock"
    # A stale lock is deliberately not removed automatically.
    with lock.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps({"pid": os.getpid(), "started": now()}))
    finished = False
    try:
        verified_cells = [
            row for trial in range(1, trials + 1) for item in items
            for row in (completed_cells(out, item, trial) or [])]
        report(out, items, trials, memo, verified_cells=verified_cells)
        check_grading_health(out, verified_cells)
        completed_keys = {(r["item_id"], r["trial"]) for r in verified_cells}
        for trial in range(1, trials + 1):
            for item in sorted(items, key=lambda i: i.item_id):
                if (item.item_id, trial) in completed_keys:
                    continue
                if recovery_only and (item.item_id, trial) not in recovered_trials:
                    continue
                if source_hashes(root) != identity["source_hashes"]:
                    raise RuntimeError("Implementation changed during campaign; stopped before next trial")
                active = f"{item.item_id}:{trial}"
                report(out, items, trials, memo, active=active, verified_cells=verified_cells)
                print(f"{now()} starting {active}", flush=True)
                ordinal = 0

                def cached_generate(request: Request) -> Response:
                    nonlocal ordinal
                    ordinal += 1
                    key = {"item": item.item_id, "trial": trial, "ordinal": ordinal,
                           "request": asdict(request)}
                    previous = recovered_requests.get((item.item_id, trial, ordinal))
                    if previous is not None and previous != json_digest(key):
                        raise ValueError("Recovery changed an original generation request")
                    if previous is not None and not (out / "cache" / "generation" / f"{previous}.json").exists():
                        raise ValueError("Recovered generation record is missing; refusing to reroll")
                    if (item.item_id, trial) in recovered_trials and previous is None:
                        raise ValueError("Recovery attempted to reroll a completed trial")
                    return Response(**memo.call(
                        "generation", key, lambda: asdict(generate(request))))

                def cached_validate(candidate: str, require_guards: bool) -> Validation:
                    key = {"candidate": digest(candidate.encode()), "require_guards": require_guards}
                    return Validation(**memo.call(
                        "validation", key, lambda: asdict(validate(candidate, require_guards))))

                def cached_judge(current: Item, candidate: str) -> dict:
                    key = {"item": current.item_id, "annotation": json_digest(current.annotation),
                           "candidate": digest(candidate.encode())}
                    if recovery_only and not (out / "cache" / "judging" / f"{json_digest(key)}.json").exists():
                        raise ValueError("Recovery-only mode cannot request a new judgment")
                    return memo.call("judging", key, lambda: judge(current, candidate))

                cached_nuscr_validate = None
                if nuscr_validate is not None:
                    def cached_nuscr_validate(candidate: str) -> dict:
                        key = {"candidate": digest(candidate.encode()),
                               "validator": nuscr_validator_id}
                        return memo.call("nuscr", key, lambda: nuscr_validate(candidate))

                job = out / "jobs" / item.item_id / f"{trial:03}"
                job.mkdir(parents=True, exist_ok=True)
                attempt = 1
                while (job / f"run-{attempt:03}").exists():
                    attempt += 1
                run_dir = job / f"run-{attempt:03}"
                run((item,), generate=cached_generate, judge=cached_judge,
                    validate=cached_validate, out=run_dir, trials=1, revisions=revisions,
                    fixture=provisional, generator_id=generator_id, judge_id=judge_id,
                    validator_id=validator_id,
                    nuscr_validate=cached_nuscr_validate,
                    frozen_config={**frozen_config, "campaign_trial": trial,
                                   "campaign_identity_sha256": json_digest(identity)})
                if (out / "recovery.json").exists():
                    from experiments.intent_loop.benchmark.recovery import verify_candidates

                    rows = [json.loads(line) for line in
                            (run_dir / "cells.jsonl").read_text(encoding="utf-8").splitlines()]
                    verify_candidates(out, [{**row, "trial": trial} for row in rows])
                files = sorted(p for p in run_dir.iterdir() if p.is_file())
                write_json(job / "complete.json", {
                    "run": run_dir.name, "sha256": {p.name: digest(p.read_bytes()) for p in files}})
                verified_cells.extend(completed_cells(out, item, trial) or [])
                state = report(out, items, trials, memo, verified_cells=verified_cells)
                check_grading_health(out, verified_cells)
                print(f"{now()} completed {active}; "
                      f"{state['trials_completed']}/{state['trials_planned']} trials", flush=True)
        result = report(out, items, trials, memo, verified_cells=verified_cells)
        if recovery_only and result["status"] != "complete":
            result = {**result, "status": "recovery_verified"}
            write_json(out / "progress.json", result)
        finished = True
        return result
    finally:
        if not finished and (out / "progress.json").exists():
            progress = read_json(out / "progress.json")
            write_json(out / "progress.json", {
                **progress, "status": "interrupted", "updated": now(),
                "interruption_note": "See process log and cache. No automatic reroll of uncertain calls.",
            })
        lock.unlink()


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--revisions", type=int, default=3)
    parser.add_argument("--provisional", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--recover-from", type=Path)
    parser.add_argument("--recovery-only", action="store_true",
                        help="Replay completed trials offline, then pause before new calls")
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--generator", default="gpt-5.4")
    parser.add_argument("--judge", default="gpt-5.6-sol")
    parser.add_argument("--max-tokens", type=int, default=16384)
    parser.add_argument("--nuscr-validate", action="store_true",
                        help="Also run a separate, honest, real-Docker nuScr "
                             "well-formedness/balance + all-role coinductive-full "
                             "projection check on every final candidate. Never "
                             "substitutes for the compiler validator above; "
                             "requires Docker and the nuscr image locally.")
    parser.add_argument("--nuscr-image", default="nuscr-coind:latest")
    parser.add_argument("--nuscr-timeout", type=float, default=60.0)
    return parser


def main() -> int:
    from unittest.mock import patch

    from experiments.intent_loop import settings
    from experiments.intent_loop.benchmark.live import build_live_adapters, replay_judgment

    args = create_parser().parse_args()
    items = load_dataset(args.annotations, ROOT, allow_draft=args.provisional)
    # Use the explicitly supplied Azure resource with CLI authentication. Never
    # transfer a key from saved settings to a different endpoint.
    configured = settings.Settings(
        provider="azure", endpoint=args.endpoint, model=args.generator,
        judge_model=args.judge, max_tokens=args.max_tokens)
    recovery_evaluator = None
    if args.recover_from is not None:
        original = read_json(args.recover_from / "campaign.json")["identity"]
        recovery_evaluator = {
            "evaluator_version": original["frozen_config"]["evaluator_version"],
            "judge_id": original["judge"],
            "system_prompt": original["frozen_config"]["prompts"]["_JUDGE_SYSTEM"],
        }
    elif args.resume and (args.out / "recovery.json").exists():
        audit = read_json(args.out / "recovery.json")
        frozen = read_json(args.out / "campaign.json")["identity"]["frozen_config"]
        recovery_evaluator = {
            "evaluator_version": audit["previous_evaluator_version"],
            "judge_id": audit["previous_judge"],
            "system_prompt": frozen["prompts"]["_JUDGE_SYSTEM"],
        }
    with patch.object(settings, "load", return_value=configured):
        generate, judge, gid, jid, _gm, _jm = build_live_adapters(
            method="source_grounded", evaluation_items=items,
            recovery_evaluator=recovery_evaluator)
        nuscr_validate = None
        nuscr_validator_id = None
        if args.nuscr_validate:
            from experiments.intent_loop.benchmark.nuscr_validation import (
                NUSCR_VALIDATOR_ID, build_docker_nuscr_validate)

            nuscr_validate = build_docker_nuscr_validate(
                stage_root=args.out / "nuscr_stage", image=args.nuscr_image,
                timeout_s=args.nuscr_timeout)
            nuscr_validator_id = NUSCR_VALIDATOR_ID
        execute(items, out=args.out, root=ROOT, trials=args.trials,
                revisions=args.revisions, provisional=args.provisional,
                generate=generate, judge=judge, generator_id=gid, judge_id=jid,
                frozen_config=generate.frozen_config, resume=args.resume,
                recover_from=args.recover_from, replay_judgment=replay_judgment,
                recovery_only=args.recovery_only,
                nuscr_validate=nuscr_validate, nuscr_validator_id=nuscr_validator_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
