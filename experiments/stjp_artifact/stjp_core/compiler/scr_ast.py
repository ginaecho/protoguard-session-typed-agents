"""scr_ast.py — a real (recursive-descent) parser for the Scribble subset the
benchmark's protocols use, producing a TREE.

WHY THIS EXISTS BESIDE `protocol_parser.py`. That module regex-scans a .scr and
returns flat lists: every message in document order, and every choice branch in
one flat list with no nesting. That is enough to describe a protocol whose
choices never nest, and it is what the LLM-facing paraphrase uses. It is NOT
enough to decide which messages a correct run must perform, because:

  * `ProtocolMessage.branch_context` is never filled — every message in the flat
    list claims to be top-level, so "is this edge inside a choice?" cannot be
    answered from it;
  * nested choices come back as N sibling branches with the nesting lost, so an
    unrolled/bounded protocol (round 2 inside round 1's revise branch) is
    indistinguishable from a 8-way choice; and
  * the same edge recurring in several rounds cannot be told apart.

Goal generation needs all three, so it parses with this module instead. The
runtime contract and the monitor do NOT use either parser — they use Scribble's
own `-fsm` projection (`efsm_parser.get_all_efsms`); this AST is a second,
independent derivation of the same source, which is what makes it useful as a
cross-check (`experiments/scripts/check_contract_consistency.py`).

FAIL LOUD. Every construct outside the supported subset raises `ScrParseError`.
A regex scanner silently returns whatever matched, which is the one behaviour a
gating step must not have.

Supported subset: `Label(Payload) from A to B;`, `choice at R { .. } or { .. }`
(any arity, nested), `rec X { .. }`, `continue X;`, `//` and `/* */` comments.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


class ScrParseError(Exception):
    """The .scr uses syntax this subset does not cover, or is malformed."""


# --------------------------------------------------------------------------
# AST
# --------------------------------------------------------------------------
@dataclass
class Msg:
    label: str
    payload: str
    frm: str
    to: str


@dataclass
class Choice:
    role: str
    branches: list["Seq"] = field(default_factory=list)


@dataclass
class Rec:
    name: str
    body: "Seq"


@dataclass
class Continue:
    name: str


@dataclass
class Seq:
    items: list = field(default_factory=list)


_MSG = re.compile(r"^(\w+)\s*\(\s*(\w*)\s*\)\s*from\s+(\w+)\s+to\s+(\w+)\s*;")
_CHOICE = re.compile(r"^choice\s+at\s+(\w+)\s*\{")
_REC = re.compile(r"^rec\s+(\w+)\s*\{")
_CONT = re.compile(r"^continue\s+(\w+)\s*;")
_OR = re.compile(r"^\}\s*or\s*\{")


def strip_comments(text: str) -> str:
    text = re.sub(r"//[^\n]*", "", text)
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def parse_protocol(scr_text: str) -> tuple[str, list[str], Seq]:
    """-> (protocol name, roles, body). Raises ScrParseError on anything the
    subset does not cover — never guesses."""
    text = strip_comments(scr_text)
    m = re.search(r"global\s+protocol\s+(\w+)\s*\(([^)]*)\)\s*\{", text, re.S)
    if not m:
        raise ScrParseError("no `global protocol Name(...) {` found")
    name, roles = m.group(1), re.findall(r"role\s+(\w+)", m.group(2))
    body_src = text[m.end():]

    pos = 0

    def parse_seq() -> Seq:
        nonlocal pos
        seq = Seq()
        while pos < len(body_src):
            rest = body_src[pos:].lstrip()
            pos = len(body_src) - len(rest)
            if not rest:
                break
            if rest.startswith("}"):
                break
            for rx, make in ((_MSG, "msg"), (_REC, "rec"),
                             (_CHOICE, "choice"), (_CONT, "cont")):
                mm = rx.match(rest)
                if not mm:
                    continue
                pos += mm.end()
                if make == "msg":
                    seq.items.append(Msg(mm.group(1), mm.group(2) or "",
                                         mm.group(3), mm.group(4)))
                elif make == "cont":
                    seq.items.append(Continue(mm.group(1)))
                elif make == "rec":
                    inner = parse_seq()
                    _expect_close()
                    seq.items.append(Rec(mm.group(1), inner))
                else:  # choice
                    ch = Choice(mm.group(1))
                    ch.branches.append(parse_seq())
                    while True:
                        rest2 = body_src[pos:].lstrip()
                        pos = len(body_src) - len(rest2)
                        om = _OR.match(rest2)
                        if not om:
                            break
                        pos += om.end()
                        ch.branches.append(parse_seq())
                    _expect_close()
                    seq.items.append(ch)
                break
            else:
                raise ScrParseError(f"unsupported syntax near: {rest[:60]!r}")
        return seq

    def _expect_close():
        nonlocal pos
        rest = body_src[pos:].lstrip()
        pos = len(body_src) - len(rest)
        if not rest.startswith("}"):
            raise ScrParseError(f"expected '}}' near: {rest[:60]!r}")
        pos += 1

    return name, roles, parse_seq()


def parse_protocol_file(path: Path) -> tuple[str, list[str], Seq]:
    return parse_protocol(Path(path).read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# walking
# --------------------------------------------------------------------------
def own_messages(node) -> list[Msg]:
    """The messages a branch performs ITSELF — descending through `rec` but NOT
    into a choice nested within it, whose messages belong to that inner
    choice's own branches.

    This is what answers "does this branch END the session?", which a naive
    scan cannot: an unrolled revise branch CONTAINS the later rounds' terminal
    messages without being an ending itself.
    """
    out: list[Msg] = []

    def walk(n):
        if isinstance(n, Seq):
            for it in n.items:
                walk(it)
        elif isinstance(n, Rec):
            walk(n.body)
        elif isinstance(n, Msg):
            out.append(n)
        # Choice: deliberately not descended.

    walk(node)
    return out


def iter_branches(node):
    """Yield BranchCtx for every branch of every choice, nested ones included,
    in document order."""
    def walk(n):
        if isinstance(n, Seq):
            for it in n.items:
                yield from walk(it)
        elif isinstance(n, Rec):
            yield from walk(n.body)
        elif isinstance(n, Choice):
            for entry, b in zip(choice_entry_labels(n), n.branches):
                yield BranchCtx(entry, n.role, b)
                yield from walk(b)
    yield from walk(node)


def role_alphabet(body: Seq, role: str) -> set[tuple[str, str, str]]:
    """{(direction, peer, label)} for `role`, direction in {'send','receive'}.

    This is the set the role's projected EFSM must have — comparing the two is
    a direct check that the contract handed to an agent, and enforced by the
    monitor, matches the protocol source a human reads.
    """
    alpha: set[tuple[str, str, str]] = set()
    for msg, _stack in iter_messages(body):
        if msg.frm == role:
            alpha.add(("send", msg.to, msg.label))
        if msg.to == role:
            alpha.add(("receive", msg.frm, msg.label))
    return alpha


def choice_entry_labels(choice: Choice) -> list[str]:
    """One DISCRIMINATING label per branch: the first label that occurs in that
    branch and in none of its siblings.

    Not simply "the first message". Branches legitimately share a prefix when
    some roles MERGE — they behave identically until the point where the
    protocol tells the roles that must know. For example:

        choice at Orchestrator {
            ReviewPlan .. PlanApproved .. SkipCritique   // Critic: skip
        } or {
            ReviewPlan .. PlanApproved .. Critique ..    // Critic: critique
        }

    Both branches open on `ReviewPlan`, and Scribble accepts this because the
    Reviewer merges and the Critic IS told. Taking the first label would give
    both branches the same entry — and a branch-conditional goal keyed on a
    label that occurs whichever branch is taken is always active, so the two
    mutually exclusive branches would both be required and no run could pass.

    Raises when a branch has no label of its own: then nothing in the trace can
    witness that this branch, rather than its sibling, was taken.
    """
    own = [[m.label for m in own_messages(b)] for b in choice.branches]
    entries = []
    for i, labels in enumerate(own):
        siblings = {l for j, other in enumerate(own) if j != i for l in other}
        unique = [l for l in labels if l not in siblings]
        if not unique:
            raise ScrParseError(
                f"choice at {choice.role}: branch {i} has no label of its own "
                f"({labels}) — nothing in a trace can witness that this branch "
                f"was taken rather than a sibling")
        entries.append(unique[0])
    if len(set(entries)) != len(entries):
        raise ScrParseError(
            f"choice at {choice.role}: branches do not have distinct "
            f"discriminating labels ({entries})")
    return entries


def branch_entry_label(branch: Seq) -> str:
    """The first label a branch performs itself. Kept for callers that have a
    branch without its siblings; prefer `choice_entry_labels`, which accounts
    for a shared prefix."""
    msgs = own_messages(branch)
    if not msgs:
        raise ScrParseError("empty choice branch — no entry label")
    return msgs[0].label


@dataclass(eq=False)
class BranchCtx:
    """One enclosing choice branch: the label that announces it, the deciding
    role, and the branch body itself.

    Equality and hashing are by the IDENTITY of the branch, deliberately. An
    unrolled protocol repeats structurally identical branches (round 2's
    approve branch is a copy of round 1's); comparing by value would merge
    them, and then "how many ways can this protocol end?" would count 2 where
    it should count 6.
    """
    entry: str
    role: str
    branch: Seq

    def _key(self):
        return (self.entry, self.role, id(self.branch))

    def __eq__(self, other):
        return isinstance(other, BranchCtx) and self._key() == other._key()

    def __hash__(self):
        return hash(self._key())


def iter_messages(node, _stack: tuple[BranchCtx, ...] = ()):
    """Yield (Msg, branch_stack) for every message in the tree, in document
    order. `branch_stack` holds one BranchCtx per enclosing choice branch,
    outermost first; an EMPTY stack means the message is outside every choice
    — i.e. every completing run performs it.

    `rec` is transparent: a message inside a recursion but outside every choice
    still has an empty stack, because the loop body is always entered at least
    once."""
    if isinstance(node, Seq):
        for it in node.items:
            yield from iter_messages(it, _stack)
    elif isinstance(node, Rec):
        yield from iter_messages(node.body, _stack)
    elif isinstance(node, Choice):
        entries = choice_entry_labels(node)
        for entry, b in zip(entries, node.branches):
            yield from iter_messages(b, _stack + (BranchCtx(entry, node.role, b),))
    elif isinstance(node, Msg):
        yield node, _stack
    # Continue carries no message
