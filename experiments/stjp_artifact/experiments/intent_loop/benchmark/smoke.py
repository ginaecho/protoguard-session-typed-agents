"""Synthetic harness demonstration, not measured translation performance."""
from __future__ import annotations

import json
from pathlib import Path

from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest
from experiments.intent_loop.benchmark.runner import Request, Response, Validation, run

SOURCE = "Buyer must receive goods before releasing final payment to Seller."
BAD = """module Demo;
global protocol Demo(role Buyer, role Seller) {
    Pay() from Buyer to Seller;
    Goods() from Seller to Buyer;
}
"""
GOOD = """module Demo;
global protocol Demo(role Buyer, role Seller) {
    Goods() from Seller to Buyer;
    Pay() from Buyer to Seller;
}
"""


def synthetic_item() -> Item:
    annotation = {
        "item_id": "synthetic_order", "family": "synthetic", "split": "calibration",
        "approval": {"status": "draft", "reviewer": None},
        "source": {"path": "(inline synthetic fixture)",
                   "sha256": digest(SOURCE.encode())},
        "requirements": [{"rid": "ORDER", "kind": "ordering", "priority": "must",
                          "scope": "protocol", "text": SOURCE,
                          "source_quote": SOURCE}],
        "allowed_elaborations": ["Nonrestrictive acknowledgments"],
        "annotation_notes": ["Synthetic plumbing fixture, not a benchmark case"],
        "witnesses": [
            {"wid": "goods_then_pay", "expectation": "allow",
             "requirement_ids": ["ORDER"], "description": "Goods then payment"},
            {"wid": "pay_then_goods", "expectation": "reject",
             "requirement_ids": ["ORDER"], "description": "Payment before goods"}],
    }
    return Item("synthetic_order", "synthetic", "calibration", SOURCE,
                json.dumps(annotation))


def generate(request: Request) -> Response:
    if request.stage.endswith("_feedback"):
        return Response("Check goods precede payment.", tokens_in=0, tokens_out=0, usd=0)
    text = GOOD if request.stage == "faithfulness_repair" else BAD
    return Response(text, tokens_in=0, tokens_out=0, usd=0)


def validate(candidate: str, require_guards: bool) -> Validation:
    if candidate not in {BAD, GOOD}:
        raise ValueError("Synthetic validator only recognizes its two fixture texts")
    return Validation(True, True, "Fixture validity flag; NOT a compiler execution")


def judge(item: Item, candidate: str) -> dict:
    if candidate not in {BAD, GOOD}:
        raise ValueError("Synthetic judge only recognizes its two fixture texts")
    good = candidate == GOOD
    return {
        "item_id": item.item_id, "annotation_sha256": json_digest(item.annotation),
        "candidate_sha256": digest(candidate.encode()), "judge": "synthetic-oracle-v1",
        "coverage": [{"rid": "ORDER", "verdict": "yes" if good else "no",
                      "evidence": "Exact fixture sequence compared"}],
        "witnesses": [{"wid": w["wid"], "verdict": "pass" if good else "fail",
                       "evidence": "Exact fixture sequence compared"}
                      for w in item.annotation["witnesses"]],
        "contradictions": [] if good else ["Final payment precedes goods"],
        "ungrounded_additions": [], "overconstraints": [],
        "usage": {"tokens_in": 0, "tokens_out": 0, "usd": 0},
    }


def run_smoke(out: Path, *, revisions: int = 2, trials: int = 1) -> dict:
    return run((synthetic_item(),), generate=generate, judge=judge,
               validate=validate, out=out, fixture=True, revisions=revisions, trials=trials,
               generator_id="synthetic-script-v1", judge_id="synthetic-oracle-v1",
               validator_id="synthetic-flags-v1",
               frozen_config={"purpose": "harness regression only"})
