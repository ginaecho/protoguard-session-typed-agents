"""Reference trace replay against projected local session types.

Checks every delivered message in a released per-trial record against the
sender's and receiver's local contracts (`protocols/mpst/local_*.mpst`).

Semantics implemented, as stated in the paper:
  * a deterministic per-role walk of the projected contract;
  * legal asynchronous reordering is permitted: within a maximal run of
    consecutive same-direction actions (e.g. the decider's four verdict
    receives, or a broadcast of notifications), arrival/emission order is
    free; order across direction changes and choices is enforced;
  * at an internal choice the sent label selects the branch; at an external
    choice the received label selects it.

This is a reference implementation for regrading released traces. It is not
the evaluated runtime implementation, and it performs no scheduling and no
message blocking of its own.

Usage:
    python -m reference_runtime.replay evidence/sdlc_records.jsonl.gz \
        benchmarks/sdlc_release_gate/protocols/mpst
"""
from __future__ import annotations

import gzip
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .localtype import Action, Node, load_role_types


@dataclass
class Cursor:
    node: Node | None
    env: dict = field(default_factory=dict)
    pending: list = field(default_factory=list)   # unconsumed Actions of a block
    follow: Node | None = None                    # node after the pending block
    deferred: list = field(default_factory=list)  # outstanding sends crossed over

    def _unfold(self):
        while self.node is not None:
            if self.node.kind == "rec":
                self.env = dict(self.env)
                self.env[self.node.var] = self.node
                self.node = self.node.body
            elif self.node.kind == "var":
                target = self.env.get(self.node.var)
                if target is None:
                    raise ValueError(f"unbound recursion variable {self.node.var}")
                self.node = target.body
            else:
                return

    def _fill_block(self):
        """Collect the maximal consecutive same-direction action chain."""
        self._unfold()
        if self.node is None or self.node.kind != "action":
            return
        direction = self.node.action.direction
        pending, node = [], self.node
        while (node is not None and node.kind == "action"
               and node.action.direction == direction):
            pending.append(node.action)
            node = node.cont
            # unfold through rec/var inside a chain conservatively: stop there
            if node is not None and node.kind in ("rec", "var"):
                break
        self.pending = pending
        self.follow = node
        self.node = None

    def advance(self, direction: str, peer: str, label: str) -> str | None:
        """Consume one action; return None on success or a reason string.

        A send that was crossed over earlier (an outstanding obligation) may
        be discharged at any later point. A receive may cross a block of
        pending sends — emission of independent sends is not a precondition
        for consuming an available input — but never crosses another receive
        or a choice.
        """
        if direction == "send":
            for a in self.deferred:
                if (a.peer, a.label) == (peer, label):
                    self.deferred.remove(a)
                    return None
        crossed = []
        while True:
            if not self.pending:
                self._fill_block()
            if self.pending:
                for a in self.pending:
                    if (a.direction, a.peer, a.label) == (direction, peer, label):
                        self.pending.remove(a)
                        if not self.pending:
                            self.node = self.follow
                            self.follow = None
                        self.deferred.extend(crossed)
                        return None
                if all(a.direction == "send" for a in self.pending):
                    crossed.extend(self.pending)
                    self.pending = []
                    self.node, self.follow = self.follow, None
                    continue
                want = ", ".join(f"{a.direction} {a.peer}!{a.label}"
                                 for a in self.pending + crossed)
                return (f"got {direction} {peer}!{label}, "
                        f"expected one of [{want}]")
            self._unfold()
            n = self.node
            if n is None or n.kind == "end":
                if crossed:
                    want = ", ".join(f"send {a.peer}!{a.label}" for a in crossed)
                    return (f"got {direction} {peer}!{label} with only "
                            f"[{want}] outstanding")
                return f"got {direction} {peer}!{label} after end of contract"
            if n.kind == "choice":
                if (direction == n.direction and peer == n.peer
                        and label in n.branches):
                    _, cont = n.branches[label]
                    self.node = cont
                    self.deferred.extend(crossed)
                    return None
                if direction == "send" and n.direction == "send":
                    # Output anticipation: the role has internally chosen a
                    # branch and emits an independent send of that branch
                    # before the branch-selecting label. Enter the branch iff
                    # exactly one branch's leading sends contain this event;
                    # the selecting send becomes an outstanding obligation.
                    hits = []
                    for blabel, (bact, bcont) in n.branches.items():
                        probe = Cursor(bcont, dict(self.env))
                        probe.deferred = [bact]
                        if probe.advance("send", peer, label) is None:
                            hits.append(probe)
                    if len(hits) == 1:
                        chosen = hits[0]
                        self.node = chosen.node
                        self.env = chosen.env
                        self.pending = chosen.pending
                        self.follow = chosen.follow
                        self.deferred = (self.deferred + crossed
                                         + chosen.deferred)
                        return None
                if direction != n.direction or peer != n.peer:
                    return (f"got {direction} {peer}!{label}, expected "
                            f"{n.direction} choice with {n.peer}")
                return (f"label {label} is not a branch of the choice "
                        f"with {n.peer} (offers: {sorted(n.branches)})")
            return f"internal: unexpected node kind {n.kind}"

    def at_end(self) -> bool:
        if self.pending or self.deferred:
            return False
        try:
            self._unfold()
        except ValueError:
            return False
        return self.node is None or self.node.kind == "end"


