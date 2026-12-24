"""Compiled answer forms: the schema form of every turn, derived from the compiled
protocol alone (the role's EFSM, the compiler's notices, the typed fields), and its verification. No model.

    form = forms.form_at(s, role, closed)            # the turn's form: moves, keys, property names, JSON schema
    d = forms.decode(form, answer_text)              # the move the answer names, as the menu form's actions
    problems = forms.verify(analysis)                # every role, state, mask and move: the two forms agree

    python -m protoguard_maf.forms <stored workflow folder>...     (exit 1 on any violation)
"""
from __future__ import annotations

import asyncio
import copy
import itertools
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any

from . import engine, facts, prompts

RESERVED = {'status', 'decision', 'reason', 'message'}
DONE, CANNOT = 'done', 'cannot_yet'
NOTE_FIELDS = {'note', 'content'}


# ------------------------------------------------------------------ fields and payloads

@dataclass(frozen=True)
class Field:
    label: str          # the message
    field: str          # its field
    type: Any           # a facts type: Money, Number, Int, Date, Bool, Text, or a list of words
    may_be_missing: bool = False


def _decl(payload: str) -> list[tuple[str, str]]:
    """The declared payload of a transition as (name, type) pairs; an unnamed single type as ('', type)."""
    out = []
    for part in str(payload or '').split(','):
        part = part.strip()
        if not part:
            continue
        if ':' in part:
            n, t = part.split(':', 1)
            out.append((n.strip(), t.strip()))
        else:
            out.append(('', part))
    return out


_DECL_TYPE = {'int': 'Int', 'integer': 'Int', 'long': 'Int', 'double': 'Number', 'float': 'Number', 'real': 'Number',
              'number': 'Number', 'decimal': 'Number', 'bool': 'Bool', 'boolean': 'Bool'}


def payload_mode(s: engine.Session, label: str, decl: str) -> tuple[str, list[Field]]:
    """How a message's payload is written, and its fields:
    'object' - a JSON object of the fields and "note" (a facts spec, or a declared payload of several named fields);
    'value'  - one typed field written as text (a declared payload of one non-text field);
    'text'   - the message itself (no fields, or one text field)."""
    spec = s.facts.get(label) or {}
    if spec:
        return 'object', [Field(label, n, f.get('type'), bool(f.get('may_be_missing'))) for n, f in spec.items()]
    parts = _decl(decl)
    named = [(n, t) for n, t in parts if n not in NOTE_FIELDS]
    if len(parts) > 1:
        return 'object', [Field(label, n or 'value', _DECL_TYPE.get(t.lower(), 'Text')) for n, t in named]
    if len(parts) == 1 and named and _DECL_TYPE.get(named[0][1].lower()):
        return 'value', [Field(label, named[0][0] or 'value', _DECL_TYPE[named[0][1].lower()])]
    return 'text', []


def json_type(t: Any) -> dict:
    if facts.is_words(t):
        return {'type': ['string', 'null'], 'enum': [*t, None]}
    base = {'Money': 'number', 'Number': 'number', 'Int': 'integer', 'Bool': 'boolean'}.get(t, 'string')
    return {'type': [base, 'null']}


def encode(mode: str, fields: list[tuple[Field, Any]], message: str) -> str:
    """The payload the gate reads, from the values (None: not given) and the message."""
    if mode == 'object':
        obj = {f.field: (facts.MISSING if v is None and f.may_be_missing else v) for f, v in fields
               if v is not None or f.may_be_missing}
        obj['note'] = message
        return json.dumps(obj, ensure_ascii=False)
    if mode == 'value':
        v = fields[0][1] if fields else None
        return '' if v is None else (json.dumps(v) if isinstance(v, bool) else str(v))
    return message


# ------------------------------------------------------------------ moves

@dataclass
class Move:
    kind: str                       # 'send' | 'branch' | 'branch_stop'
    option: dict                    # the option the role chooses first: {'to', 'label'}
    key: str = ''
    message: dict | None = None     # the role's own business message in the move: {'to', 'label', 'payload' decl}
    mode: str = 'text'
    fields: list[Field] = field(default_factory=list)


@dataclass
class Form:
    role: str
    state: str
    moves: list[Move]               # the business moves open now (send, branch)
    branch_stops: dict[str, Move]   # key -> the branch-then-stop move
    stop: dict | None               # the honest notice open now, or None (then a stop is a hard stop)
    names: dict[tuple[str, str], str]    # (label, field) -> property name
    keys: list[str]
    schema: dict
    escape: bool = True


