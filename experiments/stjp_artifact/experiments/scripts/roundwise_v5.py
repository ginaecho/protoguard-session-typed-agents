"""Bounded, source-ID semantic evaluation over frozen roundwise candidates.

Version 5 changes only evaluator transport: recall/witnesses are assessed once
and the immutable v3 precision inventory is partitioned into bounded batches.
The inventory and semantic-F1 arithmetic remain unchanged.

This evaluator-only script intentionally lives outside the legacy campaign's
hashed source tree. Its own frozen artifacts bind this file explicitly, while
all v4 continuation fingerprints remain byte-compatible and fail-closed.
"""
from __future__ import annotations

import argparse
import json
import math
from html import escape
from pathlib import Path
from pathlib import PureWindowsPath
from types import SimpleNamespace
from typing import Any

from experiments.intent_loop.benchmark.dataset import (
    Item, digest, json_digest, load_dataset, witness_scope,
)
from experiments.intent_loop.benchmark.evidence_catalog import (
    CATALOG_VERSION, build_evidence_catalog,
)
from experiments.intent_loop.benchmark.roundwise_metric import (
    INVENTORY_VERSION, METRIC_VERSION, SOURCE_ID_EVALUATOR_VERSION,
    SOURCE_ID_SCHEMA_VERSION, extract_commitments, score_judgment_v4,
    InventoryError,
)
from experiments.intent_loop.benchmark.campaign import read_json, write_json
from experiments.intent_loop.benchmark.roundwise_recovery import file_manifest
from experiments.intent_loop.llm import ApiChat, ChatLLM, EmptyReplyError, Meter


EVALUATOR_VERSION = "roundwise-source-id-batched-judge-v5"
RECALL_SCHEMA_VERSION = "roundwise-source-id-recall-witness-schema-v1"
PRECISION_SCHEMA_VERSION = "roundwise-source-id-precision-batch-schema-v1"
AGGREGATE_SCHEMA_VERSION = "roundwise-source-id-batched-aggregate-schema-v1"
PARTITION_VERSION = "ordered-inventory-24-v1"
PROMPT_VERSION = "source-id-batched-prompt-v1"
CAPACITY_POLICY_VERSION = "tiktoken-o200k-full-cap-combined-context-v2"
EXECUTION_CONTRACT_VERSION = "azure-chat-single-create-v1"

PRECISION_BATCH_SIZE = 24
MAX_INPUT_TOKENS = 100_000
MAX_COMPLETION_TOKENS = 16_384
FROZEN_ENDPOINT = "https://your-resource.openai.azure.com/"
FROZEN_JUDGE_MODEL = "gpt-5.6-sol"
FROZEN_API_VERSION = "2024-12-01-preview"
FROZEN_MAX_COMPLETION_TOKENS = MAX_COMPLETION_TOKENS
FROZEN_TOKEN_PARAMETER = "max_completion_tokens"
FROZEN_SDK_MAX_RETRIES = 0
OPERATIONAL_COMBINED_CONTEXT_BUDGET_TOKENS = 100_000
REASONING_RESERVE_TOKENS = 8_192
RECALL_OUTPUT_BASE_TOKENS = 768
RECALL_OUTPUT_TOKENS_PER_ROW = 220
PRECISION_OUTPUT_BASE_TOKENS = 768
PRECISION_OUTPUT_TOKENS_PER_UNIT = 280


def v5_execution_contract() -> dict:
    """Return the immutable, offline-reviewed live evaluator contract."""
    return {
        "contract_version": EXECUTION_CONTRACT_VERSION,
        "provider": "azure",
        "endpoint": FROZEN_ENDPOINT,
        "model": FROZEN_JUDGE_MODEL,
        "api_version": FROZEN_API_VERSION,
        "max_completion_tokens": FROZEN_MAX_COMPLETION_TOKENS,
        "token_parameter": FROZEN_TOKEN_PARAMETER,
        "sdk_max_retries": FROZEN_SDK_MAX_RETRIES,
        "logical_requests_per_plan_request": 1,
        "client_create_invocations_per_logical_request": 1,
        "operational_combined_context_budget_tokens":
            OPERATIONAL_COMBINED_CONTEXT_BUDGET_TOKENS,
        "context_budget_basis": (
            "conservative offline operational assumption; not a remotely "
            "verified deployment capability or provider context-window claim"
        ),
        "verified_deployment_context_limit_tokens": None,
        "sampling": {
            "temperature": "provider default (not sent)",
            "top_p": "provider default (not sent)",
            "seed": "not sent",
            "reasoning_effort": "provider default (not sent)",
        },
        "auth": "azure_ad_or_configured_key_not_persisted",
    }


def validate_v5_execution_contract(actual: dict, expected: dict) -> None:
    """Require byte-semantic equality with the externally frozen contract."""
    if not isinstance(actual, dict) or not isinstance(expected, dict):
        raise ValueError("v5 execution contract must be an object")
    if expected != v5_execution_contract() or actual != expected:
        raise ValueError("v5 execution contract mismatch")


RECALL_SYSTEM = f"""You are an independent protocol evidence judge.
You are blind to experimental arm and round. Assess only the original task,
approved annotation, source evidence catalog, and complete candidate supplied.
Use frozen metric {METRIC_VERSION}: yes=1, partial=0.5, no=0; unknown makes the
component unavailable. Partial means partly implemented, never uncertainty.
Assess every supplied protocol requirement exactly once. Assess witnesses only
for protocol expressiveness; external witnesses must be not_assessed with no
evidence. Do not judge externally unverifiable real-world truth.
Requirement contradiction findings may cite only a requirement whose recall
verdict is no or partial. Return one JSON object and no markdown:
{{"recall":[{{"rid":"...","verdict":"yes|partial|no|unknown",
"explanation":"..."}}],
"witnesses":[{{"wid":"...","verdict":"pass|fail|unknown|not_assessed",
"evidence_ids":["SRC-L0001|ELAB-001"],"explanation":"..."}}],
"contradictions":[{{"evidence_id":"requirement_id","explanation":"..."}}]}}
No other keys. IDs must exactly match those supplied."""


PRECISION_SYSTEM = f"""You are an independent protocol evidence judge.
You are blind to experimental arm and round. The complete candidate and source
context are supplied, but you assess ONLY the assigned immutable syntax units.
Return exactly one row for every short local_id, no more and no fewer. Never
add, remove, merge, split, rename, or deduplicate units.
Use frozen metric {METRIC_VERSION}: yes=1, partial=0.5, no=0; unknown makes the
whole candidate score unavailable. Grounding asks whether the unit follows
from the original source or an explicit ELAB entry. Compatibility asks whether
it avoids contradiction or unjustified overconstraint. Harmless implementation
notifications and order choices where intent leaves order unspecified are not
automatically false. Explicit order, concurrency, order-independence, branches,
authorizations, values, and participant-local causal context remain binding.
PARTICIPANT_LOCAL_BEFORE means interactions sharing the named participant(s)
are ordered in those participants' local actions; it does not order disjoint
asynchronous sends. Grounding yes or partial requires supplied SRC/ELAB IDs.
Faults must cite local IDs consistent with no/partial rows.
Return one JSON object and no markdown:
{{"batch_id":"...","precision":[{{"local_id":"P0001",
"grounding":"yes|partial|no|unknown",
"compatibility":"yes|partial|no|unknown",
"evidence_ids":["SRC-L0001|ELAB-001"],"explanation":"..."}}],
"contradictions":[{{"local_id":"P0001","explanation":"..."}}],
"ungrounded_additions":[{{"local_id":"P0001","explanation":"..."}}],
"overconstraints":[{{"local_id":"P0001","explanation":"..."}}]}}
No other keys."""


