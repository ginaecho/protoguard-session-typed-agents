"""The ProtoGuard runtime, all code (a port of the plugin's lib/runtime.js): scheduler, gate and
ledger drive the session; an agent is called only to act as a role when the scheduler says that
role must act.

  scheduler: the roles whose local state has an enabled send are asked, in parallel;
             a role that can only wait is never asked
  gate:      each proposed message is admitted only if the role's EFSM allows it now and its
             payload fits the declared type; a rejected role is asked again
  ledger:    every admitted message is recorded in order and delivered (FIFO per sender)
  escape (on by default): a role that has no honest message to send answers
             {"blocked": "<reason>"} instead of guessing. When the protocol has an honest branch
             (not decided / not yet) open for that role, the code plays it, so the other roles
             learn of the stop; else the run stops ("blocked"). The reason is in the ledger.

The roles are reached through a backend (see RoleBackend): ProtoGuard as a MAF orchestration
uses MAF agents (protoguard_maf.maf); tests use scripted roles.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

from . import engine, facts, prompts, schemamode, taskmode
from .replies import actions_in, blocked_in

MAX_RETRIES = 3


def turn_timeout_s() -> float | None:
    """The scheduler's limit on one role turn, in seconds (STJP_TURN_TIMEOUT_MS; 0 turns it off; default 10 minutes)."""
    raw = os.environ.get('STJP_TURN_TIMEOUT_MS')
    try:
        ms = float(raw) if raw is not None else 600000.0
    except ValueError:
        ms = 600000.0
    return ms / 1000.0 if ms > 0 else None
LOOP_REPEATS = 4    # the same message cycle this many times in a row, with nothing else: livelock
MAX_CYCLE = 6       # longest cycle (in messages) the livelock check looks for


@dataclass
class Reply:
    text: str
    usage: dict = field(default_factory=dict)       # {'input': n, 'output': n}


class RoleChat(Protocol):
    async def ask(self, text: str, schema: dict | None = None) -> Reply: ...
    async def close(self) -> None: ...


class RoleBackend(Protocol):
    async def open(self, role: str, system: str) -> RoleChat: ...


class RoleFailed(Exception):
    pass


def default_max_steps(s: engine.Session) -> int:
    """Step budget: about four uses of every message the protocol can send, and at least 40."""
    labels = {f"{t['peer']}:{t['label']}" for e in s.efsms.values() for t in e['transitions'] if t['dir'] == 'send'}
    return max(40, 4 * len(labels))


def livelock(s: engine.Session) -> list[str] | None:
    """The ledger's tail repeats one cycle LOOP_REPEATS times: that cycle, else None. A cycle with a
    bounded message (@max) is left to its bound: the gate ends it by the protocol's own rules."""
    log = [e for e in s.log if e['kind'] == 'send']
    sends = [f"{e['from']} -> {e['to']} : {e['label']}" for e in log]
    for length in range(1, MAX_CYCLE + 1):
        if len(sends) < length * LOOP_REPEATS:
            break
        tail = sends[-length * LOOP_REPEATS:]
        cycle = tail[:length]
        bounded = any((s.bounds.get(e['label']) or 0) > 0 for e in log[-length:])
        if not bounded and all(m == cycle[i % length] for i, m in enumerate(tail)):
            return cycle
    return None


# Branch notices of a compiled workflow tell the other roles which branch the decider chose. The
# decider's first notice is its decision (an agent call); the rest of that branch's notices are
# then the only message it may send, so the program sends them. They carry only which branch was
# chosen, never the decider's message: that message was written for its own receiver.
def notice_text(s: engine.Session, role: str, label: str, reason: str = '') -> str:
    n = s.notices.get(label) or {}
    if n.get('kind'):                 # an honest stop tells every role why
        return f"{role} could not go on: {reason or n.get('when') or label}"
    return f"{role} chose the branch: {n.get('when') or label}"


def _automatic(s: engine.Session, label: str) -> bool:
    """A message the program sends itself: a branch notice, or the hand-off of an honest stop."""
    return bool(s.notices.get(label) or s.relays.get(label))


def _auto_text(s: engine.Session, role: str, label: str, reason: str) -> str:
    if s.relays.get(label):
        return f"{role} could not go on: {reason or 'no reason given'}"
    return notice_text(s, role, label, reason)


def _honest_notice(s: engine.Session, label: str) -> bool:
    return bool((s.notices.get(label) or {}).get('kind'))


def _branch_of(s: engine.Session, label: str) -> str:
    return (s.notices.get(label) or {}).get('branch') or label


def _auto_now(s: engine.Session, label: str, branch: str | None = None) -> bool:
    """The program may send this now: an honest notice only as a follow-up of the branch the role
    itself just chose, since only the role can give its reason."""
    return _automatic(s, label) and (not _honest_notice(s, label) or not s.notices[label].get('branch')
                                     or _branch_of(s, label) == branch)


