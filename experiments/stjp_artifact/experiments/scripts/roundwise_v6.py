"""Set-aware semantic evaluation for permutation-complete protocol choices."""
from __future__ import annotations

import json
from pathlib import Path

from experiments.intent_loop.benchmark.campaign import read_json, write_json
from experiments.intent_loop.benchmark.dataset import (
    Item, digest, json_digest,
)
from experiments.scripts.order_set_metric import (
    ORDER_SET_INVENTORY_VERSION,
    ORDER_SET_METRIC_VERSION,
    extract_order_set_commitments,
)
from experiments.intent_loop.benchmark.roundwise_metric import (
    INVENTORY_VERSION,
    METRIC_VERSION,
)
from experiments.intent_loop.llm import ChatLLM, Meter
from experiments.scripts.roundwise_v5 import (
    AGGREGATE_SCHEMA_VERSION as V5_AGGREGATE_SCHEMA_VERSION,
    CAPACITY_POLICY_VERSION,
    PRECISION_SCHEMA_VERSION as V5_PRECISION_SCHEMA_VERSION,
    PRECISION_SYSTEM,
    PROMPT_VERSION as V5_PROMPT_VERSION,
    RECALL_SCHEMA_VERSION as V5_RECALL_SCHEMA_VERSION,
    RECALL_SYSTEM,
    _capacity,
    _provider_record,
    _provider_reports_filtering,
    _usage_delta,
    _validate_completed_provider_record,
    _validate_response_for_request,
    aggregate_v5_judgment,
    build_v5_evaluation_plan,
    v5_execution_contract,
)


EVALUATOR_VERSION = "roundwise-source-id-order-set-judge-v6"
RECALL_SCHEMA_VERSION = "roundwise-source-id-recall-witness-schema-v1"
PRECISION_SCHEMA_VERSION = "roundwise-source-id-order-set-batch-schema-v1"
AGGREGATE_SCHEMA_VERSION = "roundwise-source-id-order-set-aggregate-schema-v1"
PARTITION_VERSION = "ordered-order-set-inventory-24-v1"
PROMPT_VERSION = "source-id-order-set-prompt-v1"
BINDINGS_VERSION = "order-set-bindings-v1"

V6_RECALL_SYSTEM = RECALL_SYSTEM.replace(
    METRIC_VERSION, ORDER_SET_METRIC_VERSION)
V6_PRECISION_SYSTEM = PRECISION_SYSTEM.replace(
    METRIC_VERSION, ORDER_SET_METRIC_VERSION) + """

An `order_set` unit is a deterministic normalization of one complete choice.
Its `events` and `observed_orders` describe the allowed trace set. Assess that
complete set as one commitment. Do not treat one member order as the only
allowed order. The normalizer emits `complete: true` only after proving that
all factorial permutations occur, every branch contains the same event set,
and all branches have the same continuation."""


def load_order_set_bindings(path: Path, item: Item) -> list[dict]:
    source = json.loads(path.read_text(encoding="utf-8"))
    if (
            source.get("schema_version") != 1
            or source.get("version") != BINDINGS_VERSION
            or not isinstance(source.get("items"), dict)):
        raise ValueError("unsupported order-set bindings file")
    bindings = source["items"].get(item.item_id)
    if not isinstance(bindings, list) or not bindings:
        raise ValueError(f"no order-set bindings for {item.item_id}")
    requirements = {
        row["rid"]: row for row in item.annotation["requirements"]
        if row["scope"] == "protocol"
    }
    for binding in bindings:
        requirement = requirements.get(binding.get("requirement_id"))
        if requirement is None or requirement.get("kind") != "ordering":
            raise ValueError(
                "order-set binding must target a protocol ordering requirement")
    return bindings


def extract_v6_commitments(
        candidate: str, bindings: list[dict]) -> dict:
    return extract_order_set_commitments(candidate, bindings)


def _shadow_inventory(inventory: dict) -> dict:
    return {
        **inventory,
        "inventory_version": INVENTORY_VERSION,
        "metric_version": METRIC_VERSION,
    }


def _shadow_plan(item: Item, candidate: str, inventory: dict) -> dict:
    return build_v5_evaluation_plan(
        item, candidate, _shadow_inventory(inventory))


