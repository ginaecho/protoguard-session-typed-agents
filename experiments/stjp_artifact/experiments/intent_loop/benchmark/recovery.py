"""Recover a stopped campaign into a new directory without rerolling drafts."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from experiments.intent_loop.benchmark.campaign import (
    completed_cells, now, read_json, write_json,
)
from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest
from experiments.intent_loop.benchmark.runner import Response


RECOVERY_CODE = {
    "experiments\\intent_loop\\benchmark\\campaign.py",
    "experiments\\intent_loop\\benchmark\\recovery.py",
    "experiments\\intent_loop\\benchmark\\live.py",
    "experiments\\intent_loop\\benchmark\\grading.py",
}


def generation_config(config: dict) -> dict:
    result = deepcopy(config)
    result.pop("evaluator_version", None)
    result.pop("prompt_sha256", None)
    result.get("prompts", {}).pop("_JUDGE_SYSTEM", None)
    return result


def verify_identity(previous: dict, current: dict) -> dict:
    """Allow evaluator/driver repair only; keep the experimental method frozen."""
    allowed = {"campaign_version", "judge", "frozen_config", "source_hashes"}
    for key in set(previous) | set(current):
        if key not in allowed and previous.get(key) != current.get(key):
            raise ValueError(f"Recovery would change experiment identity: {key}")
    if generation_config(previous["frozen_config"]) != generation_config(current["frozen_config"]):
        raise ValueError("Recovery would change generation prompts or transport")
    before, after = previous["source_hashes"], current["source_hashes"]
    changes = {key: {"before": before.get(key), "after": after.get(key)}
               for key in set(before) | set(after) if before.get(key) != after.get(key)}
    unexpected = set(changes) - RECOVERY_CODE
    if unexpected:
        raise ValueError(f"Recovery would change generation/validation implementation: {sorted(unexpected)}")
    return changes


def prepare_recovery(
    parent: Path, out: Path, identity: dict, items: tuple[Item, ...],
    replay: Callable[[Item, str, dict], dict],
) -> None:
    """Uniformly replay every saved judgment before any further model call."""
    parent, out = parent.resolve(), out.resolve()
    if out == parent or parent in out.parents or out in parent.parents:
        raise ValueError("Recovery must use an independent output directory")
    manifest_path = parent / "campaign.json"
    manifest = read_json(manifest_path)
    old = manifest["identity"]
    if manifest["identity_sha256"] != json_digest(old):
        raise ValueError("Parent campaign identity checksum mismatch")
    code_changes = verify_identity(old, identity)
    by_id = {item.item_id: item for item in items}
    expected = []
    for trial in range(1, identity["trials"] + 1):
        for item in items:
            expected.extend(completed_cells(parent, item, trial) or [])
    originals = {str(path.relative_to(parent)): digest(path.read_bytes())
                 for path in parent.rglob("*") if path.is_file()}
    prepared = []
    texts = {}
    interrupted = []
    for category in ("generation", "validation", "judging"):
        for path in sorted((parent / "cache" / category).glob("*.json")):
            record = read_json(path)
            if path.stem != json_digest(record["key"]):
                raise ValueError(f"Parent cache key checksum mismatch: {path}")
            migrated = deepcopy(record)
            if record["status"] != "complete":
                if category != "generation" or record["status"] != "started":
                    raise ValueError(f"Unresolved non-generation call: {path}")
                error = ("Campaign was deliberately stopped during this provider call; "
                         "response and usage unavailable. Not retried.")
                migrated.update(status="complete", finished=now(),
                                value=asdict(Response(error=error)),
                                recovery_action="interrupted_response_not_retried")
                interrupted.append({"path": str(path), "key": record["key"],
                                    "cost": "unknown", "action": error})
            if category == "generation":
                key = record["key"]
                if key["item"] not in by_id or not 1 <= key["trial"] <= identity["trials"]:
                    raise ValueError(f"Generation cache outside campaign: {path}")
                text = migrated["value"].get("text")
                if text:
                    texts[digest(text.encode())] = text
            elif category == "judging":
                key = record["key"]
                item = by_id[key["item"]]
                if key["annotation"] != json_digest(item.annotation):
                    raise ValueError(f"Judgment annotation identity mismatch: {path}")
                candidate = texts[key["candidate"]]
                migrated["value"] = replay(item, candidate, record["value"])
                if migrated["value"].get("judge") != identity["judge"]:
                    raise ValueError("Replayed evaluator identity mismatch")
                if migrated["value"].get("error"):
                    raise ValueError(f"Uniform evaluator replay still fails: {path}: "
                                     f"{migrated['value']['error']}")
                migrated["recovery_action"] = "uniform_raw_reply_replay_no_provider_call"
                migrated["replayed_at"] = now()
                if migrated["value"].get("usage") != record["value"].get("usage"):
                    raise ValueError("Evaluator replay must preserve original usage")
            prepared.append((Path("cache") / category / path.name, migrated))
    if originals != {str(path.relative_to(parent)): digest(path.read_bytes())
                     for path in parent.rglob("*") if path.is_file()}:
        raise ValueError("Parent campaign changed during recovery; stop its writer first")
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "campaign.json", {
        "created": now(), "identity": identity, "identity_sha256": json_digest(identity)})
    write_json(out / "recovery.json", {
        "status": "prepared", "parent": str(parent),
        "parent_identity_sha256": manifest["identity_sha256"],
        "parent_file_sha256": originals, "allowed_code_changes": code_changes,
        "previous_judge": old["judge"], "current_judge": identity["judge"],
        "previous_evaluator_version": old["frozen_config"].get("evaluator_version"),
        "policy": "All saved raw judgments replayed, including successes. No model-score selection.",
        "usage_policy": "Imported usage counted once. Deterministic replay adds no provider calls. Interrupted call cost remains unknown.",
        "interrupted_generation_calls": interrupted,
        "expected_completed_cells": expected,
        "generation_request_keys": [
            {"item": record["key"]["item"], "trial": record["key"]["trial"],
             "ordinal": record["key"]["ordinal"], "sha256": json_digest(record["key"])}
            for relative, record in prepared if relative.parts[1] == "generation"],
        "cache_records_imported": len(prepared),
    })
    for relative, record in prepared:
        write_json(out / relative, record)
    write_json(out / "recovery_ready.json", {"ready": now(), "records": len(prepared)})


def verify_candidates(out: Path, rows: list[dict]) -> None:
    audit_path = out / "recovery.json"
    if not audit_path.exists():
        return
    expected = {
        (r["item_id"], r["trial"], r["condition"]): r
        for r in read_json(audit_path)["expected_completed_cells"]}
    for row in rows:
        original = expected.get((row["item_id"], row["trial"], row["condition"]))
        if original is None:
            continue
        for key in ("candidate_sha256", "error", "attempts", "repair_validation", "validation"):
            if row[key] != original[key]:
                raise ValueError(f"Recovery changed saved generation evidence: "
                                 f"{row['item_id']}:{row['trial']}:{row['condition']}:{key}")