def _sent_entry(s: engine.Session, step: int) -> dict | None:
    return next((e for e in s.log if e['kind'] == 'send' and e['step'] == step), None)


def _condition_false(s: engine.Session, role: str, label: str) -> bool:
    cond = s.conditions.get(label)
    return bool(cond) and facts.evaluate(cond, values_for(s, role)) is False


def _send_notices(s: engine.Session, role: str, reason: str, branch: str | None = None) -> int:
    sent = 0
    for _ in range(100):
        allowed = engine.allowed_sends(s, role)
        if len(allowed) != 1 or not _auto_now(s, allowed[0]['label'], branch):
            break
        a = allowed[0]
        if _condition_false(s, role, a['label']):
            break
        v = engine.send(s, role, a['to'], a['label'], _auto_text(s, role, a['label'], reason))
        if not v['admitted']:
            break
        _sent_entry(s, v['step'])['auto'] = True
        sent += 1
    return sent


def _only_notice(s: engine.Session, role: str) -> bool:
    allowed = engine.allowed_sends(s, role)
    return len(allowed) == 1 and _auto_now(s, allowed[0]['label']) and not _condition_false(s, role, allowed[0]['label'])


# ------------------------------------------------------------------ typed facts (facts.py)

def material_of(brief: Any) -> str:
    """A role's material: the "material" of its brief when the brief is an object (or the JSON
    text of one, as the builder passes it), else the whole brief."""
    if isinstance(brief, str):
        try:
            parsed = json.loads(brief)
        except ValueError:
            return brief
        if not isinstance(parsed, dict):
            return brief
        brief = parsed
    if isinstance(brief, dict):
        m = brief.get('material')
        if m is None:
            return ''
        return m if isinstance(m, str) else json.dumps(m, ensure_ascii=False)
    return str(brief or '')


def values_for(s: engine.Session, role: str, extra: dict | None = None) -> dict:
    """The field values a role knows: those of the typed messages it sent or received (the latest wins),
    and how many times each message was sent so far (Label.times_sent, counted by the program)."""
    labels = {t['label'] for e in s.efsms.values() for t in e['transitions']}
    values: dict[str, Any] = facts.times_sent(s.log, labels)
    for m in engine.history(s, role):
        spec = s.facts.get(m['label'])
        if not spec:
            continue
        obj = facts.object_of(m['own'] if 'own' in m else m['payload'])   # the sender's own fields, not the attachments
        if not obj:
            continue
        for f in spec:
            if f in obj:
                values[f"{m['label']}.{f}"] = obj[f]
    values.update(extra or {})
    return values


def received_text(s: engine.Session, role: str) -> str:
    """The texts a role has sent and received (for the "received" source)."""
    return '\n'.join(str(m['payload']) for m in engine.history(s, role))


def _shown_values(cond: str, values: dict) -> str:
    return ', '.join(f"{r} = {'(unknown)' if values.get(r) is None else json.dumps(values[r], ensure_ascii=False)}"
                     for r in facts.refs_of(cond))


def last_fed(s: engine.Session, role: str) -> dict | None:
    """The last message a role received from another role (a branch notice or a relay is not one), from the ledger."""
    for e in reversed(s.log):
        if e['kind'] == 'send' and e.get('to') == role and e.get('from') != role \
                and e['label'] not in (s.notices or {}) and e['label'] not in (s.relays or {}):
            return e
    return None


def redo_closed(s: engine.Session, role: str, label: str) -> str | None:
    """A redo branch (notices[label]['redo'], the plugin's lib/compile.js) asks the role that actually fed this one,
    read from the ledger; the redo branches of the other possible feeders are closed. A port of the plugin's redoClosed."""
    r = ((s.notices or {}).get(label) or {}).get('redo')
    if not r:
        return None
    last = last_fed(s, role)
    if last is None:              # nothing in the ledger (the compiler adds a redo only where every path feeds the role)
        return None
    restated = (getattr(s, 'restatements', None) or {}).get(last['label']) or last['label']
    if last['from'] == r['from'] and restated == r['label']:
        return None
    return f"this redo asks {r['from']} for {r['label']}, but the message {role} received last is {last['label']} from {last['from']}"


