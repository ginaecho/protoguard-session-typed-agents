"""Versioned order-set normalization layered over the frozen v3 inventory."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import itertools
import json
import math

from experiments.intent_loop.benchmark.dataset import digest
from experiments.intent_loop.benchmark.roundwise_metric import (
    InventoryError,
    extract_commitments,
)
from experiments.seam_bench.t0.drafter import split_guard_sidecar
from stjp_core.compiler.scr_ast import (
    Choice, Continue, Msg, Rec, Seq, parse_protocol,
)


ORDER_SET_INVENTORY_VERSION = "scribble-order-set-commitments-v4"
ORDER_SET_METRIC_VERSION = "semantic-f1-order-set-inventory-v4"


@dataclass(frozen=True)
class OrderSetCommitment:
    commitment_id: str
    category: str
    canonical: str
    anchor: str
    anchor_sha256: str
    context: tuple[str, ...]
    details: dict


def _stable_id(category: str, canonical: str) -> str:
    short = hashlib.sha256(f"{category}\0{canonical}".encode()).hexdigest()[:20]
    return f"{ORDER_SET_INVENTORY_VERSION}:{category}:{short}"


def _message_key(message: Msg) -> str:
    return f"{message.frm}->{message.to}:{message.label}({message.payload})"


def _first_messages(node) -> list[Msg]:
    if isinstance(node, Msg):
        return [node]
    if isinstance(node, Continue):
        return []
    if isinstance(node, Rec):
        return _first_messages(node.body)
    if isinstance(node, Choice):
        return [
            message
            for branch in node.branches
            for message in _first_messages(branch)
        ]
    if isinstance(node, Seq):
        for item in node.items:
            found = _first_messages(item)
            if found:
                return found
        return []
    raise InventoryError(f"Unsupported AST node: {type(node).__name__}")


def _branch_context(
        context: tuple[str, ...], choice: Choice, index: int,
        branch: Seq) -> tuple[str, ...]:
    entries = [_message_key(message) for message in _first_messages(branch)]
    if not entries:
        raise InventoryError(f"choice at {choice.role} has an empty branch")
    signature = hashlib.sha256(json.dumps(entries).encode()).hexdigest()[:10]
    return context + (f"choice:{choice.role}:{index}:{signature}",)


def _ast_signature(node) -> object:
    if isinstance(node, Msg):
        return ["message", _message_key(node)]
    if isinstance(node, Continue):
        return ["continue", node.name]
    if isinstance(node, Rec):
        return ["rec", node.name, _ast_signature(node.body)]
    if isinstance(node, Choice):
        return [
            "choice", node.role,
            [_ast_signature(branch) for branch in node.branches],
        ]
    if isinstance(node, Seq):
        return ["sequence", [_ast_signature(item) for item in node.items]]
    raise InventoryError(f"Unsupported AST node: {type(node).__name__}")


def _iter_choices(node, context: tuple[str, ...] = ()):
    if isinstance(node, Seq):
        for item in node.items:
            yield from _iter_choices(item, context)
        return
    if isinstance(node, Rec):
        yield from _iter_choices(
            node.body, context + (f"rec:{node.name}",))
        return
    if isinstance(node, Choice):
        yield node, context
        for index, branch in enumerate(node.branches):
            yield from _iter_choices(
                branch, _branch_context(context, node, index, branch))


def _binding_event_key(event: dict) -> str:
    required = {"sender", "receiver", "label", "payload"}
    if not isinstance(event, dict) or set(event) != required:
        raise InventoryError(
            "order-set event must contain sender, receiver, label, payload")
    if any(not isinstance(event[key], str) or not event[key]
           for key in required):
        raise InventoryError("order-set event fields must be nonempty text")
    return (
        f"{event['sender']}->{event['receiver']}:"
        f"{event['label']}({event['payload']})"
    )


def _detect_order_set(choice: Choice, context: tuple[str, ...],
                      binding: dict) -> dict | None:
    if choice.role != binding.get("selector"):
        return None
    expected = tuple(_binding_event_key(row) for row in binding["events"])
    if len(expected) < 2 or len(set(expected)) != len(expected):
        raise InventoryError("order-set events must be distinct")
    if len(choice.branches) != math.factorial(len(expected)):
        return None

    observed = []
    branch_tokens = []
    tail_signature = None
    discriminator_receiver = binding.get("discriminator_receiver")
    for index, branch in enumerate(choice.branches):
        if not branch.items or not isinstance(branch.items[0], Msg):
            return None
        discriminator = branch.items[0]
        if (
                discriminator.frm != choice.role
                or discriminator.to != discriminator_receiver):
            return None
        ordered = []
        position = 1
        while position < len(branch.items) and isinstance(
                branch.items[position], Msg):
            key = _message_key(branch.items[position])
            if key not in expected:
                break
            ordered.append(key)
            position += 1
        if len(ordered) != len(expected) or set(ordered) != set(expected):
            return None
        current_tail = _ast_signature(Seq(branch.items[position:]))
        if tail_signature is None:
            tail_signature = current_tail
        elif current_tail != tail_signature:
            return None
        observed.append(tuple(ordered))
        branch_tokens.append(
            _branch_context(context, choice, index, branch)[-1])

    all_orders = set(itertools.permutations(expected))
    if set(observed) != all_orders:
        return None
    labels = [branch.items[0].label for branch in choice.branches]
    if len(set(labels)) != len(labels):
        return None
    return {
        "binding_id": binding["binding_id"],
        "requirement_id": binding["requirement_id"],
        "selector": choice.role,
        "discriminator_receiver": discriminator_receiver,
        "events": list(expected),
        "observed_orders": [list(order) for order in sorted(observed)],
        "required_order_count": len(all_orders),
        "branch_context_tokens": branch_tokens,
        "context": context,
    }


def extract_order_set_commitments(
        candidate: str, bindings: list[dict]) -> dict:
    """Normalize proven permutation-complete choices into semantic order sets."""
    if not isinstance(bindings, list) or not bindings:
        raise InventoryError("order-set bindings must be a nonempty list")
    base = extract_commitments(candidate)
    protocol, _refn = split_guard_sidecar(candidate)
    _name, _roles, body = parse_protocol(protocol)
    choices = list(_iter_choices(body))
    detected = []
    for binding in bindings:
        if not isinstance(binding, dict):
            raise InventoryError("order-set binding must be an object")
        required = {
            "binding_id", "requirement_id", "selector",
            "discriminator_receiver", "events",
        }
        if set(binding) != required:
            raise InventoryError("order-set binding keys differ")
        matches = [
            result
            for choice, context in choices
            if (result := _detect_order_set(choice, context, binding))
            is not None
        ]
        if len(matches) != 1:
            raise InventoryError(
                f"order-set binding {binding['binding_id']!r} matched "
                f"{len(matches)} choices, expected exactly one")
        detected.append(matches[0])

    token_to_group = {}
    internal_edges = set()
    for order_set in detected:
        group = f"order-set:{order_set['binding_id']}"
        for token in order_set["branch_context_tokens"]:
            if token in token_to_group:
                raise InventoryError("order-set branch belongs to two groups")
            token_to_group[token] = group
        events = set(order_set["events"])
        internal_edges.update(
            (order_set["binding_id"], before, after)
            for before in events for after in events if before != after
        )

    units = []
    seen: set[tuple[str, str]] = set()
    for unit in base["units"]:
        context = tuple(
            token_to_group.get(part, part)
            for part in unit.get("context", []))
        group_ids = {
            value.removeprefix("order-set:")
            for value in context if value.startswith("order-set:")
        }
        details = unit.get("details", {})
        if (
                unit["category"] == "control_dependency"
                and any(
                    (group_id, details.get("before"), details.get("after"))
                    in internal_edges
                    for group_id in group_ids)):
            continue
        canonical = json.dumps({
            "category": unit["category"],
            "context": context,
            "anchor": unit["anchor"],
            "details": details,
        }, ensure_ascii=False, sort_keys=True)
        key = unit["category"], canonical
        if key in seen:
            continue
        seen.add(key)
        units.append({
            **unit,
            "commitment_id": _stable_id(unit["category"], canonical),
            "canonical": canonical,
            "context": list(context),
        })

    for order_set in detected:
        canonical = json.dumps(order_set, ensure_ascii=False, sort_keys=True)
        anchor = f"choice at {order_set['selector']}"
        units.append(asdict(OrderSetCommitment(
            _stable_id("order_set", canonical),
            "order_set",
            canonical,
            anchor,
            digest(anchor.encode()),
            tuple(order_set["context"]),
            {
                **order_set,
                "complete": True,
                "assessment_rule": (
                    "Assess the complete allowed order set as one commitment. "
                    "Do not treat one member order as the only allowed order."),
            },
        )))

    return {
        **base,
        "inventory_version": ORDER_SET_INVENTORY_VERSION,
        "metric_version": ORDER_SET_METRIC_VERSION,
        "units": units,
        "unit_count": len(units),
        "order_sets": detected,
        "normalization": (
            "Permutation-complete choice branches share one semantic context. "
            "Exact duplicate units collapse after context normalization; "
            "internal member-order dependencies are replaced by one order_set "
            "commitment. Other messages and causal edges remain explicit."
        ),
    }