def build_v6_evaluation_plan(
        item: Item, candidate: str, inventory: dict) -> dict:
    if inventory.get("inventory_version") != ORDER_SET_INVENTORY_VERSION:
        raise ValueError("v6 requires the order-set inventory")
    plan = _shadow_plan(item, candidate, inventory)
    old_assignment_sha = plan["assignment_manifest_sha256"]
    inventory_sha = json_digest(inventory)
    assignment = {
        **plan["assignment_manifest"],
        "partition_version": PARTITION_VERSION,
        "inventory_sha256": inventory_sha,
    }
    assignment_sha = json_digest(assignment)

    for request in plan["requests"]:
        if request["kind"] == "recall_witness":
            request["schema_version"] = RECALL_SCHEMA_VERSION
            request["system"] = V6_RECALL_SYSTEM
        else:
            request["schema_version"] = PRECISION_SCHEMA_VERSION
            request["system"] = V6_PRECISION_SYSTEM
            request["user"] = request["user"].replace(
                old_assignment_sha, assignment_sha)
        request["system_sha256"] = digest(request["system"].encode())
        request["user_sha256"] = digest(request["user"].encode())
        capacity = request["capacity"]
        request["capacity"] = _capacity(
            request["system"],
            request["user"],
            capacity["estimated_visible_output_tokens"],
            capacity["max_input_tokens"],
            capacity["max_completion_tokens"],
            capacity["operational_combined_context_budget_tokens"],
        )
        if not request["capacity"]["within_limits"]:
            raise ValueError(
                f"v6 request capacity exceeded: {request['request_id']}")

    plan.update({
        "evaluator_version": EVALUATOR_VERSION,
        "aggregate_schema_version": AGGREGATE_SCHEMA_VERSION,
        "recall_schema_version": RECALL_SCHEMA_VERSION,
        "precision_schema_version": PRECISION_SCHEMA_VERSION,
        "partition_version": PARTITION_VERSION,
        "prompt_version": PROMPT_VERSION,
        "metric_version": ORDER_SET_METRIC_VERSION,
        "inventory_version": ORDER_SET_INVENTORY_VERSION,
        "inventory_sha256": inventory_sha,
        "assignment_manifest": assignment,
        "assignment_manifest_sha256": assignment_sha,
    })
    plan["plan_sha256"] = json_digest({
        key: value for key, value in plan.items() if key != "plan_sha256"
    })
    return plan


def validate_v6_evaluation_plan(
        item: Item, candidate: str, inventory: dict, plan: dict) -> None:
    if plan != build_v6_evaluation_plan(item, candidate, inventory):
        raise ValueError("v6 evaluation plan drift")


def aggregate_v6_judgment(
        item: Item, candidate: str, inventory: dict, plan: dict,
        recall_response: dict, precision_responses: list[dict], *,
        judge_id: str) -> dict:
    validate_v6_evaluation_plan(item, candidate, inventory, plan)
    shadow_inventory = _shadow_inventory(inventory)
    shadow_plan = _shadow_plan(item, candidate, inventory)
    aggregate = aggregate_v5_judgment(
        item,
        candidate,
        shadow_inventory,
        shadow_plan,
        recall_response,
        precision_responses,
        judge_id=judge_id,
    )
    score = aggregate["score"]
    score.update({
        "inventory_sha256": json_digest(inventory),
        "metric_version": ORDER_SET_METRIC_VERSION,
        "evaluator_version": EVALUATOR_VERSION,
        "judge_schema_version": AGGREGATE_SCHEMA_VERSION,
    })
    combined = aggregate["combined_judgment"]
    combined.update({
        "inventory_sha256": json_digest(inventory),
        "metric_version": ORDER_SET_METRIC_VERSION,
        "evaluator_version": EVALUATOR_VERSION,
        "judge_schema_version": AGGREGATE_SCHEMA_VERSION,
    })
    aggregate.update({
        "evaluator_version": EVALUATOR_VERSION,
        "aggregate_schema_version": AGGREGATE_SCHEMA_VERSION,
        "plan_sha256": plan["plan_sha256"],
        "assignment_manifest_sha256": plan[
            "assignment_manifest_sha256"],
    })
    return aggregate