def _sends(s: engine.Session, role: str, state: str) -> list[dict]:
    return [t for t in s.efsms[role]['transitions'] if t['src'] == state and t['dir'] == 'send' and not engine.exhausted(s, t['label'])]


def _post_branch(s: engine.Session, role: str, t: dict) -> str:
    """The state after a branch notice and the copies the program sends to the other roles."""
    state = t['dst']
    for _ in range(32):
        nxt = _sends(s, role, state)
        if len(nxt) == 1 and nxt[0]['label'] == t['label']:
            state = nxt[0]['dst']
        else:
            break
    return state


def _decl_of(s: engine.Session, role: str, label: str, to: str) -> str:
    return next((t.get('payload', '') for t in s.efsms[role]['transitions']
                 if t['dir'] == 'send' and t['label'] == label and t['peer'] == to), '')


def _with_fallback(s: engine.Session, role: str, closed: dict[str, str]) -> dict[str, str]:
    """The plain stop beside redo branches (notices[label]['fallback']) is closed while a redo branch is open, as the
    runtime's closed_for closes it when a redo fits the ledger: so the form has one honest option, the redo."""
    allowed = [a for a in engine.allowed_sends(s, role) if a['label'] not in closed]
    notices = s.notices or {}
    if not any((notices.get(a['label']) or {}).get('redo') for a in allowed):
        return closed
    return {**closed, **{a['label']: 'a redo fits the ledger: ask again first' for a in allowed
                         if (notices.get(a['label']) or {}).get('fallback')}}


def _shown(s: engine.Session, role: str, closed: dict[str, str]) -> list[dict]:
    """The options the menu form shows now (prompts.turn): the enabled sends not closed by a condition."""
    closed = _with_fallback(s, role, closed)
    return [a for a in engine.allowed_sends(s, role) if a['label'] not in closed]


def _message_move(s: engine.Session, role: str, kind: str, option: dict, msg: dict | None) -> Move:
    m = Move(kind, {'to': option['to'], 'label': option['label']})
    if msg:
        m.message = {'to': msg['to'], 'label': msg['label']}
        m.mode, m.fields = payload_mode(s, msg['label'], _decl_of(s, role, msg['label'], msg['to']))
    return m


def moves_at(s: engine.Session, role: str, closed: dict[str, str]) -> tuple[list[Move], dict | None, list[Move]]:
    """(business moves, the honest notice open now or None, branch-then-stop moves), at the role's current state."""
    out: list[Move] = []
    stops: list[Move] = []
    honest = None
    seen: set[tuple[str, str]] = set()
    for a in _shown(s, role, closed):
        n = s.notices.get(a['label']) or {}
        key = (a['label'], a['to'] if not n else '')
        if key in seen:
            continue
        seen.add(key)
        if n.get('kind'):
            honest = honest or {'to': a['to'], 'label': a['label']}
        elif n.get('guards'):
            chain = prompts.chain_after(s, role, a)
            msg = next((t for t in chain if t['label'] == n['guards']), None)
            out.append(_message_move(s, role, 'send', a, {'to': msg['peer'], 'label': msg['label']} if msg else None))
        elif n:
            chain = [t for t in prompts.chain_after(s, role, a) if not s.notices.get(t['label'])]
            msg = chain[0] if chain else None
            out.append(_message_move(s, role, 'branch', a, {'to': msg['peer'], 'label': msg['label']} if msg else None))
            t = next(t for t in _sends(s, role, s.states[role]) if t['label'] == a['label'] and t['peer'] == a['to'])
            if _sends(s, role, _post_branch(s, role, t)):
                stops.append(Move('branch_stop', {'to': a['to'], 'label': a['label']}))
        elif s.relays.get(a['label']):
            continue                                    # the program writes a relay
        else:
            out.append(_message_move(s, role, 'send', a, a))
    return out, honest, stops


def _key(s: engine.Session, role: str, m: Move) -> str:
    n = s.notices.get(m.option['label']) or {}
    if m.kind == 'branch':
        return n.get('when') or m.option['label']
    msg = m.message or m.option
    return prompts.describe(s, role, msg['to'], msg['label']) or msg['label']


