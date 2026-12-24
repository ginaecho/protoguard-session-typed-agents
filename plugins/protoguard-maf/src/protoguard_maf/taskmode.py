"""The task form of a role's turn: the role reads no labels, receivers or options. It reads what it
received, what it has sent, and the task now in plain words ("write the expense summary: ..."), with
the values it must include when the message is typed. It writes its message as text, with one closing
line VALUES: {...} for those values.

Code then does what the menu used to make the role do:
- when the protocol allows one business message now, that is the message (its label and receiver come
  from the protocol state, the "can be sent" choice is implied);
- when it allows several (a decision), the checking model (referee.py, Microsoft Decision 1) is asked,
  once per open branch, whether the text is that branch; the clear winner is the branch. When no
  branch wins clearly, the role is asked one short question with the branch descriptions and answers
  with a number: the branch is then its own choice;
- the honest stop is not offered; the checking model is asked whether the text says the task cannot
  be done because a fact is missing or two facts disagree, and a yes takes the protocol's own "not
  yet" / "not decided" path with the text as the reason.
The gate, the typed checks and the ledger then work exactly as before.

Switched on per session: session.prompt_mode = 'task' (the benchmark's config sets it). Needs the
checking model (STJP_DECISION_ENDPOINT); without it, a decision is always put to the role as the
numbered question and the stop is read from the text's leading words only.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from . import engine, facts, prompts, referee

STOP_WORDS = re.compile(r'^\W*(BLOCKED|NOT YET|NOT DECIDED)\b', re.I)
STOP_THRESHOLD = 0.85   # the stop question needs a clearer yes than a branch question
VALUES = re.compile(r'VALUES\s*:\s*(\{.*\})\s*$', re.S | re.M)
MARGIN = 0.2     # a branch wins when its score beats the next one by this much


def enabled(s: engine.Session) -> bool:
    return getattr(s, 'prompt_mode', None) == 'task'


@dataclass
class Option:
    kind: str                    # 'send' (a business message), 'branch' (a decision), 'honest' (not yet / not decided)
    choice: dict | None          # the notice the role sends first, if any ({'to','label'})
    label: str | None = None     # the business message (send), or the branch's own message when the role sends it
    to: str | None = None
    when: str = ''               # a branch: its condition in words
    items: list = field(default_factory=list)    # a branch: the messages the role sends next (prompts.chain_after)

    def message_labels(self) -> list[str]:
        return [self.label] if self.kind == 'send' and self.label else [t['label'] for t in self.items]


def options(s: engine.Session, role: str, closed: dict[str, str]) -> list[Option]:
    """What the protocol lets the role do now, one entry per label (a notice to several roles is one choice)."""
    out: list[Option] = []
    seen: set[str] = set()
    for a in engine.allowed_sends(s, role):
        if a['label'] in closed or a['label'] in seen:
            continue
        seen.add(a['label'])
        n = s.notices.get(a['label'])
        if n and n.get('kind'):
            out.append(Option('honest', a))
        elif n and n.get('guards'):
            items = prompts.chain_after(s, role, a)
            first = next((t for t in items if t['label'] == n['guards']), None)
            out.append(Option('send', a, n['guards'], first['peer'] if first else None))
        elif n:
            out.append(Option('branch', a, when=n.get('when') or a['label'], items=prompts.chain_after(s, role, a)))
        else:
            out.append(Option('send', None, a['label'], a['to']))
    return out


def business(opts: list[Option]) -> list[Option]:
    return [o for o in opts if o.kind != 'honest']


def describe(s: engine.Session, role: str, o: Option) -> str:
    """An option in business words, no label: what the message carries, or the branch's condition and then its message."""
    if o.kind == 'send':
        return prompts.describe(s, role, o.to, o.label) or o.label
    parts = [o.when]
    for t in o.items:
        if not s.notices.get(t['label']):
            d = prompts.describe(s, role, t['peer'], t['label'])
            if d:
                parts.append(f'then: {d}')
    return '; '.join(parts)