def evaluate_v6_candidate(
        item: Item, candidate: str, inventory: dict, plan: dict,
        llm: ChatLLM, meter: Meter, *, judge_id: str, cache_root: Path,
        transport: dict, require_provider_metadata: bool = True) -> dict:
    validate_v6_evaluation_plan(item, candidate, inventory, plan)
    if transport != v5_execution_contract():
        raise ValueError("v6 requires the frozen v5 Azure transport")
    complete_record = getattr(llm, "complete_record", None)
    if require_provider_metadata and not callable(complete_record):
        raise ValueError(
            "v6 live evaluation requires provider completion metadata")

    cache_root.mkdir(parents=True, exist_ok=True)
    parsed_responses = []
    record_paths = []
    for request in plan["requests"]:
        key = {
            "evaluator_version": EVALUATOR_VERSION,
            "recall_schema_version": RECALL_SCHEMA_VERSION,
            "precision_schema_version": PRECISION_SCHEMA_VERSION,
            "aggregate_schema_version": AGGREGATE_SCHEMA_VERSION,
            "partition_version": PARTITION_VERSION,
            "prompt_version": PROMPT_VERSION,
            "capacity_policy_version": CAPACITY_POLICY_VERSION,
            "execution_contract": v5_execution_contract(),
            "execution_contract_sha256": json_digest(
                v5_execution_contract()),
            "metric_version": ORDER_SET_METRIC_VERSION,
            "inventory_version": ORDER_SET_INVENTORY_VERSION,
            "judge_id": judge_id,
            "item_id": item.item_id,
            "candidate_sha256": plan["candidate_sha256"],
            "inventory_sha256": plan["inventory_sha256"],
            "annotation_sha256": plan["annotation_sha256"],
            "source_sha256": plan["source_sha256"],
            "source_catalog_sha256": plan["source_catalog_sha256"],
            "assignment_manifest_sha256":
                plan["assignment_manifest_sha256"],
            "plan_sha256": plan["plan_sha256"],
            "request_id": request["request_id"],
            "system_sha256": request["system_sha256"],
            "user_sha256": request["user_sha256"],
            "capacity": request["capacity"],
            "transport": transport,
        }
        path = cache_root / f"{json_digest(key)}.json"
        if path.exists():
            record = read_json(path)
            if record.get("key") != key or record.get("request") != request:
                raise RuntimeError(f"v6 cache identity mismatch: {path.name}")
            if record.get("status") != "complete":
                raise RuntimeError(
                    f"cached v6 failure is final; no reroll: {path.name}")
            _validate_completed_provider_record(record.get("provider", {}))
            parsed = record.get("parsed_response")
            _validate_response_for_request(item, plan, request, parsed)
            parsed_responses.append(parsed)
            record_paths.append(str(path))
            continue

        before = (meter.tokens_in, meter.tokens_out, meter.measured_calls)
        raw_reply = ""
        provider = _provider_record(None)
        prior_completion = getattr(llm, "last_completion_record", None)
        try:
            if callable(complete_record):
                completion = complete_record(
                    request["system"], request["user"],
                    stage=f"roundwise_v6_{request['kind']}")
                if not isinstance(completion, dict):
                    raise TypeError("complete_record must return an object")
                raw_reply = completion.get("text")
                if not isinstance(raw_reply, str):
                    raise TypeError("completion text must be a string")
                provider = _provider_record(completion)
            else:
                raw_reply = llm.complete(
                    request["system"], request["user"],
                    stage=f"roundwise_v6_{request['kind']}")
            if provider["metadata_available"]:
                _validate_completed_provider_record(provider)
                if _provider_reports_filtering(provider):
                    raise RuntimeError(
                        "provider response reports content filtering")
                if provider["finish_reason"] != "stop":
                    raise RuntimeError(
                        "provider completion is incomplete: "
                        f"finish_reason={provider['finish_reason']!r}")
            parsed = json.loads(raw_reply)
            if not isinstance(parsed, dict):
                raise ValueError("v6 response must be one JSON object")
            _validate_response_for_request(item, plan, request, parsed)
        except Exception as exc:
            latest = getattr(llm, "last_completion_record", None)
            if latest is not None and latest is not prior_completion:
                provider = _provider_record(latest)
                if isinstance(latest.get("text"), str):
                    raw_reply = latest["text"]
            record = {
                "schema_version": 1,
                "status": "failed",
                "key": key,
                "request": request,
                "raw_reply": raw_reply,
                "parsed_response": None,
                "provider": provider,
                "usage": _usage_delta(meter, before),
                "error": f"{type(exc).__name__}: {exc}",
                "retry_policy":
                    "failure is final; do not repair, reroll, or impute",
            }
            write_json(path, record)
            raise RuntimeError(
                f"v6 evaluation stopped at {request['request_id']}: "
                f"{record['error']}") from exc

        record = {
            "schema_version": 1,
            "status": "complete",
            "key": key,
            "request": request,
            "raw_reply": raw_reply,
            "parsed_response": parsed,
            "provider": provider,
            "usage": _usage_delta(meter, before),
            "error": None,
            "retry_policy": "completed response is immutable",
        }
        write_json(path, record)
        parsed_responses.append(parsed)
        record_paths.append(str(path))

    aggregate = aggregate_v6_judgment(
        item,
        candidate,
        inventory,
        plan,
        parsed_responses[0],
        parsed_responses[1:],
        judge_id=judge_id,
    )
    return {
        "schema_version": 1,
        "status": "complete",
        "candidate_sha256": plan["candidate_sha256"],
        "plan_sha256": plan["plan_sha256"],
        "response_records": record_paths,
        "aggregate": aggregate,
    }