def _keys(s: engine.Session, role: str, moves: list[Move]) -> list[str]:
    keys: list[str] = []
    for m in moves:
        k = _key(s, role, m)
        if k in keys and m.message:
            k = f"{k} (to {m.message['to']})"
        base, n = k, 2
        while k in keys:
            k, n = f'{base} ({n})', n + 1
        keys.append(k)
    return keys


_SAFE = re.compile(r'[^A-Za-z0-9_]')


def names_at(s: engine.Session, role: str) -> dict[tuple[str, str], str]:
    """The property name of every typed field of every move at the role's state, over all of its moves (not only
    those open now), so a name does not depend on which branches a condition closed."""
    every, _, _ = moves_at(s, role, {})
    types: dict[str, set[str]] = {}
    for m in every:
        for f in m.fields:
            types.setdefault(f.field, set()).add(json.dumps([f.type, f.may_be_missing]))
    names: dict[tuple[str, str], str] = {}
    for m in every:
        for f in m.fields:
            plain = f.field not in RESERVED and len(types[f.field]) == 1 and _SAFE.sub('_', f.field) == f.field
            names[(f.label, f.field)] = f.field if plain else _SAFE.sub('_', f'{f.label}_{f.field}')
    return names


def form_at(s: engine.Session, role: str, closed: dict[str, str]) -> Form:
    closed = _with_fallback(s, role, closed)
    moves, honest, stops = moves_at(s, role, closed)
    keys = _keys(s, role, moves)
    for m, k in zip(moves, keys):
        m.key = k
    branch_stops = {}
    for st in stops:
        k = next(m.key for m in moves if m.kind == 'branch' and m.option['label'] == st.option['label'])
        st.key = k
        branch_stops[k] = st
    names = names_at(s, role)
    props: dict[str, Any] = {}
    status = s.escape or honest is not None
    if status:
        props['status'] = {'type': 'string', 'enum': [DONE, CANNOT]}
    if len(moves) > 1 or any(m.kind == 'branch' for m in moves):
        props['decision'] = {'type': ['string', 'null'] if status else 'string', 'enum': [*keys, *([None] if status else [])]}
        props['reason'] = {'type': 'string'}
    props['message'] = {'type': 'string'}
    for m in moves:
        for f in m.fields:
            props.setdefault(names[(f.label, f.field)], json_type(f.type))
    schema = {'type': 'object', 'properties': props, 'required': list(props), 'additionalProperties': False}
    return Form(role, s.states[role], moves, branch_stops, honest, names, keys, schema, s.escape)


# ------------------------------------------------------------------ decoding

@dataclass
class Decoded:
    actions: list[dict] = field(default_factory=list)
    stop: str | None = None             # a stop at the current state, with its reason
    stop_after: str | None = None       # a stop after the actions (a branch, then cannot_yet), with its reason
    problem: str | None = None          # the answer names no move: the reason, for the role
    move: Move | None = None


def answer_of(text: str) -> Any:
    from .replies import json_values_in
    vals = json_values_in(text or '')
    return vals[0] if vals else None


def decode(f: Form, text: str) -> Decoded:
    a = answer_of(text)
    if not isinstance(a, dict):
        return Decoded(problem='your answer was not one JSON object in the given form.')
    message = str(a.get('message') or '').strip()
    reason = str(a.get('reason') or '').strip() or message
    has_decision = 'decision' in f.schema['properties']
    d = a.get('decision') if has_decision else None
    if f.schema['properties'].get('status') and a.get('status') == CANNOT:
        if d is not None and d in f.branch_stops:
            st = f.branch_stops[d]
            return Decoded(actions=[{'to': st.option['to'], 'label': st.option['label'], 'payload': reason}],
                           stop_after=message or reason, move=st)
        return Decoded(stop=message or reason or 'no reason given')
    if f.schema['properties'].get('status') and a.get('status') != DONE:
        return Decoded(problem='its "status" must be "done" or "cannot_yet".')
    if not f.moves:
        return Decoded(problem='nothing can be sent now; answer "cannot_yet" with the reason.')
    if not has_decision:
        m = f.moves[0]
    elif d in f.keys:
        m = f.moves[f.keys.index(d)]
    else:
        return Decoded(problem='its "decision" must be one of: ' + '; '.join(json.dumps(k) for k in f.keys) + '.')
    return Decoded(actions=actions_of(f, m, a, message, reason), move=m)