class V5ApiChat(ApiChat):
    """Metadata-preserving one-shot evaluator adapter.

    Generation continues to use ``ApiChat`` unchanged. V5 evaluation makes one
    bounded provider request and preserves an empty/incomplete response as a
    terminal failed record rather than silently buying a larger retry.
    """

    @staticmethod
    def _jsonable(value):
        if value is None:
            return None
        dump = getattr(value, "model_dump", None)
        if callable(dump):
            return dump(mode="json")
        if isinstance(value, list):
            return [V5ApiChat._jsonable(member) for member in value]
        if isinstance(value, dict):
            return {
                key: V5ApiChat._jsonable(member)
                for key, member in value.items()
            }
        if isinstance(value, (str, int, float, bool)):
            return value
        if hasattr(value, "__dict__"):
            return {
                key: V5ApiChat._jsonable(member)
                for key, member in vars(value).items()
                if not key.startswith("_")
            }
        return None

    @staticmethod
    def _build(settings):
        if settings.provider != "azure":
            raise ValueError("v5 execution contract requires Azure transport")
        from openai import AzureOpenAI
        kwargs = {
            "azure_endpoint": settings.endpoint,
            "api_version": settings.api_version,
            "max_retries": FROZEN_SDK_MAX_RETRIES,
        }
        if settings.api_key:
            kwargs["api_key"] = settings.api_key
        else:
            from stjp_core.foundry.az_credential import make_token_provider
            kwargs["azure_ad_token_provider"] = make_token_provider(
                "https://cognitiveservices.azure.com/.default")
        return AzureOpenAI(**kwargs)

    def _create(self, messages: list[dict], max_tokens: int):
        """Make exactly one SDK create invocation with one frozen token field."""
        return self._client.chat.completions.create(
            model=self.settings.model,
            messages=messages,
            max_completion_tokens=max_tokens,
        )

    @classmethod
    def _exception_metadata(cls, exc: Exception) -> dict:
        response = getattr(exc, "response", None)
        status = getattr(exc, "status_code", None)
        if status is None and response is not None:
            status = getattr(response, "status_code", None)
        request_id = getattr(exc, "request_id", None)
        if request_id is None and response is not None:
            headers = getattr(response, "headers", None)
            if headers is not None:
                try:
                    request_id = headers.get("x-request-id")
                except Exception:
                    request_id = None
        body = getattr(exc, "body", None)
        if body is None and response is not None:
            response_json = getattr(response, "json", None)
            if callable(response_json):
                try:
                    body = response_json()
                except Exception:
                    body = None
        return {
            "exception_type": type(exc).__name__,
            "status_code": status,
            "request_id": request_id,
            "response_body": cls._jsonable(body),
            "headers_persisted": False,
            "unavailable_fields": [
                key for key, value in (
                    ("status_code", status),
                    ("request_id", request_id),
                    ("response_body", body),
                )
                if value is None
            ],
        }

    @staticmethod
    def _usage_from_body(body: Any):
        if not isinstance(body, dict):
            return None
        usage = body.get("usage")
        if not isinstance(usage, dict):
            return None
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        if prompt is None and completion is None:
            return None
        return SimpleNamespace(
            prompt_tokens=prompt or 0,
            completion_tokens=completion or 0,
        )

    def complete_record(self, system: str, user: str, *,
                        stage: str = "misc") -> dict:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        prompt_chars = len(system) + len(user)
        attempt = {
            "attempt_number": 1,
            "started": True,
            "completed": False,
            "token_parameter": FROZEN_TOKEN_PARAMETER,
            "max_completion_tokens": self.max_tokens,
            "finish_reason": None,
            "visible_reply": False,
        }
        record = {
            "text": "",
            "finish_reason": None,
            "content_filter_results": None,
            "prompt_filter_results": None,
            "completion_details": None,
            "attempts": [attempt],
            "provider_response": None,
            "provider_exception": None,
        }
        self.last_completion_record = record
        try:
            response = self._create(messages, self.max_tokens)
        except Exception as exc:
            exception = self._exception_metadata(exc)
            usage = self._usage_from_body(exception["response_body"])
            self.meter.add(
                stage, prompt_chars, 0, usage=usage,
                model=self.settings.model)
            record["provider_exception"] = exception
            record["provider_response"] = exception["response_body"]
            body = exception["response_body"]
            if isinstance(body, dict):
                record["content_filter_results"] = body.get(
                    "content_filter_results") or body.get("error")
                record["prompt_filter_results"] = body.get(
                    "prompt_filter_results")
            attempt["error_type"] = type(exc).__name__
            raise
        choice = response.choices[0]
        reply = choice.message.content or ""
        self.meter.add(
            stage, prompt_chars, len(reply),
            usage=getattr(response, "usage", None),
            model=self.settings.model)
        finish_reason = getattr(choice, "finish_reason", None)
        usage = getattr(response, "usage", None)
        attempt.update({
            "completed": True,
            "finish_reason": finish_reason,
            "visible_reply": bool(reply.strip()),
        })
        record.update({
            "text": reply,
            "finish_reason": finish_reason,
            "content_filter_results": self._jsonable(
                getattr(choice, "content_filter_results", None)),
            "prompt_filter_results": self._jsonable(
                getattr(response, "prompt_filter_results", None)),
            "completion_details": {
                "completion_tokens_details": self._jsonable(
                    getattr(usage, "completion_tokens_details", None)),
                "prompt_tokens_details": self._jsonable(
                    getattr(usage, "prompt_tokens_details", None)),
            } if usage is not None else None,
            "provider_response": self._jsonable(response),
        })
        if not reply.strip():
            raise EmptyReplyError(
                f"stage={stage}: {self.label} returned no visible text")
        return record


def create_v5_live_adapter(settings, meter: Meter, contract: dict) -> V5ApiChat:
    """Validate frozen transport identity before constructing the SDK client."""
    actual = {
        **v5_execution_contract(),
        "provider": settings.provider,
        "endpoint": settings.endpoint,
        "model": settings.model,
        "api_version": settings.api_version,
        "max_completion_tokens": settings.max_tokens,
    }
    validate_v5_execution_contract(actual, contract)
    return V5ApiChat(settings, meter=meter)


def _canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _token_count(system: str, user: str) -> tuple[int, dict]:
    """Count request tokens with installed tiktoken or a labeled fallback."""
    text = system + "\n" + user
    try:
        import tiktoken

        encoding = tiktoken.get_encoding("o200k_base")
        count = len(encoding.encode(text)) + 16
        return count, {
            "method": "tiktoken",
            "encoding": "o200k_base",
            "package_version": getattr(tiktoken, "__version__", "unavailable"),
            "message_overhead_tokens": 16,
            "conservative": True,
        }
    except (ImportError, KeyError):
        return math.ceil(len(text) / 3) + 32, {
            "method": "conservative_chars",
            "characters_per_token": 3,
            "message_overhead_tokens": 32,
            "package_version": None,
            "conservative": True,
        }


def _common_context(item: Item, candidate: str, catalog: dict) -> str:
    return (
        f"=== ORIGINAL TASK SPECIFICATION ===\n{item.intent}\n\n"
        "=== APPROVED ANNOTATION ===\n"
        f"{json.dumps(item.annotation, ensure_ascii=False, indent=2)}\n\n"
        "=== FIXED SOURCE / ALLOWED-ELABORATION CATALOG ===\n"
        f"{json.dumps(catalog, ensure_ascii=False, indent=2)}\n\n"
        f"=== COMPLETE CANDIDATE PROTOCOL ===\n{candidate}"
    )


def _capacity(system: str, user: str, visible_output_tokens: int,
              max_input_tokens: int, max_completion_tokens: int,
              operational_combined_context_budget_tokens: int) -> dict:
    input_tokens, method = _token_count(system, user)
    output_tokens = visible_output_tokens + REASONING_RESERVE_TOKENS
    result = {
        "policy_version": CAPACITY_POLICY_VERSION,
        "estimated_input_tokens": input_tokens,
        "estimated_output_tokens": output_tokens,
        "estimated_visible_output_tokens": visible_output_tokens,
        "reserved_reasoning_tokens": REASONING_RESERVE_TOKENS,
        "max_input_tokens": max_input_tokens,
        "max_completion_tokens": max_completion_tokens,
        "operational_combined_context_budget_tokens":
            operational_combined_context_budget_tokens,
        "combined_context_reserved_tokens":
            input_tokens + max_completion_tokens,
        "combined_context_uses_full_completion_cap": True,
        "context_budget_is_verified_provider_capability": False,
        "estimator": method,
    }
    result["within_limits"] = (
        input_tokens <= max_input_tokens
        and output_tokens <= max_completion_tokens
        and input_tokens + max_completion_tokens
        <= operational_combined_context_budget_tokens
    )
    return result


def _compact_unit(local_id: str, unit: dict) -> dict:
    return {
        "local_id": local_id,
        "category": unit["category"],
        "anchor": unit["anchor"],
        "context": unit.get("context", []),
        "details": unit.get("details", {}),
    }


def build_v5_evaluation_plan(
        item: Item, candidate: str, inventory: dict, *,
        max_input_tokens: int = MAX_INPUT_TOKENS,
        max_completion_tokens: int = MAX_COMPLETION_TOKENS,
        operational_combined_context_budget_tokens: int = (
            OPERATIONAL_COMBINED_CONTEXT_BUDGET_TOKENS),
        batch_size: int = PRECISION_BATCH_SIZE) -> dict:
    """Build and capacity-check a deterministic no-call evaluation plan."""
    if batch_size < 1 or batch_size > PRECISION_BATCH_SIZE:
        raise ValueError(f"batch_size must be in 1..{PRECISION_BATCH_SIZE}")
    candidate_sha = digest(candidate.encode())
    if inventory.get("inventory_version") != INVENTORY_VERSION:
        raise ValueError("unsupported inventory version")
    if inventory.get("candidate_sha256") != candidate_sha:
        raise ValueError("inventory is not bound to candidate")
    units = inventory.get("units")
    if (not isinstance(units, list) or not units
            or inventory.get("unit_count") != len(units)):
        raise ValueError("empty or inconsistent precision inventory")
    unit_ids = [row.get("commitment_id") for row in units]
    if any(not isinstance(value, str) or not value for value in unit_ids):
        raise ValueError("precision inventory contains an invalid ID")
    if len(unit_ids) != len(set(unit_ids)):
        raise ValueError("precision inventory contains duplicate IDs")

    catalog = build_evidence_catalog(item)
    common = _common_context(item, candidate, catalog)
    requirements = [
        row for row in item.annotation["requirements"]
        if row["scope"] == "protocol"
    ]
    scopes = {
        row["wid"]: witness_scope(row, item.annotation["requirements"])
        for row in item.annotation["witnesses"]
    }
    if not requirements:
        raise ValueError("empty protocol recall denominator")

    assignments = []
    for offset in range(0, len(units), batch_size):
        assigned = units[offset:offset + batch_size]
        index = len(assignments) + 1
        batch_id = f"B{index:04d}"
        local_map = {
            f"P{i:04d}": unit["commitment_id"]
            for i, unit in enumerate(assigned, start=offset + 1)
        }
        assignments.append({
            "batch_id": batch_id,
            "local_id_map": local_map,
            "request_units": [
                _compact_unit(local_id, unit)
                for local_id, unit in zip(local_map, assigned)
            ],
        })

    assignment_binding = {
        "partition_version": PARTITION_VERSION,
        "batch_size": batch_size,
        "candidate_sha256": candidate_sha,
        "inventory_sha256": json_digest(inventory),
        "batches": [{
            "batch_id": row["batch_id"],
            "local_id_map": row["local_id_map"],
        } for row in assignments],
    }
    assignment_sha = json_digest(assignment_binding)

    recall_user = (
        f"{common}\n\n=== FIXED PROTOCOL RECALL REQUIREMENTS ===\n"
        f"{json.dumps(requirements, ensure_ascii=False, indent=2)}\n\n"
        "=== FIXED WITNESS SCOPES ===\n"
        f"{json.dumps(scopes, ensure_ascii=False, indent=2)}"
    )
    recall_output = RECALL_OUTPUT_BASE_TOKENS + (
        RECALL_OUTPUT_TOKENS_PER_ROW *
        (len(requirements) + len(item.annotation["witnesses"]))
    )
    requests = [{
        "request_id": "recall-witness",
        "kind": "recall_witness",
        "schema_version": RECALL_SCHEMA_VERSION,
        "system": RECALL_SYSTEM,
        "user": recall_user,
        "system_sha256": digest(RECALL_SYSTEM.encode()),
        "user_sha256": digest(recall_user.encode()),
        "capacity": _capacity(
            RECALL_SYSTEM, recall_user, recall_output,
            max_input_tokens, max_completion_tokens,
            operational_combined_context_budget_tokens),
    }]

    for batch in assignments:
        precision_user = (
            f"{common}\n\n=== ASSIGNMENT MANIFEST SHA-256 ===\n"
            f"{assignment_sha}\n\n=== BATCH ID ===\n{batch['batch_id']}\n\n"
            "=== ASSIGNED SYNTAX UNITS (LOCAL IDs ONLY) ===\n"
            f"{json.dumps(batch['request_units'], ensure_ascii=False, indent=2)}"
        )
        output_tokens = (
            PRECISION_OUTPUT_BASE_TOKENS
            + PRECISION_OUTPUT_TOKENS_PER_UNIT * len(batch["request_units"])
        )
        requests.append({
            "request_id": f"precision-{batch['batch_id']}",
            "kind": "precision",
            "batch_id": batch["batch_id"],
            "schema_version": PRECISION_SCHEMA_VERSION,
            "system": PRECISION_SYSTEM,
            "user": precision_user,
            "system_sha256": digest(PRECISION_SYSTEM.encode()),
            "user_sha256": digest(precision_user.encode()),
            "capacity": _capacity(
                PRECISION_SYSTEM, precision_user, output_tokens,
                max_input_tokens, max_completion_tokens,
                operational_combined_context_budget_tokens),
        })

    over = [row["request_id"] for row in requests
            if not row["capacity"]["within_limits"]]
    if over:
        raise ValueError(f"v5 request capacity exceeded: {', '.join(over)}")

    plan = {
        "schema_version": 1,
        "evaluator_version": EVALUATOR_VERSION,
        "aggregate_schema_version": AGGREGATE_SCHEMA_VERSION,
        "recall_schema_version": RECALL_SCHEMA_VERSION,
        "precision_schema_version": PRECISION_SCHEMA_VERSION,
        "partition_version": PARTITION_VERSION,
        "prompt_version": PROMPT_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "source_catalog_version": CATALOG_VERSION,
        "item_id": item.item_id,
        "source_sha256": digest(item.intent.encode()),
        "annotation_sha256": json_digest(item.annotation),
        "source_catalog_sha256": catalog["catalog_sha256"],
        "candidate_sha256": candidate_sha,
        "inventory_sha256": json_digest(inventory),
        "precision_unit_count": len(units),
        "recall_requirement_count": len(requirements),
        "witness_count": len(item.annotation["witnesses"]),
        "assignment_manifest": assignment_binding,
        "assignment_manifest_sha256": assignment_sha,
        "precision_batches": assignments,
        "requests": requests,
        "capacity_summary": {
            "all_within_limits": True,
            "request_count": len(requests),
            "estimated_input_tokens": sum(
                row["capacity"]["estimated_input_tokens"] for row in requests),
            "estimated_output_tokens": sum(
                row["capacity"]["estimated_output_tokens"] for row in requests),
            "max_estimated_input_tokens": max(
                row["capacity"]["estimated_input_tokens"] for row in requests),
            "max_estimated_output_tokens": max(
                row["capacity"]["estimated_output_tokens"] for row in requests),
            "max_combined_context_reserved_tokens": max(
                row["capacity"]["combined_context_reserved_tokens"]
                for row in requests),
            "estimates_are_not_provider_measurements": True,
        },
    }
    plan["plan_sha256"] = json_digest(plan)
    return plan