def closed_for(s: engine.Session, role: str) -> dict[str, str]:
    """The options the program closes for a role now, each with its reason: a branch whose
    condition is false, and a redo branch that asks a role other than the one that fed this one.
    (The plugin's conflict check needs its classifier; it is not run here.)"""
    closed: dict[str, str] = {}
    for a in engine.allowed_sends(s, role):
        why = redo_closed(s, role, a['label'])
        if why:
            closed[a['label']] = why
    # the plain stop beside redo branches (notices[label]['fallback']) is for the paths with no one to ask: closed when a
    # redo branch fits the ledger (the plugin's closedFor)
    allowed = engine.allowed_sends(s, role)
    notices = s.notices or {}
    if any((notices.get(a['label']) or {}).get('redo') and a['label'] not in closed for a in allowed):
        for a in allowed:
            if (notices.get(a['label']) or {}).get('fallback'):
                closed[a['label']] = 'a redo fits the ledger: ask again first'
    for a in engine.allowed_sends(s, role):
        cond = s.conditions.get(a['label'])
        if not cond or a['label'] in closed:
            continue
        values = values_for(s, role)
        if facts.evaluate(cond, values) is False:
            closed[a['label']] = f'its condition {cond} is false ({_shown_values(cond, values)})'
    return closed


def auto_branch_on(s: engine.Session) -> bool:
    """The program takes every routing decision (on by default; STJP_AUTO_BRANCH=off, or session.auto_branch =
    False, asks the deciding role instead, with the false branches closed); the same switch as the plugin's."""
    on = getattr(s, 'auto_branch', None)
    return bool(on) if on is not None else os.environ.get('STJP_AUTO_BRANCH', 'on').lower() != 'off'


def route_at(s: engine.Session, role: str) -> dict | None:
    """A port of the plugin's routeAt. A routing decision (every branch
    has "if") is taken by the program: the branch whose condition holds on the values the deciding role holds.
    When no branch can be worked out (a value not supplied, a loop limit closed the branch the values choose),
    the program takes the decision's "not decided" path with that reason. A role's judgement (no "if") is never
    taken for it. Returns {'option', 'reason', 'routed'} | {'option', 'reason', 'unroutable'} | {'stop'} | None."""
    notices = s.notices or {}
    open_ = [a for a in engine.allowed_sends(s, role) if (notices.get(a['label']) or {}).get('route')]
    if not open_:
        return None
    values = values_for(s, role)
    holds, unknown = [], []
    for a in open_:
        cond = None if notices[a['label']].get('kind') else s.conditions.get(a['label'])
        if not cond:
            continue
        r = facts.evaluate(cond, values)
        if r is True:
            holds.append(a)
        elif r is None:
            unknown += [x for x in facts.refs_of(cond) if facts.is_missing(values.get(x)) and x not in unknown]
    labels = list(dict.fromkeys(a['label'] for a in holds))
    if len(labels) == 1:
        cond = s.conditions[labels[0]]
        return {'option': holds[0], 'reason': f'the program checked {cond} ({_shown_values(cond, values)}): true', 'routed': True}
    if len(labels) > 1:
        why = f"the conditions of several branches hold ({'; '.join(s.conditions[l] for l in labels)}), so the program cannot route"
    elif unknown:
        why = f"{', '.join(unknown)} {'are' if len(unknown) > 1 else 'is'} not supplied, so the program cannot route"
    else:
        why = 'no open branch has a condition that holds (a loop limit closed the branch the values choose), so the program cannot route'
    stop = next((a for a in open_ if notices[a['label']].get('kind') == 'not_decided'), None)
    return {'option': stop, 'reason': why, 'unroutable': True} if stop else {'stop': why}


def _shape(spec: dict) -> str:
    parts = []
    for n, f in spec.items():
        inner = facts.type_name(f.get('type')) + (' YYYY-MM-DD' if f.get('type') == 'Date' else '')
        if f.get('may_be_missing'):
            inner += ', or "' + facts.MISSING + '"'
        parts.append('"' + n + '": <' + inner + '>')
    return '{' + ', '.join(parts) + ', "note": "<the message itself, in full: everything it carries besides these fields>"}'


def fact_problem(s: engine.Session, role: str, a: dict, brief: Any) -> str | None:
    """A typed message: every field of its type and backed by its source, and the message's
    checks hold. None, or the reason for the rejection."""
    spec = s.facts.get(a['label'])
    if not spec:
        return None
    obj = facts.object_of(a['payload'])
    if obj is None:
        return f"{a['label']} carries fields: answer its payload as a JSON object {_shape(spec)}"
    material = material_of(brief)
    received = received_text(s, role)
    for name, f in spec.items():
        if f.get('may_be_missing') and facts.is_not_supplied(obj.get(name)):
            continue
        t = facts.type_problem(f.get('type'), obj.get(name))
        if t:
            hint = f'; write "{facts.MISSING}" if your facts do not give it' if f.get('may_be_missing') else ''
            return f'field {name} ' + (f'is missing{hint}' if t == 'missing'
                                       else f'{t} (got {json.dumps(obj.get(name), ensure_ascii=False)}){hint}')
        why = facts.source_problem(f, obj[name], material=material, received=received)
        if why:
            literal = (' This source requires a literal value from the evidence, not a paraphrase or a conversion '
                       'from prose to true/false.') if facts.is_words(f.get('type')) or f.get('type') not in facts.NUMERIC | {'Date'} else ''
            return (f'field {name} = {json.dumps(obj[name], ensure_ascii=False)} {why}. Use only figures you hold; '
                    'if your facts do not give it, ' + (schemamode.STOP_HINT if schemamode.enabled(s)
                                                        else 'choose the "not yet" option, or answer {"blocked": "<reason>"}') + literal)
    own = {f"{a['label']}.{n}": obj.get(n) for n in spec}
    for c in s.checks.get(a['label']) or []:
        values = values_for(s, role, own)
        result = facts.evaluate(c, values)
        if result is not True:
            return f"the check {c} is {'false' if result is False else 'unknown'} ({_shown_values(c, values)})"
    return None


