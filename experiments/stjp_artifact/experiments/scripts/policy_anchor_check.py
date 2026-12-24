"""Static anchor check for `.policy` sidecars against a drafted protocol.

This module answers exactly one question, entirely from text on disk: does
every positive event pattern named by a policy sidecar match at least one
edge of the drafted Scribble protocol? A policy whose `before:` / `after:` /
`count:` / `first:` / `second:` / `source:` / `declassify:` pattern matches
no protocol edge is unenforceable-by-construction, and the drafting loop
must refuse the draft rather than ship a policy that can never fire.

It is a static syntax-and-anchoring check, authored for this repository. It
reads protocol text and policy text and never observes, blocks, or
sequences anything. Policy *evaluation over traces* is upstream code and is
deliberately absent here.

Sidecar grammar (the subset needed for anchoring — mirrors the upstream
parser's sections and fields):

    [sequence]                  ordering obligation
    id: CAT_PAYMENT
    before: Buyer -> Escrow : FundEscrow
    after:  Escrow -> Seller : ReleasePayment

    [aggregate]  count: <edge>          max: N
    [separation] first: <edge>          second: <edge>
    [flow]       source: <edge>         forbidden_role: R | forbidden: <edge>
                 declassify: <edge>     (optional)

Edge patterns are written `Sender -> Receiver : Label`; each position
accepts `*` as a wildcard.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


class PolicyParseError(ValueError):
    pass


_EDGE_RE = re.compile(
    r"^\s*([\w*]+)\s*->\s*([\w*]+)\s*(?::\s*([\w*]+))?\s*$")
_SECTION_RE = re.compile(
    r"^\[\s*(flow|sequence|separation|aggregate)\s*\]\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class EdgePattern:
    """A (sender, receiver, label) pattern; '*' matches anything."""
    sender: str = "*"
    receiver: str = "*"
    label: str = "*"

    @staticmethod
    def parse(text: str) -> "EdgePattern":
        m = _EDGE_RE.match(text)
        if not m:
            raise PolicyParseError(
                f"bad edge pattern {text!r} — expected "
                f"'Sender -> Receiver : Label' (each position may be '*')")
        return EdgePattern(m.group(1), m.group(2), m.group(3) or "*")

    def matches(self, sender: str, receiver: str, label: str) -> bool:
        return ((self.sender == "*" or self.sender == sender)
                and (self.receiver == "*" or self.receiver == receiver)
                and (self.label == "*" or self.label == label))

    def __str__(self) -> str:
        return f"{self.sender} -> {self.receiver} : {self.label}"


@dataclass
class AnchoredPolicy:
    """One parsed policy, reduced to what anchoring needs: its id, kind, and
    the named event patterns that must each match a real protocol edge."""
    id: str
    kind: str
    patterns: list[tuple[str, EdgePattern]] = field(default_factory=list)


@dataclass
class PolicySet:
    policies: list[AnchoredPolicy] = field(default_factory=list)
    source_path: Path | None = None

    def __iter__(self):
        return iter(self.policies)

    def __len__(self):
        return len(self.policies)

    def __bool__(self):
        return bool(self.policies)


#: field name -> is it a positive anchor (must match an edge)? The upstream
#: anchor check treats these as positive: sequence before/after, aggregate
#: count, separation first/second, flow source/declassify. flow's
#: `forbidden` names an edge that must NOT occur, so it is not required to
#: match an edge of the drafted protocol.
_ANCHOR_FIELDS = {
    "sequence": ("before", "after"),
    "aggregate": ("count",),
    "separation": ("first", "second"),
    "flow": ("source", "declassify"),
}
_REQUIRED_FIELDS = {
    "sequence": ("before", "after"),
    "aggregate": ("count",),
    "separation": ("first", "second"),
    "flow": ("source",),
}


def parse_policy_text(text: str) -> PolicySet:
    policies: list[AnchoredPolicy] = []
    kind: str | None = None
    fields: dict[str, str] = {}
    n_anon = 0

    def _flush() -> None:
        nonlocal kind, fields, n_anon
        if kind is None:
            return
        n_anon += 1
        pid = fields.get("id", f"{kind.upper()[0]}{n_anon}")
        for req in _REQUIRED_FIELDS[kind]:
            if req not in fields:
                raise PolicyParseError(
                    f"policy {pid}: missing required field '{req}:'")
        patterns = [(name, EdgePattern.parse(fields[name]))
                    for name in _ANCHOR_FIELDS[kind] if name in fields]
        policies.append(AnchoredPolicy(id=pid, kind=kind, patterns=patterns))
        kind, fields = None, {}

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _SECTION_RE.match(line)
        if m:
            _flush()
            kind = m.group(1).lower()
            continue
        if kind is None:
            continue
        if ":" in line:
            key, val = line.split(":", 1)
            val = val.split("#", 1)[0].strip() if " #" in val else val.strip()
            fields[key.strip().lower()] = val
    _flush()
    return PolicySet(policies=policies)


def parse_policy_file(path: Path) -> PolicySet:
    ps = parse_policy_text(Path(path).read_text(encoding="utf-8"))
    ps.source_path = Path(path)
    return ps


def protocol_edges(protocol_path: Path) -> set[tuple[str, str, str]]:
    """Every (sender, receiver, label) edge of the drafted protocol."""
    from stjp_core.compiler.protocol_parser import parse_protocol_file
    parsed = parse_protocol_file(protocol_path)
    return {(m.sender, m.receiver, m.message_name) for m in parsed.messages}


def load_policy_material(case_dir: Path, meta: dict):
    """Return policies plus stable source metadata, or an empty policy set."""
    for name in ("v1.policy", "v1.scr.policy"):
        path = case_dir / "protocols" / name
        if path.is_file():
            raw = path.read_bytes()
            return parse_policy_file(path), str(path.relative_to(case_dir)), raw
    inline = meta.get("safety_policies")
    if inline:
        raw = str(inline).encode("utf-8")
        return parse_policy_text(str(inline)), "case.yaml:safety_policies", raw
    return PolicySet(policies=[]), "(none found)", b""


def policy_anchor_failures(policies: PolicySet,
                           edges: set[tuple[str, str, str]]) -> list[str]:
    """Find positive policy event patterns that match no protocol edge."""
    failures: list[str] = []
    for policy in policies:
        for name, pattern in policy.patterns:
            if not any(pattern.matches(*edge) for edge in edges):
                failures.append(
                    f"POLICY {policy.id}: {name} anchor [{pattern}] matches "
                    "no protocol edge")
    return failures