def actions_of(f: Form, m: Move, a: dict, message: str, reason: str) -> list[dict]:
    """The menu form's answer for the move: its choice (a branch, with the reason) and its message."""
    out: list[dict] = []
    if m.kind == 'branch':
        out.append({'to': m.option['to'], 'label': m.option['label'], 'payload': reason})
    if m.message:
        values = [(fl, a.get(f.names[(fl.label, fl.field)])) for fl in m.fields]
        out.append({'to': m.message['to'], 'label': m.message['label'], 'payload': encode(m.mode, values, message)})
    return out


def skeleton_of(schema: dict) -> str:
    """The form as one line of text, for a client that cannot enforce a schema."""
    parts = []
    for n, p in schema['properties'].items():
        if 'enum' in p:
            parts.append(f'"{n}": ' + ' | '.join(json.dumps(v) for v in p['enum']))
        else:
            t = p['type'] if isinstance(p['type'], str) else '/'.join(p['type'])
            parts.append(f'"{n}": <{t}>')
    return 'Answer with this JSON object only: {' + ', '.join(parts) + '}'


# ------------------------------------------------------------------ verification

SAMPLE_TEXT = 'REF-1'
SAMPLE_DATE = '2026-03-13'


def sample(t: Any) -> Any:
    if facts.is_words(t):
        return t[0]
    return {'Money': 40, 'Number': 40, 'Int': 40, 'Bool': True, 'Date': SAMPLE_DATE}.get(t, SAMPLE_TEXT)


def _material(s: engine.Session) -> str:
    words = sorted({w for spec in s.facts.values() for f in spec.values() if facts.is_words(f.get('type')) for w in f['type']})
    # a Bool copied from the material or a received message must find its value written there, as a word does
    if any(f.get('type') == 'Bool' and f.get('source') != 'decided' for spec in s.facts.values() for f in spec.values()):
        words += ['true', 'false']
    return f'Record {SAMPLE_TEXT}: 40 units, 40 USD, dated {SAMPLE_DATE}.' + (f' Findings: {", ".join(words)}.' if words else '')


def _session_at(analysis: dict, role: str, state: str, mask: set[str], mode: str | None) -> engine.Session:
    s = engine.new_session(analysis, id='verify')
    # the forms are verified where the role is asked: with the program routing (the default), a routing state is
    # never put to a role, so verifying with it off covers every state a role can see
    s.auto_branch = False
    s.states[role] = state
    s.checks = {}                                   # the same action list meets the same checks under both forms
    # the mask: a bounded label is used up (its bound's worth of earlier sends in the log), any other is closed by
    # a condition that is false
    for label in mask:
        if s.bounds.get(label):
            s.log += [{'kind': 'send', 'step': 0, 'from': role, 'to': role, 'label': label, 'payload': '', 'fake': True}] * s.bounds[label]
    s.conditions = {label: '1 > 2' for label in mask if not s.bounds.get(label)}
    if mode:
        s.prompt_mode = mode
    return s


class _Script:
    def __init__(self, answers: list[str]):
        self.answers = list(answers)
        self.asked: list[tuple[str, dict | None]] = []

    async def open(self, role, system):
        script = self

        class Chat:
            async def ask(self, text, schema=None):
                from .runtime import Reply
                script.asked.append((text, schema))
                return Reply(script.answers.pop(0) if script.answers else '{"blocked": "script ran out"}', {})

            async def close(self):
                pass
        return Chat()


def _play(analysis: dict, role: str, state: str, mask: set[str], mode: str | None, turns: list[str]) -> tuple[list, Any]:
    """Run `turns` answers of the role at the state (one _play_turn per element) and return its sends and result."""
    from . import runtime
    s = _session_at(analysis, role, state, mask, mode)
    script = _Script(turns)
    ctx = runtime._Ctx(session=s, backend=script, briefs={role: {'material': _material(s)}}, shared='',
                       shown={r: set() for r in s.roles}, usage={r: {} for r in s.roles})
    result = None
    for _ in turns:
        try:
            result = asyncio.run(runtime._play_turn(ctx, role))
        except runtime.RoleFailed as e:
            result = {'failed': str(e)}
        if result:
            break
    # a "can be sent" notice's note is not information: the choice is implied by its message ("sent with X") or
    # written out by the role, two spellings of one move; every other note (a branch's or a stop's reason) is compared
    sends = [(e['from'], e['to'], e['label'], _norm(e['payload']),
              None if (s.notices.get(e['label']) or {}).get('guards') else e.get('note'))
             for e in s.log if e['kind'] == 'send' and not e.get('fake')]
    if result and 'stop' in result:
        result = {'stop': result['stop']['reason']}
    return sends, result