def validate_v5_evaluation_plan(
        item: Item, candidate: str, inventory: dict, plan: dict) -> None:
    """Fail closed if any frozen request, assignment, or capacity fact drifted."""
    if not isinstance(plan, dict) or plan.get("schema_version") != 1:
        raise ValueError("unsupported v5 evaluation plan")
    requests = plan.get("requests")
    if not isinstance(requests, list) or not requests:
        raise ValueError("v5 plan has no requests")
    first_capacity = requests[0].get("capacity", {})
    assignments = plan.get("assignment_manifest", {})
    expected = build_v5_evaluation_plan(
        item,
        candidate,
        inventory,
        max_input_tokens=first_capacity.get("max_input_tokens", -1),
        max_completion_tokens=first_capacity.get("max_completion_tokens", -1),
        operational_combined_context_budget_tokens=first_capacity.get(
            "operational_combined_context_budget_tokens", -1),
        batch_size=assignments.get("batch_size", -1),
    )
    if plan != expected:
        raise ValueError("v5 evaluation plan drift")


def _exact_keys(value: dict, expected: set[str], label: str) -> None:
    if not isinstance(value, dict) or set(value) != expected:
        actual = set(value) if isinstance(value, dict) else set()
        raise ValueError(f"{label} keys differ from schema: {sorted(actual ^ expected)}")


def _exact_rows(rows: Any, expected_ids: list[str], id_key: str,
                label: str) -> dict[str, dict]:
    if not isinstance(rows, list):
        raise ValueError(f"{label} must be a list")
    mapped: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get(id_key), str):
            raise ValueError(f"invalid {label} row")
        row_id = row[id_key]
        if row_id in mapped:
            raise ValueError(f"duplicate {label} ID: {row_id}")
        mapped[row_id] = row
    if set(mapped) != set(expected_ids) or len(mapped) != len(expected_ids):
        raise ValueError(f"{label} IDs must exactly match fixed denominator")
    return mapped


def aggregate_v5_judgment(
        item: Item, candidate: str, inventory: dict, plan: dict,
        recall_response: dict, precision_responses: list[dict], *,
        judge_id: str) -> dict:
    """Validate every disjoint batch, then apply unchanged v3 F1 arithmetic."""
    if not isinstance(judge_id, str) or not judge_id.strip():
        raise ValueError("judge_id is required")
    validate_v5_evaluation_plan(item, candidate, inventory, plan)
    _exact_keys(
        recall_response,
        {"recall", "witnesses", "contradictions"},
        "recall/witness response",
    )
    requirements = [
        row["rid"] for row in item.annotation["requirements"]
        if row["scope"] == "protocol"
    ]
    recall_rows = _exact_rows(
        recall_response["recall"], requirements, "rid", "recall")
    for row in recall_rows.values():
        _exact_keys(row, {"rid", "verdict", "explanation"}, "recall row")
    witness_ids = [row["wid"] for row in item.annotation["witnesses"]]
    witness_rows = _exact_rows(
        recall_response["witnesses"], witness_ids, "wid", "witness")
    for row in witness_rows.values():
        _exact_keys(
            row, {"wid", "verdict", "evidence_ids", "explanation"},
            "witness row")
    recall_faults = recall_response["contradictions"]
    if not isinstance(recall_faults, list):
        raise ValueError("recall contradictions must be a list")
    for row in recall_faults:
        _exact_keys(
            row, {"evidence_id", "explanation"},
            "recall contradiction finding")

    expected_batches = {
        row["batch_id"]: row for row in plan["precision_batches"]
    }
    if not isinstance(precision_responses, list):
        raise ValueError("precision responses must be a list")
    returned_batches: dict[str, dict] = {}
    for response in precision_responses:
        if not isinstance(response, dict) or not isinstance(
                response.get("batch_id"), str):
            raise ValueError("invalid precision batch response")
        batch_id = response["batch_id"]
        if batch_id in returned_batches:
            raise ValueError(f"duplicate precision batch: {batch_id}")
        returned_batches[batch_id] = response
    if set(returned_batches) != set(expected_batches):
        raise ValueError("precision batch IDs must exactly match plan")

    full_precision = []
    precision_faults = {
        "contradictions": [],
        "ungrounded_additions": [],
        "overconstraints": [],
    }
    seen_full_ids: set[str] = set()
    for batch_id, batch in expected_batches.items():
        response = returned_batches[batch_id]
        _exact_keys(
            response,
            {"batch_id", "precision", "contradictions",
             "ungrounded_additions", "overconstraints"},
            "precision batch response",
        )
        local_map = batch["local_id_map"]
        local_rows = _exact_rows(
            response["precision"], list(local_map), "local_id",
            f"precision {batch_id}")
        for local_id in local_map:
            row = local_rows[local_id]
            _exact_keys(
                row,
                {"local_id", "grounding", "compatibility",
                 "evidence_ids", "explanation"},
                "precision row",
            )
            commitment_id = local_map[local_id]
            if commitment_id in seen_full_ids:
                raise ValueError("precision commitment appears in multiple batches")
            seen_full_ids.add(commitment_id)
            full_precision.append({
                "commitment_id": commitment_id,
                "grounding": row["grounding"],
                "compatibility": row["compatibility"],
                "evidence_ids": row["evidence_ids"],
                "explanation": row["explanation"],
            })
        for field in precision_faults:
            values = response[field]
            if not isinstance(values, list):
                raise ValueError(f"{field} must be a list")
            for finding in values:
                _exact_keys(
                    finding, {"local_id", "explanation"},
                    f"{field} finding")
                local_id = finding["local_id"]
                if local_id not in local_map:
                    raise ValueError(
                        f"{field} finding uses ID outside {batch_id}")
                precision_faults[field].append({
                    "evidence_id": local_map[local_id],
                    "explanation": finding["explanation"],
                })

    inventory_ids = [row["commitment_id"] for row in inventory["units"]]
    if [row["commitment_id"] for row in full_precision] != inventory_ids:
        raise ValueError("precision disjoint union differs from fixed inventory")

    combined = {
        "item_id": item.item_id,
        "annotation_sha256": json_digest(item.annotation),
        "candidate_sha256": digest(candidate.encode()),
        "inventory_sha256": json_digest(inventory),
        "source_sha256": digest(item.intent.encode()),
        "source_catalog_sha256": build_evidence_catalog(item)["catalog_sha256"],
        "metric_version": METRIC_VERSION,
        # Reuse v4's source/evidence validator before relabeling the result.
        "evaluator_version": SOURCE_ID_EVALUATOR_VERSION,
        "judge_schema_version": SOURCE_ID_SCHEMA_VERSION,
        "judge": judge_id,
        "recall": list(recall_rows.values()),
        "precision": full_precision,
        "witnesses": list(witness_rows.values()),
        "contradictions": (
            list(recall_faults) + precision_faults["contradictions"]),
        "ungrounded_additions": precision_faults["ungrounded_additions"],
        "overconstraints": precision_faults["overconstraints"],
    }
    score = score_judgment_v4(
        item, candidate, inventory, combined,
        catalog=build_evidence_catalog(item))
    score["evaluator_version"] = EVALUATOR_VERSION
    score["judge_schema_version"] = AGGREGATE_SCHEMA_VERSION
    return {
        "schema_version": 1,
        "evaluator_version": EVALUATOR_VERSION,
        "aggregate_schema_version": AGGREGATE_SCHEMA_VERSION,
        "judge": judge_id,
        "plan_sha256": plan["plan_sha256"],
        "assignment_manifest_sha256": plan["assignment_manifest_sha256"],
        "combined_judgment": {
            **combined,
            "evaluator_version": EVALUATOR_VERSION,
            "judge_schema_version": AGGREGATE_SCHEMA_VERSION,
        },
        "score": score,
    }


