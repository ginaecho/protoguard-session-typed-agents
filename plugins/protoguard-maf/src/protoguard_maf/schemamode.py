"""The schema form of a role's turn: the role answers one JSON object whose shape the provider enforces
(response_format, a strict JSON schema), and code routes it. The role sees no labels, receivers or menu.

What the role reads per turn: what it has sent and received, and its task now in plain words. When the
protocol leaves it a decision, the cases it may choose are listed by their condition in words, and the
answer's "decision" field must be one of them (an enum the provider enforces).

The answer object:
  status    "done", or "cannot_yet" when a fact it needs is missing or two of its facts disagree
            (the one way to stop: the protocol's own "not yet" / "not decided" path, else the run stops)
  decision  only when several cases are open: one of them, word for word
  reason    only with a decision: why this case (the roles told of the decision read it)
  message   the message itself, in full, as its receiver should read it; with cannot_yet, which facts are missing
            or disagree
  <field>   each value a typed message carries, in its own field (null when the facts do not give it)

The form, its moves and the decoding of the answer are compiled from the protocol (forms.py; the definition
and the properties checked for every state of every protocol are in the module forms.py). The
answer becomes exactly the list of actions the menu form would have admitted, and the gate, the typed checks,
the closed branches and the ledger work on it unchanged; "cannot_yet" with a decision takes the branch and
then stops, as the menu form's next turn would. This module is what the role reads.

Switched on per session: session.prompt_mode = 'schema'.
"""
from __future__ import annotations

from typing import Any

from . import engine, facts, forms, prompts, taskmode


def enabled(s: engine.Session) -> bool:
    return getattr(s, 'prompt_mode', None) == 'schema'


STOP_HINT = 'set "status" to "cannot_yet" and say why in "message"'

FORM = ('ANSWER in the JSON form given. "message": your message in full, as its receiver reads it. Each value in its '
        'own field, null if your facts lack it. "status": "cannot_yet" if a fact you need is missing or two of your facts '
        'disagree (your BLOCKED; say which in "message"), else "done". An instruction you cannot follow is no reason to stop.')

MATERIAL_HEADER = 'YOUR MATERIAL (only you hold it; every figure you report comes from it or from messages you receive):'


def brief_text(brief: Any, decided: list[str] | None = None) -> str:
    """The brief, its material under one short header (the menu form's header is longer)."""
    return prompts.brief_text(brief, decided).replace(prompts.MATERIAL_HEADER, MATERIAL_HEADER).strip()


def system(s: engine.Session, role: str, brief: Any = '', shared: str = '') -> str:
    lines = [f'You are {role} in "{s.task}".', '',
             *(['WHAT EVERY ROLE KNOWS:', shared, ''] if shared else []),
             brief_text(brief, prompts.decided_fields(s, role)) or '(no brief)',
             *([''] + prompts.knowledge_lines(s.knowledge.get(role)) if s.knowledge.get(role) else []), '', FORM]
    return '\n'.join(lines)


form = forms.form_at
skeleton_of = forms.skeleton_of


SOURCE = {'material': 'from your material', 'received': 'from your material or messages, sums allowed',
          'decided': 'your decision'}


def _field_lines(s: engine.Session, f: forms.Form) -> list[str]:
    several = len(f.moves) > 1
    lines: dict[str, str] = {}
    for k, m in enumerate(f.moves, 1):
        spec = s.facts.get(m.message['label']) if m.message else None
        for fl in m.fields:
            name = f.names[(fl.label, fl.field)]
            if name in lines:
                continue
            t = facts.type_name(fl.type) + (', YYYY-MM-DD' if fl.type == 'Date' else '')
            src = SOURCE.get(((spec or {}).get(fl.field) or {}).get('source'), 'your decision') if spec else 'as you write it'
            case = f' (case {k})' if several and name != fl.field else ''
            lines[name] = f'- {name}: {t}, {src}{", may be null" if fl.may_be_missing else ""}{case}'
    if not lines:
        return []
    return ['Values' + (' (of the case you choose; null for the others)' if several else '') + ':', *lines.values()]


def _describe(s: engine.Session, role: str, m: forms.Move) -> str:
    msg = m.message and (prompts.describe(s, role, m.message['to'], m.message['label']) or m.message['label'])
    if m.kind == 'branch':
        return m.key + (f'; then: {msg}' if msg else '')
    return msg or m.key


def turn(s: engine.Session, role: str, inbox: list[dict], rejection: str | None, f: forms.Form) -> str:
    lines: list[str] = []
    if rejection:
        lines += [f'Your last answer was NOT delivered: {rejection}', 'Answer again with that put right.', '']
    own = [e for e in s.log if e['kind'] == 'send' and e['from'] == role and not e.get('auto') and e['label'] not in s.notices]
    if own:
        lines += ['Messages you have sent (oldest first):',
                  *(f"- to {e['to']}: {prompts.payload_text(e['payload'])}" for e in own), '']
    shown = [m for m in inbox if not _announces(s, m, inbox)]
    if shown:
        lines += ['Messages you have received (oldest first):', *(taskmode._received_line(s, m) for m in shown), '']
    else:
        lines += ['No messages received yet.', '']
    if 'decision' not in f.schema['properties'] and f.moves:
        m = f.moves[0]
        desc = _describe(s, role, m)
        if m.message:
            o = taskmode.Option('send', None, m.message['label'], m.message['to'])
            later = taskmode.next_sends(s, role, o)
            if taskmode.shares_description(s, role, o, desc, later):
                desc += f" (this one for {m.message['to']})"
            if later:
                desc += '. This is one message; right after it you will be asked for: ' + '; '.join(later)
        lines.append('YOUR TASK NOW: ' + desc + '.')
    elif f.moves:
        lines.append('YOUR DECISION NOW: choose "decision", one of these cases, then write its message:')
        for m in f.moves:
            msg = m.message and (prompts.describe(s, role, m.message['to'], m.message['label']) or m.message['label'])
            lines.append(f'- "{m.key}"' + (f': then {msg}' if msg and m.kind == 'branch' else ''))
        if f.branch_stops:
            lines.append('"cannot_yet" with a decision: you decide that case but cannot write its message yet.')
    else:
        lines.append('YOUR TASK NOW: nothing can be sent; answer "cannot_yet" and say in "message" what you are waiting for.')
    lines += _field_lines(s, f)
    return '\n'.join(lines)


def _announces(s: engine.Session, m: dict, inbox: list[dict]) -> bool:
    """A "X can be sent" notice whose message X the role received too: the message says all the notice says."""
    g = (s.notices.get(m['label']) or {}).get('guards')
    return bool(g) and any(x['label'] == g and x['from'] == m['from'] for x in inbox)


def resolve(s: engine.Session, role: str, text: str, f: forms.Form) -> taskmode.Resolution:
    """The actions the answer stands for (exactly what the menu form would have sent), or the stop."""
    d = forms.decode(f, text)
    res = taskmode.Resolution(actions=d.actions, stop=d.stop, stop_after=d.stop_after)
    res.log['answer'] = {'move': d.move.kind if d.move else ('stop' if d.stop else None), 'key': d.move.key if d.move else None}
    if d.problem:
        res.log['problem'] = d.problem
    return res