def _norm(payload: Any) -> str:
    obj = facts.object_of(payload)
    return json.dumps(obj, sort_keys=True, ensure_ascii=False) if obj is not None else str(payload)


def _menu_answers(f: Form, m: Move | None, kind: str) -> list[list[str]]:
    """The menu form's answer(s) for a move, in every way the menu offers it."""
    reason, message = 'the reason', 'the message'
    if kind == 'stop':
        out = [[json.dumps({'blocked': reason})]]
        if f.stop:
            out.append([json.dumps([{'label': f.stop['label'], 'payload': reason}])])
        return out
    if kind == 'branch_stop':
        return [[json.dumps([{'label': m.option['label'], 'payload': reason}]), json.dumps({'blocked': reason})]]
    acts = []
    if m.kind == 'branch':
        acts.append({'label': m.option['label'], 'payload': reason})
    msg = None
    if m.message:
        values = [(fl, sample(fl.type)) for fl in m.fields]
        p = encode(m.mode, values, message)
        msg = {'to': m.message['to'], 'label': m.message['label'], 'payload': facts.object_of(p) if m.mode == 'object' else p}
        acts.append(msg)
    out = [[json.dumps(acts)]]
    if msg and m.kind == 'send' and m.option['label'] != m.message['label']:
        # the "can be sent" choice written out, then its message
        out.append([json.dumps([{'label': m.option['label'], 'payload': reason}, msg])])
    if msg and m.kind == 'branch':
        # the branch alone, then its message on the next turn
        out.append([json.dumps([acts[0]]), json.dumps([msg])])
    return out


def _schema_answer(f: Form, m: Move | None, kind: str) -> str:
    props = f.schema['properties']
    a: dict[str, Any] = {k: None for k in props}
    if 'status' in props:
        a['status'] = CANNOT if kind in ('stop', 'branch_stop') else DONE
    if 'decision' in props:
        a['decision'] = None if kind == 'stop' else m.key
    if 'reason' in props:
        a['reason'] = 'the reason'
    a['message'] = 'the reason' if kind in ('stop', 'branch_stop') else 'the message'
    if m is not None and kind == 'move':
        for fl in m.fields:
            a[f.names[(fl.label, fl.field)]] = sample(fl.type)
    return json.dumps(a)