def replay_trial(events: list, types: dict) -> dict:
    cursors = {role: Cursor(node) for role, node in types.items()}
    violations = []
    for e in events:
        if e.get("gate_verdict") not in (None, "delivered"):
            continue                     # blocked/rejected: never delivered
        s, r, label = e.get("sender"), e.get("receiver"), e.get("label")
        step = e.get("step")
        if s in cursors:
            reason = cursors[s].advance("send", r, label)
            if reason:
                violations.append({"step": step, "role": s, "reason": reason})
        if r in cursors:
            reason = cursors[r].advance("recv", s, label)
            if reason:
                violations.append({"step": step, "role": r, "reason": reason})
    return {
        "conformant": not violations,
        "violations": violations,
        "terminated": all(c.at_end() for c in cursors.values()),
    }


def replay_file(records_path: str, mpst_dir: str, arm_filter=None) -> dict:
    types = load_role_types(mpst_dir)
    if not types:
        raise SystemExit(f"no local_*.mpst files under {mpst_dir}")
    opener = gzip.open if str(records_path).endswith(".gz") else open
    totals = {"trials": 0, "conformant": 0, "terminated": 0,
              "nonconformant": []}
    with opener(records_path, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d.get("failure"):
                continue
            if arm_filter and d.get("arm") not in arm_filter:
                continue
            res = replay_trial(d.get("events") or [], types)
            totals["trials"] += 1
            totals["conformant"] += res["conformant"]
            totals["terminated"] += res["terminated"]
            if not res["conformant"]:
                totals["nonconformant"].append({
                    "source": d.get("source"), "arm": d.get("arm"),
                    "model": d.get("model_key"), "trial": d.get("trial"),
                    "first_violation": res["violations"][0],
                })
    return totals


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    arm_filter = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else None
    t = replay_file(sys.argv[1], sys.argv[2], arm_filter)
    print(f"trials replayed:      {t['trials']}")
    print(f"structurally clean:   {t['conformant']}")
    print(f"reached a terminal:   {t['terminated']}")
    print(f"nonconformant trials: {len(t['nonconformant'])}")
    for v in t["nonconformant"][:20]:
        fv = v["first_violation"]
        print(f"  {v['model']}/{v['arm']}/trial {v['trial']} step "
              f"{fv['step']} role {fv['role']}: {fv['reason']}")


if __name__ == "__main__":
    main()