def _validate_response_for_request(
        item: Item, plan: dict, request: dict, parsed: dict) -> None:
    """Validate one response without accepting a partial candidate score."""
    if request["kind"] == "recall_witness":
        _exact_keys(
            parsed, {"recall", "witnesses", "contradictions"},
            "recall/witness response")
        requirement_ids = [
            row["rid"] for row in item.annotation["requirements"]
            if row["scope"] == "protocol"
        ]
        for row in _exact_rows(
                parsed["recall"], requirement_ids, "rid", "recall").values():
            _exact_keys(
                row, {"rid", "verdict", "explanation"}, "recall row")
        witness_ids = [row["wid"] for row in item.annotation["witnesses"]]
        for row in _exact_rows(
                parsed["witnesses"], witness_ids, "wid", "witness").values():
            _exact_keys(
                row, {"wid", "verdict", "evidence_ids", "explanation"},
                "witness row")
        if not isinstance(parsed["contradictions"], list):
            raise ValueError("recall contradictions must be a list")
        for finding in parsed["contradictions"]:
            _exact_keys(
                finding, {"evidence_id", "explanation"},
                "recall contradiction finding")
        return

    _exact_keys(
        parsed,
        {"batch_id", "precision", "contradictions",
         "ungrounded_additions", "overconstraints"},
        "precision batch response")
    if parsed["batch_id"] != request["batch_id"]:
        raise ValueError("precision response batch_id mismatch")
    batch = next(
        row for row in plan["precision_batches"]
        if row["batch_id"] == request["batch_id"])
    local_ids = list(batch["local_id_map"])
    for row in _exact_rows(
            parsed["precision"], local_ids, "local_id",
            f"precision {request['batch_id']}").values():
        _exact_keys(
            row,
            {"local_id", "grounding", "compatibility",
             "evidence_ids", "explanation"},
            "precision row")
    for field in ("contradictions", "ungrounded_additions", "overconstraints"):
        values = parsed[field]
        if not isinstance(values, list):
            raise ValueError(f"{field} must be a list")
        for finding in values:
            _exact_keys(
                finding, {"local_id", "explanation"}, f"{field} finding")
            if finding["local_id"] not in batch["local_id_map"]:
                raise ValueError(f"{field} finding uses ID outside batch")


def _usage_delta(meter: Meter, before: tuple[int, int, int]) -> dict:
    measured = meter.measured_calls > before[2]
    return {
        "tokens_in": meter.tokens_in - before[0] if measured else None,
        "tokens_out": meter.tokens_out - before[1] if measured else None,
        "usd": None,
        "measurement": "provider" if measured else "unavailable",
    }


def _provider_record(value: dict | None) -> dict:
    value = value or {}
    return {
        "metadata_available": bool(value),
        "finish_reason": value.get("finish_reason"),
        "content_filter_results": value.get("content_filter_results"),
        "prompt_filter_results": value.get("prompt_filter_results"),
        "completion_details": value.get("completion_details"),
        "attempts": value.get("attempts"),
        "provider_response": value.get("provider_response"),
        "provider_exception": value.get("provider_exception"),
        "unavailable_fields": [
            key for key in (
                "finish_reason", "content_filter_results",
                "prompt_filter_results", "completion_details",
                "attempts", "provider_response", "provider_exception")
            if key not in value
        ],
    }


def _provider_reports_filtering(provider: dict) -> bool:
    def contains_filtered(value: Any) -> bool:
        if isinstance(value, dict):
            return any(
                (key == "filtered" and member is True)
                or contains_filtered(member)
                for key, member in value.items()
            )
        if isinstance(value, list):
            return any(contains_filtered(member) for member in value)
        return False

    return contains_filtered(provider.get("content_filter_results")) or (
        contains_filtered(provider.get("prompt_filter_results"))
    )


def _validate_completed_provider_record(provider: dict) -> None:
    attempts = provider.get("attempts")
    if (not isinstance(attempts, list) or len(attempts) != 1
            or attempts[0].get("attempt_number") != 1
            or attempts[0].get("started") is not True
            or attempts[0].get("completed") is not True
            or attempts[0].get("token_parameter") != FROZEN_TOKEN_PARAMETER
            or attempts[0].get("max_completion_tokens")
            != FROZEN_MAX_COMPLETION_TOKENS):
        raise ValueError("v5 completed provider attempt record is uncertain")
    if provider.get("provider_exception") is not None:
        raise ValueError("v5 completed provider record contains an exception")


def evaluate_v5_candidate(
        item: Item, candidate: str, inventory: dict, plan: dict,
        llm: ChatLLM, meter: Meter, *, judge_id: str, cache_root: Path,
        transport: dict, require_provider_metadata: bool = True) -> dict:
    """Execute a frozen plan with fail-closed, non-rerolling response caches."""
    validate_v5_evaluation_plan(item, candidate, inventory, plan)
    if not isinstance(transport, dict) or not transport:
        raise ValueError("frozen transport identity is required")
    complete_record = getattr(llm, "complete_record", None)
    if require_provider_metadata and not callable(complete_record):
        raise ValueError(
            "v5 live evaluation requires provider completion metadata")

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
            "execution_contract_sha256": json_digest(v5_execution_contract()),
            "metric_version": METRIC_VERSION,
            "inventory_version": INVENTORY_VERSION,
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
                raise RuntimeError(f"v5 cache identity mismatch: {path.name}")
            if record.get("status") != "complete":
                raise RuntimeError(
                    f"cached v5 failure is final; no reroll: {path.name}")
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
                    stage=f"roundwise_v5_{request['kind']}")
                if not isinstance(completion, dict):
                    raise TypeError("complete_record must return an object")
                raw_reply = completion.get("text")
                if not isinstance(raw_reply, str):
                    raise TypeError("completion text must be a string")
                provider = _provider_record(completion)
            else:
                raw_reply = llm.complete(
                    request["system"], request["user"],
                    stage=f"roundwise_v5_{request['kind']}")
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
                raise ValueError("v5 response must be one JSON object")
            _validate_response_for_request(item, plan, request, parsed)
        except Exception as exc:
            latest_completion = getattr(llm, "last_completion_record", None)
            if latest_completion is not None and latest_completion is not prior_completion:
                provider = _provider_record(latest_completion)
                if isinstance(latest_completion.get("text"), str):
                    raw_reply = latest_completion["text"]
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
                f"v5 evaluation stopped at {request['request_id']}: "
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

    recall = parsed_responses[0]
    precision = parsed_responses[1:]
    aggregate = aggregate_v5_judgment(
        item, candidate, inventory, plan, recall, precision,
        judge_id=judge_id)
    return {
        "schema_version": 1,
        "status": "complete",
        "candidate_sha256": plan["candidate_sha256"],
        "plan_sha256": plan["plan_sha256"],
        "response_records": record_paths,
        "aggregate": aggregate,
    }


def _artifact_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative:
        raise ValueError("empty artifact path")
    parts = PureWindowsPath(relative).parts
    path = (root / Path(*parts)).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("artifact path escapes parent")
    return path


def _formal_summary(formal: Any) -> dict | None:
    if not isinstance(formal, dict):
        return None
    nuscr = formal.get("nuscr") if isinstance(formal.get("nuscr"), dict) else {}
    return {
        "valid": formal.get("valid"),
        "status": nuscr.get("status"),
        "failure_class": nuscr.get("failure_class"),
        "validator_id": nuscr.get("validator_id"),
        "candidate_sha256": nuscr.get("candidate_sha256"),
    }


def _code_fingerprints(repo_root: Path) -> dict:
    paths = (
        "experiments/scripts/roundwise_v5.py",
        "experiments/intent_loop/benchmark/roundwise_metric.py",
        "experiments/intent_loop/benchmark/evidence_catalog.py",
        "experiments/intent_loop/benchmark/dataset.py",
        "experiments/intent_loop/benchmark/roundwise.py",
        "experiments/intent_loop/llm.py",
        "experiments/intent_loop/settings.py",
    )
    return {
        relative: digest((repo_root / relative).read_bytes())
        for relative in paths
    }


