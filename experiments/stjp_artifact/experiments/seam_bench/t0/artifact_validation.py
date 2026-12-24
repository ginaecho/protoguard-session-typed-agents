"""Offline artifact admission: structural validation plus sidecar well-formedness.

The real sidecar parser deliberately ignores unknown lines. This boundary checks
that every emitted line is consumed, then checks its parsed contracts against
the existing protocol extractor. It is NOT a proof of intent faithfulness,
predicate satisfiability/totality, branch coverage, or a universal loop bound.
Unsupported attachment shapes fail closed rather than becoming an empty policy.
"""
from __future__ import annotations

import ast
import inspect
from collections.abc import Callable

from experiments.seam_bench.t0.drafter import (
    GUARD_SIDECAR_SENTINEL, split_guard_sidecar)
from stjp_core.compiler.protocol_parser import parse_protocol
from stjp_core.compiler.refinement_checker import (
    SAFE_BUILTINS, SAFE_HELPERS, ChoiceGuard, Refinement,
    _CHOICE_HEADER_RE, _HEADER_RE,
    _validate_ast, parse_refn_text)

_GLOBALS = {**SAFE_BUILTINS, **SAFE_HELPERS}
_SORT_TYPES = {
    "String": "str", "string": "str", "str": "str",
    "Int": "int", "Integer": "int", "int": "int",
    "Double": "float", "Float": "float", "double": "float", "float": "float",
    "Bool": "bool", "Boolean": "bool", "bool": "bool",
}
_SUCCESS = "refinement syntax/attachment checks passed; not a semantic proof"


def _check_lines(text: str) -> None:
    """Reject ignored text and parser overwrites, using the parser's patterns."""
    section = None
    fields: set[str] = set()
    anchors: set[tuple[str, ...]] = set()
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        header = _HEADER_RE.fullmatch(line)
        choice = _CHOICE_HEADER_RE.fullmatch(line)
        if header or choice:
            if header:
                anchor = header.groups()
                if anchor in anchors:
                    raise ValueError(f"line {number}: duplicate payload guard {anchor}")
                anchors.add(anchor)
            section = "payload" if header else "choice"
            fields = set()
            continue
        key, sep, value = line.partition(":")
        allowed = {"type", "require"} if section == "payload" else (
            {"when", "require", "over"} if section == "choice" else set())
        if not sep or key not in allowed or not value.strip():
            raise ValueError(f"line {number}: unrecognized or empty refinement clause")
        if key in fields and not (section == "payload" and key == "require"):
            raise ValueError(f"line {number}: duplicate {key} clause")
        if key == "over" and any(not label.strip() for label in value.split(",")):
            raise ValueError(f"line {number}: empty choice alternative")
        fields.add(key)


def _known_type(node: ast.AST, bindings: dict[str, type]) -> type | None:
    """Reject definite scalar type errors, not data-dependent evaluation errors."""
    if isinstance(node, ast.Constant):
        return type(node.value)
    if isinstance(node, ast.Name):
        return bindings.get(node.id)
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            name = node.func.id
            if name == "len" and node.args:
                argument = _known_type(node.args[0], bindings)
                if argument in {int, float, bool}:
                    raise ValueError("len() applied to a scalar numeric/bool value")
            return {"int": int, "float": float, "str": str, "bool": bool,
                    "len": int, "no_count": int, "isinstance": bool,
                    "matches": bool, "startswith": bool, "endswith": bool,
                    "contains": bool}.get(name)
        if isinstance(node.func, ast.Attribute):
            receiver = _known_type(node.func.value, bindings)
            if receiver is not None and receiver is not str:
                raise ValueError("string method applied to a non-string value")
            return bool if node.func.attr in {"startswith", "endswith"} else str
    if isinstance(node, ast.Compare):
        operands = [node.left, *node.comparators]
        for left, op, right in zip(operands, node.ops, operands[1:]):
            lhs, rhs = _known_type(left, bindings), _known_type(right, bindings)
            if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                if lhs is not None and rhs is not None and not (
                    lhs is rhs is str or lhs in {int, float, bool} and rhs in {int, float, bool}
                ):
                    raise ValueError("incompatible types in ordered comparison")
        return bool
    if isinstance(node, ast.BinOp):
        lhs, rhs = _known_type(node.left, bindings), _known_type(node.right, bindings)
        if lhs is not None and rhs is not None:
            if lhs in {int, float, bool} and rhs in {int, float, bool}:
                return float if float in {lhs, rhs} or isinstance(node.op, ast.Div) else int
            if isinstance(node.op, ast.Add) and lhs is rhs is str:
                return str
            if isinstance(node.op, ast.Mult) and {lhs, rhs} == {str, int}:
                return str
            if isinstance(node.op, ast.Mod) and lhs is str:
                return str
            raise ValueError("incompatible types in arithmetic expression")
    if isinstance(node, ast.UnaryOp):
        operand = _known_type(node.operand, bindings)
        if isinstance(node.op, ast.Not):
            return bool
        if operand is not None and operand not in {int, float, bool}:
            raise ValueError("numeric unary operator applied to a nonnumeric value")
        return operand
    return None


