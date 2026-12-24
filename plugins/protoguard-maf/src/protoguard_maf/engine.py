"""The ProtoGuard session engine, as functions over a plain session object (a port of the
plugin's lib/engine.js).

  scheduler: the roles that may act now (those with an enabled send)
  gate:      a message is admitted only if the sender's EFSM allows exactly that send now,
             its payload fits the declared type, and its loop bound (@max) is not used up
Delivery is asynchronous: a message waits in the receiver's buffer until the receiver's
EFSM reaches the matching receive (FIFO per sender).
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class Session:
    id: str
    workflow: str
    task: str
    roles: list[str]
    efsms: dict[str, dict]
    projections: dict[str, str]
    protocol: str = ''
    bounds: dict[str, int] = field(default_factory=dict)
    # a compiled workflow: branch notices (sent by the program) and what each message carries
    notices: dict[str, dict] = field(default_factory=dict)
    descriptions: dict[str, str] = field(default_factory=dict)
    descriptions_by: dict[str, str] = field(default_factory=dict)   # "From>To>Label" -> that copy's description
    views: dict[str, str] = field(default_factory=dict)
    bound_groups: dict[str, list[str]] = field(default_factory=dict)
    relays: dict[str, Any] = field(default_factory=dict)
    stop_marks: dict[str, Any] = field(default_factory=dict)   # the interim result that ends an honest stop path
    role_kinds: dict[str, dict] = field(default_factory=dict)  # tools and processes the program plays (v0.2)
    restatements: dict[str, Any] = field(default_factory=dict)  # a redo's resent message -> the label it restates
    honest: bool = False
    # typed facts (facts.py): the fields of each typed message, the checks that must hold when it
    # is sent, and the condition of each branch notice the program closes when false
    facts: dict[str, dict] = field(default_factory=dict)
    checks: dict[str, list[str]] = field(default_factory=dict)
    conditions: dict[str, str] = field(default_factory=dict)
    # "From>To>Label" -> the messages the program attaches to it, word for word (the plugin's lib/needs.js)
    carries: dict[str, list[str]] = field(default_factory=dict)
    # role -> its part of the protocol and the intent's sentences that concern it (the plugin's lib/knowledge.js)
    knowledge: dict[str, dict] = field(default_factory=dict)
    states: dict[str, str] = field(default_factory=dict)
    buffers: dict[str, list[dict]] = field(default_factory=dict)
    log: list[dict] = field(default_factory=list)
    step: int = 0
    rejected: int = 0
    escape: bool = True
    started: str = ''
    turns: list[dict] = field(default_factory=list)
    stop: dict | None = None
    no_action: int = 0
    max_steps: int | None = None


def validate_supported_analysis(analysis: dict) -> None:
    """Every expression of the stored workflow must parse: a check or a condition the program
    cannot read would leave a message unchecked or a branch open by accident."""
    from . import facts
    for label, exprs in (analysis.get('checks') or {}).items():
        for expr in exprs or []:
            try:
                facts.parse(expr)
            except ValueError as e:
                raise ValueError(f'the stored workflow has a check on {label} the program cannot read ({expr}): {e}') from e
    for label, expr in (analysis.get('conditions') or {}).items():
        try:
            facts.parse(expr)
        except ValueError as e:
            raise ValueError(f'the stored workflow has a condition on {label} the program cannot read ({expr}): {e}') from e


def new_session(analysis: dict, *, id: str, workflow: str = '', task: str = '', escape: bool = True) -> Session:
    """A fresh session on a stored analysis (the plugin's analysis.json)."""
    validate_supported_analysis(analysis)
    s = Session(
        id=id, workflow=workflow, task=task, protocol=analysis.get('protocol', ''),
        roles=list(analysis['roles']), efsms=analysis['efsms'], projections=dict(analysis.get('projections') or {}),
        bounds=dict(analysis.get('bounds') or {}), notices=dict(analysis.get('notices') or {}),
        descriptions=dict(analysis.get('descriptions') or {}), descriptions_by=dict(analysis.get('descriptionsBy') or {}), views=dict(analysis.get('views') or {}),
        bound_groups=dict(analysis.get('boundGroups') or {}), relays=dict(analysis.get('relays') or {}),
        stop_marks=dict(analysis.get('stopMarks') or {}), restatements=dict(analysis.get('restatements') or {}), role_kinds=dict(analysis.get('roleKinds') or {}), honest=bool(analysis.get('honest')),
        facts={k: dict(v) for k, v in (analysis.get('facts') or {}).items()},
        checks={k: list(v) for k, v in (analysis.get('checks') or {}).items()},
        conditions=dict(analysis.get('conditions') or {}),
        carries={k: list(v) for k, v in (analysis.get('carries') or {}).items()},
        knowledge=dict(analysis.get('knowledge') or {}),
        escape=escape, started=datetime.now(timezone.utc).isoformat())
    for role in s.roles:
        s.states[role] = s.efsms[role]['initial']
        s.buffers[role] = []
    return s


def _transitions_from(s: Session, role: str, direction: str) -> list[dict]:
    return [t for t in s.efsms[role]['transitions'] if t['src'] == s.states[role] and t['dir'] == direction]


def used(s: Session, label: str) -> int:
    """How many times the label (or any label sharing its loop's budget) has been sent."""
    group = set(s.bound_groups.get(label) or [label])
    return sum(1 for e in s.log if e['kind'] == 'send' and e['label'] in group)


def exhausted(s: Session, label: str) -> bool:
    limit = s.bounds.get(label) or 0
    return limit > 0 and used(s, label) >= limit


def allowed_sends(s: Session, role: str) -> list[dict]:
    """The sends the EFSM allows now, minus those whose loop bound (@max) is used up."""
    return [{'to': t['peer'], 'label': t['label'], 'payload': t.get('payload', '')}
            for t in _transitions_from(s, role, 'send') if not exhausted(s, t['label'])]


def is_final(s: Session, role: str) -> bool:
    return s.states[role] in s.efsms[role]['accepting']


def deliver(s: Session) -> None:
    """Move buffered messages into their receivers while any receive is enabled."""
    progress = True
    while progress:
        progress = False
        for role in s.roles:
            buffer = s.buffers[role]
            head_of: set[str] = set()
            for i, msg in enumerate(buffer):
                if msg['from'] in head_of:          # FIFO per sender
                    continue
                head_of.add(msg['from'])
                t = next((x for x in _transitions_from(s, role, 'receive')
                          if x['peer'] == msg['from'] and x['label'] == msg['label']), None)
                if t is None:
                    continue
                s.states[role] = t['dst']
                buffer.pop(i)
                s.log.append({'kind': 'deliver', 'step': msg['step'], 'to': role})
                progress = True
                break


def frontier(s: Session) -> list[dict]:
    deliver(s)
    out = []
    for role in s.roles:
        allowed = allowed_sends(s, role)
        if allowed:
            out.append({'role': role, 'allowed': allowed})
    return out


def status(s: Session) -> dict:
    front = frontier(s)
    buffered = sum(len(s.buffers[r]) for r in s.roles)
    complete = buffered == 0 and all(is_final(s, r) for r in s.roles)
    acting = {f['role'] for f in front}
    return {
        'complete': complete,
        'stuck': not complete and not front,
        'frontier': front,
        'waiting': [r for r in s.roles if not is_final(s, r) and r not in acting],
        'unfinished': [r for r in s.roles if not is_final(s, r)],
    }


_INT = re.compile(r'^[-+]?\d+$')
_BOOL = re.compile(r'^(true|false)$', re.I)


def _parse_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = re.sub(r'^(USD|EUR|GBP|\$|€|£)\s*', '', value.strip(), flags=re.I)
        value = re.sub(r'\s*(USD|EUR|GBP|credits?)$', '', value, flags=re.I)
        value = re.sub(r',(?=\d{3}\b)', '', value)
        if not value:
            return None
    elif not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (ValueError, OverflowError):
        return None


def _field_fits(type: str, value: Any) -> bool:
    if type in ('int', 'integer', 'long'):
        number = _parse_number(value)
        return number is not None and number.is_integer()
    if type in ('double', 'float', 'real', 'number', 'decimal'):
        return _parse_number(value) is not None
    if type in ('bool', 'boolean'):
        return isinstance(value, bool) or bool(_BOOL.fullmatch(str(value).strip()))
    return True


def _not_supplied(v: Any) -> bool:
    return isinstance(v, str) and v.strip().lower() == 'not supplied'


def payload_fits(declared: str, value: Any, may_be_missing: tuple | list = ()) -> bool:
    """Int / Double / Bool are checked, including required fields of named JSON payloads. A field the
    workflow marks may_be_missing also fits as "not supplied" (as in the plugin's gate)."""
    fields = [p.strip().split(':') for p in str(declared or '').split(',') if p.strip()]
    if len(fields) > 1 and all(len(p) == 2 for p in fields):
        try:
            obj = json.loads(value) if isinstance(value, str) else None
        except (ValueError, TypeError):
            return False
        if not isinstance(obj, dict):
            return False
        return all(name.strip() == 'note' or (name.strip() in may_be_missing and _not_supplied(obj.get(name.strip()))) or (
            name.strip() in obj and obj[name.strip()] is not None and obj[name.strip()] != ''
            and _field_fits(type.strip().lower(), obj[name.strip()])) for name, type in fields)
    types = [p[-1].strip().lower() for p in fields]
    types = [t for t in types if t]
    if len(types) != 1:
        return True
    v = '' if value is None else str(value).strip()
    if types[0] in ('int', 'integer', 'long'):
        return bool(_INT.match(v))
    if types[0] in ('double', 'float', 'real', 'number', 'decimal'):
        try:
            return v != '' and math.isfinite(float(v))
        except ValueError:
            return False
    if types[0] in ('bool', 'boolean'):
        return bool(_BOOL.match(v))
    return True


def gate_verdict(s: Session, sender: str, to: str, label: str, payload: Any) -> str | None:
    """None when the gate admits the message, else the reason it is rejected."""
    if sender not in s.roles:
        return f"unknown role {sender}; roles: {', '.join(s.roles)}"
    if to not in s.roles:
        return f"unknown role {to}; roles: {', '.join(s.roles)}"
    allowed = allowed_sends(s, sender)
    match = next((a for a in allowed if a['to'] == to and a['label'] == label), None)
    if match is None:
        if exhausted(s, label) and any(t['label'] == label and t['peer'] == to for t in _transitions_from(s, sender, 'send')):
            return (f'{label} has reached its bound (@max {s.bounds[label]}); choose another branch: '
                    f"{', '.join(a['label'] for a in allowed) or 'none'}")
        return (f'{sender} may not send {label} to {to} now' if allowed
                else f'{sender} has no send enabled now (it must wait for a message, or it has finished)')
    missing_ok = [n for n, f in (s.facts.get(label) or {}).items() if isinstance(f, dict) and f.get('may_be_missing')]
    if not payload_fits(match['payload'], payload, missing_ok):
        return f"payload {json.dumps(payload)} does not fit {label}({match['payload']})"
    return None


def step_limit_reached(s: Session) -> bool:
    return s.max_steps is not None and s.step >= s.max_steps


def send(s: Session, sender: str, to: str, label: str, payload: Any) -> dict:
    """The gate: admit (and apply) or reject one message."""
    deliver(s)
    if step_limit_reached(s):
        return {'admitted': False, 'reason': f'{s.max_steps} message limit reached', 'step_limit': True}
    reason = gate_verdict(s, sender, to, label, payload)
    if reason:
        s.rejected += 1
        s.log.append({'kind': 'reject', 'from': sender, 'to': to, 'label': label, 'reason': reason})
        return {'admitted': False, 'reason': reason, 'allowed': allowed_sends(s, sender) if sender in s.roles else []}
    t = next(x for x in _transitions_from(s, sender, 'send') if x['peer'] == to and x['label'] == label)
    attached = attachments(s, sender, to, label)
    sent = with_attached(payload, attached) if attached else payload
    s.states[sender] = t['dst']
    s.step += 1
    s.buffers[to].append({'step': s.step, 'from': sender, 'label': label, 'payload': sent})
    entry = {'kind': 'send', 'step': s.step, 'from': sender, 'to': to, 'label': label, 'payload': sent}
    if attached:
        entry.update(own=payload, attached=attached)
    s.log.append(entry)
    deliver(s)
    return {'admitted': True, 'step': s.step}


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith('ies'):
        return w[:-3] + 'y'
    return w[:-1] if len(w) > 3 and w.endswith('s') and not w.endswith('ss') else w


def head_of(label: str) -> str:
    """The head noun of a label: its last word, lower case (TestedCode -> code), as in the plugin's needs.js."""
    parts = [p for p in re.split(r'[^A-Za-z0-9]+', re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(label or ''))) if p]
    return _stem(parts[-1].lower()) if parts else ''