def _validate_parent_and_collect(
        parent: Path, reviewed_manifest_sha256: str,
        annotations_path: Path) -> tuple[list[Item], dict, dict, list[dict]]:
    """Validate the complete frozen generation parent before creating output."""
    from experiments.intent_loop.benchmark.roundwise import (
        CONDITIONS, DEFAULT_CASES, ROOT,
    )

    parent = parent.resolve()
    parent_manifest = file_manifest(parent)
    actual_manifest_sha = json_digest(parent_manifest)
    if actual_manifest_sha != reviewed_manifest_sha256:
        raise ValueError(
            "externally reviewed parent full-manifest SHA-256 mismatch")
    items = list(load_dataset(annotations_path, ROOT))
    if [item.item_id for item in items] != list(DEFAULT_CASES):
        raise ValueError("v5 input requires exactly the approved four cases")
    campaign = read_json(parent / "campaign.json")
    identity = campaign.get("identity")
    if not isinstance(identity, dict):
        raise ValueError("parent campaign identity missing")
    if (identity.get("cases") != list(DEFAULT_CASES)
            or identity.get("trials") != 1
            or identity.get("revisions") != 3
            or identity.get("conditions") != list(CONDITIONS)
            or identity.get("metric_version") != METRIC_VERSION
            or identity.get("inventory_version") != INVENTORY_VERSION):
        raise ValueError("parent campaign envelope differs from frozen calibration")
    if (identity.get("sources") != {
            item.item_id: item.intent for item in items}
            or identity.get("annotations") != [
                item.annotation for item in items]):
        raise ValueError("parent source or approved annotation drift")

    collected: list[dict] = []
    expected_grid = [
        (condition, round_number)
        for condition in CONDITIONS for round_number in range(4)
    ]
    for item in items:
        job = parent / "jobs" / item.item_id / "001"
        generation_path = job / "generation.json"
        marker = read_json(job / "generation_complete.json")
        if (marker.get("record") != "generation.json"
                or marker.get("sha256") != digest(generation_path.read_bytes())):
            raise ValueError(f"{item.item_id}: generation-complete marker drift")
        generation = read_json(generation_path)
        if (generation.get("status") != "generation_complete"
                or generation.get("item_id") != item.item_id
                or generation.get("trial") != 1):
            raise ValueError(f"{item.item_id}: incomplete generation record")
        rows = generation.get("rows")
        if (not isinstance(rows, list)
                or [(row.get("condition"), row.get("round")) for row in rows]
                != expected_grid):
            raise ValueError(f"{item.item_id}: generation row grid drift")

        appearances: dict[str, list[dict]] = {}
        referenced: dict[str, str] = {}
        for row in rows:
            if (not isinstance(row.get("accepted"), bool)
                    or not isinstance(row.get("acceptance_reason"), str)
                    or not row["acceptance_reason"]):
                raise ValueError(
                    f"{item.item_id}: invalid acceptance decision lineage")
            for slot in ("proposal", "retained"):
                ref = row.get(slot)
                if ref is None and slot == "proposal":
                    usage = row.get("generation_usage", {})
                    if (row.get("no_op_carry_forward") is True
                            and row.get("accepted") is False
                            and row.get("generation_error") is None
                            and usage.get("calls") == 0):
                        continue
                if not isinstance(ref, dict):
                    raise ValueError(f"{item.item_id}: missing {slot} candidate")
                candidate_sha = ref.get("candidate_sha256")
                artifact = _artifact_path(parent, ref.get("artifact"))
                if (not artifact.is_file()
                        or digest(artifact.read_text(
                            encoding="utf-8").encode()) != candidate_sha):
                    raise ValueError(
                        f"{item.item_id}: candidate artifact binding mismatch")
                prior = referenced.setdefault(candidate_sha, ref["artifact"])
                if prior != ref["artifact"]:
                    raise ValueError(
                        f"{item.item_id}: candidate has conflicting artifact paths")
                appearances.setdefault(candidate_sha, []).append({
                    "trial": 1,
                    "condition": row["condition"],
                    "round": row["round"],
                    "slot": slot,
                    "formal": _formal_summary(row.get(f"{slot}_formal")),
                    "no_op": row.get("no_op_carry_forward"),
                    "accepted": row["accepted"],
                    "acceptance_reason": row["acceptance_reason"],
                })

        declared = generation.get("candidates")
        if not isinstance(declared, list):
            raise ValueError(f"{item.item_id}: candidate index missing")
        declared_map = {
            row.get("candidate_sha256"): row.get("artifact") for row in declared
        }
        if (len(declared_map) != len(declared)
                or declared_map != referenced
                or generation.get("unique_candidates") != len(referenced)):
            raise ValueError(f"{item.item_id}: candidate index drift")
        shared_sha = generation.get("shared_initial", {}).get("candidate_sha256")
        round_zero = {
            row["proposal"]["candidate_sha256"]
            for row in rows if row["round"] == 0
        }
        if round_zero != {shared_sha}:
            raise ValueError(f"{item.item_id}: paired shared initial drift")

        for candidate_sha, relative in sorted(referenced.items()):
            source = _artifact_path(parent, relative)
            collected.append({
                "item": item,
                "candidate_sha256": candidate_sha,
                "candidate": source.read_text(encoding="utf-8"),
                "parent_artifact": relative,
                "appearances": appearances[candidate_sha],
            })
    return items, campaign, parent_manifest, collected