def fields_of(s: engine.Session, labels: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for label in labels:
        for n, f in (s.facts.get(label) or {}).items():
            out.setdefault(n, f)
    return out


def field_lines(spec: dict[str, dict], several: bool) -> list[str]:
    if not spec:
        return []
    lines = ['Values to include' + (' (those that apply to what you decided)' if several else '') + ':']
    for n, f in spec.items():
        t = facts.type_name(f.get('type')) + (', YYYY-MM-DD' if f.get('type') == 'Date' else '')
        src = prompts.SOURCE.get(f.get('source'), 'your own decision')
        missing = ', or "not supplied" when it is not' if f.get('may_be_missing') else ''
        lines.append(f'- {n}: {t}, {src}{missing}')
    lines.append('Everything else the task mentions goes in the text, not in VALUES.')
    return lines


FORM = ('HOW TO ANSWER: write your message as plain text, in full: everything the receiver needs. A program '
        'delivers it to the right role. When values are asked for, end with one line\nVALUES: {"name": value, ...}\n'
        'with exactly those names; everything else the task mentions goes in the text. If a fact you need is missing or two of your facts disagree, do not guess: '
        'say so plainly, with the facts, instead of the message.')


def system(s: engine.Session, role: str, brief: Any = '', shared: str = '') -> str:
    lines = [f'You are {role} in the team that runs "{s.task}". You work on one task at a time and send its result as a message.', '',
             *(['WHAT EVERY ROLE KNOWS:', shared, ''] if shared else []),
             'YOUR BRIEF (only you have this):', prompts.brief_text(brief, prompts.decided_fields(s, role)),
             *([''] + prompts.knowledge_lines(s.knowledge.get(role)) if s.knowledge.get(role) else []), '', FORM]
    return '\n'.join(lines)


def turn(s: engine.Session, role: str, inbox: list[dict], rejection: str | None, opts: list[Option]) -> str:
    biz = business(opts)
    lines: list[str] = []
    if rejection:
        lines += [f'Your last answer was NOT delivered: {rejection}',
                  'Answer again: the same message with that put right.', '']
    own = [e for e in s.log if e['kind'] == 'send' and e['from'] == role and not e.get('auto') and e['label'] not in s.notices]
    if own:
        lines += ['Messages you have sent (oldest first):',
                  *(f"- to {e['to']}: {prompts.payload_text(e['payload'])}" for e in own), '']
    if inbox:
        lines += ['Messages you have received (oldest first):', *(_received_line(s, m) for m in inbox), '']
    else:
        lines += ['No messages received yet.', '']
    if len(biz) == 1:
        o = biz[0]
        desc = describe(s, role, o)
        later = next_sends(s, role, o)
        if o.kind == 'send' and o.to and shares_description(s, role, o, desc, later):
            desc += f' (this one for {o.to})'
        lines.append('YOUR TASK NOW: ' + desc + '.')
        lines += field_lines(fields_of(s, o.message_labels()), False)
        if later:
            lines.append('This is one message; it goes out on its own. Right after it you will be asked for: ' + '; '.join(later) + '.')
    elif biz:
        lines.append('YOUR TASK NOW: from what you have and what you received, decide what happens next and write your message, with your reason.')
        lines += field_lines(fields_of(s, [l for o in biz for l in o.message_labels()]), True)
    else:
        lines.append('YOUR TASK NOW: nothing can be sent; say what you are waiting for.')
    return '\n'.join(lines)


def shares_description(s: engine.Session, role: str, o: Option, desc: str, later: list[str]) -> bool:
    """Does another message of this role read the same (one it sent, or one it sends next)? Then the receiver is
    the only thing that tells them apart, and it is named."""
    if desc in later:
        return True
    for e in s.log:
        if e['kind'] == 'send' and e['from'] == role and not e.get('auto') and e['label'] not in s.notices and e['label'] != o.label:
            if (prompts.describe(s, role, e['to'], e['label']) or e['label']) == desc:
                return True
    return False


def next_sends(s: engine.Session, role: str, o: Option) -> list[str]:
    """The messages the role sends right after this one, with nothing to receive in between (a quote request
    to one supplier, then to the other): in business words, so the role does not take the first for the whole task."""
    labels = o.message_labels()
    if not labels:
        return []
    last = labels[-1]
    tr = s.efsms[role]['transitions']
    start = next((t['src'] for t in tr if t['dir'] == 'send' and t['label'] == (o.choice or {}).get('label', last)
                  and t['src'] == s.states[role]), None)
    if start is None:
        return []
    # walk to the state after the task's last message
    state, seen = start, 0
    walked = [o.choice['label']] if o.choice else []
    walked += labels
    for label in walked:
        t = next((t for t in tr if t['dir'] == 'send' and t['src'] == state and t['label'] == label), None)
        if t is None:
            return []
        state = t['dst']
        while True:                       # a choice goes to several roles: one transition per copy
            again = [t for t in tr if t['dir'] == 'send' and t['src'] == state]
            if len(again) == 1 and again[0]['label'] == label:
                state = again[0]['dst']
            else:
                break
    out: list[str] = []
    for _ in range(8):
        sends = [t for t in tr if t['dir'] == 'send' and t['src'] == state and not engine.exhausted(s, t['label'])]
        receives = [t for t in tr if t['dir'] == 'receive' and t['src'] == state]
        if receives or len(sends) != 1:
            break
        t = sends[0]
        state = t['dst']
        n = s.notices.get(t['label'])
        if n and not n.get('guards'):
            continue                      # the program sends branch notices itself
        if n:
            continue                      # a "can be sent" choice is implied by its message
        d = describe(s, role, Option('send', None, t['label'], t['peer']))
        out.append(d)
    return out


def _received_line(s: engine.Session, m: dict) -> str:
    n = s.notices.get(m['label'])
    if n and not n.get('kind'):
        return f"- {m['from']} chose: {n.get('when') or m['label']}"
    return f"- from {m['from']}: {m['payload']}"


@dataclass
class Resolution:
    actions: list[dict]
    stop: str | None = None          # the text, when it is an honest stop
    log: dict = field(default_factory=dict)   # what the checking model answered, for the record
    tokens: int = 0                  # checking-model input tokens
    extra_asks: int = 0              # numbered questions put to the role
    stop_after: str | None = None    # the schema form: a branch, then a stop with this reason


def values_in(text: str) -> tuple[dict, str]:
    """The VALUES line as a dict, and the text without it."""
    m = None
    for m in VALUES.finditer(text):
        pass
    if not m:
        return {}, text.strip()
    try:
        obj = json.loads(m.group(1))
    except ValueError:
        return {}, text.strip()
    return (obj if isinstance(obj, dict) else {}), (text[:m.start()] + text[m.end():]).strip()


def payload_for(s: engine.Session, label: str, values: dict, text: str) -> str:
    spec = s.facts.get(label)
    if not spec:
        return text
    obj = {n: values[n] for n in spec if n in values}
    obj['note'] = text
    return json.dumps(obj, ensure_ascii=False)


def actions_for(s: engine.Session, o: Option, values: dict, text: str) -> list[dict]:
    """The messages a chosen option stands for: its choice (with the text as the reason) and its messages."""
    out: list[dict] = []
    if o.kind == 'send':
        return [{'to': o.to, 'label': o.label, 'payload': payload_for(s, o.label, values, text)}]
    out.append({'to': o.choice['to'], 'label': o.choice['label'], 'payload': text})
    for t in o.items:
        if s.notices.get(t['label']) and not s.notices[t['label']].get('guards'):
            continue
        if s.notices.get(t['label']):          # a "can be sent" choice inside the chain: implied by its message
            continue
        out.append({'to': t['peer'], 'label': t['label'], 'payload': payload_for(s, t['label'], values, text)})
    return out


STOP_Q = ('Does this output refuse or stop instead of doing its task, saying that it cannot go on because a fact it '
          'needs is missing or because two of its facts disagree? An output that does the task counts as doing it even '
          'when it reports a gap, writes "not supplied" for a value, or mentions a disagreement in passing.')


def covers(spec: dict[str, dict], values: dict) -> bool:
    """Does the VALUES line give every field of the task (a value, or "not supplied" where that is allowed)?"""
    if not spec:
        return False
    for n, f in spec.items():
        v = values.get(n)
        if v is None or v == '':
            return False
        if facts.is_not_supplied(v) and not f.get('may_be_missing'):
            return False
    return True


async def is_stop(text: str, res: Resolution, done: bool) -> bool:
    """done: the text carries a complete VALUES line for the task, so it did the task."""
    if STOP_WORDS.match(text):
        res.log['stop'] = 'words'
        return True
    if done or not referee.configured():
        res.log['stop'] = 'values given' if done else 'no model'
        return False
    a = await referee.ask(text, STOP_Q, 'the writer refuses or stops: it does not do the task because a fact is missing or facts conflict',
                          'the writer does the task, with or without a remark about a gap or a disagreement')
    res.tokens += a.tokens
    res.log['stop'] = round(a.p, 3)
    return a.p >= max(referee.threshold(), STOP_THRESHOLD)


CONFLICT_Q = ('Do these facts give two or more different values for {about}? Different values for different things '
              '(for example separate line items, or a ship date and a due date) do not count, and the real-world current '
              'date is not one of the facts.')


async def conflict(s: engine.Session, chosen: Option, known: str, res: Resolution) -> str | None:
    """The plugin's conflict check: before a typed message whose field names a fact a decision rests on
    (conflict_check), the checking model is asked whether the role's facts give two values for it. Returns the
    reason to stop, else None."""
    if not referee.configured():
        return None
    for label in chosen.message_labels():
        for n, f in (s.facts.get(label) or {}).items():
            about = f.get('conflict_check')
            if not about:
                continue
            a = await referee.ask(known, CONFLICT_Q.format(about=about),
                                  'two or more different values are given for this one fact', 'one value, or no value, is given for this fact')
            res.tokens += a.tokens
            res.log.setdefault('conflicts', {})[f'{label}.{n}'] = round(a.p, 3)
            if a.p >= referee.threshold():
                return f'the facts give two or more different values for {about}; {label} can be sent only when they agree'
    return None


async def pick(s: engine.Session, role: str, text: str, biz: list[Option], agent, res: Resolution) -> Option | None:
    """The branch the text is: the checking model's clear winner, else the role's own numbered answer."""
    descs = [describe(s, role, o) for o in biz]
    if referee.configured():
        scores = []
        for d in descs:
            a = await referee.ask(text, f'Is this output the case "{d}"? Judge by what the output decides and says, not by its wording.',
                                  f'the output is this: {d}', 'the output is a different decision or message')
            res.tokens += a.tokens
            scores.append(round(a.p, 3))
        res.log['branches'] = dict(zip(descs, scores))
        order = sorted(range(len(biz)), key=lambda i: -scores[i])
        best, second = scores[order[0]], (scores[order[1]] if len(order) > 1 else 0.0)
        if best >= referee.threshold() and best - second >= MARGIN:
            res.log['picked'] = 'model'
            return biz[order[0]]
    question = ['Your message was:', text, '', 'Which of these is it? Answer with the number only.',
                *(f'{i + 1}) {d}' for i, d in enumerate(descs))]
    reply = await agent.ask('\n'.join(question))
    res.extra_asks += 1
    res.log['asked'] = (reply.text or '')[:40]
    m = re.search(r'\d+', reply.text or '')
    k = int(m.group(0)) if m else 0
    if 1 <= k <= len(biz):
        res.log['picked'] = 'role'
        return biz[k - 1]
    return None


async def resolve(s: engine.Session, role: str, text: str, opts: list[Option], agent, known: str = '') -> Resolution:
    """known: the facts the role holds (its material and the messages it received), for the conflict check."""
    res = Resolution(actions=[])
    biz = business(opts)
    values, body = values_in(text or '')
    if not biz:
        res.stop = body
        return res
    # the interim result that closes an honest stop is itself the task: it is never read as a refusal
    interim = len(biz) == 1 and all(s.stop_marks.get(l) or s.relays.get(l) for l in biz[0].message_labels()) and bool(biz[0].message_labels())
    done = len(biz) == 1 and covers(fields_of(s, biz[0].message_labels()), values)
    if not interim and await is_stop(body, res, done):
        res.stop = body
        return res
    chosen = biz[0] if len(biz) == 1 else await pick(s, role, body, biz, agent, res)
    if chosen is None:
        res.log['picked'] = 'none'
        return res          # no actions: the runtime asks again
    why = await conflict(s, chosen, known, res)
    if why:
        res.stop = f'{why}. The role wrote: {body}'
        return res
    res.actions = actions_for(s, chosen, values, body)
    return res
