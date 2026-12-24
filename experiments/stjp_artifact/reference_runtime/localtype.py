"""Parser for the artifact's local session types (`protocols/mpst/local_*.mpst`).

This is a REFERENCE implementation written against the semantics stated in the
paper: each role's projected contract is a state machine whose transitions are
labelled sends and receives; a branching point offers one continuation per
label. It is sufficient to replay the released traces; it is not the evaluated
runtime implementation.

Grammar (see the Notation block in each .mpst file):

    T ::= end
        | t                      (recursion variable)
        | mu t . T               (recursion binder)
        | Peer&Label(Sort). T    (receive Label from Peer)
        | Peer(+)Label(Sort). T  (send Label to Peer)
        | Peer&{L1(S1). T1, ...}    (external choice: receive one of)
        | Peer(+){L1(S1). T1, ...}  (internal choice: send one of)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Action:
    direction: str          # 'send' | 'recv'
    peer: str
    label: str
    sort: str = ""


@dataclass
class Node:
    kind: str               # 'action' | 'choice' | 'rec' | 'var' | 'end'
    action: Action | None = None
    cont: "Node | None" = None
    # choice: peer, direction, and label -> (Action, Node)
    peer: str = ""
    direction: str = ""
    branches: dict | None = None
    var: str = ""
    body: "Node | None" = None


_TOKEN = re.compile(r"""
    (?P<mu>\bmu\s+(?P<muvar>\w+)\s*\.)
  | (?P<open>(?P<cpeer>\w+)\s*(?P<cdir>&|\(\+\))\s*\{)
  | (?P<act>(?P<peer>\w+)\s*(?P<dir>&|\(\+\))\s*(?P<label>\w+)\s*\(\s*(?P<sort>\w*)\s*\)\s*\.)
  | (?P<bhead>(?P<blabel>\w+)\s*\(\s*(?P<bsort>\w*)\s*\)\s*\.)
  | (?P<close>\})
  | (?P<comma>,)
  | (?P<end>\bend\b)
  | (?P<var>\b\w+\b)
""", re.VERBOSE)


class _Parser:
    def __init__(self, text: str):
        self.toks = list(_TOKEN.finditer(text))
        self.i = 0

    def _peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _next(self):
        m = self.toks[self.i]
        self.i += 1
        return m

    def parse(self) -> Node:
        m = self._peek()
        if m is None:
            raise ValueError("unexpected end of local type")
        if m.group("mu"):
            self._next()
            return Node("rec", var=m.group("muvar"), body=self.parse())
        if m.group("open"):
            self._next()
            peer = m.group("cpeer")
            direction = "recv" if m.group("cdir") == "&" else "send"
            branches = {}
            while True:
                bm = self._peek()
                if bm is None:
                    raise ValueError("unterminated choice block")
                if bm.group("close"):
                    self._next()
                    break
                if bm.group("comma"):
                    self._next()
                    continue
                if bm.group("bhead"):
                    self._next()
                    act = Action(direction, peer, bm.group("blabel"),
                                 bm.group("bsort"))
                elif bm.group("act"):
                    self._next()
                    act = Action(direction, bm.group("peer"),
                                 bm.group("label"), bm.group("sort"))
                else:
                    raise ValueError(f"bad choice branch at {bm.group(0)!r}")
                branches[act.label] = (act, self.parse())
            return Node("choice", peer=peer, direction=direction,
                        branches=branches)
        if m.group("act"):
            self._next()
            act = Action("recv" if m.group("dir") == "&" else "send",
                         m.group("peer"), m.group("label"), m.group("sort"))
            return Node("action", action=act, cont=self.parse())
        if m.group("end"):
            self._next()
            return Node("end")
        if m.group("var"):
            self._next()
            return Node("var", var=m.group("var"))
        raise ValueError(f"unexpected token {m.group(0)!r}")


def strip_comments(text: str) -> str:
    lines = []
    in_notation = False
    for ln in text.splitlines():
        if ln.strip().startswith("#"):
            continue
        if ln.strip() == "Notation":
            in_notation = True
            continue
        if in_notation:
            if re.match(r"\s*G\|\w+\s*=", ln):
                in_notation = False
            else:
                continue
        lines.append(ln)
    text = "\n".join(lines)
    m = re.search(r"G\|\w+\s*=", text)
    return text[m.end():] if m else text


def load_local_type(path: str | Path) -> Node:
    return _Parser(strip_comments(Path(path).read_text(encoding="utf-8"))).parse()


def load_role_types(mpst_dir: str | Path) -> dict:
    out = {}
    for p in sorted(Path(mpst_dir).glob("local_*.mpst")):
        role = p.stem[len("local_"):]
        out[role] = load_local_type(p)
    return out
