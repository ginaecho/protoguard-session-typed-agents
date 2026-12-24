"""Explicit, offline prompt-pack mining from frozen benchmark runs only."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from experiments.intent_loop.benchmark.dataset import (
    Item, digest, json_digest, validate_approval,
)
from experiments.intent_loop.benchmark.grading import grade
from experiments.intent_loop.benchmark.runner import Response
from experiments.intent_loop.optimize import PromptPack, harvest_rulebook, mine_exemplars
from experiments.intent_loop.schema import LoopRecord
from experiments.seam_bench.t0.exemplars import ExemplarCandidate

PACK_SCHEMA = "benchmark-prompt-training-v1"
RUN_FILES = ("manifest.json", "cells.jsonl", "attempts.jsonl",
             "judgments.jsonl", "events.jsonl", "summary.json")


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _run_snapshot(directory: Path) -> tuple[dict, dict]:
    hashes = {name: digest((directory / name).read_bytes()) for name in RUN_FILES}
    for name in ("requests.jsonl", "final_validations.jsonl"):
        if (directory / name).exists():
            hashes[name] = digest((directory / name).read_bytes())
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "complete" or manifest.get("fixture") is not False:
        raise ValueError("Training/draft reuse requires completed non-fixture runs")
    if manifest.get("annotation_sha256") != json_digest(manifest["annotations"]):
        raise ValueError("Run annotation hash mismatch")
    if manifest.get("config_sha256") != json_digest(manifest["frozen_config"]):
        raise ValueError("Run configuration hash mismatch")
    return manifest, {"path": str(directory.resolve()), "files": hashes,
                      "sha256": json_digest(hashes)}


def _source_check(annotation: dict, intent: str, root: Path) -> None:
    validate_approval(annotation)
    path = (root / annotation["source"]["path"]).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Training source escapes repository")
    raw = path.read_bytes()
    if digest(raw) != annotation["source"]["sha256"]:
        raise ValueError("Training source hash changed")
    if raw.decode("utf-8-sig").replace("\r\n", "\n") != intent:
        raise ValueError("Training intent differs from frozen source")


@dataclass(frozen=True)
class TrainingPack:
    payload: dict

    @property
    def identity(self) -> dict:
        return {"schema": PACK_SCHEMA, "version": self.payload["version"],
                "sha256": json_digest(self.payload),
                "provenance": self.payload["provenance"],
                "lesson_origin": self.payload["lesson_origin"]}

    def prompt_pack(self) -> PromptPack:
        return PromptPack(self.payload["version"], self.payload["rulebook"],
                          [ExemplarCandidate(**row) for row in self.payload["exemplars"]],
                          self.payload["provenance"])

    def render(self, intent: str) -> str:
        pack = self.prompt_pack()
        pairs = pack.select_exemplars(intent, k=2)
        return ("\n=== FROZEN TRAINING CONTEXT ===\n"
                "Examples are analogies, NOT requirements for the current source. "
                "Do not copy their roles, policies, thresholds or workflow blindly.\n"
                "Error-family lessons (curated mappings selected by observed failures):\n"
                + "\n".join(pack.rulebook)
                + "\n" + "\n".join(f"TRAINING SOURCE:\n{s}\nVALID+FAITHFUL EXAMPLE:\n{p}"
                                   for s, p in pairs))

    def check_eval(self, items: tuple[Item, ...], *, allow_overlap: bool = False) -> dict:
        training = self.payload["provenance"]["items"]
        overlaps = []
        for item in items:
            for row in training:
                reasons = []
                if item.item_id == row["item_id"]:
                    reasons.append("item_id")
                if item.family == row["family"]:
                    reasons.append("family")
                if (item.annotation["source"]["sha256"] == row["source_sha256"]
                        or digest(item.intent.encode()) == row["intent_sha256"]):
                    reasons.append("source")
                if reasons:
                    overlaps.append({"eval_item": item.item_id,
                                     "training_item": row["item_id"], "reasons": reasons})
        if overlaps and (not allow_overlap or any(i.split == "held_out" for i in items)):
            raise ValueError("Train/eval item, family or source overlap; held_out overlap is never allowed")
        return {"disjoint": not overlaps, "overlaps": overlaps,
                "claim_scope": "development same-case reuse" if overlaps else
                "disjoint evaluation; not by itself evidence of generalization"}


def build_training_pack(run_dirs: list[Path], out: Path, repo_root: Path, *,
                        version: str) -> TrainingPack:
    if not run_dirs or not version.strip():
        raise ValueError("Explicit run directories and version are required")
    if out.exists():
        raise FileExistsError(out)
    records, runs, provenance = [], [], []
    for directory in run_dirs:
        manifest, run_info = _run_snapshot(directory)
        if manifest.get("validator") not in {
                "local-scribble-and-refinement-checks"}:
            raise ValueError("Training requires recorded real local compiler validation")
        if any(a["split"] not in {"train", "calibration"} for a in manifest["annotations"]):
            raise ValueError("held_out results must never be used for training")
        runs.append(run_info)
        annotations = {a["item_id"]: a for a in manifest["annotations"]}
        for item_id, annotation in annotations.items():
            _source_check(annotation, manifest["sources"][item_id], repo_root)
        judgments = {(r["item_id"], r["trial"], r["condition"]): r["judgment"]
                     for r in _rows(directory / "judgments.jsonl")}
        for cell in _rows(directory / "cells.jsonl"):
            annotation = annotations[cell["item_id"]]
            if (cell["family"], cell["split"]) != (annotation["family"], annotation["split"]):
                raise ValueError("Cell provenance differs from frozen annotation")
            source = manifest["sources"][cell["item_id"]]
            accepted = [a for a in cell["attempts"] if a.get("accepted", True)]
            candidate = accepted[-1]["candidate"] if accepted else None
            key = (cell["item_id"], cell["trial"], cell["condition"])
            raw_grade = judgments.get(key)
            faithful = False
            if candidate and raw_grade and not raw_grade.get("error"):
                if raw_grade["judge"] != manifest["judge"]:
                    raise ValueError("Training judge differs from run manifest")
                item = Item(cell["item_id"], cell["family"], cell["split"], source,
                            json.dumps(annotation))
                faithful = grade(item, candidate, raw_grade)["faithful"]
            validity = cell["validation"]
            valid = (validity["structure"] is True and validity["refinements"] is True
                     and cell.get("error") is None and cell.get("grading_error") is None)
            episode = f"{run_info['sha256']}:{cell['item_id']}:{cell['trial']}:{cell['condition']}"
            rejected = [{"valid": False, "validator_msg": a["validation"]["diagnostic"],
                         "candidate_sha256": digest(a["candidate"].encode())}
                        for a in cell["attempts"]
                        if a["validation"]["structure"] is False
                        or a["validation"]["refinements"] is False]
            records.append(LoopRecord(
                episode, digest(source.encode()), len(source),
                {"mission": source, "requirements": []}, [], rejected,
                candidate, valid, {"faithful": faithful}, {}, manifest["started"]))
            provenance.append({
                "episode_id": episode, "item_id": cell["item_id"], "family": cell["family"],
                "split": cell["split"], "source_path": annotation["source"]["path"],
                "source_sha256": annotation["source"]["sha256"],
                "intent_sha256": digest(source.encode()), "run_sha256": run_info["sha256"],
                "annotation_sha256": json_digest(annotation), "judge": manifest["judge"],
                "candidate_sha256": digest(candidate.encode()) if candidate else None,
                "exemplar": bool(valid and faithful), "rejected_attempts": rejected})
    mined = mine_exemplars(records)
    sources = {r.episode_id: r.distilled["mission"] for r in records}
    unique = {}
    for e in mined:
        unique.setdefault((sources[e.item_id], e.protocol),
                          ExemplarCandidate(e.item_id, sources[e.item_id], e.protocol))
    exemplars = list(unique.values())
    if not exemplars:
        raise ValueError("No compiler-valid and independently faithful training examples")
    pack = PromptPack(version, harvest_rulebook(records), exemplars)
    payload = {
        "schema": PACK_SCHEMA, "version": version, "rulebook": pack.rulebook,
        "exemplars": [vars(e) for e in pack.exemplars],
        "provenance": {"runs": runs, "items": provenance,
                       "builder_sha256": digest(Path(__file__).read_bytes()),
                       "optimize_sha256": digest(
                           Path(__file__).parents[1].joinpath("optimize.py").read_bytes())},
        "lesson_origin": "Curated optimize.py error-family rules selected by observed "
                         "compiler rejections; examples are mined, not hand-written training.",
    }
    result = TrainingPack(payload)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8") as stream:
        json.dump({"payload": payload, "sha256": json_digest(payload)}, stream,
                  ensure_ascii=False, indent=2)
    return result


def load_training_pack(path: Path, repo_root: Path) -> TrainingPack:
    data = json.loads(path.read_text(encoding="utf-8"))
    payload = data["payload"]
    if payload.get("schema") != PACK_SCHEMA or data["sha256"] != json_digest(payload):
        raise ValueError("Training pack schema/hash mismatch")
    if not payload["exemplars"] or not payload["provenance"]["items"]:
        raise ValueError("Training pack lacks examples/provenance")
    for run_info in payload["provenance"]["runs"]:
        _, actual = _run_snapshot(Path(run_info["path"]))
        if actual != run_info:
            raise ValueError("Training run hash changed")
    rows = {p["episode_id"]: p for p in payload["provenance"]["items"]}
    for row in rows.values():
        if row["split"] not in {"train", "calibration"}:
            raise ValueError("held_out results must never be used for training")
        source = (repo_root / row["source_path"]).resolve()
        if not source.is_relative_to(repo_root.resolve()):
            raise ValueError("Training source escapes repository")
        if digest(source.read_bytes()) != row["source_sha256"]:
            raise ValueError("Training source hash changed")
    for example in payload["exemplars"]:
        row = rows[example["item_id"]]
        if (row["exemplar"] is not True
                or digest(example["intent"].encode()) != row["intent_sha256"]
                or digest(example["protocol"].encode()) != row["candidate_sha256"]):
            raise ValueError("Training exemplar provenance mismatch")
    return TrainingPack(payload)


def load_initial_drafts(directory: Path, items: tuple[Item, ...], trials: int
                        ) -> tuple[dict, dict]:
    manifest, snapshot = _run_snapshot(directory)
    for item in items:
        if manifest["sources"].get(item.item_id) != item.intent:
            raise ValueError("Initial draft source mismatch")
    drafts = {}
    for event in _rows(directory / "events.jsonl"):
        if event["request"]["stage"] == "draft":
            item_id, trial, arm = event["cell"].split(":")
            key = (item_id, int(trial))
            if key in drafts or arm != "shared":
                raise ValueError("Initial drafts must be unique shared drafts")
            drafts[key] = Response(**event["response"])
    required = {(i.item_id, trial) for i in items for trial in range(1, trials + 1)}
    if not required <= drafts.keys():
        raise ValueError("Initial draft capture lacks requested trials")
    return {key: drafts[key] for key in required}, snapshot