def verify(analysis: dict, max_mask: int = 6) -> tuple[list[str], dict]:
    """Every role, every state the runtime asks a role at, every mask of its conditioned options, every move:
    P1-P7. Returns (violations, counts)."""
    from . import runtime
    bad: list[str] = []
    n = {'states': 0, 'masks': 0, 'moves': 0, 'stops': 0, 'branch_stops': 0}
    for role in analysis['roles']:
        trans = analysis['efsms'][role]['transitions']
        for state in sorted({t['src'] for t in trans if t['dir'] == 'send'}, key=str):
            sends = [t for t in trans if t['src'] == state and t['dir'] == 'send']
            pairs = [(t['peer'], t['label']) for t in sends]
            where = f'{role}@{state}'
            if len(pairs) != len(set(pairs)):
                bad.append(f'{where}: P1 two sends with the same peer and label')
            base = _session_at(analysis, role, state, set(), 'schema')
            if runtime._only_notice(base, role) or not engine.allowed_sends(base, role):
                continue
            n['states'] += 1
            conditioned = sorted({a['label'] for a in engine.allowed_sends(base, role)
                                  if analysis.get('conditions', {}).get(a['label']) or (analysis.get('bounds') or {}).get(a['label'])})
            masks = [set(c) for k in range(len(conditioned) + 1) for c in itertools.combinations(conditioned, k)][:2 ** max_mask]
            for mask in masks:
                s = _session_at(analysis, role, state, mask, 'schema')
                if runtime._only_notice(s, role) or not engine.allowed_sends(s, role):
                    continue            # under this mask the program sends the only notice left itself: no turn here
                n['masks'] += 1
                f = form_at(s, role, {l: 'masked' for l in mask if not s.bounds.get(l)})
                w = f'{where} mask={sorted(mask)}'
                if len(set(f.keys)) != len(f.keys):
                    bad.append(f'{w}: P2 keys not distinct {f.keys}')
                names = [f.names[(fl.label, fl.field)] for m in f.moves for fl in m.fields]
                if any(x in RESERVED for x in names):
                    bad.append(f'{w}: P3 a reserved property name')
                by_name: dict[str, set] = {}
                for m in f.moves:
                    for fl in m.fields:
                        by_name.setdefault(f.names[(fl.label, fl.field)], set()).add(json.dumps([fl.type, fl.may_be_missing]))
                if any(len(v) > 1 for v in by_name.values()):
                    bad.append(f'{w}: P3 one property name with two types {by_name}')
                # P4: the payload encoded from samples fits the declared payload and the facts types
                for m in f.moves:
                    if not m.message:
                        continue
                    decl = _decl_of(s, role, m.message['label'], m.message['to'])
                    p = encode(m.mode, [(fl, sample(fl.type)) for fl in m.fields], 'the message')
                    missing = [fl.field for fl in m.fields if fl.may_be_missing]
                    if not engine.payload_fits(decl, p, missing):
                        bad.append(f"{w}: P4 {m.message['label']} payload {p!r} does not fit {decl!r}")
                    obj = facts.object_of(p) or {}
                    for fl in m.fields:
                        if m.mode == 'object' and (s.facts.get(m.message['label']) or {}) and facts.type_problem(fl.type, obj.get(fl.field)):
                            bad.append(f"{w}: P4 {m.message['label']}.{fl.field} sample does not fit {fl.type}")
                # P5: every option the menu shows is a move (or the honest stop), and every move is a shown option
                shown = _shown(s, role, {l: 'masked' for l in mask if not s.bounds.get(l)})
                firsts = {(m.option['label']) for m in f.moves}
                for a in shown:
                    nn = s.notices.get(a['label']) or {}
                    if not nn.get('kind') and not s.relays.get(a['label']) and a['label'] not in firsts:
                        bad.append(f"{w}: P5 the menu option {a['label']} is no move")
                    if nn.get('kind') and (f.stop or {}).get('label') != a['label']:
                        bad.append(f"{w}: P5 the honest option {a['label']} is not the stop")
                # P6: the same sends and result under both forms, for every move, the stop and every branch-then-stop
                cases = [('move', m) for m in f.moves] + [('branch_stop', m) for m in f.branch_stops.values()]
                if 'status' in f.schema['properties']:
                    cases.append(('stop', None))
                for kind, m in cases:
                    n['moves' if kind == 'move' else kind + 's'] += 1
                    schema_run = _play(analysis, role, state, mask, 'schema', [_schema_answer(f, m, kind)])
                    for menu in _menu_answers(f, m, kind):
                        menu_run = _play(analysis, role, state, mask, None, menu)
                        if menu_run != schema_run:
                            label = m.key if m else 'stop'
                            bad.append(f'{w}: P6 {kind} "{label}": menu {menu_run} != schema {schema_run}')
                    if kind == 'move' and not schema_run[0]:
                        bad.append(f'{w}: P6 {kind} "{m.key}" sent nothing')
                # P7: answers that name no move are refused, never acted on
                props = f.schema['properties']
                junk = ['not json', '[]']
                if 'status' in props:
                    junk.append(json.dumps({'status': 'maybe', 'message': 'x'}))
                if 'decision' in props:
                    junk.append(json.dumps({'status': 'done', 'decision': '#no such case#', 'message': 'x'}))
                    if 'status' in props:
                        junk.append(json.dumps({'status': 'done', 'decision': None, 'message': 'x'}))
                for j in junk:
                    d = decode(f, j)
                    if d.actions or d.stop or d.stop_after or not d.problem:
                        bad.append(f'{w}: P7 the answer {j!r} was not refused')
    return bad, n


def main(argv: list[str] | None = None) -> int:
    from .store import load_workflow
    total = 0
    for folder in (argv if argv is not None else sys.argv[1:]):
        stored = load_workflow(folder)
        bad, n = verify(stored.analysis)
        total += len(bad)
        print(f"{stored.id}: {n['states']} states, {n['masks']} masks, {n['moves']} moves, {n['branch_stops']} branch-then-stops, "
              f"{n['stops']} stops; {len(bad)} violations")
        for b in bad[:20]:
            print('  ', b)
    return 1 if total else 0


if __name__ == '__main__':
    raise SystemExit(main())
