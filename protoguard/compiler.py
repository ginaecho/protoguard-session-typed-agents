"""Static validation and projection with nuScr, and the parser of the value-guard file.

nuScr is the official browser build, run headless in Node by the plugin's `lib/nuscr.js`.
Install it once with: node plugins/stjp-workflows/bin/stjp.js setup
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .monitor import ChoiceGuard, _validate_ast

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "stjp-workflows"
_NUSCR = ("const {check} = require(process.argv[1]);"
          "check(require('fs').readFileSync(0, 'utf8')).then("
          "r => { console.log(JSON.stringify(r)); process.exit(0); },"
          "e => { console.error(e.message); process.exit(2); });")
_TYPES = {"Double": "int", "Float": "int", "Integer": "int", "Boolean": "bool", "Bool": "bool"}


class InvalidProtocol(ValueError):
    """nuScr rejected the protocol. The message is nuScr's own diagnostic."""


def to_nuscr(scribble: str) -> str:
    """Scribble (.scr) to nuScr: drop the `module` and `data` lines, use nuScr's type names."""
    lines = [l for l in scribble.splitlines() if not re.match(r"^\s*(module\s+[\w.]+|data\s+.*)\s*;\s*$", l)]
    text = "\n".join(lines).strip() + "\n"
    for scribble_type, nuscr_type in _TYPES.items():
        text = re.sub(rf"\(\s*{scribble_type}\s*\)", f"({nuscr_type})", text)
    return text


