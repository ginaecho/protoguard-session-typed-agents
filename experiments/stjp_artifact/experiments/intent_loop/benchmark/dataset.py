"""Load frozen annotations without trusting a translator's distillation."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from experiments.intent_loop.schema import REQUIREMENT_KINDS


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_digest(value: object) -> str:
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False).encode())


@dataclass(frozen=True)
class Item:
    item_id: str
    family: str
    split: str
    intent: str
    annotation_json: str

    @property
    def annotation(self) -> dict:
        """Return a copy so graders cannot mutate subsequent trials."""
        return json.loads(self.annotation_json)

    @property
    def requires_guards(self) -> bool:
        return any(r["scope"] == "protocol" and r["kind"] == "value"
                   for r in self.annotation["requirements"])


def _nonempty(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


def validate_approval(row: dict, *, allow_draft: bool = False) -> None:
    approval = row["approval"]
    if approval["status"] not in {"draft", "approved"}:
        raise ValueError(f"Invalid approval status for {row['item_id']}")
    if approval["status"] == "approved":
        _nonempty(approval.get("reviewer"), "approval reviewer")
        payload = {k: v for k, v in row.items() if k != "approval"}
        if approval.get("annotation_sha256") != json_digest(payload):
            raise ValueError(f"Stale annotation approval for {row['item_id']}")
    elif not allow_draft:
        raise ValueError(f"{row['item_id']}: human annotation approval required")


def witness_scope(witness: dict, requirements: list[dict]) -> str:
    """Resolve scope without mutating the approved annotation or its hash.

    A mixed witness always retains protocol assessment. An explicit scope may
    clarify a witness, but cannot hide any referenced protocol requirement.
    """
    scopes = {r["rid"]: r["scope"] for r in requirements}
    refs = witness["requirement_ids"]
    if (not isinstance(refs, list) or not refs
            or any(not isinstance(rid, str) or rid not in scopes for rid in refs)):
        raise ValueError(f"Witness references unknown requirements: {witness['wid']}")
    referenced = {scopes[rid] for rid in refs}
    inferred = "mixed" if len(referenced) == 2 else next(iter(referenced))
    explicit = witness.get("scope", inferred)
    if explicit not in {"protocol", "external", "mixed"}:
        raise ValueError(f"Invalid witness scope: {witness['wid']}")
    if explicit != inferred and not (explicit == "protocol" and inferred == "mixed"):
        raise ValueError(f"Witness scope discards or misstates requirements: {witness['wid']}")
    # Keep both facets visible even when the author explicitly asks to assess
    # the protocol facet of a mixed witness.
    return inferred


def load_dataset(path: Path, repo_root: Path, *, allow_draft: bool = False
                 ) -> tuple[Item, ...]:
    """Check bytes, quotes, approval and family isolation before execution."""
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != 1:
        raise ValueError("Unsupported annotation schema_version")
    rows = document.get("items")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Annotations must contain a nonempty items list")
    root = repo_root.resolve()
    items = []
    seen: set[str] = set()
    families: dict[str, str] = {}
    for row in rows:
        item_id = _nonempty(row["item_id"], "item_id")
        if not re.fullmatch(r"[a-z][a-z0-9_]*", item_id) or item_id in seen:
            raise ValueError(f"Invalid or duplicate item_id: {item_id}")
        seen.add(item_id)
        family = _nonempty(row["family"], "family")
        split = row["split"]
        if split not in {"train", "calibration", "held_out"}:
            raise ValueError(f"Invalid split for {item_id}")
        if family in families and families[family] != split:
            raise ValueError(f"Family {family} crosses dataset splits")
        families[family] = split
        validate_approval(row, allow_draft=allow_draft)
        source = row["source"]
        source_path = (root / source["path"]).resolve()
        if not source_path.is_relative_to(root):
            raise ValueError(f"Source escapes repository: {item_id}")
        raw = source_path.read_bytes()
        if digest(raw) != source["sha256"]:
            raise ValueError(f"Source hash changed for {item_id}; re-annotate")
        intent = raw.decode("utf-8-sig").replace("\r\n", "\n")
        source_format = source.get("format", "text")
        if source_format == "yaml_intent":
            import yaml

            parsed = yaml.safe_load(intent)
            if not isinstance(parsed, dict):
                raise ValueError(f"{item_id}: YAML source must be a mapping")
            intent = _nonempty(parsed.get("intent"), f"{item_id} YAML intent")
        elif source_format != "text":
            raise ValueError(f"Unsupported source format: {source_format}")
        requirements = row["requirements"]
        if not isinstance(requirements, list) or not requirements:
            raise ValueError(f"No requirements for {item_id}")
        rids: set[str] = set()
        protocol_count = 0
        for req in requirements:
            rid = _nonempty(req["rid"], "rid")
            if rid in rids:
                raise ValueError(f"Duplicate requirement {rid}")
            rids.add(rid)
            _nonempty(req["text"], f"{rid} text")
            quote = _nonempty(req["source_quote"], f"{rid} source quote")
            if quote not in intent:
                raise ValueError(f"Unverifiable source quote for {rid}")
            if req["kind"] not in REQUIREMENT_KINDS:
                raise ValueError(f"Invalid requirement kind for {rid}")
            if req["priority"] not in {"must", "should", "nice"}:
                raise ValueError(f"Invalid priority for {rid}")
            if req["scope"] not in {"protocol", "external"}:
                raise ValueError(f"Invalid scope for {rid}")
            if req["kind"] in {"policy", "interior"} and req["scope"] != "external":
                raise ValueError(f"{rid}: policy/interior must remain external")
            protocol_count += req["scope"] == "protocol"
        if not protocol_count:
            raise ValueError(f"{item_id} has no protocol-scored requirements")
        for key in ("allowed_elaborations", "annotation_notes"):
            if not isinstance(row[key], list):
                raise ValueError(f"{key} must be a list")
            for text in row[key]:
                _nonempty(text, key)
        wids: set[str] = set()
        witnesses = row["witnesses"]
        if not isinstance(witnesses, list) or not witnesses:
            raise ValueError(f"{item_id} needs behavioral witnesses")
        for witness in witnesses:
            wid = _nonempty(witness["wid"], "wid")
            if wid in wids:
                raise ValueError(f"Duplicate witness {wid}")
            wids.add(wid)
            if witness["expectation"] not in {"allow", "reject"}:
                raise ValueError(f"Invalid witness expectation: {wid}")
            witness_scope(witness, requirements)
            _nonempty(witness["description"], wid)
        if {w["expectation"] for w in witnesses} != {"allow", "reject"}:
            raise ValueError(f"{item_id} needs positive and negative witnesses")
        items.append(Item(item_id, family, split, intent,
                          json.dumps(row, ensure_ascii=False, sort_keys=True)))
    return tuple(items)