def attachments(s: Session, sender: str, to: str, label: str) -> list[dict]:
    """For a message that carries others: per carried label, the newest message with that head noun the sender
    sent, received, or received attached; when that message itself carries the document, the document."""
    want = s.carries.get(f'{sender}>{to}>{label}') or []
    seen = list(reversed(history(s, sender)))
    out: list[dict] = []
    for c in want:
        h = head_of(c)
        found = None
        for e in seen:
            if head_of(e['label']) == h and e['label'] not in s.notices:
                inner = next((x for x in e.get('attached') or [] if head_of(x['label']) == h), None)
                found = inner or {'label': e['label'], 'from': e['from'], 'step': e['step'], 'payload': e.get('own', e['payload'])}
                break
            a = next((x for x in e.get('attached') or [] if head_of(x['label']) == h), None)
            if a:
                found = a
                break
        if found and not any(o['label'] == found['label'] and o['from'] == found['from'] for o in out):
            out.append(found)
    return out


def _as_text(p: Any) -> str:
    return p if isinstance(p, str) else json.dumps(p, indent=1)


def with_attached(payload: Any, attached: list[dict]) -> Any:
    """A typed payload (a dict, or the JSON text of one) keeps its fields readable: the attachments go in as one more
    key; plain text gets them after it."""
    key = {'attached_by_program': {f"{a['label']} from {a['from']}": _as_text(a['payload']) for a in attached}}
    if isinstance(payload, dict):
        return {**payload, **key}
    if isinstance(payload, str) and payload.lstrip().startswith('{'):
        try:
            obj = json.loads(payload)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            return json.dumps({**obj, **key})
    return _as_text(payload) + '\n\n' + '\n\n'.join(
        f"[attached by the program, word for word: {a['label']} from {a['from']}]\n{_as_text(a['payload'])}" for a in attached)


def history(s: Session, role: str) -> list[dict]:
    """What a role has sent and received so far, oldest first."""
    received = {e['step'] for e in s.log if e['kind'] == 'deliver' and e['to'] == role}
    return [e for e in s.log if e['kind'] == 'send' and (e['from'] == role or (e['to'] == role and e['step'] in received))]
