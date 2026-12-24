"""Offline tests for permutation-complete order-set evaluation."""
from __future__ import annotations

from itertools import permutations
from pathlib import Path

import pytest

from experiments.intent_loop.benchmark.dataset import digest, load_dataset
from experiments.scripts.order_set_metric import (
    ORDER_SET_INVENTORY_VERSION,
    ORDER_SET_METRIC_VERSION,
    extract_order_set_commitments,
)
from experiments.intent_loop.benchmark.roundwise_metric import (
    InventoryError,
    extract_commitments,
)
from experiments.intent_loop.benchmark.smoke import synthetic_item
from experiments.scripts.roundwise_v6 import (
    EVALUATOR_VERSION,
    aggregate_v6_judgment,
    build_v6_evaluation_plan,
    load_order_set_bindings,
)


ROOT = Path(__file__).resolve().parents[3]
EVENTS = (
    ("ReviewerA", "VerdictA"),
    ("ReviewerB", "VerdictB"),
    ("ReviewerC", "VerdictC"),
)

BINDING = {
    "binding_id": "R-ORDER-review-verdict-orders",
    "requirement_id": "R-ORDER",
    "selector": "Merger",
    "discriminator_receiver": "Author",
    "events": [
        {
            "sender": role,
            "receiver": "Merger",
            "label": label,
            "payload": "String",
        }
        for role, label in EVENTS
    ],
}


def candidate_for(
        orders: list[tuple[tuple[str, str], ...]], *,
        changed_tail: bool = False) -> str:
    branches = []
    for index, order in enumerate(orders):
        tail = "DifferentDone" if changed_tail and index == 0 else "Done"
        body = [f"Order{index}(String) from Merger to Author;"]
        body.extend(
            f"{label}(String) from {role} to Merger;"
            for role, label in order
        )
        body.append(f"{tail}(String) from Merger to Author;")
        branches.append("\n".join(f"        {line}" for line in body))
    choice = "\n    } or {\n".join(branches)
    return f"""global protocol Orders(
    role ReviewerA, role ReviewerB, role ReviewerC,
    role Merger, role Author) {{
    choice at Merger {{
{choice}
    }}
}}"""


def test_order_set_inventory_collapses_complete_permutation_choice():
    candidate = candidate_for(list(permutations(EVENTS)))
    v3 = extract_commitments(candidate)
    v4 = extract_order_set_commitments(candidate, [BINDING])

    assert v4["inventory_version"] == ORDER_SET_INVENTORY_VERSION
    assert v4["metric_version"] == ORDER_SET_METRIC_VERSION
    assert v4["unit_count"] < v3["unit_count"]
    order_sets = [
        row for row in v4["units"] if row["category"] == "order_set"
    ]
    assert len(order_sets) == 1
    assert order_sets[0]["details"]["complete"] is True
    assert order_sets[0]["details"]["required_order_count"] == 6
    event_keys = set(order_sets[0]["details"]["events"])
    assert not any(
        row["category"] == "control_dependency"
        and row["details"]["before"] in event_keys
        and row["details"]["after"] in event_keys
        for row in v4["units"]
    )


def test_order_set_inventory_rejects_missing_permutation():
    candidate = candidate_for(list(permutations(EVENTS))[:-1])
    with pytest.raises(InventoryError, match="matched 0 choices"):
        extract_order_set_commitments(candidate, [BINDING])


def test_order_set_inventory_rejects_duplicate_permutation():
    orders = list(permutations(EVENTS))
    orders[-1] = orders[0]
    candidate = candidate_for(orders)
    with pytest.raises(InventoryError, match="matched 0 choices"):
        extract_order_set_commitments(candidate, [BINDING])


def test_order_set_inventory_rejects_different_branch_behavior():
    candidate = candidate_for(
        list(permutations(EVENTS)), changed_tail=True)
    with pytest.raises(InventoryError, match="matched 0 choices"):
        extract_order_set_commitments(candidate, [BINDING])


def test_v6_plan_binds_order_set_versions_and_prompt():
    candidate = candidate_for(list(permutations(EVENTS)))
    inventory = extract_order_set_commitments(candidate, [BINDING])
    plan = build_v6_evaluation_plan(
        synthetic_item(), candidate, inventory)

    assert plan["evaluator_version"] == EVALUATOR_VERSION
    assert plan["inventory_version"] == ORDER_SET_INVENTORY_VERSION
    assert plan["metric_version"] == ORDER_SET_METRIC_VERSION
    precision = next(
        row for row in plan["requests"] if row["kind"] == "precision")
    assert "allowed trace set" in precision["system"]


def test_v6_aggregation_scores_one_complete_order_set_unit():
    item = synthetic_item()
    candidate = candidate_for(list(permutations(EVENTS)))
    inventory = extract_order_set_commitments(candidate, [BINDING])
    plan = build_v6_evaluation_plan(item, candidate, inventory)
    source_id = "SRC-L0001"
    recall = {
        "recall": [{
            "rid": row["rid"],
            "verdict": "yes",
            "explanation": "implemented",
        } for row in item.annotation["requirements"]
            if row["scope"] == "protocol"],
        "witnesses": [{
            "wid": row["wid"],
            "verdict": "pass",
            "evidence_ids": [source_id],
            "explanation": "represented",
        } for row in item.annotation["witnesses"]],
        "contradictions": [],
    }
    precision = [{
        "batch_id": batch["batch_id"],
        "precision": [{
            "local_id": local_id,
            "grounding": "yes",
            "compatibility": "yes",
            "evidence_ids": [source_id],
            "explanation": "grounded and compatible",
        } for local_id in batch["local_id_map"]],
        "contradictions": [],
        "ungrounded_additions": [],
        "overconstraints": [],
    } for batch in plan["precision_batches"]]

    result = aggregate_v6_judgment(
        item, candidate, inventory, plan, recall, precision,
        judge_id="fixture-v6")

    assert result["score"]["semantic_f1"] == 100.0
    assert result["score"]["precision_denominator"] == inventory["unit_count"]
    assert result["score"]["metric_version"] == ORDER_SET_METRIC_VERSION


def test_reported_sdlc_candidate_has_one_complete_24_order_set():
    item = next(
        row for row in load_dataset(
            ROOT / "experiments" / "intent_loop" / "benchmark" /
            "annotations.json",
            ROOT,
        )
        if row.item_id == "sdlc_release_gate_concurrent_withhold_v3"
    )
    candidate = (
        ROOT / "paper-writing" / "intent-scribble-faithfulness" /
        "sdlc_order_set_v6_candidate.scr"
    ).read_text(encoding="utf-8")
    bindings = load_order_set_bindings(
        ROOT / "experiments" / "scripts" / "order_set_bindings.json",
        item,
    )

    inventory = extract_order_set_commitments(candidate, bindings)

    assert digest(candidate.encode()) == (
        "2bce911afa51d40a048013c35b28f2c7b43595db2d7fd4978cdade827f8c6029"
    )
    assert inventory["unit_count"] == 240
    assert len(inventory["order_sets"]) == 1
    assert inventory["order_sets"][0]["required_order_count"] == 24