def batch_fact_problem(s: engine.Session, role: str, actions: list[dict], brief: Any) -> str | None:
    """The fact checks of a whole answer, on a copy of the session: a later message's checks may
    read the fields of an earlier one in the same answer."""
    staged = copy.copy(s)
    staged.states = dict(s.states)
    staged.log = list(s.log)
    staged.buffers = {r: list(b) for r, b in s.buffers.items()}
    for a in actions:
        resolve_to(staged, role, a)
        if not a.get('to'):
            peers = sorted({t['peer'] for t in staged.efsms[role]['transitions'] if t['dir'] == 'send' and t['label'] == a['label']})
            return NO_RECEIVER.format(label=a['label'], peers=', '.join(peers) or 'no role (unknown label)')
        if _automatic(staged, a['label']) and not any(
                x['label'] == a['label'] and x['to'] == a['to'] for x in engine.allowed_sends(staged, role)):
            continue
        problem = fact_problem(staged, role, a, brief)
        if problem:
            return f"{a['label']}: {problem}"
        if _condition_false(staged, role, a['label']):
            return f"{a['label']} is closed by the program: its condition {staged.conditions[a['label']]} is false."
        opener = implied_choice(staged, role, a)
        if opener and engine.send(staged, role, opener['to'], opener['label'], notice_text(staged, role, opener['label'], ''))['admitted']:
            _send_notices(staged, role, '', _branch_of(staged, opener['label']))
        notice = a['label'] in staged.notices
        payload = notice_text(staged, role, a['label'], a['payload']) if notice else a['payload']
        if not engine.send(staged, role, a['to'], a['label'], payload)['admitted']:
            break
        if notice:
            _send_notices(staged, role, a['payload'], _branch_of(staged, a['label']))
    return None


def resolve_to(s: engine.Session, role: str, a: dict) -> dict:
    """The receiver of a label is fixed by the protocol state, so a role need not name it: the
    unique peer the role may send that label to now, else the unique peer of that label anywhere
    in its EFSM (the gate then says why it is not allowed now). Left empty only when the same
    label may go to two peers, which the turn text shows."""
    if a.get('to'):
        return a
    peers = sorted({x['to'] for x in engine.allowed_sends(s, role) if x['label'] == a['label']})
    if len(peers) != 1:
        peers = sorted({t['peer'] for t in s.efsms[role]['transitions'] if t['dir'] == 'send' and t['label'] == a['label']})
    if len(peers) == 1:
        a['to'] = peers[0]
    elif peers and a['label'] in s.notices:
        # a branch choice is one decision, whoever hears it first: the program sends the notice to
        # every other role that must hear it, so the role need not pick a receiver
        a['to'] = peers[0]
    return a


NO_RECEIVER = 'say in "to" which role {label} goes to: {peers}'


REAL_DATE = ('a stop must rest on the facts of this process, and the real-world date is not one of them: '
             'the messages are the events (a delivery message means the goods were delivered). Decide from the facts you were given.')


def implied_choice(s: engine.Session, role: str, a: dict) -> dict | None:
    """The "X can be sent" choice that a message X implies when X is not allowed yet but the choice
    is: the role sends X, the choice is made by that. None when X is allowed as it is or no such
    choice is open now."""
    allowed = engine.allowed_sends(s, role)
    if a['label'] in s.notices or any(x['label'] == a['label'] and x['to'] == a.get('to') for x in allowed):
        return None
    opens = [x for x in allowed if (s.notices.get(x['label']) or {}).get('guards') == a['label']]
    return opens[0] if len(opens) == 1 else None


def _last_reason(s: engine.Session, role: str) -> str:
    """The reason a role gave for its latest honest stop, else its latest message."""
    mine = [e for e in s.log if e['kind'] == 'send' and e['from'] == role]
    honest = next((e for e in reversed(mine) if not e.get('auto') and _honest_notice(s, e['label'])), None)
    last = honest or (mine[-1] if mine else None)
    return (last.get('note') or last['payload']) if last else ''