def _capacity_html(rows: list[dict], summary: dict) -> str:
    def cell(value):
        return "unknown" if value is None else str(value)

    body = "\n".join(
        "<tr>"
        f"<td>{escape(row['item_id'])}</td>"
        f"<td><code>{escape(row['candidate_sha256'][:12])}</code></td>"
        f"<td>{cell(row['precision_units'])}</td>"
        f"<td>{row['precision_batches']}</td>"
        f"<td>{row['logical_request_upper_bound']}</td>"
        f"<td>{row['estimated_input_tokens']}</td>"
        f"<td>{row['estimated_output_tokens']}</td>"
        "</tr>"
        for row in rows
    )
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Roundwise v5 capacity plan</title>
<style>body{{font:14px system-ui;margin:2rem}}table{{border-collapse:collapse}}
td,th{{border:1px solid #bbb;padding:.35rem;text-align:right}}
td:first-child,th:first-child{{text-align:left}}code{{font-size:12px}}</style>
</head><body><h1>Roundwise v5 frozen evaluator capacity</h1>
<p>Offline only; no model or Docker calls. Evaluator cohort is disjoint from
v4 scores. Unique candidate-item pairs: {summary['unique_candidates']};
logical request upper bound: {summary['logical_request_upper_bound']}.
With the frozen retry-zero transport this is also the client create-invocation
bound; no provider HTTP-attempt bound is claimed without a remote probe.</p>
<table><thead><tr><th>case</th><th>candidate</th><th>units</th>
<th>batches</th><th>calls</th><th>estimated input</th>
<th>estimated output</th></tr></thead><tbody>{body}</tbody></table>
</body></html>"""


def prepare_v5_input_artifact(
        parent: Path, reviewed_manifest_sha256: str, out: Path,
        annotations_path: Path) -> dict:
    """Freeze the full four-case v5 cohort and exact requests with zero calls."""
    from experiments.intent_loop.benchmark.roundwise import ROOT

    if out.exists():
        raise FileExistsError(f"v5 output already exists: {out}")
    items, campaign, parent_manifest, collected = _validate_parent_and_collect(
        parent, reviewed_manifest_sha256, annotations_path)

    prepared = []
    capacity_rows = []
    for source in collected:
        try:
            inventory = extract_commitments(source["candidate"])
            plan = build_v5_evaluation_plan(
                source["item"], source["candidate"], inventory)
            inventory_error = None
        except InventoryError as exc:
            inventory = None
            plan = None
            inventory_error = str(exc)
        prepared.append({
            **source,
            "inventory": inventory,
            "plan": plan,
            "inventory_error": inventory_error,
        })
        capacity_rows.append({
            "item_id": source["item"].item_id,
            "candidate_sha256": source["candidate_sha256"],
            "inventory_status": "valid" if plan else "unknown",
            "inventory_error": inventory_error,
            "precision_units": inventory["unit_count"] if inventory else None,
            "precision_batches": len(plan["precision_batches"]) if plan else 0,
            "logical_request_upper_bound": len(plan["requests"]) if plan else 0,
            "estimated_input_tokens": (
                plan["capacity_summary"]["estimated_input_tokens"]
                if plan else 0),
            "estimated_output_tokens": (
                plan["capacity_summary"]["estimated_output_tokens"]
                if plan else 0),
            "max_estimated_input_tokens": (
                plan["capacity_summary"]["max_estimated_input_tokens"]
                if plan else 0),
            "max_estimated_output_tokens": (
                plan["capacity_summary"]["max_estimated_output_tokens"]
                if plan else 0),
        })

    out.mkdir(parents=True)
    write_json(out / "parent_manifest.json", parent_manifest)
    frozen_items = [{
        "item_id": item.item_id,
        "family": item.family,
        "split": item.split,
        "intent": item.intent,
        "annotation": item.annotation,
        "source_sha256": digest(item.intent.encode()),
        "annotation_sha256": json_digest(item.annotation),
    } for item in items]
    write_json(out / "items.json", frozen_items)
    config = {
        "schema_version": 1,
        "status": "prepared_offline_no_calls",
        "regime": EVALUATOR_VERSION,
        "evaluator_version": EVALUATOR_VERSION,
        "recall_schema_version": RECALL_SCHEMA_VERSION,
        "precision_schema_version": PRECISION_SCHEMA_VERSION,
        "aggregate_schema_version": AGGREGATE_SCHEMA_VERSION,
        "partition_version": PARTITION_VERSION,
        "prompt_version": PROMPT_VERSION,
        "capacity_policy_version": CAPACITY_POLICY_VERSION,
        "execution_contract": v5_execution_contract(),
        "execution_contract_sha256": json_digest(v5_execution_contract()),
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "parent": str(parent.resolve()),
        "parent_full_manifest_sha256": reviewed_manifest_sha256,
        "parent_campaign_identity_sha256": json_digest(campaign["identity"]),
        "annotations_path": str(annotations_path.resolve()),
        "code_fingerprints": _code_fingerprints(ROOT),
        "model_calls": 0,
        "docker_calls": 0,
        "v4_scores_imported": 0,
        "human_approved": False,
        "selection":
            "agent-selected-after-user-unavailable; independent review and "
            "fresh live budget authorization required",
        "rel08_calibration_caveat":
            "The source requires common-receiver arbitrary completion order. "
            "A sequential receive order is not automatically compliant; v5 "
            "must judge the unchanged approved REL-08 annotation and report "
            "semantic calibration uncertainty rather than silently grant credit.",
    }
    write_json(out / "frozen_config.json", config)

    cohort = []
    for row in prepared:
        item_id = row["item"].item_id
        candidate_sha = row["candidate_sha256"]
        candidate_path = out / "candidates" / f"{candidate_sha}.txt"
        candidate_path.parent.mkdir(parents=True, exist_ok=True)
        if candidate_path.exists():
            if candidate_path.read_text(encoding="utf-8") != row["candidate"]:
                raise ValueError("cross-case candidate SHA collision")
        else:
            candidate_path.write_text(row["candidate"], encoding="utf-8")
        inventory_relative = (
            Path("inventories") / item_id / f"{candidate_sha}.json"
            if row["inventory"] is not None else None)
        plan_relative = (
            Path("plans") / item_id / f"{candidate_sha}.json"
            if row["plan"] is not None else None)
        if inventory_relative is not None:
            write_json(out / inventory_relative, row["inventory"])
            write_json(out / plan_relative, row["plan"])
        cohort.append({
            "item_id": item_id,
            "candidate_sha256": candidate_sha,
            "candidate_artifact": candidate_path.relative_to(out).as_posix(),
            "parent_artifact": row["parent_artifact"].replace("\\", "/"),
            "inventory_status": (
                "valid" if row["inventory"] is not None else "unknown"),
            "inventory_error": row["inventory_error"],
            "inventory": (
                inventory_relative.as_posix() if inventory_relative else None),
            "inventory_sha256": (
                json_digest(row["inventory"])
                if row["inventory"] is not None else None),
            "plan": plan_relative.as_posix() if plan_relative else None,
            "plan_sha256": (
                row["plan"]["plan_sha256"] if row["plan"] else None),
            "precision_units": (
                row["inventory"]["unit_count"] if row["inventory"] else None),
            "precision_batches": (
                len(row["plan"]["precision_batches"]) if row["plan"] else 0),
            "logical_request_upper_bound": (
                len(row["plan"]["requests"]) if row["plan"] else 0),
            "appearances": row["appearances"],
        })
    write_json(out / "cohort.json", {
        "schema_version": 1,
        "evaluator_version": EVALUATOR_VERSION,
        "unique_candidate_item_pairs": len(cohort),
        "entries": cohort,
    })
    summary = {
        "schema_version": 1,
        "status": "capacity_checked_offline",
        "unique_candidates": len(cohort),
        "assessable_candidates": sum(
            row["inventory_status"] == "valid" for row in capacity_rows),
        "inventory_unknown_candidates": sum(
            row["inventory_status"] == "unknown" for row in capacity_rows),
        "precision_batches": sum(
            row["precision_batches"] for row in capacity_rows),
        "recall_witness_calls": sum(
            row["inventory_status"] == "valid" for row in capacity_rows),
        "logical_request_upper_bound": sum(
            row["logical_request_upper_bound"] for row in capacity_rows),
        "client_create_invocation_upper_bound": sum(
            row["logical_request_upper_bound"] for row in capacity_rows),
        "provider_http_attempt_upper_bound": None,
        "provider_http_attempt_bound_reason":
            "No remote capability/transport probe was performed offline.",
        "estimated_input_tokens": sum(
            row["estimated_input_tokens"] for row in capacity_rows),
        "estimated_output_tokens": sum(
            row["estimated_output_tokens"] for row in capacity_rows),
        "max_estimated_input_tokens": max(
            row["max_estimated_input_tokens"] for row in capacity_rows),
        "max_estimated_output_tokens": max(
            row["max_estimated_output_tokens"] for row in capacity_rows),
        "max_combined_context_reserved_tokens": max(
            row["max_estimated_input_tokens"] + FROZEN_MAX_COMPLETION_TOKENS
            for row in capacity_rows),
        "operational_combined_context_budget_tokens":
            OPERATIONAL_COMBINED_CONTEXT_BUDGET_TOKENS,
        "context_budget_is_verified_provider_capability": False,
        "estimates_are_not_provider_measurements": True,
        "rows": capacity_rows,
    }
    write_json(out / "capacity_plan.json", summary)
    (out / "capacity_report.html").write_text(
        _capacity_html(capacity_rows, summary), encoding="utf-8")
    write_json(out / "artifact.json", {
        **config,
        "cohort": "cohort.json",
        "capacity_plan": "capacity_plan.json",
        "capacity_report": "capacity_report.html",
    })
    payload_manifest = file_manifest(out)
    write_json(out / "payload_manifest.json", {
        "schema_version": 1,
        "excludes": ["payload_manifest.json"],
        "files": payload_manifest,
        "payload_manifest_sha256": json_digest(payload_manifest),
    })
    full_manifest = file_manifest(out)
    return {
        "out": str(out.resolve()),
        "file_count": len(full_manifest),
        "full_manifest_sha256": json_digest(full_manifest),
        "payload_manifest_sha256": json_digest(payload_manifest),
        **{key: summary[key] for key in (
            "unique_candidates", "precision_batches",
            "recall_witness_calls", "logical_request_upper_bound",
            "client_create_invocation_upper_bound",
            "estimated_input_tokens", "estimated_output_tokens",
            "max_estimated_input_tokens", "max_estimated_output_tokens")},
        "model_calls": 0,
        "docker_calls": 0,
    }


def validate_v5_input_artifact(
        root: Path, reviewed_manifest_sha256: str,
        annotations_path: Path) -> dict:
    """Validate external full-manifest, lineage, code, and every frozen plan."""
    from experiments.intent_loop.benchmark.roundwise import ROOT

    root = root.resolve()
    full_manifest = file_manifest(root)
    if json_digest(full_manifest) != reviewed_manifest_sha256:
        raise ValueError("externally reviewed v5 input full-manifest mismatch")
    payload_record = read_json(root / "payload_manifest.json")
    payload_actual = {
        name: value for name, value in full_manifest.items()
        if name != "payload_manifest.json"
    }
    if (payload_record.get("files") != payload_actual
            or payload_record.get("payload_manifest_sha256")
            != json_digest(payload_actual)):
        raise ValueError("v5 input payload manifest mismatch")
    config = read_json(root / "frozen_config.json")
    if (config.get("evaluator_version") != EVALUATOR_VERSION
            or config.get("metric_version") != METRIC_VERSION
            or config.get("inventory_version") != INVENTORY_VERSION
            or config.get("execution_contract") != v5_execution_contract()
            or config.get("execution_contract_sha256")
            != json_digest(v5_execution_contract())
            or config.get("code_fingerprints") != _code_fingerprints(ROOT)):
        raise ValueError("v5 evaluator/configuration/code drift")
    parent = Path(config["parent"])
    parent_manifest = file_manifest(parent)
    if (json_digest(parent_manifest)
            != config.get("parent_full_manifest_sha256")
            or parent_manifest != read_json(root / "parent_manifest.json")):
        raise ValueError("v5 parent lineage changed")
    items = list(load_dataset(annotations_path, ROOT))
    frozen_items = read_json(root / "items.json")
    expected_items = [{
        "item_id": item.item_id,
        "family": item.family,
        "split": item.split,
        "intent": item.intent,
        "annotation": item.annotation,
        "source_sha256": digest(item.intent.encode()),
        "annotation_sha256": json_digest(item.annotation),
    } for item in items]
    if frozen_items != expected_items:
        raise ValueError("v5 frozen source/annotation drift")
    item_map = {item.item_id: item for item in items}
    _, _, _, expected_collected = _validate_parent_and_collect(
        parent,
        config["parent_full_manifest_sha256"],
        annotations_path,
    )
    expected_lineage = {
        (row["item"].item_id, row["candidate_sha256"]): {
            "parent_artifact": row["parent_artifact"].replace("\\", "/"),
            "appearances": row["appearances"],
        }
        for row in expected_collected
    }
    cohort = read_json(root / "cohort.json")
    if (cohort.get("unique_candidate_item_pairs")
            != len(cohort.get("entries", []))):
        raise ValueError("v5 cohort count drift")
    for entry in cohort["entries"]:
        item = item_map.get(entry["item_id"])
        if item is None:
            raise ValueError("v5 cohort contains an unknown item")
        lineage = expected_lineage.pop(
            (entry["item_id"], entry["candidate_sha256"]), None)
        if (lineage is None
                or entry.get("parent_artifact") != lineage["parent_artifact"]
                or entry.get("appearances") != lineage["appearances"]):
            raise ValueError("v5 cohort appearance/acceptance lineage drift")
        candidate = (root / entry["candidate_artifact"]).read_text(
            encoding="utf-8")
        if digest(candidate.encode()) != entry["candidate_sha256"]:
            raise ValueError("v5 cohort artifact binding mismatch")
        if entry.get("inventory_status") == "unknown":
            if (not isinstance(entry.get("inventory_error"), str)
                    or not entry["inventory_error"]
                    or entry.get("inventory") is not None
                    or entry.get("plan") is not None
                    or entry.get("logical_request_upper_bound") != 0):
                raise ValueError("invalid inventory-unknown cohort entry")
            try:
                extract_commitments(candidate)
            except InventoryError as exc:
                if str(exc) != entry["inventory_error"]:
                    raise ValueError("inventory error drift") from exc
            else:
                raise ValueError("inventory-unknown candidate now parsed")
        else:
            inventory = read_json(root / entry["inventory"])
            plan = read_json(root / entry["plan"])
            if (json_digest(inventory) != entry["inventory_sha256"]
                    or plan.get("plan_sha256") != entry["plan_sha256"]):
                raise ValueError("v5 cohort artifact binding mismatch")
            validate_v5_evaluation_plan(item, candidate, inventory, plan)
    if expected_lineage:
        raise ValueError("v5 cohort omits parent candidate lineage")
    return {
        "root": root,
        "config": config,
        "items": items,
        "cohort": cohort,
        "capacity": read_json(root / "capacity_plan.json"),
        "full_manifest_sha256": reviewed_manifest_sha256,
        "file_count": len(full_manifest),
    }


def build_v5_report(
        cohort: dict, results: dict[str, dict], capacity: dict, *,
        stop_error: str | None = None) -> dict:
    """Build all-appearance and retained-trajectory summaries without best-of."""
    from experiments.intent_loop.benchmark.roundwise import _ci95

    appearance_rows = []
    grouped: dict[tuple, dict[str, dict]] = {}
    unique_complete = 0
    unique_unknown = 0
    unique_failed = 0
    for entry in cohort.get("entries", []):
        key = f"{entry['item_id']}:{entry['candidate_sha256']}"
        result = results.get(key)
        status = "pending" if result is None else result.get("status", "failed")
        score = (
            result.get("aggregate", {}).get("score", {})
            if status == "complete"
            else result.get("score", {})
            if isinstance(result, dict) else {}
        ) or {}
        score_complete = bool(score.get("score_complete"))
        if status == "complete" and score_complete:
            unique_complete += 1
        elif status in {"complete", "inventory_unknown"}:
            unique_unknown += 1
        elif status != "pending":
            unique_failed += 1
        for appearance in entry.get("appearances", []):
            row = {
                "item_id": entry["item_id"],
                "trial": appearance["trial"],
                "condition": appearance["condition"],
                "round": appearance["round"],
                "slot": appearance["slot"],
                "candidate_sha256": entry["candidate_sha256"],
                "evaluation_status": status,
                "score_complete": score_complete,
                "semantic_f1": score.get("semantic_f1"),
                "recall": score.get("recall"),
                "precision": score.get("precision"),
                "formal": appearance.get("formal"),
                "no_op": appearance.get("no_op"),
                "accepted": appearance.get("accepted"),
                "acceptance_reason": appearance.get("acceptance_reason"),
                "rejected_proposal": (
                    appearance["slot"] == "proposal"
                    and appearance.get("accepted") is False
                ),
                "witnesses": (
                    score.get("witnesses", []) if score_complete else []),
                "faults": {
                    field: score.get(field, []) if score_complete else []
                    for field in (
                        "contradictions", "ungrounded_additions",
                        "overconstraints")
                },
            }
            appearance_rows.append(row)
            group_key = (
                row["item_id"], row["condition"], row["round"], row["slot"])
            grouped.setdefault(group_key, {})[row["candidate_sha256"]] = row

    round_metrics = []
    for key, candidate_rows in sorted(grouped.items()):
        rows = list(candidate_rows.values())
        known = [
            row for row in rows
            if row["score_complete"]
        ]
        unknown = len(rows) - len(known)
        witness_counts = {
            verdict: 0
            for verdict in ("pass", "fail", "unknown", "not_assessed")
        }
        for row in known:
            for witness in row["witnesses"]:
                verdict = witness.get("verdict")
                if verdict in witness_counts:
                    witness_counts[verdict] += 1
        witness_counts["total_assessments"] = sum(witness_counts.values())
        witness_counts["candidates_unavailable"] = unknown
        fault_counts = {}
        for field in (
                "contradictions", "ungrounded_additions", "overconstraints"):
            counts = [len(row["faults"][field]) for row in known]
            fault_counts[field] = {
                "findings": sum(counts),
                "candidates_with_findings": sum(count > 0 for count in counts),
                "candidates_evaluated": len(known),
                "candidates_unavailable": unknown,
            }
        f1_values = [row["semantic_f1"] for row in known]
        round_metrics.append({
            "item_id": key[0],
            "condition": key[1],
            "round": key[2],
            "slot": key[3],
            "effective_n": len(rows),
            "known_n": len(known),
            "unknown_n": unknown,
            "mean_semantic_f1": (
                sum(f1_values) / len(f1_values)
                if known else None),
            "semantic_f1_ci95_descriptive": _ci95(f1_values),
            "mean_recall": (
                sum(row["recall"] for row in known) / len(known)
                if known else None),
            "mean_precision": (
                sum(row["precision"] for row in known) / len(known)
                if known else None),
            "formally_valid_n": sum(
                (row.get("formal") or {}).get("valid") is True
                for row in rows),
            "formally_invalid_or_unsupported_n": sum(
                (row.get("formal") or {}).get("valid") is False
                for row in rows),
            "formal_status_unknown_n": sum(
                (row.get("formal") or {}).get("valid") not in {True, False}
                for row in rows),
            "accepted_n": sum(row.get("accepted") is True for row in rows),
            "rejected_proposals_n": sum(
                row["rejected_proposal"] for row in rows),
            "no_op_carry_forwards_n": sum(
                row.get("no_op") is True for row in rows),
            "acceptance_reasons": {
                reason: sum(row.get("acceptance_reason") == reason for row in rows)
                for reason in sorted({
                    row.get("acceptance_reason") for row in rows
                    if row.get("acceptance_reason")
                })
            },
            "witness_results": witness_counts,
            "fault_findings": fault_counts,
        })

    retained: dict[tuple[str, str], dict[int, dict[int, dict]]] = {}
    for row in appearance_rows:
        if row["slot"] != "retained":
            continue
        by_trial = retained.setdefault(
            (row["item_id"], row["condition"]), {})
        by_round = by_trial.setdefault(row["trial"], {})
        if row["round"] in by_round:
            raise ValueError("duplicate retained trajectory appearance")
        by_round[row["round"]] = row

    paired_changes = []
    for (item_id, condition), trials in sorted(retained.items()):
        target_rounds = sorted({
            round_number for rounds in trials.values()
            for round_number in rounds if round_number > 0
        })
        for to_round in target_rounds:
            for comparison, from_round in (
                    ("initial", 0), ("previous", to_round - 1)):
                counts = {
                    "improved": 0, "tied": 0, "regressed": 0, "unknown": 0,
                }
                deltas = []
                for rounds in trials.values():
                    before = rounds.get(from_round)
                    after = rounds.get(to_round)
                    before_value = (
                        before.get("semantic_f1")
                        if before and before.get("score_complete") else None)
                    after_value = (
                        after.get("semantic_f1")
                        if after and after.get("score_complete") else None)
                    if before_value is None or after_value is None:
                        counts["unknown"] += 1
                        continue
                    delta = after_value - before_value
                    deltas.append(delta)
                    counts[
                        "improved" if delta > 0
                        else "regressed" if delta < 0
                        else "tied"
                    ] += 1
                paired_changes.append({
                    "item_id": item_id,
                    "condition": condition,
                    "comparison": comparison,
                    "trajectory_slot": "retained",
                    "from_round": from_round,
                    "to_round": to_round,
                    "planned_pairs": len(trials),
                    "known_pairs": len(deltas),
                    **counts,
                    "mean_delta": (
                        sum(deltas) / len(deltas) if deltas else None),
                    "delta_ci95_descriptive": _ci95(
                        deltas, -100.0, 100.0) if deltas else None,
                })

    appearance_known = sum(row["score_complete"] for row in appearance_rows)
    status = (
        "stopped_with_partial_v5_evaluation" if stop_error
        else "complete_with_evaluation_unknowns"
        if unique_unknown or unique_failed
        else "complete"
        if unique_complete == cohort.get("unique_candidate_item_pairs")
        else "partial"
    )
    return {
        "schema_version": 1,
        "status": status,
        "evaluator_version": EVALUATOR_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "v4_scores_included": 0,
        "no_cross_version_blending": True,
        "selection": (
            "No best-of; all proposal and retained appearances are reported."),
        "trajectory_policy": (
            "Paired changes use retained state only. Proposal outcomes, including "
            "rejections, remain independently visible in appearance and round rows."),
        "counts": {
            "unique_candidates_planned":
                cohort.get("unique_candidate_item_pairs", 0),
            "unique_candidates_complete": unique_complete,
            "unique_candidates_unknown": unique_unknown,
            "unique_candidates_failed": unique_failed,
            "unique_candidates_pending": (
                cohort.get("unique_candidate_item_pairs", 0)
                - unique_complete - unique_unknown - unique_failed),
            "appearances_planned": len(appearance_rows),
            "appearances_known": appearance_known,
            "appearances_unknown": len(appearance_rows) - appearance_known,
        },
        "capacity": capacity,
        "round_metrics": round_metrics,
        "paired_changes": paired_changes,
        "appearances": sorted(
            appearance_rows,
            key=lambda row: (
                row["item_id"], row["condition"], row["round"], row["slot"])),
        "stop_error": stop_error,
        "limitations": [
            "Syntax anchors fix the precision denominator but do not prove "
            "semantic judgment correctness.",
            "Repeated proposal/retained appearances are shown but never inflate "
            "the unique-candidate effective sample size.",
            "This v5 cohort is evaluator-incompatible with v4; no v4 score is "
            "imported, normalized, or blended.",
            "Single-trial calibration estimates have n=1 trajectory support and "
            "are not evidence for population-level improvement.",
            "Operational context capacity is an offline conservative assumption, "
            "not a remotely verified deployment capability.",
        ],
    }


def render_v5_html(report: dict, path: Path) -> None:
    """Render decisions, findings, unknowns, and paired retained trajectories."""
    def score_text(value):
        return "—" if value is None else f"{value:.3f}"

    rows = "\n".join(
        "<tr>"
        f"<td>{escape(row['item_id'])}</td>"
        f"<td>{escape(row['condition'])}</td>"
        f"<td>{row['round']}</td><td>{escape(row['slot'])}</td>"
        f"<td>{row['effective_n']}</td><td>{row['known_n']}</td>"
        f"<td>{row['unknown_n']}</td>"
        f"<td>{score_text(row['mean_semantic_f1'])}</td>"
        f"<td>{score_text(row['mean_recall'])}</td>"
        f"<td>{score_text(row['mean_precision'])}</td>"
        f"<td>{row['witness_results']['pass']}/"
        f"{row['witness_results']['fail']}/"
        f"{row['witness_results']['unknown']}/"
        f"{row['witness_results']['not_assessed']}</td>"
        f"<td>{row['fault_findings']['contradictions']['findings']}/"
        f"{row['fault_findings']['ungrounded_additions']['findings']}/"
        f"{row['fault_findings']['overconstraints']['findings']}</td>"
        f"<td>{row['formally_valid_n']}</td>"
        f"<td>{row['formally_invalid_or_unsupported_n']}</td>"
        f"<td>{row['accepted_n']}/{row['rejected_proposals_n']}/"
        f"{row['no_op_carry_forwards_n']}</td>"
        "</tr>"
        for row in report["round_metrics"]
    )
    paired_rows = "\n".join(
        "<tr>"
        f"<td>{escape(row['item_id'])}</td>"
        f"<td>{escape(row['condition'])}</td>"
        f"<td>{escape(row['comparison'])}</td>"
        f"<td>{row['from_round']}→{row['to_round']}</td>"
        f"<td>{score_text(row['mean_delta'])}</td>"
        f"<td>{row['improved']}</td><td>{row['tied']}</td>"
        f"<td>{row['regressed']}</td><td>{row['unknown']}</td>"
        f"<td>{row['known_pairs']}/{row['planned_pairs']}</td>"
        "</tr>"
        for row in report["paired_changes"]
    )
    decision_rows = "\n".join(
        "<tr>"
        f"<td>{escape(row['item_id'])}</td>"
        f"<td>{escape(row['condition'])}</td><td>{row['round']}</td>"
        f"<td>{escape(row['slot'])}</td>"
        f"<td>{escape(str(row['accepted']))}</td>"
        f"<td>{escape(str(row['acceptance_reason']))}</td>"
        f"<td>{escape(str(row['rejected_proposal']))}</td>"
        f"<td>{escape(str(row['no_op']))}</td>"
        "</tr>"
        for row in report["appearances"]
    )
    counts = report["counts"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Roundwise v5 evaluation</title>
<style>body{{font:14px system-ui;margin:2rem}}table{{border-collapse:collapse}}
td,th{{border:1px solid #bbb;padding:.35rem}}.unknown{{color:#9a5b00}}</style>
</head><body><h1>Roundwise v5 semantic evaluation</h1>
<p>Status: <strong>{escape(report['status'])}</strong>. Unique candidates:
{counts['unique_candidates_complete']} complete,
<span class="unknown">{counts['unique_candidates_unknown']} unknown,
{counts['unique_candidates_failed']} failed,
{counts['unique_candidates_pending']} pending</span>.
v4 scores included: 0.</p>
<table><thead><tr><th>case</th><th>arm</th><th>round</th><th>trajectory</th>
<th>effective n</th><th>known</th><th>unknown</th><th>mean F1</th>
<th>recall</th><th>precision</th>
<th>witness pass/fail/unknown/not-assessed</th>
<th>fault contradiction/addition/overconstraint</th>
<th>formal valid</th><th>formal invalid/unsupported</th>
<th>accepted/rejected proposal/no-op</th></tr></thead>
<tbody>{rows}</tbody></table>
<h2>Paired retained-state change</h2>
<table><thead><tr><th>case</th><th>arm</th><th>comparison</th>
<th>rounds</th><th>mean ΔF1</th><th>improved</th><th>tied</th>
<th>regressed</th><th>unknown</th><th>known/planned</th></tr></thead>
<tbody>{paired_rows}</tbody></table>
<h2>All proposal and retained decisions</h2>
<table><thead><tr><th>case</th><th>arm</th><th>round</th><th>slot</th>
<th>accepted</th><th>acceptance reason</th><th>rejected proposal</th>
<th>no-op</th></tr></thead><tbody>{decision_rows}</tbody></table>
<h2>Limitations</h2><ul>{''.join(f'<li>{escape(x)}</li>' for x in report['limitations'])}</ul>
</body></html>""", encoding="utf-8")


def evaluate_v5_artifact(
        input_root: Path, reviewed_input_manifest_sha256: str, out: Path,
        annotations_path: Path, llm: ChatLLM, meter: Meter, *,
        judge_id: str, transport: dict, resume: bool = False) -> dict:
    """Evaluate every frozen candidate once; stop on the first uncertain record."""
    validated = validate_v5_input_artifact(
        input_root, reviewed_input_manifest_sha256, annotations_path)
    frozen_transport = validated["config"]["execution_contract"]
    validate_v5_execution_contract(transport, frozen_transport)
    if judge_id != frozen_transport["model"]:
        raise ValueError("v5 judge differs from frozen execution contract")
    config = {
        "schema_version": 1,
        "evaluator_version": EVALUATOR_VERSION,
        "input": str(Path(input_root).resolve()),
        "input_full_manifest_sha256": reviewed_input_manifest_sha256,
        "judge_id": judge_id,
        "transport": frozen_transport,
        "retry_policy":
            "one bounded provider call per request; no empty-response retry, "
            "response repair, schema retry, reroll, or imputation",
        "v4_scores_imported": 0,
    }
    if out.exists():
        if not resume:
            raise FileExistsError(
                f"evaluation output exists; use --resume: {out}")
        if read_json(out / "evaluation_config.json") != config:
            raise ValueError("v5 live output configuration drift")
    else:
        out.mkdir(parents=True)
        write_json(out / "evaluation_config.json", config)
        write_json(out / "input_binding.json", {
            "input": config["input"],
            "full_manifest_sha256": reviewed_input_manifest_sha256,
            "file_count": validated["file_count"],
            "parent": validated["config"]["parent"],
            "parent_full_manifest_sha256":
                validated["config"]["parent_full_manifest_sha256"],
        })

    item_map = {item.item_id: item for item in validated["items"]}
    results: dict[str, dict] = {}
    for result_path in sorted((out / "results").glob("*/*.json")):
        result = read_json(result_path)
        key = f"{result.get('item_id')}:{result.get('candidate_sha256')}"
        if (result_path.stem != result.get("candidate_sha256")
                or key in results
                or result.get("evaluator_version") != EVALUATOR_VERSION
                or result.get("input_full_manifest_sha256")
                != reviewed_input_manifest_sha256):
            raise ValueError("uncertain or mismatched v5 result checkpoint")
        results[key] = result

    def checkpoint(stop_error=None):
        report = build_v5_report(
            validated["cohort"], results, validated["capacity"],
            stop_error=stop_error)
        report["usage"] = meter.to_dict()
        write_json(out / "progress.json", report)
        render_v5_html(report, out / "report.html")
        return report

    for entry in validated["cohort"]["entries"]:
        key = f"{entry['item_id']}:{entry['candidate_sha256']}"
        if key in results:
            if results[key].get("status") != "complete":
                if results[key].get("status") == "inventory_unknown":
                    continue
                raise RuntimeError("cached v5 candidate failure is final; no reroll")
            continue
        item = item_map[entry["item_id"]]
        candidate = (
            validated["root"] / entry["candidate_artifact"]
        ).read_text(encoding="utf-8")
        if entry.get("inventory_status") == "unknown":
            result = {
                "schema_version": 1,
                "status": "inventory_unknown",
                "item_id": entry["item_id"],
                "candidate_sha256": entry["candidate_sha256"],
                "evaluator_version": EVALUATOR_VERSION,
                "input_full_manifest_sha256":
                    reviewed_input_manifest_sha256,
                "inventory_error": entry["inventory_error"],
                "score": {
                    "metric_version": METRIC_VERSION,
                    "evaluator_version": EVALUATOR_VERSION,
                    "candidate_sha256": entry["candidate_sha256"],
                    "recall": None,
                    "precision": None,
                    "semantic_f1": None,
                    "score_complete": False,
                    "recall_denominator": sum(
                        row["scope"] == "protocol"
                        for row in item.annotation["requirements"]),
                    "precision_denominator": None,
                    "unknown_recall": None,
                    "unknown_precision": None,
                    "inventory_status": "unknown",
                },
                "model_calls": 0,
            }
            result_path = (
                out / "results" / entry["item_id"] /
                f"{entry['candidate_sha256']}.json")
            write_json(result_path, result)
            results[key] = result
            checkpoint()
            continue
        inventory = read_json(validated["root"] / entry["inventory"])
        plan = read_json(validated["root"] / entry["plan"])
        result_path = (
            out / "results" / entry["item_id"] /
            f"{entry['candidate_sha256']}.json")
        try:
            evaluation = evaluate_v5_candidate(
                item, candidate, inventory, plan, llm, meter,
                judge_id=judge_id, cache_root=out / "cache",
                transport=transport)
            result = {
                **evaluation,
                "item_id": entry["item_id"],
                "evaluator_version": EVALUATOR_VERSION,
                "input_full_manifest_sha256":
                    reviewed_input_manifest_sha256,
            }
            write_json(result_path, result)
            results[key] = result
            checkpoint()
        except Exception as exc:
            failed = {
                "schema_version": 1,
                "status": "failed",
                "item_id": entry["item_id"],
                "candidate_sha256": entry["candidate_sha256"],
                "evaluator_version": EVALUATOR_VERSION,
                "input_full_manifest_sha256":
                    reviewed_input_manifest_sha256,
                "error": f"{type(exc).__name__}: {exc}",
                "score": None,
                "retry_policy": "failure is final; no reroll or imputation",
            }
            write_json(result_path, failed)
            results[key] = failed
            report = checkpoint(failed["error"])
            write_json(out / "evaluation_stop.json", {
                "status": "stopped",
                "failed_candidate": key,
                "error": failed["error"],
                "report": "progress.json",
                "usage": meter.to_dict(),
            })
            raise RuntimeError(failed["error"]) from exc

    report = checkpoint()
    write_json(out / "complete.json", {
        "schema_version": 1,
        "status": report["status"],
        "evaluator_version": EVALUATOR_VERSION,
        "input_full_manifest_sha256": reviewed_input_manifest_sha256,
        "unique_candidates": report["counts"]["unique_candidates_complete"],
        "usage": meter.to_dict(),
        "report": "progress.json",
        "html": "report.html",
    })
    payload = {
        name: value for name, value in file_manifest(out).items()
        if name != "payload_manifest.json"
    }
    write_json(out / "payload_manifest.json", {
        "schema_version": 1,
        "excludes": ["payload_manifest.json"],
        "files": payload,
        "payload_manifest_sha256": json_digest(payload),
    })
    full = file_manifest(out)
    return {
        "out": str(out.resolve()),
        "status": report["status"],
        "file_count": len(full),
        "full_manifest_sha256": json_digest(full),
        "report": report,
    }


def create_parser() -> argparse.ArgumentParser:
    from experiments.intent_loop.benchmark.roundwise import DEFAULT_ANNOTATIONS

    parser = argparse.ArgumentParser(
        description=(
            "Prepare or execute the versioned batched v5 semantic evaluator. "
            "Preparation is offline; evaluation requires explicit paid-call "
            "authorization."))
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser(
        "prepare", help="Freeze requests and capacity plan; zero model calls")
    prepare.add_argument("--parent", type=Path, required=True)
    prepare.add_argument("--parent-manifest-sha256", required=True)
    prepare.add_argument("--out", type=Path, required=True)
    prepare.add_argument(
        "--annotations", type=Path, default=DEFAULT_ANNOTATIONS)

    evaluate = commands.add_parser(
        "evaluate", help="Run a reviewed frozen v5 input artifact")
    evaluate.add_argument("--input", type=Path, required=True)
    evaluate.add_argument("--input-manifest-sha256", required=True)
    evaluate.add_argument("--out", type=Path, required=True)
    evaluate.add_argument(
        "--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    evaluate.add_argument("--endpoint", required=True)
    evaluate.add_argument("--judge", default=FROZEN_JUDGE_MODEL)
    evaluate.add_argument(
        "--max-completion-tokens", type=int,
        default=FROZEN_MAX_COMPLETION_TOKENS)
    evaluate.add_argument(
        "--api-version", default=FROZEN_API_VERSION)
    evaluate.add_argument("--resume", action="store_true")
    evaluate.add_argument("--authorized-live", action="store_true")
    return parser


def main() -> int:
    args = create_parser().parse_args()
    if args.command == "prepare":
        result = prepare_v5_input_artifact(
            args.parent, args.parent_manifest_sha256, args.out,
            args.annotations)
        print(json.dumps(result, indent=2))
        return 0

    if not args.authorized_live:
        raise SystemExit("Refusing v5 model calls without --authorized-live")
    # The complete external and transitive lineage guard runs before adapters.
    validated = validate_v5_input_artifact(
        args.input, args.input_manifest_sha256, args.annotations)
    actual_transport = {
        **v5_execution_contract(),
        "endpoint": args.endpoint,
        "model": args.judge,
        "api_version": args.api_version,
        "max_completion_tokens": args.max_completion_tokens,
    }
    validate_v5_execution_contract(
        actual_transport, validated["config"]["execution_contract"])

    from experiments.intent_loop.settings import Settings

    settings = Settings(
        provider="azure",
        endpoint=args.endpoint,
        model=args.judge,
        judge_model=args.judge,
        api_version=args.api_version,
        max_tokens=args.max_completion_tokens,
    )
    meter = Meter()
    llm = create_v5_live_adapter(
        settings, meter, validated["config"]["execution_contract"])
    result = evaluate_v5_artifact(
        args.input, args.input_manifest_sha256, args.out,
        args.annotations, llm, meter, judge_id=args.judge,
        transport=actual_transport, resume=args.resume)
    print(json.dumps({
        key: result[key] for key in (
            "out", "status", "file_count", "full_manifest_sha256")
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
