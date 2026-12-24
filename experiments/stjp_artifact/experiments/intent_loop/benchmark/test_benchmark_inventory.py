"""Offline source and inventory checks; no models, writes, or approval changes."""
from __future__ import annotations

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import yaml

from experiments.intent_loop.benchmark.dataset import load_dataset, witness_scope
from experiments.intent_loop.benchmark.inventory import (
    BASELINE, CURATED, INVENTORY, OUTPUT, ROOT, approved_blocks, validate,
)


def test_complete_original_inventory():
    paths = list((ROOT / "experiments" / "cases").glob("*/case.yaml"))
    paths += list((ROOT / "experiments" / "cases" / "skills_safety").glob("*/case.yaml"))
    items = load_dataset(OUTPUT, ROOT, allow_draft=True)
    assert len(paths) == len(items) == 38
    assert {p.parent.name for p in paths} == {i.item_id for i in items}
    for item in items:
        assert item.split == "calibration"
        if item.item_id in CURATED:
            row = item.annotation
            assert row["approval"] == {"status": "draft", "reviewer": ""}
            assert row["source"]["format"] == "yaml_intent"
            path = ROOT / row["source"]["path"]
            expected = yaml.safe_load(path.read_bytes().decode("utf-8-sig"))["intent"]
            assert item.intent == expected.replace("\r\n", "\n")
            assert all(r["source_quote"] in item.intent for r in row["requirements"])


def test_preserved_approved_bytes():
    baseline_raw = BASELINE.read_bytes()
    blocks = approved_blocks(baseline_raw)
    assert len(blocks) == 4
    assert approved_blocks(OUTPUT.read_bytes())[:4] == blocks
    original = json.loads(baseline_raw)["items"]
    expanded = json.loads(OUTPUT.read_bytes())["items"]
    assert original == expanded[:4]
    assert all(row["approval"]["status"] == "approved" for row in original)


def test_external_witness_boundary():
    for item in load_dataset(OUTPUT, ROOT, allow_draft=True):
        row = item.annotation
        by_id = {r["rid"]: r for r in row["requirements"]}
        for witness in row["witnesses"]:
            scope = witness_scope(witness, row["requirements"])
            if scope == "external":
                assert all(by_id[rid]["scope"] == "external"
                           for rid in witness["requirement_ids"])
            if item.item_id in CURATED and scope == "protocol":
                assert all(by_id[rid]["scope"] == "protocol"
                           for rid in witness["requirement_ids"])


def test_inventory_and_fail_closed():
    summary = validate()
    assert summary["case_count"] == 38
    assert summary["approved_count"] == 4
    assert summary["draft_count"] == 34
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    assert inventory["training_pack_used"] is False
    assert inventory["campaign_request"]["executed"] is False
    assert inventory["campaign_request"]["provisional_run_authorized"] is True
    assert inventory["campaign_request"]["fixture"] is True
    assert inventory["campaign_request"]["empirical_claim_allowed"] is False
    for row in inventory["items"]:
        assert row["review_ready"] is True
        assert row["provisional_run_authorized"] is True
        assert row["empirical_claim_allowed"] is False
        assert row["campaign_approved"] != row["draft"]
        assert row["requirement_count"] == (
            row["protocol_requirement_count"] + row["external_requirement_count"])
    try:
        load_dataset(OUTPUT, ROOT)
    except ValueError as error:
        assert "human annotation approval required" in str(error)
    else:
        raise AssertionError("Default loader must refuse the new unapproved annotations")


if __name__ == "__main__":
    test_complete_original_inventory()
    test_preserved_approved_bytes()
    test_external_witness_boundary()
    test_inventory_and_fail_closed()
    print("ALL PASS (4 inventory checks; 38 source-bound cases)")