def project(protocol: Path) -> dict:
    """Validate a global protocol and return {role: contract}. Raises InvalidProtocol."""
    run = subprocess.run(["node", "-e", _NUSCR, str(PLUGIN / "lib" / "nuscr.js")],
                         input=to_nuscr(Path(protocol).read_text(encoding="utf-8")),
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    if run.returncode:
        raise RuntimeError(run.stderr.strip().replace("run: stjp setup", "run: node plugins/stjp-workflows/bin/stjp.js setup"))
    result = json.loads(run.stdout)
    if not result["ok"]:
        raise InvalidProtocol(result["error"])
    contracts = {}
    for role in result["roles"]:
        fsm = result["efsms"][role]
        contracts[role] = {
            "role": role, "protocol_name": result["protocol"], "states": fsm["states"],
            "initial": fsm["initial"], "accepting": fsm["accepting"],
            "transitions": [{"source": t["src"], "target": t["dst"], "direction": t["dir"], "label": t["label"],
                             "peer": t["peer"], "payload_type": t["payload"]} for t in fsm["transitions"]]}
    return contracts


def same_contract(a: dict, b: dict) -> bool:
    """Do two contracts allow the same behaviour? State names and payload type names may differ."""
    def moves(contract, state):
        return {(t["direction"], t["peer"], t["label"]): t["target"]
                for t in contract["transitions"] if t["source"] == state}
    seen, pending = set(), [(a["initial"], b["initial"])]
    while pending:
        pair = pending.pop()
        if pair in seen:
            continue
        seen.add(pair)
        left, right = moves(a, pair[0]), moves(b, pair[1])
        if left.keys() != right.keys():
            return False
        pending += [(left[k], right[k]) for k in left]
    return True


def parse_guards(text: str) -> list[dict]:
    """Parse a guard file (.refn):

        [Buyer -> Escrow : FundEscrow]      a rule on one message; x is the payload
        type: float
        require: x > 0

        [choice at Merger]                  a rule on a decision; labels are received payloads
        when: no_count(QualityVerdict, SecurityVerdict) == 0
        require: ApprovedAuthor
        over: ReviseAuthor, RejectedAuthor
    """
    guards: list[dict] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        message = re.fullmatch(r"\[\s*(\w+)\s*->\s*(\w+)\s*:\s*(\w+)\s*\]", line)
        choice = re.fullmatch(r"\[\s*choice\s+at\s+(\w+)\s*\]", line)
        field = re.fullmatch(r"(type|require|when|over)\s*:\s*(.+)", line)
        if message:
            sender, receiver, label = message.groups()
            guards.append({"kind": "refinement", "sender": sender, "receiver": receiver, "label": label,
                           "declared_type": "", "predicates": []})
        elif choice:
            guards.append({"kind": "choice_guard", "role": choice[1], "when": "", "require": "", "over": []})
        elif field and guards:
            key, value = field.groups()
            guard = guards[-1]
            if guard["kind"] == "refinement" and key == "type":
                guard["declared_type"] = value
            elif guard["kind"] == "refinement" and key == "require":
                _expression(value, number)
                guard["predicates"].append(value)
            elif guard["kind"] == "choice_guard" and key == "when":
                _expression(value, number)
                guard["when"] = value
            elif guard["kind"] == "choice_guard" and key == "require":
                guard["require"] = value
            elif guard["kind"] == "choice_guard" and key == "over":
                guard["over"] = [v.strip() for v in value.split(",")]
            else:
                raise ValueError(f"guard file, line {number}: {key!r} does not belong here")
        else:
            raise ValueError(f"guard file, line {number}: cannot read {line!r}")
    for guard in guards:
        if guard["kind"] == "choice_guard" and not (guard["when"] and guard["require"] and guard["over"]):
            raise ValueError(f"choice at {guard['role']}: when, require and over are all needed")
    return guards


def _expression(source: str, line: int) -> None:
    import ast
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as error:
        raise ValueError(f"guard file, line {line}: {error.msg}: {source}") from error
    if not _validate_ast(tree):
        raise ValueError(f"guard file, line {line}: expression not allowed: {source}")


def check_guards(guards: list[dict], contracts: dict) -> None:
    """Every guard must be about messages that its role really sends or receives."""
    sends = {(role, t["peer"], t["label"]) for role, c in contracts.items()
             for t in c["transitions"] if t["direction"] == "send"}
    for guard in guards:
        if guard["kind"] == "refinement":
            if (guard["sender"], guard["receiver"], guard["label"]) not in sends:
                raise ValueError(f"guard on {guard['sender']} -> {guard['receiver']} : {guard['label']}, "
                                 "which is not a message of the protocol")
            continue
        role = guard["role"]
        sent = {label for sender, _, label in sends if sender == role}
        known = {label for sender, receiver, label in sends if role in (sender, receiver)}
        read = ChoiceGuard(role, guard["when"]).referenced_labels()
        for label in [guard["require"], *guard["over"]]:
            if label not in sent:
                raise ValueError(f"choice at {role}: {role} never sends {label}")
        if read - known:
            raise ValueError(f"choice at {role}: {role} never sees {', '.join(sorted(read - known))}")


def contract_prompt(case: dict, role: str, contract: dict, guards: list[dict]) -> str:
    """The system prompt of one role under C3, C4 and C5: its brief and its local contract."""
    lines = [f"You are the **{role}** in the {case['case_id']} team.", "",
             "Your task brief:", case.get("role_briefs", {}).get(role, case["role_descriptions"][role]), "",
             "Role descriptions (what each agent does):",
             *(f"  - {r}: {case['role_descriptions'][r]}" for r in case["roles"]), "",
             "Your projected local contract:",
             f"{role}@{contract['protocol_name']} local type "
             "(SEND = you emit; RECV = peer emits, WAIT until you reach a SEND state):"]
    choices = [g for g in guards if g["kind"] == "choice_guard" and g["role"] == role]
    for state in contract["states"]:
        moves = [t for t in contract["transitions"] if t["source"] == state]
        tag = " (start)" if state == contract["initial"] else ""
        for t in moves:
            verb, word = ("SEND", "to") if t["direction"] == "send" else ("RECV", "from")
            lines.append(f"  state {state}{tag}: {verb} {t['label']}({t['payload_type']}) {word} {t['peer']} "
                         f"-> state {t['target']}")
    for g in choices:
        lines.append(f"  DECISION RULE (HARD): IF {g['when']} THEN SEND {g['require']}; "
                     f"ELSE SEND {', '.join(g['over'])}. Wrong branch = choice_guard_violation.")
    payload = [g for g in guards if g["kind"] == "refinement" and g["sender"] == role]
    if payload:
        lines += ["", "Payload guards (HARD; runtime rejects violations):"]
        lines += [f"  -> {g['receiver']}.{g['label']} (type {g['declared_type'] or 'any'}): "
                  f"require {' AND '.join(g['predicates']) or 'any'}" for g in payload]
    lines += ["", f"The contract ends at state {', '.join(contract['accepting']) or '-'}. Reply WAIT once you reach it.", "",
              'Reply ONE JSON: {"send_to":"<Role|null>","label":"<Label>","payload":"<v>","rationale":"<1 line>"}',
              'Use send_to=null, label="WAIT" if nothing to send.']
    return "\n".join(lines) + "\n"


def compile_team(folder: Path) -> dict:
    """protocol.scr + guards.refn + case.json -> contracts.json, guards.json and the C3-C5 prompts."""
    folder = Path(folder)
    contracts = project(folder / "protocol.scr")
    refn = folder / "guards.refn"
    guards = parse_guards(refn.read_text(encoding="utf-8")) if refn.exists() else []
    check_guards(guards, contracts)
    case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    if set(case["roles"]) != set(contracts):
        raise ValueError(f"case.json roles {case['roles']} differ from the protocol's {list(contracts)}")
    prompts = folder / "prompts" / "C3_C4_C5_local_contract"
    prompts.mkdir(parents=True, exist_ok=True)
    for role in case["roles"]:
        (prompts / f"{role}.md").write_text(contract_prompt(case, role, contracts[role], guards), encoding="utf-8")
    (folder / "contracts.json").write_text(json.dumps(contracts, indent=1) + "\n", encoding="utf-8")
    (folder / "guards.json").write_text(json.dumps(guards, indent=1) + "\n", encoding="utf-8")
    return contracts
