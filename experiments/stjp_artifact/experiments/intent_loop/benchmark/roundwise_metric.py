"""Versioned syntax-anchored semantic F1 for roundwise protocol evaluation.

The precision denominator is extracted deterministically from protocol syntax.
The independent judge may assess immutable units, but cannot add, remove, split,
merge, or deduplicate them.  This is an evidence-accounting metric, not a proof
that a model's semantic judgment is correct.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re
from typing import Iterable

from experiments.intent_loop.benchmark.dataset import Item, digest, json_digest, witness_scope
from experiments.intent_loop.benchmark.evidence_catalog import (
    build_evidence_catalog, exact_source_provenance,
    immutable_anchor_provenance, resolve_evidence_ids,
)
from experiments.seam_bench.t0.artifact_validation import validate_refinement_sidecar
from experiments.seam_bench.t0.drafter import split_guard_sidecar
from stjp_core.compiler.scr_ast import (
    Choice, Continue, Msg, Rec, ScrParseError, Seq, parse_protocol, strip_comments,
)

INVENTORY_VERSION = "scribble-syntax-commitments-v3"
METRIC_VERSION = "semantic-f1-syntax-inventory-v3"
PARTIAL_CREDIT = 0.5
SOURCE_ID_EVALUATOR_VERSION = "blind-syntax-inventory-judge-v4"
SOURCE_ID_SCHEMA_VERSION = "source-id-evidence-v1"
VERDICTS = frozenset({"yes", "partial", "no", "unknown"})
WITNESS_VERDICTS = frozenset({"pass", "fail", "unknown", "not_assessed"})
FAULT_RULES = {
    "contradictions": {
        "requirement": ("verdict", "recall"),
        "commitment": ("compatibility", "precision compatibility"),
    },
    "ungrounded_additions": {
        "commitment": ("grounding", "precision grounding"),
    },
    "overconstraints": {
        "commitment": ("compatibility", "precision compatibility"),
    },
}


class InventoryError(ValueError):
    """Candidate syntax cannot be completely inventoried."""


@dataclass(frozen=True)
class Commitment:
    commitment_id: str
    category: str
    canonical: str
    anchor: str
    anchor_sha256: str
    context: tuple[str, ...]
    details: dict


def _stable_id(category: str, canonical: str) -> str:
    short = hashlib.sha256(f"{category}\0{canonical}".encode()).hexdigest()[:20]
    return f"{INVENTORY_VERSION}:{category}:{short}"


def _node_text(node) -> str:
    if isinstance(node, Msg):
        return f"{node.label}({node.payload}) from {node.frm} to {node.to};"
    if isinstance(node, Continue):
        return f"continue {node.name};"
    if isinstance(node, Rec):
        return f"rec {node.name}"
    if isinstance(node, Choice):
        return f"choice at {node.role}"
    raise InventoryError(f"Unsupported AST node: {type(node).__name__}")


def _first_messages(node) -> list[Msg]:
    if isinstance(node, Msg):
        return [node]
    if isinstance(node, Continue):
        return []
    if isinstance(node, Rec):
        return _first_messages(node.body)
    if isinstance(node, Choice):
        return [m for branch in node.branches for m in _first_messages(branch)]
    if isinstance(node, Seq):
        for item in node.items:
            found = _first_messages(item)
            if found:
                return found
        return []
    raise InventoryError(f"Unsupported AST node: {type(node).__name__}")


def _message_key(message: Msg) -> str:
    return f"{message.frm}->{message.to}:{message.label}({message.payload})"


def _branch_context(context: tuple[str, ...], choice: Choice, index: int,
                    branch: Seq) -> tuple[str, ...]:
    entries = [_message_key(message) for message in _first_messages(branch)]
    if not entries:
        raise InventoryError(f"choice at {choice.role} has an empty branch")
    signature = hashlib.sha256(json.dumps(entries).encode()).hexdigest()[:10]
    return context + (f"choice:{choice.role}:{index}:{signature}",)


def _add(rows: list[Commitment], seen: set[tuple[str, str]], category: str,
         canonical: str, anchor: str, context: tuple[str, ...], details: dict) -> None:
    key = category, canonical
    if key in seen:
        return
    seen.add(key)
    rows.append(Commitment(
        _stable_id(category, canonical), category, canonical, anchor,
        digest(anchor.encode()), context, details,
    ))


def _walk(node, rows: list[Commitment], seen: set[tuple[str, str]],
          context: tuple[str, ...] = ()) -> None:
    if isinstance(node, Seq):
        for item in node.items:
            _walk(item, rows, seen, context)
        return
    if isinstance(node, Msg):
        canonical = json.dumps({"context": context, "message": _message_key(node)},
                               sort_keys=True)
        _add(rows, seen, "message", canonical, _node_text(node), context, {
            "sender": node.frm, "receiver": node.to, "label": node.label,
            "payload": node.payload,
        })
        return
    if isinstance(node, Rec):
        canonical = json.dumps({"context": context, "name": node.name}, sort_keys=True)
        _add(rows, seen, "recursion", canonical, _node_text(node), context,
             {"name": node.name})
        _walk(node.body, rows, seen, context + (f"rec:{node.name}",))
        return
    if isinstance(node, Continue):
        canonical = json.dumps({"context": context, "name": node.name}, sort_keys=True)
        _add(rows, seen, "continue", canonical, _node_text(node), context,
             {"name": node.name})
        return
    if isinstance(node, Choice):
        branch_signatures = []
        for index, branch in enumerate(node.branches):
            entries = [_message_key(m) for m in _first_messages(branch)]
            if not entries:
                raise InventoryError(f"choice at {node.role} has an empty branch")
            branch_signatures.append(entries)
            branch_context = _branch_context(context, node, index, branch)
            _walk(branch, rows, seen, branch_context)
        canonical = json.dumps({"context": context, "role": node.role,
                                "branches": branch_signatures}, sort_keys=True)
        _add(rows, seen, "branch", canonical, _node_text(node), context, {
            "decider": node.role, "branches": branch_signatures,
        })
        return
    raise InventoryError(f"Unsupported AST node: {type(node).__name__}")


def _dependency_context(before: tuple[str, ...],
                        after: tuple[str, ...]) -> tuple[str, ...]:
    """Keep the most specific branch path involved in a causal edge."""
    merged = list(before)
    merged.extend(part for part in after if part not in merged)
    return tuple(merged)


def _causal_walk(node, states: list[dict[str, tuple[Msg, tuple[str, ...]]]],
                 rows: list[Commitment], seen: set[tuple[str, str]],
                 context: tuple[str, ...] = (),
                 active_recursions: tuple[str, ...] = ()) -> list[dict]:
    """Extract immediate MPST participant-causality, not textual adjacency.

    Each interaction advances the local order of its sender and receiver. Its
    immediate causal predecessors are those participants' latest interactions,
    even across intervening participant-disjoint actions. Choice paths remain
    separate so dependencies entering or leaving a branch keep that branch's
    context.
    """
    if isinstance(node, Seq):
        current = states
        for item in node.items:
            current = _causal_walk(
                item, current, rows, seen, context, active_recursions)
        return current
    if isinstance(node, Msg):
        output = []
        for state in states:
            predecessors = {}
            for participant in (node.frm, node.to):
                previous = state.get(participant)
                if previous is not None:
                    key = (_message_key(previous[0]), previous[1])
                    predecessors[key] = previous
            for previous, previous_context in predecessors.values():
                before, after = _message_key(previous), _message_key(node)
                if before == after:
                    continue
                edge_context = _dependency_context(previous_context, context)
                shared = sorted(
                    {previous.frm, previous.to} & {node.frm, node.to})
                if not shared:
                    raise InventoryError("internal non-causal dependency")
                canonical = json.dumps({
                    "context": edge_context, "before": before, "after": after,
                    "shared_participants": shared,
                }, sort_keys=True)
                _add(
                    rows, seen, "control_dependency", canonical,
                    f"{_node_text(previous)} "
                    f"PARTICIPANT_LOCAL_BEFORE({','.join(shared)}) "
                    f"{_node_text(node)}",
                    edge_context,
                    {"before": before, "after": after,
                     "shared_participants": shared,
                     "basis": "immediate participant-local MPST causality"},
                )
            updated = dict(state)
            event = (node, context)
            updated[node.frm] = event
            updated[node.to] = event
            output.append(updated)
        return output
    if isinstance(node, Choice):
        output = []
        for index, branch in enumerate(node.branches):
            branch_context = _branch_context(context, node, index, branch)
            output.extend(_causal_walk(
                branch, [dict(state) for state in states], rows, seen,
                branch_context, active_recursions))
        return output
    if isinstance(node, Rec):
        return _causal_walk(
            node.body, states, rows, seen, context + (f"rec:{node.name}",),
            active_recursions + (node.name,))
    if isinstance(node, Continue):
        if node.name not in active_recursions:
            raise InventoryError(
                f"continue targets inactive recursion: {node.name}")
        # A continuation transfers control to its named recursion and cannot
        # reach any following item on this unfolding. Recursion/continue units
        # represent the loop; this finite causal inventory intentionally does
        # not synthesize cross-iteration message dependencies.
        return []
    raise InventoryError(f"Unsupported AST node: {type(node).__name__}")


def _refinement_units(protocol: str, refn: str | None, rows: list[Commitment],
                      seen: set[tuple[str, str]]) -> None:
    if refn is None:
        return
    ok, diagnostic = validate_refinement_sidecar(protocol, refn)
    if not ok:
        raise InventoryError(diagnostic)
    sections: list[list[str]] = []
    current: list[str] = []
    for raw in refn.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        is_header = line.startswith("[")
        if is_header and current:
            sections.append(current)
            current = []
        current.append(line)
    if current:
        sections.append(current)
    if not sections:
        raise InventoryError("empty refinement inventory")
    for section in sections:
        anchor = "\n".join(section)
        canonical = json.dumps(section, ensure_ascii=False)
        _add(rows, seen, "value_refinement", canonical, anchor, (),
             {"clauses": section})


_PREFIX_DECL_RE = re.compile(
    r"\s*(?:"
    r"(?P<module>module\s+[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\s*;)"
    r"|"
    r"(?P<data>data\s+<[^>\r\n]+>\s+\"[^\"\r\n]+\"\s+from\s+"
    r"\"[^\"\r\n]+\"\s+as\s+[A-Za-z_]\w*\s*;)"
    r")",
    re.IGNORECASE,
)


def _assert_protocol_envelope(protocol: str) -> list[dict[str, str]]:
    """Allowlist every byte outside the one supported global protocol."""
    if re.search(r"@use\b", protocol, re.IGNORECASE):
        raise InventoryError("unsupported composition directive in prefix comments")
    text = strip_comments(protocol)
    starts = list(re.finditer(r"\bglobal\s+protocol\b", text))
    if len(starts) != 1:
        raise InventoryError("candidate must contain exactly one global protocol")
    opening = text.find("{", starts[0].end())
    if opening < 0:
        raise InventoryError("global protocol has no body")
    prefix = text[:starts[0].start()]
    declarations = []
    position = 0
    while position < len(prefix):
        if not prefix[position:].strip():
            break
        declaration = _PREFIX_DECL_RE.match(prefix, position)
        if declaration is None:
            excerpt = prefix[position:].strip()[:80]
            raise InventoryError(f"unsupported prefix syntax near: {excerpt!r}")
        kind = "module" if declaration.group("module") else "data"
        declarations.append({
            "kind": kind,
            "text": (declaration.group(kind) or "").strip(),
        })
        position = declaration.end()
    modules = [row for row in declarations if row["kind"] == "module"]
    if len(modules) > 1:
        raise InventoryError("unsupported prefix: multiple module declarations")
    if modules and declarations[0]["kind"] != "module":
        raise InventoryError("unsupported prefix: module declaration must be first")
    depth = 0
    closing = None
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth < 0:
                raise InventoryError("unbalanced protocol braces")
            if depth == 0:
                closing = index
                break
    if closing is None:
        raise InventoryError("unclosed global protocol body")
    if text[closing + 1:].strip():
        raise InventoryError("unsupported trailing syntax after global protocol")
    return declarations


def extract_commitments(candidate: str) -> dict:
    """Return the complete fixed precision inventory or fail explicitly."""
    if not isinstance(candidate, str) or not candidate.strip():
        raise InventoryError("candidate is empty")
    protocol, refn = split_guard_sidecar(candidate)
    prefix_declarations = _assert_protocol_envelope(protocol)
    try:
        name, roles, body = parse_protocol(protocol)
    except ScrParseError as exc:
        raise InventoryError(f"unsupported or malformed Scribble syntax: {exc}") from exc
    if not roles:
        raise InventoryError("protocol has no roles")
    rows: list[Commitment] = []
    seen: set[tuple[str, str]] = set()
    _walk(body, rows, seen)
    _causal_walk(body, [{}], rows, seen)
    _refinement_units(protocol, refn, rows, seen)
    if not rows:
        raise InventoryError("candidate produced an empty commitment inventory")
    ids = [row.commitment_id for row in rows]
    if len(ids) != len(set(ids)):
        raise InventoryError("commitment ID collision")
    return {
        "schema_version": 1,
        "inventory_version": INVENTORY_VERSION,
        "candidate_sha256": digest(candidate.encode()),
        "protocol_name": name,
        "roles": roles,
        "prefix_declarations": prefix_declarations,
        "units": [asdict(row) for row in rows],
        "unit_count": len(rows),
        "deduplication": (
            "Exact canonical duplicates within the same control-flow context and "
            "category collapse to one unit. Branch contexts remain distinct."
        ),
        "supported_subset": (
            "allowlisted module/data prefix declarations; one global protocol "
            "containing messages, nested choice/or, rec/continue, comments, and "
            "validated refinement sidecars. Imports, auxiliary protocols, @use "
            "composition, and every other construct fail closed"
        ),
        "causality": (
            "Immediate participant-local MPST causality: an interaction depends "
            "on the latest prior interaction of its sender and receiver across "
            "intervening independent actions; choice paths retain branch context. "
            "continue is non-fallthrough. Explicit recursion and continue units "
            "represent looping; no cross-iteration message edge is synthesized."
        ),
    }


def _rows_exact(rows: object, expected: Iterable[str], id_key: str, label: str) -> dict:
    if not isinstance(rows, list):
        raise ValueError(f"{label} must be a list")
    expected = list(expected)
    mapped = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{label} rows must be objects")
        key = row.get(id_key)
        if not isinstance(key, str) or key in mapped:
            raise ValueError(f"missing or duplicate {label} ID: {key}")
        mapped[key] = row
    if set(mapped) != set(expected):
        raise ValueError(
            f"{label} IDs must exactly match fixed denominator; "
            f"missing={sorted(set(expected)-set(mapped))}, "
            f"unknown={sorted(set(mapped)-set(expected))}"
        )
    return mapped


def _credit(verdict: str) -> float | None:
    if verdict == "yes":
        return 1.0
    if verdict == "partial":
        return PARTIAL_CREDIT
    if verdict == "no":
        return 0.0
    if verdict == "unknown":
        return None
    raise ValueError(f"invalid verdict: {verdict}")


def _require_evidence(row: dict, *, source: str, candidate: str | None = None,
                      candidate_anchor: str | None = None,
                      approved_quote: str | None = None) -> None:
    explanation = row.get("explanation")
    if not isinstance(explanation, str) or not explanation.strip():
        raise ValueError("every assessment needs a nonempty explanation")
    source_quote = row.get("source_quote", "")
    if not isinstance(source_quote, str):
        raise ValueError("source_quote must be text")
    if source_quote and source_quote not in source:
        raise ValueError("fabricated source grounding")
    if (row.get("grounding") in {"yes", "partial"} and not source_quote):
        raise ValueError("grounded precision verdict needs original-source evidence")
    if approved_quote is not None and source_quote != approved_quote:
        raise ValueError("recall evidence must use the approved original source quote")
    if candidate_anchor is not None:
        quote = row.get("candidate_anchor")
        if quote != candidate_anchor:
            raise ValueError("precision evidence must reproduce its immutable syntax anchor")
        local_order = re.fullmatch(
            r"(.*) PARTICIPANT_LOCAL_BEFORE\([^)]*\) (.*)",
            candidate_anchor,
            re.DOTALL,
        )
        anchors = list(local_order.groups()) if local_order else [candidate_anchor]
        if candidate is None or any(anchor not in candidate for anchor in anchors):
            raise ValueError("precision syntax anchor is not present in candidate")


def score_judgment(item: Item, candidate: str, inventory: dict, judgment: dict) -> dict:
    """Validate all bindings/evidence and compute recall, precision and F1.

    Any unknown verdict makes the corresponding component and F1 unavailable.
    Missing/extra/duplicate IDs and invalid evidence are evaluator errors.
    """
    if not isinstance(judgment, dict):
        raise ValueError("independent judgment must be an object")
    if judgment.get("error"):
        raise ValueError(f"independent judgment error: {judgment['error']}")
    bindings = {
        "item_id": item.item_id,
        "annotation_sha256": json_digest(item.annotation),
        "candidate_sha256": digest(candidate.encode()),
        "inventory_sha256": json_digest(inventory),
        "metric_version": METRIC_VERSION,
    }
    for key, value in bindings.items():
        if judgment.get(key) != value:
            raise ValueError(f"judgment binding mismatch: {key}")
    if inventory.get("candidate_sha256") != bindings["candidate_sha256"]:
        raise ValueError("inventory is not bound to candidate")
    if inventory.get("inventory_version") != INVENTORY_VERSION:
        raise ValueError("unsupported inventory version")
    requirements = {
        row["rid"]: row for row in item.annotation["requirements"]
        if row["scope"] == "protocol"
    }
    if not requirements:
        raise ValueError("empty protocol recall denominator")
    recall_rows = _rows_exact(judgment.get("recall"), requirements, "rid", "recall")
    unit_rows = inventory.get("units", [])
    if not isinstance(unit_rows, list):
        raise ValueError("inventory units must be a list")
    units = {row["commitment_id"]: row for row in unit_rows}
    if not units:
        raise ValueError("empty precision denominator")
    if (len(units) != len(unit_rows)
            or inventory.get("unit_count") != len(unit_rows)):
        raise ValueError("duplicate or inconsistent precision inventory")
    if not isinstance(judgment.get("judge"), str) or not judgment["judge"].strip():
        raise ValueError("independent judgment needs a judge identity")
    precision_rows = _rows_exact(
        judgment.get("precision"), units, "commitment_id", "precision")

    recall_credits = []
    normalized_recall = []
    for rid, requirement in requirements.items():
        row = dict(recall_rows[rid])
        if row.get("verdict") not in VERDICTS:
            raise ValueError(f"invalid recall verdict: {rid}")
        _require_evidence(row, source=item.intent,
                          approved_quote=requirement["source_quote"])
        recall_credits.append(_credit(row["verdict"]))
        normalized_recall.append(row)

    precision_credits = []
    normalized_precision = []
    for cid, unit in units.items():
        row = dict(precision_rows[cid])
        grounding, compatibility = row.get("grounding"), row.get("compatibility")
        if grounding not in VERDICTS or compatibility not in VERDICTS:
            raise ValueError(f"invalid precision verdict: {cid}")
        _require_evidence(row, source=item.intent, candidate=candidate,
                          candidate_anchor=unit["anchor"])
        parts = (_credit(grounding), _credit(compatibility))
        precision_credits.append(None if None in parts else min(parts))
        normalized_precision.append(row)

    witnesses = item.annotation["witnesses"]
    witness_map = _rows_exact(
        judgment.get("witnesses"), (w["wid"] for w in witnesses), "wid", "witness")
    normalized_witnesses = []
    for witness in witnesses:
        row = dict(witness_map[witness["wid"]])
        scope = witness_scope(witness, item.annotation["requirements"])
        verdict = row.get("verdict")
        allowed = {"not_assessed"} if scope == "external" else {
            "pass", "fail", "unknown"}
        if verdict not in allowed:
            raise ValueError(f"invalid witness verdict: {witness['wid']}")
        _require_evidence(row, source=item.intent)
        row["scope"] = scope
        normalized_witnesses.append(row)

    faults = {}
    for field, rules in FAULT_RULES.items():
        values = judgment.get(field)
        if not isinstance(values, list):
            raise ValueError(f"{field} must be a list")
        for finding in values:
            if (not isinstance(finding, dict)
                    or not isinstance(finding.get("evidence_id"), str)
                    or not isinstance(finding.get("explanation"), str)
                    or not finding["explanation"].strip()):
                raise ValueError(f"invalid evidence-bearing {field} finding")
            evidence_id = finding["evidence_id"]
            if evidence_id in requirements:
                id_kind = "requirement"
                assessment = recall_rows[evidence_id]
            elif evidence_id in units:
                id_kind = "commitment"
                assessment = precision_rows[evidence_id]
            else:
                raise ValueError(f"invalid evidence-bearing {field} finding")
            if id_kind not in rules:
                allowed = ", ".join(sorted(rules))
                raise ValueError(
                    f"{field} evidence_id kind must be one of: {allowed}")
            dimension, description = rules[id_kind]
            consistent = assessment.get(dimension) in {"no", "partial"}
            if not consistent:
                raise ValueError(
                    f"{field} finding requires no|partial {description} for "
                    f"{evidence_id}")
        faults[field] = values

    recall = (None if any(v is None for v in recall_credits)
              else 100 * sum(recall_credits) / len(recall_credits))
    precision = (None if any(v is None for v in precision_credits)
                 else 100 * sum(precision_credits) / len(precision_credits))
    f1 = (None if recall is None or precision is None else 0.0
          if recall + precision == 0 else 2 * recall * precision / (recall + precision))
    return {
        **bindings,
        "judge": judgment.get("judge"),
        "evaluator_version": judgment.get("evaluator_version"),
        "partial_credit": PARTIAL_CREDIT,
        "recall": recall,
        "precision": precision,
        "semantic_f1": f1,
        "score_complete": f1 is not None,
        "recall_denominator": len(recall_credits),
        "precision_denominator": len(precision_credits),
        "unknown_recall": sum(v is None for v in recall_credits),
        "unknown_precision": sum(v is None for v in precision_credits),
        "recall_assessments": normalized_recall,
        "precision_assessments": normalized_precision,
        "witnesses": normalized_witnesses,
        **faults,
        "limitation": (
            "Syntax anchors fix evidence units and denominator; they do not prove "
            "that the independent semantic judgments are correct."
        ),
    }


def _exact_keys(row: dict, expected: set[str], label: str) -> None:
    if set(row) != expected:
        raise ValueError(
            f"{label} keys differ from evaluator schema: "
            f"{sorted(set(row) ^ expected)}")


def score_judgment_v4(
        item: Item, candidate: str, inventory: dict, judgment: dict,
        catalog: dict | None = None) -> dict:
    """Validate source-ID evaluator v4 and compute unchanged v3 arithmetic."""
    if not isinstance(judgment, dict):
        raise ValueError("independent judgment must be an object")
    if judgment.get("error"):
        raise ValueError(f"independent judgment error: {judgment['error']}")
    catalog = catalog or build_evidence_catalog(item)
    bindings = {
        "item_id": item.item_id,
        "annotation_sha256": json_digest(item.annotation),
        "candidate_sha256": digest(candidate.encode()),
        "inventory_sha256": json_digest(inventory),
        "source_sha256": digest(item.intent.encode()),
        "source_catalog_sha256": catalog["catalog_sha256"],
        "metric_version": METRIC_VERSION,
    }
    for key, value in bindings.items():
        if judgment.get(key) != value:
            raise ValueError(f"judgment binding mismatch: {key}")
    if inventory.get("candidate_sha256") != bindings["candidate_sha256"]:
        raise ValueError("inventory is not bound to candidate")
    if inventory.get("inventory_version") != INVENTORY_VERSION:
        raise ValueError("unsupported inventory version")
    if not isinstance(judgment.get("judge"), str) or not judgment["judge"].strip():
        raise ValueError("independent judgment needs a judge identity")
    if judgment.get("evaluator_version") != SOURCE_ID_EVALUATOR_VERSION:
        raise ValueError("unsupported evaluator identity")
    if judgment.get("judge_schema_version") != SOURCE_ID_SCHEMA_VERSION:
        raise ValueError("unsupported judge schema identity")

    requirements = {
        row["rid"]: row for row in item.annotation["requirements"]
        if row["scope"] == "protocol"
    }
    if not requirements:
        raise ValueError("empty protocol recall denominator")
    recall_rows = _rows_exact(judgment.get("recall"), requirements, "rid", "recall")
    unit_rows = inventory.get("units", [])
    if not isinstance(unit_rows, list):
        raise ValueError("inventory units must be a list")
    units = {row["commitment_id"]: row for row in unit_rows}
    if not units:
        raise ValueError("empty precision denominator")
    if (len(units) != len(unit_rows)
            or inventory.get("unit_count") != len(unit_rows)):
        raise ValueError("duplicate or inconsistent precision inventory")
    precision_rows = _rows_exact(
        judgment.get("precision"), units, "commitment_id", "precision")

    recall_credits = []
    normalized_recall = []
    for rid, requirement in requirements.items():
        row = dict(recall_rows[rid])
        _exact_keys(row, {"rid", "verdict", "explanation"}, "recall row")
        if row.get("verdict") not in VERDICTS:
            raise ValueError(f"invalid recall verdict: {rid}")
        if not isinstance(row.get("explanation"), str) or not row["explanation"].strip():
            raise ValueError("every assessment needs a nonempty explanation")
        row["resolved_source_evidence"] = exact_source_provenance(
            item.intent, requirement["source_quote"], binding_id=rid)
        recall_credits.append(_credit(row["verdict"]))
        normalized_recall.append(row)

    precision_credits = []
    normalized_precision = []
    for cid, unit in units.items():
        row = dict(precision_rows[cid])
        _exact_keys(
            row,
            {"commitment_id", "grounding", "compatibility",
             "evidence_ids", "explanation"},
            "precision row",
        )
        grounding, compatibility = row.get("grounding"), row.get("compatibility")
        if grounding not in VERDICTS or compatibility not in VERDICTS:
            raise ValueError(f"invalid precision verdict: {cid}")
        if not isinstance(row.get("explanation"), str) or not row["explanation"].strip():
            raise ValueError("every assessment needs a nonempty explanation")
        resolved = resolve_evidence_ids(catalog, row["evidence_ids"])
        if grounding in {"yes", "partial"} and not resolved:
            raise ValueError("grounded precision verdict needs source or elaboration evidence")
        row["resolved_evidence"] = resolved
        row["resolved_candidate_anchor"] = immutable_anchor_provenance(unit)
        parts = (_credit(grounding), _credit(compatibility))
        precision_credits.append(None if None in parts else min(parts))
        normalized_precision.append(row)

    witnesses = item.annotation["witnesses"]
    witness_map = _rows_exact(
        judgment.get("witnesses"), (w["wid"] for w in witnesses), "wid", "witness")
    normalized_witnesses = []
    for witness in witnesses:
        row = dict(witness_map[witness["wid"]])
        _exact_keys(
            row, {"wid", "verdict", "evidence_ids", "explanation"}, "witness row")
        scope = witness_scope(witness, item.annotation["requirements"])
        verdict = row.get("verdict")
        allowed = {"not_assessed"} if scope == "external" else {
            "pass", "fail", "unknown"}
        if verdict not in allowed:
            raise ValueError(f"invalid witness verdict: {witness['wid']}")
        if not isinstance(row.get("explanation"), str) or not row["explanation"].strip():
            raise ValueError("every assessment needs a nonempty explanation")
        resolved = resolve_evidence_ids(catalog, row["evidence_ids"])
        if scope == "external" and resolved:
            raise ValueError("external witness evidence must remain unassessed")
        if scope != "external" and verdict in {"pass", "fail"} and not resolved:
            raise ValueError("assessed protocol witness needs source or elaboration evidence")
        row["resolved_evidence"] = resolved
        row["scope"] = scope
        normalized_witnesses.append(row)

    faults = {}
    for field, rules in FAULT_RULES.items():
        values = judgment.get(field)
        if not isinstance(values, list):
            raise ValueError(f"{field} must be a list")
        seen_findings = set()
        for finding in values:
            if not isinstance(finding, dict):
                raise ValueError(f"invalid evidence-bearing {field} finding")
            _exact_keys(
                finding, {"evidence_id", "explanation"}, f"{field} finding")
            evidence_id = finding.get("evidence_id")
            if (not isinstance(evidence_id, str)
                    or evidence_id in seen_findings
                    or not isinstance(finding.get("explanation"), str)
                    or not finding["explanation"].strip()):
                raise ValueError(f"invalid or duplicate evidence-bearing {field} finding")
            seen_findings.add(evidence_id)
            if evidence_id in requirements:
                id_kind, assessment = "requirement", recall_rows[evidence_id]
            elif evidence_id in units:
                id_kind, assessment = "commitment", precision_rows[evidence_id]
            else:
                raise ValueError(f"invalid evidence-bearing {field} finding")
            if id_kind not in rules:
                allowed_kinds = ", ".join(sorted(rules))
                raise ValueError(
                    f"{field} evidence_id kind must be one of: {allowed_kinds}")
            dimension, description = rules[id_kind]
            if assessment.get(dimension) not in {"no", "partial"}:
                raise ValueError(
                    f"{field} finding requires no|partial {description} for "
                    f"{evidence_id}")
        faults[field] = values

    recall = (None if any(v is None for v in recall_credits)
              else 100 * sum(recall_credits) / len(recall_credits))
    precision = (None if any(v is None for v in precision_credits)
                 else 100 * sum(precision_credits) / len(precision_credits))
    f1 = (None if recall is None or precision is None else 0.0
          if recall + precision == 0 else 2 * recall * precision / (recall + precision))
    return {
        **bindings,
        "judge": judgment["judge"],
        "evaluator_version": judgment["evaluator_version"],
        "judge_schema_version": judgment["judge_schema_version"],
        "partial_credit": PARTIAL_CREDIT,
        "recall": recall,
        "precision": precision,
        "semantic_f1": f1,
        "score_complete": f1 is not None,
        "recall_denominator": len(recall_credits),
        "precision_denominator": len(precision_credits),
        "unknown_recall": sum(v is None for v in recall_credits),
        "unknown_precision": sum(v is None for v in precision_credits),
        "recall_assessments": normalized_recall,
        "precision_assessments": normalized_precision,
        "witnesses": normalized_witnesses,
        **faults,
        "limitation": (
            "Fixed syntax units and source/elaboration IDs make evidence "
            "addressable but do not prove that a cited span entails the verdict "
            "or that the independent semantic judgment is correct."
        ),
    }
