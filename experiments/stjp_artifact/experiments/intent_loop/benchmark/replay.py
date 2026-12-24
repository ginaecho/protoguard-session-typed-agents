"""Recorded adapters. No LLM clients, credentials or network operations."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest
from experiments.intent_loop.benchmark.runner import Request, Response, Validation


class Replay:
    """Bind every recorded response to the exact request and frozen oracle."""

    def __init__(self, path: Path):
        raw = path.read_bytes()
        self.sha256 = digest(raw)
        self.data = json.loads(raw)
        if self.data.get("schema_version") != 1:
            raise ValueError("Unsupported replay schema_version")
        self._index = 0
        self._judgments = {}
        for row in self.data["judgments"]:
            key = (row["item_id"], row["annotation_sha256"], row["candidate_sha256"])
            if key in self._judgments:
                raise ValueError("Duplicate replay judgment")
            self._judgments[key] = row

    def generate(self, request: Request) -> Response:
        events = self.data["events"]
        if self._index >= len(events):
            raise ValueError(f"Replay exhausted at {request.stage}")
        event = events[self._index]
        if event["request_sha256"] != json_digest(asdict(request)):
            raise ValueError(f"Replay request mismatch at event {self._index}")
        self._index += 1
        return Response(**event["response"])

    def validate(self, candidate: str, require_guards: bool) -> Validation:
        key = digest(candidate.encode())
        if require_guards:
            # Legacy captures did not distinguish optional/emitted checks from
            # final required-sidecar checks; do not fabricate a passing result.
            row = self.data.get("required_guard_validations", {}).get(key)
            if row is None:
                return Validation(False, False, "Replay lacks final required-guards validation")
        else:
            row = self.data["validations"][key]
        if type(row["structure"]) is not bool or type(row["refinements"]) is not bool:
            raise ValueError("Replay validity flags must be booleans")
        return Validation(**row)

    def judge(self, item: Item, candidate: str) -> dict:
        # Do not silently accept a replay captured under different annotations.
        key = (item.item_id, json_digest(item.annotation), digest(candidate.encode()))
        return dict(self._judgments[key])