def _add_usage(total: dict, usage: dict | None) -> dict:
    for k, v in (usage or {}).items():
        total[k] = total.get(k, 0) + (v or 0)
    return total


@dataclass
class _Ctx:
    session: engine.Session
    backend: RoleBackend
    briefs: dict[str, str]
    shared: str
    shown: dict[str, set[int]]
    usage: dict[str, dict]
    agents: dict[str, RoleChat] = field(default_factory=dict)
    turn_timeout: float | None = None

    async def agent(self, role: str) -> RoleChat:
        if role not in self.agents:
            build = (taskmode.system if taskmode.enabled(self.session) else schemamode.system if schemamode.enabled(self.session)
                     else prompts.system)
            self.agents[role] = await self.backend.open(
                role, build(self.session, role, self.briefs.get(role, ''), self.shared))
        return self.agents[role]


async def _play_turn(ctx: _Ctx, role: str) -> dict | None:
    """Ask one role until the gate admits its message(s), or it runs out of retries.
    Returns None, or {'stop': ...} when the role stopped honestly with no honest branch open."""
    s = ctx.session
    if engine.step_limit_reached(s):
        return {'step_limit': True}
    if _only_notice(s, role):                  # nothing to decide: no agent call
        _send_notices(s, role, _last_reason(s, role))
        return None
    closed = closed_for(s, role)               # options the program closes now (conditions)
    for label, why in closed.items():          # every condition the program worked out, in the ledger
        s.log.append({'kind': 'condition', 'role': role, 'label': label, 'result': False, 'reason': why})
    auto = route_at(s, role) if auto_branch_on(s) else None
    if auto and 'stop' in auto:                # a routing decision with no branch and no "not decided" path
        s.log.append({'kind': 'condition', 'role': role, 'result': 'unroutable', 'reason': auto['stop'], 'auto': True})
        return {'stop': {'role': role, 'reason': auto['stop'], 'state': s.states[role]}}
    if auto:                                   # the branch is decided by code: no model call
        label = auto['option']['label']
        v = engine.send(s, role, auto['option']['to'], label, notice_text(s, role, label, auto['reason']))
        if v.get('step_limit'):
            return {'step_limit': True}
        if v['admitted']:
            entry = _sent_entry(s, v['step'])
            entry['note'] = auto['reason']
            entry['computed'] = True
            s.log.append({'kind': 'condition', 'role': role, 'label': label, 'result': True if auto.get('routed') else 'unroutable',
                          'reason': auto['reason'], 'auto': True})
            _send_notices(s, role, auto['reason'], _branch_of(s, label))
            return None
    brief = ctx.briefs.get(role, '')
    known = f'{material_of(brief)}\n{received_text(s, role)}'
    rejection = None
    failures = 0
    while True:
        agent = await ctx.agent(role)
        received = [m for m in engine.history(s, role) if m['to'] == role]
        # a stateless role call brings every message the role has received; a session role only the new ones
        # the turn brings the messages received since the role's last turn; a stateless call also carries the rest
        # of the role's messages as its retained facts (prompts.turn)
        inbox = [m for m in received if m['step'] not in ctx.shown[role]]
        ctx.shown[role].update(m['step'] for m in inbox)
        by_code = bool(getattr(agent, 'by_code', False))
        if by_code:                                    # a tool or a process: played by code, given the turn as data
            reply = await agent.act(inbox, engine.allowed_sends(s, role), s.notices, rejection)
            _add_usage(ctx.usage[role], reply.usage)
            resolution = None
            actions = actions_in(reply.text)
            record = {'role': role, 'attempt': failures, 'reply': reply.text, 'admitted': [], 'rejected': None}
        elif taskmode.enabled(s):
            # the task form: no labels or options in the turn; code and the checking model read the text
            opts = taskmode.options(s, role, closed)
            try:
                reply = await asyncio.wait_for(agent.ask(taskmode.turn(s, role, inbox, rejection, opts)), ctx.turn_timeout)
            except asyncio.TimeoutError:
                return _end_turn(ctx, role, closed, f'no answer within {round(ctx.turn_timeout)} s', failures + 1)
            _add_usage(ctx.usage[role], reply.usage)
            resolution = await taskmode.resolve(s, role, reply.text, opts, agent, known)
            if resolution.tokens or resolution.extra_asks:
                _add_usage(ctx.usage.setdefault('checking-model', {}), {'input': resolution.tokens, 'output': 0, 'calls': 0})
            actions = resolution.actions
            record = {'role': role, 'attempt': failures, 'reply': reply.text, 'admitted': [], 'rejected': None,
                      'task': resolution.log, 'extra_asks': resolution.extra_asks}
        elif schemamode.enabled(s):
            # the schema form: one JSON object the provider enforces; code routes it, no other model is asked
            form = schemamode.form(s, role, closed)
            try:
                reply = await asyncio.wait_for(agent.ask(schemamode.turn(s, role, inbox, rejection, form), schema=form.schema), ctx.turn_timeout)
            except asyncio.TimeoutError:
                return _end_turn(ctx, role, closed, f'no answer within {round(ctx.turn_timeout)} s', failures + 1)
            _add_usage(ctx.usage[role], reply.usage)
            resolution = schemamode.resolve(s, role, reply.text, form)
            actions = resolution.actions
            record = {'role': role, 'attempt': failures, 'reply': reply.text, 'admitted': [], 'rejected': None,
                      'task': resolution.log}
        else:
            try:
                reply = await asyncio.wait_for(agent.ask(prompts.turn(s, role, inbox, rejection, closed)), ctx.turn_timeout)
            except asyncio.TimeoutError:
                return _end_turn(ctx, role, closed, f'no answer within {round(ctx.turn_timeout)} s', failures + 1)
            _add_usage(ctx.usage[role], reply.usage)
            resolution = None
            actions = actions_in(reply.text)
            record = {'role': role, 'attempt': failures, 'reply': reply.text, 'admitted': [], 'rejected': None}
        s.turns.append(record)
        if engine.step_limit_reached(s):
            return {'step_limit': True}
        rejection = None
        blocked = resolution.stop if resolution is not None else (blocked_in(reply.text) if s.escape else None)
        if blocked and not actions and facts.uses_real_date(blocked, known):
            rejection = record['rejected'] = REAL_DATE
            s.log.append({'kind': 'reject', 'from': role, 'label': '(blocked)', 'reason': REAL_DATE})
            failures += 1
            if failures > MAX_RETRIES:
                return _end_turn(ctx, role, closed, f'no admissible message after {MAX_RETRIES + 1} tries', failures)
            continue
        if blocked and not actions:
            return _stop_here(s, role, blocked, closed, record)
        if not actions:
            s.no_action += 1
            rejection = (resolution.log.get('problem') or 'your answer could not be matched to one of the things you may do now.'
                         if resolution is not None else 'your answer had no {"to","label","payload"} object.')
        else:
            bad = next((a for a in actions if a['label'] in closed), None)
            real_date = next((a for a in actions if _honest_notice(s, a['label']) and facts.uses_real_date(a['payload'], known)), None)
            # "X can be sent" for a typed message comes with X in the same answer, so X's fields are
            # checked before the choice is made, and "not yet" stays open when they fail
            lone = next((a for a in actions if (s.notices.get(a['label']) or {}).get('guards')
                         and s.facts.get(s.notices[a['label']]['guards'])
                         and not any(x['label'] == s.notices[a['label']]['guards'] for x in actions)), None)
            if bad:
                rejection = record['rejected'] = f"{bad['label']} is closed by the program: {closed[bad['label']]}."
            elif real_date:
                rejection = record['rejected'] = REAL_DATE
            elif lone:
                g = s.notices[lone['label']]['guards']
                rejection = record['rejected'] = (
                    f"{lone['label']} opens {g}: send both in one answer, a JSON array "
                    f'[{{"to": "{lone["to"]}", "label": "{lone["label"]}", ...}}, {{"to": ..., "label": "{g}", "payload": {{...}}}}], '
                    f"so {g}'s fields are checked first")
            else:
                p = batch_fact_problem(s, role, actions, brief)
                if p:
                    rejection = record['rejected'] = p
            if rejection:
                s.log.append({'kind': 'reject', 'from': role, 'label': actions[0]['label'], 'reason': rejection})
        if not rejection and actions:
            for a in actions:
                resolve_to(s, role, a)
                # a branch notice is the role's decision only when the role has a choice now; the
                # rest of that branch's notices are sent by the program, so the ones a role writes are dropped
                notice = a['label'] in s.notices
                if notice and _only_notice(s, role):
                    continue
                # a notice or hand-off the program has already sent for this turn: the role's copy is dropped
                if record['admitted'] and _automatic(s, a['label']) and not any(
                        x['label'] == a['label'] and x['to'] == a['to'] for x in engine.allowed_sends(s, role)):
                    continue
                # a typed message sent without its "can be sent" choice makes that choice
                opener = implied_choice(s, role, a)
                if opener:
                    reason = f"sent with {a['label']}"
                    v0 = engine.send(s, role, opener['to'], opener['label'], notice_text(s, role, opener['label'], reason))
                    if v0.get('step_limit'):
                        return {'step_limit': True}
                    if v0['admitted']:
                        _sent_entry(s, v0['step'])['note'] = reason
                        record['admitted'].append(v0['step'])
                        _send_notices(s, role, reason, _branch_of(s, opener['label']))
                # a decision delivers which branch was chosen; the decider's own words stay in the ledger
                payload = notice_text(s, role, a['label'], a['payload']) if notice else a['payload']
                v = engine.send(s, role, a['to'], a['label'], payload)
                if v.get('step_limit'):
                    return {'step_limit': True}
                if not v['admitted']:
                    rejection = record['rejected'] = f"{a['label']} to {a['to']} was rejected: {v['reason']}."
                    break
                entry = _sent_entry(s, v['step'])
                if notice:
                    entry['note'] = a['payload']
                if by_code:
                    entry['by_code'] = True
                record['admitted'].append(v['step'])
                if notice:
                    _send_notices(s, role, a['payload'], _branch_of(s, a['label']))
        # done once something was admitted; a rejected tail is offered again on the role's next turn
        if record['admitted']:
            first = _sent_entry(s, record['admitted'][0])
            _send_notices(s, role, (first.get('note') or first['payload']) if first else '',
                          _branch_of(s, first['label']) if first and first['label'] in s.notices else None)
            after = getattr(resolution, 'stop_after', None)
            if after and not rejection:
                # the schema form's decision followed by a stop (a branch, then "cannot yet"): the stop of the state
                # the branch reached, as the menu form's next turn answering {"blocked"} would make it
                return _stop_here(s, role, after, closed_for(s, role), record)
            return None
        failures += 1
        if failures > MAX_RETRIES:
            return _end_turn(ctx, role, closed, f'no admissible message after {MAX_RETRIES + 1} tries', failures)


