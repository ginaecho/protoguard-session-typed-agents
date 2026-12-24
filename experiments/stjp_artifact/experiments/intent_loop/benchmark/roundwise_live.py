"""Independent live semantic judge for the roundwise F1 regime."""
from __future__ import annotations

import json

from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest, witness_scope
from experiments.intent_loop.benchmark.evidence_catalog import (
    CATALOG_VERSION, build_evidence_catalog,
)
from experiments.intent_loop.benchmark.roundwise_metric import (
    INVENTORY_VERSION, METRIC_VERSION, SOURCE_ID_EVALUATOR_VERSION,
    SOURCE_ID_SCHEMA_VERSION, score_judgment_v4,
)
from experiments.intent_loop.llm import ChatLLM, Meter
from experiments.intent_loop.schema import parse_json_block

EVALUATOR_VERSION = SOURCE_ID_EVALUATOR_VERSION
JUDGE_SCHEMA_VERSION = SOURCE_ID_SCHEMA_VERSION

JUDGE_SYSTEM = f"""You are an independent protocol evidence judge.
You receive an original task specification, its approved annotation, one
Scribble candidate, and a deterministic immutable syntax inventory.

You are blind to experimental arm and round. Never infer them. The inventory
({INVENTORY_VERSION}) fixes the precision denominator: return exactly one row
for every supplied commitment_id. Do not add, remove, split, merge, rename, or
deduplicate units. The recall denominator is exactly the protocol-scored
annotation requirement IDs. External requirements are not scored.

Frozen credit policy ({METRIC_VERSION}): yes=1, partial=0.5, no=0, unknown makes
the component unavailable. Use partial only when a unit is partly supported;
do not use it as confidence hedging.

Recall asks whether each annotated source obligation is implemented. Precision
asks BOTH whether each syntax unit is grounded in the original source or an
explicit allowed elaboration, and whether it is compatible (does not contradict
or overconstrain required behavior). A harmless implementation notification is
not automatically false. Where source leaves order unspecified, choosing an
order alone is not an overconstraint. Explicit order, concurrency,
order-independence, branches, authorizations, and values remain binding.
For a control_dependency anchor, PARTICIPANT_LOCAL_BEFORE(P...) means the two
interactions share participant(s) P and are ordered in those participants'
local actions. It does not assert an order between participant-disjoint
asynchronous sends.
External real-world truth is unassessed: judge only protocol expressiveness.

Evidence rules:
- Return IDs only. Never return source_quote or candidate_anchor fields.
- Recall evidence is bound locally to each approved requirement source quote.
- Precision evidence_ids may cite only supplied SRC-* original-source entries
  or ELAB-* annotation-derived allowed-elaboration entries. They are distinct
  provenance namespaces. Grounding yes|partial requires at least one ID.
- Candidate anchors are bound locally from the immutable syntax inventory.
- Witness evidence_ids use the same fixed catalogs. External witnesses must
  be not_assessed with an empty list.
- Every explanation is required and specific.
- Unknown is allowed but blocks a scalar F1.
- Witnesses with external scope must be not_assessed. For protocol/mixed
  witnesses assess only their protocol requirements.
- Fault findings are separate from F1 rows and use field-specific IDs:
  contradictions may cite a requirement ID only when recall is no|partial, or
  a commitment ID only when compatibility is no|partial;
  ungrounded_additions may cite only a commitment ID whose grounding is
  no|partial; overconstraints may cite only a commitment ID whose compatibility
  is no|partial. Requirement IDs are forbidden in the latter two fields. Any
  finding inconsistent with its cited row is an evaluator error.

Return exactly one JSON object with these keys:
{{"recall":[{{"rid":"...","verdict":"yes|partial|no|unknown",
"explanation":"..."}}],
"precision":[{{"commitment_id":"...","grounding":"yes|partial|no|unknown",
"compatibility":"yes|partial|no|unknown","evidence_ids":["SRC-L0001|ELAB-001"],
"explanation":"..."}}],
"witnesses":[{{"wid":"...","verdict":"pass|fail|unknown|not_assessed",
"evidence_ids":["SRC-L0001|ELAB-001"],"explanation":"..."}}],
"contradictions":[{{"evidence_id":"requirement_id|commitment_id per rule",
"explanation":"..."}}],
"ungrounded_additions":[{{"evidence_id":"commitment_id only",
"explanation":"..."}}],
"overconstraints":[{{"evidence_id":"commitment_id only",
"explanation":"..."}}]}}
No markdown and no other keys."""