def _check_expression(expression: str, names: set[str],
                      bindings: dict[str, type] | None = None) -> None:
    tree = ast.parse(expression, mode="eval")
    if not _validate_ast(tree):
        raise ValueError("unsafe refinement expression")
    unknown = {node.id for node in ast.walk(tree)
               if isinstance(node, ast.Name)} - names - _GLOBALS.keys()
    if unknown:
        raise ValueError(f"unknown expression names: {sorted(unknown)}")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            if not callable(_GLOBALS.get(node.func.id)):
                raise ValueError(f"non-callable expression name: {node.func.id}")
            try:
                signature = inspect.signature(_GLOBALS[node.func.id])
            except (ValueError, TypeError):
                pass  # Some builtins expose no signature.
            else:
                signature.bind(*([None] * len(node.args)))
        elif not isinstance(node.func, ast.Attribute):
            raise ValueError("unsupported expression call target")
    for node in ast.walk(tree):
        _known_type(node, bindings or {})


def validate_refinement_sidecar(
    protocol_text: str, refn_text: str | None, *, required: bool = False,
) -> tuple[bool, str]:
    """Check all supplied guards, including optional ones, without executing them.

    ``None`` means absent; an emitted empty/comments-only policy is invalid.
    Payload types use the runtime's str/int/float/bool coercions. Payload and
    choice guard formats are supported; other refinement entries are rejected.
    """
    if refn_text is None:
        if required:
            return False, (
                "missing required refinement-guard sidecar; append "
                f"{GUARD_SIDECAR_SENTINEL} followed by "
                "[Sender -> Receiver : MessageLabel], type: int, "
                "require: x > 0 on separate lines")
        return True, "no refinement sidecar supplied (optional)"
    try:
        _check_lines(refn_text)
        refinements = parse_refn_text(refn_text)
        if not refinements:
            raise ValueError("empty refinement sidecar (no parsed guards)")
        parsed = parse_protocol(protocol_text)
        edges: dict[tuple[str, str, str], set[str]] = {}
        identities: dict[str, set[tuple[str, str]]] = {}
        for message in parsed.messages:
            anchor = message.sender, message.receiver, message.message_name
            edges.setdefault(anchor, set()).add(message.payload_type)
            identities.setdefault(message.message_name, set()).add(
                (message.sender, message.receiver))
        labels = set(identities)
        for key, guard in refinements.items():
            if isinstance(guard, Refinement):
                if key not in edges:
                    raise ValueError(f"detached refinement anchor: {key}")
                if not guard.declared_type and not guard.predicates:
                    raise ValueError(f"empty payload guard: {key}")
                declared = guard.declared_type or "str"
                if declared not in {"str", "int", "float", "bool"}:
                    raise ValueError(f"unsupported refinement type: {declared}")
                for sort in edges[key]:
                    if _SORT_TYPES.get(sort) != declared:
                        raise ValueError(
                            f"refinement type {declared} does not match "
                            f"payload sort {sort!r} at {key}")
                for predicate in guard.predicates:
                    _check_expression(predicate, {"x"}, {
                        "x": {"str": str, "int": int, "float": float, "bool": bool}[declared]})
            elif isinstance(guard, ChoiceGuard):
                if guard.role not in parsed.roles or guard.role not in parsed.choice_roles:
                    raise ValueError(f"detached choice role: {guard.role}")
                if not guard.when or not guard.require or not guard.over:
                    raise ValueError("choice guard needs when, require, and safe over alternatives")
                if guard.require in guard.over:
                    raise ValueError("required choice label is also an over alternative")
                for label in [guard.require, *guard.over]:
                    if not any(sender == guard.role for sender, _ in identities.get(label, set())):
                        raise ValueError(f"choice label {label!r} is not sent by {guard.role}")
                observable = {label for label, pairs in identities.items()
                              if any(guard.role in pair for pair in pairs)}
                # Choice evidence is retained as raw strings by the runtime.
                _check_expression(guard.when, observable,
                                  {label: str for label in observable})
            else:
                raise ValueError(f"unsupported parsed refinement entry: {key}")
    except (ValueError, TypeError, SyntaxError, RecursionError, OverflowError) as exc:
        return False, f"refinement validation: {exc}"
    return True, _SUCCESS


def validate_artifact(
    text: str, *, validate_fn: Callable[[str], tuple[bool, str]],
    require_guard_sidecar: bool = False,
) -> tuple[bool, str]:
    """Keep the structural validator protocol-only; admit the whole artifact."""
    protocol, refn = split_guard_sidecar(text)
    ok, message = validate_fn(protocol)
    if not ok:
        return ok, message
    if GUARD_SIDECAR_SENTINEL in text:
        if text.count(GUARD_SIDECAR_SENTINEL) != 1 or not any(
            line.strip() == GUARD_SIDECAR_SENTINEL for line in text.splitlines()
        ):
            return False, "refinement validation: expected one standalone sidecar sentinel"
        refn = refn or ""
    ok, guard_message = validate_refinement_sidecar(
        protocol, refn, required=require_guard_sidecar)
    return (True, message) if ok else (False, guard_message)