def _end_turn(ctx: '_Ctx', role: str, closed: dict[str, str], cause: str, attempts: int) -> dict | None:
    """A turn the scheduler ends (the plugin's endTurn): the role gave no admissible answer after its
    retries, or no answer in time. The program takes the protocol's honest move for it when it has one now (not
    decided / not yet, or the interim result when that is all it may send); the ledger records the step, the role, its
    state and the cause. With no honest move there, the role fails and the error names the step and the state."""
    s = ctx.session
    entry = {'kind': 'timeout', 'step': s.step, 'role': role, 'state': s.states[role], 'cause': cause, 'attempts': attempts}
    reason = f"the scheduler ended {role}'s turn: {cause}"
    honest = next((a for a in engine.allowed_sends(s, role)
                   if (s.notices.get(a['label']) or {}).get('kind') and a['label'] not in closed), None)
    if honest:
        v = engine.send(s, role, honest['to'], honest['label'], notice_text(s, role, honest['label'], reason))
        if v.get('step_limit'):
            return {'step_limit': True}
        if v['admitted']:
            _sent_entry(s, v['step'])['note'] = reason
            s.log.append({**entry, 'handled': 'honest', 'label': honest['label']})
            _send_notices(s, role, reason, _branch_of(s, honest['label']))
            return None
    marks = engine.allowed_sends(s, role)
    if marks and all(s.stop_marks.get(a['label']) for a in marks):
        v = engine.send(s, role, marks[0]['to'], marks[0]['label'], f'UNRESOLVED: {reason}')
        if v.get('admitted'):
            s.log.append({**entry, 'handled': 'interim', 'label': marks[0]['label']})
            return None
    s.log.append({**entry, 'handled': False})
    raise RoleFailed(f'{role} at step {s.step} (state {s.states[role]}): {cause}, and no honest move is open there')


