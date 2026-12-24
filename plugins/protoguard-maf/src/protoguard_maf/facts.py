"""Typed facts (a port of the plugin's lib/facts.js): what a message must contain, where each value
may come from, and conditions worked out by code. No model is involved here.

A stored workflow (its analysis.json) carries:
  facts:      {Label: {field: {type, source, conflict_check?, may_be_missing?}}}
  checks:     {Label: ["Label.field >= Other.field", ...]}  expressions that must hold when it is sent
  conditions: {BranchNotice: "Label.field > 10000"}         a branch the program closes when false
  type:   Money | Number (a decimal number), Int, Date (YYYY-MM-DD), Bool, Text, or a list of
          allowed words, e.g. ["clear", "suspicious"]
  source: material  - the value must appear in the sender's own material (its brief's "material")
          received  - the value must come from a message the sender received, or its material,
                      or simple arithmetic on those (a sum, a difference, a product)
          decided   - the sender decides it (a verdict, a date it records now)
  may_be_missing: the sender may write "not supplied" for this one field; a condition that reads
          it stays open
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

NUMERIC = {'Money', 'Number', 'Int'}
TYPES = {'Money', 'Number', 'Int', 'Date', 'Bool', 'Text'}
MISSING = 'not supplied'
_ISO = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_BOOL = re.compile(r'^(true|false)$', re.I)
_MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september',
           'october', 'november', 'december']


def is_words(t: Any) -> bool:
    return isinstance(t, list) and len(t) > 0 and all(isinstance(w, str) and w.strip() for w in t)


def type_name(t: Any) -> str:
    return 'one of ' + ', '.join(f'"{w}"' for w in t) if isinstance(t, list) else str(t)


def is_not_supplied(v: Any) -> bool:
    return isinstance(v, str) and v.strip().lower() == MISSING


def is_missing(v: Any) -> bool:
    """A value a condition cannot use: absent, empty, or written as not supplied."""
    return v is None or v == '' or is_not_supplied(v)


# ---------------------------------------------------------------- values

def _amount_of(v: dict) -> Any:
    """An amount written as an object ({"amount": 180, "currency": "EUR"}) is its amount, as "180 EUR" is
    (the plugin's facts.js)."""
    keys = [k for k in v if k in ('amount', 'value')]
    if len(keys) == 1 and all(k in keys or k in ('currency', 'unit') for k in v):
        return v[keys[0]]
    return None


def parse_number(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, dict):
        a = _amount_of(v)
        return None if a is None or isinstance(a, (dict, list)) else parse_number(a)
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip()
    s = re.sub(r'^(USD|EUR|GBP|\$|€|£)\s*', '', s, flags=re.I)
    s = re.sub(r'\s*(USD|EUR|GBP|credits?)$', '', s, flags=re.I)
    s = re.sub(r',(?=\d{3}\b)', '', s)
    if s == '':
        return None
    try:
        n = float(s)
    except ValueError:
        return None
    return n if math.isfinite(n) else None


def type_problem(t: Any, v: Any) -> str | None:
    """None when the value fits the field type, else the reason it does not."""
    if v is None or v == '':
        return 'missing'
    if is_words(t):
        return None if str(v) in t else f'must be {type_name(t)}'
    if t in ('Money', 'Number'):
        return None if parse_number(v) is not None else 'must be a number'
    if t == 'Int':
        n = parse_number(v)
        return None if n is not None and n.is_integer() else 'must be a whole number'
    if t == 'Date':
        return None if _ISO.match(str(v).strip()) else 'must be a date written YYYY-MM-DD'
    if t == 'Bool':
        return None if isinstance(v, bool) or _BOOL.match(str(v)) else 'must be true or false'
    return None


def object_of(payload: Any) -> dict | None:
    """A payload as an object (a JSON text, or already an object), else None."""
    import json
    if isinstance(payload, dict):
        return payload
    try:
        v = json.loads(str(payload or ''))
    except (ValueError, TypeError):
        return None
    return v if isinstance(v, dict) else None


# ---------------------------------------------------------------- sources

_NUMS = re.compile(r'(?<![A-Za-z0-9-])\$?\d[\d,]*(?:\.\d+)?(?![\d-])')


def numbers_in(text: Any) -> set[float]:
    """The numbers of a text (thousands separators dropped; "USD6,800" counts as 6800)."""
    out: set[float] = set()
    t = re.sub(r'\b(USD|EUR|GBP|CHF|JPY)(?=\d)', r'\1 ', str(text or ''))
    for m in _NUMS.finditer(t):
        n = parse_number(m.group(0).lstrip('$').replace(',', ''))
        if n is not None:
            out.add(n)
    return out


def dates_in(text: Any) -> set[str]:
    """The dates of a text: full dates as YYYY-MM-DD, dates written without a year as MM-DD
    (ISO, "13 March 2026", "March 13, 2026", "Mar 13", "13/03/2026" read both ways)."""
    t = str(text or '')
    out: set[str] = set()
    for m in re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b', t):
        out.add(m.group(0))
    mon = '|'.join(_MONTHS + [x[:3] for x in _MONTHS])

    def month_of(w: str) -> int:
        k = w.lower()[:3]
        return next((i + 1 for i, x in enumerate(_MONTHS) if x.startswith(k)), 0)

    def add(d: int, m: int, y: str | None) -> None:
        if m < 1 or m > 12 or d < 1 or d > 31:
            return
        md = f'{m:02d}-{d:02d}'
        out.add(f'{y}-{md}' if y else md)

    for m in re.finditer(rf'\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({mon})\.?(?:,?\s+(\d{{4}}))?\b', t, re.I):
        add(int(m.group(1)), month_of(m.group(2)), m.group(3))
    for m in re.finditer(rf'\b({mon})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b', t, re.I):
        add(int(m.group(2)), month_of(m.group(1)), m.group(3))
    for m in re.finditer(r'\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b', t):
        add(int(m.group(1)), int(m.group(2)), m.group(3))
        add(int(m.group(2)), int(m.group(1)), m.group(3))
    return out


def _close(a: float, b: float) -> bool:
    return abs(a - b) < 0.005 + 1e-9 * abs(b)


SUMS_CAP = 200000
MAX_TERMS = 6
MAX_NUMBERS = 120


def _subset_sums(nums: list[float]) -> set[int]:
    """The sums of at most MAX_TERMS different numbers of the list (each used once), in cents."""
    best: dict[int, int] = {0: 0}            # sum -> fewest numbers that make it
    for v in nums:
        c = round(v * 100)
        nxt = dict(best)
        for r, k in best.items():
            if k >= MAX_TERMS:
                continue
            prev = nxt.get(r + c)
            if prev is None or prev > k + 1:
                nxt[r + c] = k + 1
        if len(nxt) > SUMS_CAP:
            break
        best = nxt
    return set(best.keys())


def derivable(x0: float, values: set[float]) -> bool:
    """x is one of the numbers, a difference of two, or a sum of some of them plus at most one
    product of two (a total of line items, quantity x price plus delivery). A figure that appears
    as such anywhere in the text is always backed, however long the text."""
    x = abs(x0)
    all_ = [v for v in {abs(v) for v in values} if v > 0]
    if any(_close(v, x) for v in all_):
        return True
    s = all_[:MAX_NUMBERS]
    cx = round(x * 100)
    sums = _subset_sums(s)
    if cx in sums:
        return True
    for i in range(len(s)):
        for j in range(i, len(s)):
            if _close(abs(s[i] - s[j]), x):
                return True
            p = round(s[i] * s[j] * 100)
            if p <= cx and (cx - p) in sums:
                return True
    return False


def source_problem(spec: dict, value: Any, material: str = '', received: str = '') -> str | None:
    """Is a field value backed by its source? None, or the reason it is not."""
    source = spec.get('source')
    if source == 'decided':
        return None
    t = spec.get('type')
    if t == 'Date':
        v = str(value).strip()

        def ok(text: str) -> bool:
            d = dates_in(text)
            return v in d or v[5:] in d           # MM-DD only for dates written without a year
        if ok(material) or (source == 'received' and ok(received)):
            return None
        return ('is not a date in your material' if source == 'material'
                else 'is not a date in your material or in the messages you received')
    if is_words(t) or t not in NUMERIC:
        literal = re.sub(r'\s+', ' ', str(value).strip()).lower()
        pattern = re.compile(rf'(?<![a-z0-9_]){re.escape(literal)}(?![a-z0-9_])', re.I)

        def in_text(text: str) -> bool:
            return literal != '' and bool(pattern.search(re.sub(r'\s+', ' ', str(text))))
        if in_text(material) or (source == 'received' and in_text(received)):
            return None
        return ('is not a value in your material' if source == 'material'
                else 'is not a value in your material or in the messages you received')
    n = parse_number(value)
    if n is None:
        return None                              # the type check reports it
    if source == 'material':
        return None if derivable(n, numbers_in(material)) else 'is not a figure in your material, nor a sum of its figures'
    return (None if derivable(n, numbers_in(material) | numbers_in(received))
            else 'is not a figure in your material or the messages you received, nor a sum, difference or product of them')


# ---------------------------------------------------------------- expressions
# value := number | 'text' | "text" | true | false | Label.field ; operators: + - * / ,
# comparisons > >= < <= == != , and, or, not, parentheses. Dates (YYYY-MM-DD text) compare as text.

_TOKEN = re.compile(r'\s*(?:(\d+(?:\.\d+)?)|(\'[^\']*\'|"[^"]*")|([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)'
                    r'|(>=|<=|==|!=|>|<|\+|-|\*|/|\(|\)))')


def _tokens(src: str) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    s = str(src)
    i = 0
    while i < len(s):
        if s[i:].strip() == '':
            break
        m = _TOKEN.match(s, i)
        if not m:
            raise ValueError(f'cannot read "{s[i:].strip()[:20]}"')
        i = m.end()
        if m.group(1):
            out.append(('num', float(m.group(1))))
        elif m.group(2):
            out.append(('str', m.group(2)[1:-1]))
        elif m.group(3):
            w = m.group(3)
            if w.lower() in ('and', 'or', 'not'):
                out.append(('op', w.lower()))
            elif w.lower() in ('true', 'false'):
                out.append(('bool', w.lower() == 'true'))
            elif '.' in w:
                out.append(('ref', w))
            else:
                raise ValueError(f'"{w}" is not a value; refer to a field as Label.field')
        else:
            out.append(('op', m.group(4)))
    return out


def parse(src: str) -> dict:
    """The parsed expression tree; raises ValueError with the reason."""
    t = _tokens(src)
    p = 0

    def peek() -> tuple[str, Any] | None:
        return t[p] if p < len(t) else None

    def take() -> tuple[str, Any]:
        nonlocal p
        x = t[p]
        p += 1
        return x

    def is_op(v: str) -> bool:
        x = peek()
        return x is not None and x[0] == 'op' and x[1] == v

    def or_() -> dict:
        a = and_()
        while is_op('or'):
            take()
            a = {'op': 'or', 'a': a, 'b': and_()}
        return a

    def and_() -> dict:
        a = not_()
        while is_op('and'):
            take()
            a = {'op': 'and', 'a': a, 'b': not_()}
        return a

    def not_() -> dict:
        if is_op('not'):
            take()
            return {'op': 'not', 'a': not_()}
        return cmp()

    def cmp() -> dict:
        a = sum_()
        x = peek()
        if x is not None and x[0] == 'op' and x[1] in ('>', '>=', '<', '<=', '==', '!='):
            return {'op': take()[1], 'a': a, 'b': sum_()}
        return a

    def sum_() -> dict:
        a = prod()
        while is_op('+') or is_op('-'):
            o = take()[1]
            a = {'op': o, 'a': a, 'b': prod()}
        return a

    def prod() -> dict:
        a = atom()
        while is_op('*') or is_op('/'):
            o = take()[1]
            a = {'op': o, 'a': a, 'b': atom()}
        return a

    def atom() -> dict:
        if peek() is None:
            raise ValueError('the expression ends too early')
        x = take()
        if x[0] == 'op' and x[1] == '(':
            e = or_()
            if not is_op(')'):
                raise ValueError('a ")" is missing')
            take()
            return e
        if x[0] == 'op' and x[1] == '-':
            return {'op': 'neg', 'a': atom()}
        if x[0] == 'op':
            raise ValueError(f'unexpected "{x[1]}"')
        return {'k': x[0], 'v': x[1]}

    e = or_()
    if p < len(t):
        raise ValueError(f'unexpected "{t[p][1]}"')
    return e


# A counted condition reads Label.times_sent: how many times the message Label was sent so far in the run,
# counted by the program from its ledger (a branch notice sent to several roles counts once per copy); a
# label of the protocol not sent yet counts 0
TIMES_SENT = 'times_sent'


def times_sent(log: list[dict], labels: Any = ()) -> dict[str, int]:
    out = {f'{label}.{TIMES_SENT}': 0 for label in labels}
    for e in log or []:
        if e.get('kind') == 'send':
            key = f"{e['label']}.{TIMES_SENT}"
            out[key] = out.get(key, 0) + 1
    return out


def refs_of(src: str) -> list[str]:
    """The Label.field references of an expression."""
    out: list[str] = []

    def walk(n: dict | None) -> None:
        if not n:
            return
        if n.get('k') == 'ref':
            out.append(n['v'])
        walk(n.get('a'))
        walk(n.get('b'))
    walk(parse(src))
    return out


_U = object()   # unknown


def evaluate(src: str, values: dict[str, Any]) -> bool | None:
    """Evaluate with values {'Label.field': value}: True / False, or None when a value is missing."""
    def val(n: dict) -> Any:
        k = n.get('k')
        if k in ('num', 'str', 'bool'):
            return n['v']
        if k == 'ref':
            v = values.get(n['v'])
            if is_missing(v):
                return _U
            if isinstance(v, bool):
                return v
            if _BOOL.match(str(v).strip()):
                return str(v).strip().lower() == 'true'
            num = parse_number(v)
            return num if num is not None and not _ISO.match(str(v)) else str(v)
        op = n['op']
        a = val(n['a']) if n.get('a') is not None else _U
        if op == 'not':
            return _U if a is _U else not a
        if op == 'neg':
            return _U if a is _U else -a
        if op == 'and':
            b = val(n['b'])
            if a is False or b is False:
                return False
            return _U if a is _U or b is _U else bool(a and b)
        if op == 'or':
            b = val(n['b'])
            if a is True or b is True:
                return True
            return _U if a is _U or b is _U else bool(a or b)
        b = val(n['b'])
        if a is _U or b is _U:
            return _U
        numeric = isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool)
        try:
            if op == '+':
                return a + b
            if op == '-':
                return a - b
            if op == '*':
                return a * b
            if op == '/':
                return _U if b == 0 else a / b
            if op == '>':
                return a > b
            if op == '>=':
                return a >= b
            if op == '<':
                return a < b
            if op == '<=':
                return a <= b
        except TypeError:
            return _U
        if op == '==':
            return _close(a, b) if numeric else str(a) == str(b)
        if op == '!=':
            return (not _close(a, b)) if numeric else str(a) != str(b)
        return _U
    r = val(parse(src))
    return None if r is _U else bool(r)


def uses_real_date(text: Any, known: Any = '', now: datetime | None = None) -> bool:
    """A text a role gives as the reason for a stop: does it rest on the real-world date? The words
    "today", "current date", "as of now", or today's / yesterday's date when that date is not one
    of the role's own facts (known: the text of its material and messages)."""
    t = str(text or '')
    if re.search(r'\btoday\b|\bcurrent date\b|\bas of now\b|\bthe date now\b', t, re.I) and \
            not re.search(r'\btoday\b|\bcurrent date\b', str(known or ''), re.I):
        return True
    known_dates = dates_in(known)
    now = now or datetime.now(timezone.utc)
    mentioned = dates_in(t)
    for back in (0, 1):
        d = (now - timedelta(days=back)).strftime('%Y-%m-%d')
        if d in mentioned and d not in known_dates and d[5:] not in known_dates:
            return True
    return False