def _judge_user(item: Item, candidate: str, inventory: dict,
                catalog: dict) -> str:
    annotation = item.annotation
    protocol_requirements = [
        row for row in annotation["requirements"] if row["scope"] == "protocol"
    ]
    witness_scopes = {
        row["wid"]: witness_scope(row, annotation["requirements"])
        for row in annotation["witnesses"]
    }
    return (
        f"=== ORIGINAL TASK SPECIFICATION ===\n{item.intent}\n\n"
        f"=== APPROVED ANNOTATION (interpretation context; ELAB entries are "
        f"annotation-derived, not original source) ===\n"
        f"{json.dumps(annotation, ensure_ascii=False, indent=2)}\n\n"
        f"=== FIXED ORIGINAL-SOURCE AND ALLOWED-ELABORATION CATALOGS ===\n"
        f"{json.dumps(catalog, ensure_ascii=False, indent=2)}\n\n"
        f"=== FIXED RECALL REQUIREMENTS ===\n"
        f"{json.dumps(protocol_requirements, ensure_ascii=False, indent=2)}\n\n"
        f"=== FIXED WITNESS SCOPES ===\n"
        f"{json.dumps(witness_scopes, ensure_ascii=False, indent=2)}\n\n"
        f"=== IMMUTABLE SYNTAX INVENTORY ===\n"
        f"{json.dumps(inventory, ensure_ascii=False, indent=2)}\n\n"
        f"=== CANDIDATE PROTOCOL ===\n{candidate}"
    )


def legacy_judge_frozen_config() -> dict:
    """Return the exact evaluator configuration persisted by the live parent."""
    return {
        "evaluator_version": EVALUATOR_VERSION,
        "judge_schema_version": JUDGE_SCHEMA_VERSION,
        "metric_version": METRIC_VERSION,
        "inventory_version": INVENTORY_VERSION,
        "judge_system": JUDGE_SYSTEM,
        "judge_system_sha256": digest(JUDGE_SYSTEM.encode()),
    }


def judge_frozen_config(items=()) -> dict:
    """Return the complete deterministic evaluator configuration."""
    return {
        **legacy_judge_frozen_config(),
        "judge_user_prompt_version": "source-id-evidence-user-prompt-v1",
        "source_catalog_version": CATALOG_VERSION,
        "source_catalog_sha256": {
            item.item_id: build_evidence_catalog(item)["catalog_sha256"]
            for item in items
        },
    }


def make_roundwise_judge(llm: ChatLLM, meter: Meter, judge_id: str, items=()):
    if not isinstance(judge_id, str) or not judge_id.strip():
        raise ValueError("judge_id is required")

    def judge(item: Item, candidate: str, inventory: dict) -> dict:
        annotation = item.annotation
        catalog = build_evidence_catalog(item)
        user = _judge_user(item, candidate, inventory, catalog)
        base = {
            "item_id": item.item_id,
            "annotation_sha256": json_digest(annotation),
            "candidate_sha256": digest(candidate.encode()),
            "inventory_sha256": json_digest(inventory),
            "metric_version": METRIC_VERSION,
            "evaluator_version": EVALUATOR_VERSION,
            "judge": judge_id,
            "source_sha256": digest(item.intent.encode()),
            "source_catalog_sha256": catalog["catalog_sha256"],
            "system_prompt_sha256": digest(JUDGE_SYSTEM.encode()),
            "user_prompt_sha256": digest(user.encode()),
            "judge_schema_version": JUDGE_SCHEMA_VERSION,
        }
        before = meter.tokens_in, meter.tokens_out, meter.measured_calls
        reply = ""
        try:
            reply = llm.complete(JUDGE_SYSTEM, user, stage="roundwise_judge")
        except Exception as exc:  # provider failures remain explicit and cached
            return {
                **base, "raw_reply": reply,
                "error": f"{type(exc).__name__}: {exc}",
                "usage": {"tokens_in": None, "tokens_out": None, "usd": None},
            }
        measured = meter.measured_calls > before[2]
        usage = {
            "tokens_in": meter.tokens_in - before[0] if measured else None,
            "tokens_out": meter.tokens_out - before[1] if measured else None,
            "usd": None,
        }
        raw = {**base, "raw_reply": reply, "usage": usage}
        try:
            parsed = parse_json_block(reply)
            if not isinstance(parsed, dict):
                raise ValueError("judge response must be an object")
            allowed = {
                "recall", "precision", "witnesses", "contradictions",
                "ungrounded_additions", "overconstraints",
            }
            if set(parsed) != allowed:
                raise ValueError(
                    f"judge keys differ from schema: {sorted(set(parsed) ^ allowed)}")
            result = {**raw, **parsed}
            score = score_judgment_v4(
                item, candidate, inventory, result, catalog=catalog)
            return {**result, "validated_score": score}
        except (ValueError, TypeError, KeyError) as exc:
            return {**raw, "error": f"{type(exc).__name__}: {exc}"}

    judge.frozen_config = judge_frozen_config(items)
    def cache_identity(item: Item, candidate: str, inventory: dict) -> dict:
        catalog = build_evidence_catalog(item)
        user = _judge_user(item, candidate, inventory, catalog)
        return {
            "evaluator_version": EVALUATOR_VERSION,
            "judge_schema_version": JUDGE_SCHEMA_VERSION,
            "judge_id": judge_id,
            "system_prompt_sha256": digest(JUDGE_SYSTEM.encode()),
            "user_prompt_sha256": digest(user.encode()),
            "source_catalog_sha256": catalog["catalog_sha256"],
            "annotation_sha256": json_digest(item.annotation),
            "inventory_sha256": json_digest(inventory),
            "source_sha256": digest(item.intent.encode()),
            "candidate_sha256": digest(candidate.encode()),
        }

    judge.cache_identity = cache_identity
    return judge