def _stop_here(s: engine.Session, role: str, reason: str, closed: dict[str, str], record: dict) -> dict | None:
    """A role's stop at its current state: the protocol's own honest branch (not decided / not yet) when one is
    open now, played by the program so the other roles learn of it; else the run stops ("blocked")."""
    record['blocked'] = reason
    honest = next((a for a in engine.allowed_sends(s, role)
                   if (s.notices.get(a['label']) or {}).get('kind') and a['label'] not in closed), None)
    if honest:
        v = engine.send(s, role, honest['to'], honest['label'], notice_text(s, role, honest['label'], reason))
        if v.get('step_limit'):
            return {'step_limit': True}
        if v['admitted']:
            _sent_entry(s, v['step'])['note'] = reason
            record['admitted'].append(v['step'])
            _send_notices(s, role, reason, _branch_of(s, honest['label']))
            return None
    return {'stop': {'role': role, 'reason': reason, 'state': s.states[role]}}


def _honest_stop_of(s: engine.Session, outcome: str) -> dict | None:
    """The send that carries the reason of an honest stop (not decided / not yet), else None. The
    compiler ends every such path with an interim result (stop marks); a run that ended early after
    a notice whose branch can only stop counts too."""
    sends = [e for e in s.log if e['kind'] == 'send']

    def honest(e: dict) -> bool:
        return not e.get('auto') and _honest_notice(s, e['label'])

    mark = next((i for i, e in enumerate(sends) if s.stop_marks.get(e['label'])), -1)
    if mark >= 0:
        return next((e for e in reversed(sends[:mark]) if honest(e)), sends[mark])
    if outcome == 'complete' and s.stop_marks:
        return None
    return next((e for e in sends if honest(e) and s.notices[e['label']].get('stop')), None)


