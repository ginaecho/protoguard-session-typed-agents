"""Deterministic source and annotation-evidence catalogs for evaluator v4."""
from __future__ import annotations

from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest

CATALOG_VERSION = "source-evidence-catalog-v1"


def _line_entries(source: str) -> list[dict]:
    entries = []
    offset = 0
    for line_number, raw in enumerate(source.splitlines(keepends=True), 1):
        text = raw.rstrip("\r\n")
        if text:
            entries.append({
                "evidence_id": f"SRC-L{line_number:04d}",
                "provenance": "original_source",
                "line_start": line_number,
                "line_end": line_number,
                "offset_start": offset,
                "offset_end": offset + len(text),
                "text": text,
                "text_sha256": digest(text.encode()),
            })
        offset += len(raw)
    if source and not source.splitlines(keepends=True):
        raise AssertionError("nonempty source produced no lines")
    return entries


def build_evidence_catalog(item: Item) -> dict:
    """Freeze exact source line spans and annotation-derived elaborations."""
    annotation = item.annotation
    base = {
        "schema_version": 1,
        "catalog_version": CATALOG_VERSION,
        "item_id": item.item_id,
        "source_sha256": digest(item.intent.encode()),
        "annotation_sha256": json_digest(annotation),
        "offset_unit": "Python Unicode code-point index in the normalized source",
        "source": _line_entries(item.intent),
        "allowed_elaborations": [{
            "evidence_id": f"ELAB-{index:03d}",
            "provenance": "annotation_allowed_elaboration",
            "annotation_index": index - 1,
            "text": text,
            "text_sha256": digest(text.encode()),
        } for index, text in enumerate(annotation["allowed_elaborations"], 1)],
    }
    ids = [
        row["evidence_id"]
        for field in ("source", "allowed_elaborations")
        for row in base[field]
    ]
    if len(ids) != len(set(ids)):
        raise ValueError("evidence catalog ID collision")
    return {**base, "catalog_sha256": json_digest(base)}


def resolve_evidence_ids(catalog: dict, evidence_ids: object) -> list[dict]:
    """Resolve exact IDs without fuzzy matching, normalization, or fallback."""
    if not isinstance(evidence_ids, list):
        raise ValueError("evidence_ids must be a list")
    if any(not isinstance(value, str) for value in evidence_ids):
        raise ValueError("evidence IDs must be strings")
    if len(evidence_ids) != len(set(evidence_ids)):
        raise ValueError("duplicate evidence ID")
    rows = catalog["source"] + catalog["allowed_elaborations"]
    mapped = {row["evidence_id"]: row for row in rows}
    resolved = []
    for evidence_id in evidence_ids:
        if not evidence_id.startswith(("SRC-", "ELAB-")):
            raise ValueError(f"invalid evidence ID namespace: {evidence_id}")
        if evidence_id not in mapped:
            raise ValueError(f"unknown evidence ID: {evidence_id}")
        resolved.append(mapped[evidence_id])
    return resolved


def exact_source_provenance(source: str, text: str, *, binding_id: str) -> dict:
    """Resolve an approved exact quote locally, retaining all literal spans."""
    if not isinstance(text, str) or not text or text not in source:
        raise ValueError(f"approved source binding is not literal: {binding_id}")
    spans = []
    start = 0
    while True:
        offset = source.find(text, start)
        if offset < 0:
            break
        spans.append({
            "offset_start": offset,
            "offset_end": offset + len(text),
            "line_start": source.count("\n", 0, offset) + 1,
            "line_end": source.count("\n", 0, offset + len(text)) + 1,
        })
        start = offset + 1
    return {
        "provenance": "approved_requirement_original_source",
        "binding_id": binding_id,
        "text": text,
        "text_sha256": digest(text.encode()),
        "spans": spans,
    }


def immutable_anchor_provenance(unit: dict) -> dict:
    """Resolve the candidate anchor from the fixed inventory, not judge prose."""
    return {
        "provenance": "immutable_syntax_inventory",
        "commitment_id": unit["commitment_id"],
        "text": unit["anchor"],
        "text_sha256": unit["anchor_sha256"],
        "context": unit["context"],
    }