async def run(session: engine.Session, backend: RoleBackend, *, briefs: dict[str, str] | None = None,
              shared: str = '', max_steps: int | None = None,
              on_step: Callable[[engine.Session], Awaitable[None] | None] | None = None,
              turn_timeout: float | None = -1.0) -> dict:
    """Run the team to its end. Returns the result: outcome (complete, unresolved, blocked,
    stalled, livelock, step_limit, role_failed), error, stop, usage per role and in total."""
    s = session
    budget = default_max_steps(s) if max_steps is None else max_steps
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 1:
        raise ValueError('max_steps must be a positive whole number')
    s.max_steps = budget
    ctx = _Ctx(session=s, backend=backend, briefs=dict(briefs or {}), shared=shared,
               shown={r: set() for r in s.roles}, usage={r: {} for r in s.roles},
               turn_timeout=turn_timeout_s() if turn_timeout == -1.0 else turn_timeout)

    async def stepped() -> None:
        if on_step:
            r = on_step(s)
            if asyncio.iscoroutine(r):
                await r

    started = time.time()
    outcome = 'complete'
    error = None
    try:
        while True:
            st = engine.status(s)
            if st['complete']:
                break
            if st['stuck']:
                outcome = 'stalled'
                break
            cycle = livelock(s)
            if cycle:
                outcome = 'livelock'
                error = f"the roles repeated [{', '.join(cycle)}] {LOOP_REPEATS} times in a row with no other message"
                break
            if s.step >= budget:
                outcome = 'step_limit'
                error = f'{budget} messages without completing'
                break
            wave = [f['role'] for f in st['frontier']]
            # every role of the wave finishes before anything is decided, so no turn changes the
            # session after the run ended
            results = await asyncio.gather(*(_play_turn(ctx, role) for role in wave), return_exceptions=True)
            failed = next((r for r in results if isinstance(r, BaseException)), None)
            if failed:
                raise failed
            if any(r and r.get('step_limit') for r in results):
                outcome = 'step_limit'
                error = f'{budget} messages without completing'
                await stepped()
                break
            stops = [r['stop'] for r in results if r and 'stop' in r]
            if stops:
                first = stops[0]
                outcome = 'blocked'
                error = '; '.join(f"{b['role']}: {b['reason']}" for b in stops)
                s.stop = {'role': first['role'], 'reason': first['reason'], 'outcome': outcome, 'relayed': 0,
                          'others': stops[1:]}
                s.log.append({'kind': 'stop', 'role': first['role'], 'outcome': outcome, 'reason': first['reason']})
                for b in stops[1:]:
                    s.log.append({'kind': 'stop', 'role': b['role'], 'outcome': 'blocked', 'reason': b['reason']})
                await stepped()
                break
            await stepped()
    except Exception as e:  # noqa: BLE001 - a role (or its agent) that fails ends the run as role_failed
        outcome = 'role_failed'
        error = str(e) or type(e).__name__
    finally:
        for a in ctx.agents.values():
            try:
                await a.close()
            except Exception:  # noqa: BLE001 - a role that fails to close does not change the result
                pass
    honest_stop = _honest_stop_of(s, outcome)
    if honest_stop:
        reason = honest_stop.get('note') or honest_stop['payload']
        later = None if outcome == 'complete' else {'outcome': outcome, 'error': error, 'stop': s.stop}
        outcome = 'unresolved'
        error = f"{honest_stop['from']}: {reason}" + (
            f"; afterwards {later['outcome']}{': ' + later['error'] if later['error'] else ''}" if later else '')
        s.stop = {'role': honest_stop['from'], 'reason': reason, 'outcome': outcome, 'relayed': 0,
                  'branch': honest_stop['label'], **({'later': later} if later else {})}
        s.log.append({'kind': 'stop', 'role': honest_stop['from'], 'outcome': outcome, 'reason': reason})
    total: dict[str, Any] = {}
    for u in ctx.usage.values():
        _add_usage(total, u)
    return {'outcome': outcome, 'error': error, 'max_steps': budget, 'no_action': s.no_action, 'stop': s.stop,
            'seconds': round(time.time() - started), 'usage': ctx.usage, 'total': total}
