"""Reading a role's answer (a port of the plugin's lib/hooks.js parsing): the JSON objects in the
text, the messages {"to", "label", "payload"} among them, and an honest stop {"blocked": "<reason>"}."""
from __future__ import annotations

import json
from typing import Any


def json_values_in(text: str) -> list[Any]:
    """Every JSON object or array in the text, in order (text around them is ignored)."""
    out: list[Any] = []
    s = str(text or '')
    i = 0
    while i < len(s):
        if s[i] not in '{[':
            i += 1
            continue
        depth = 0
        in_str = False
        esc = False
        end = -1
        for j in range(i, len(s)):
            c = s[j]
            if in_str:
                if esc:
                    esc = False
                elif c == '\\':
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c in '{[':
                depth += 1
            elif c in '}]':
                depth -= 1
                if depth == 0:
                    end = j
                    break
        if end >= 0:
            try:
                out.append(json.loads(s[i:end + 1]))
                i = end + 1
                continue
            except ValueError:
                pass                                # not JSON: try the next bracket
        i += 1
    return out


def objects_in(text: str) -> list[dict]:
    """The objects of the answer; a wrapper object that only holds a list of messages is opened."""
    out: list[dict] = []

    def add(v: Any) -> None:
        if isinstance(v, list):
            for x in v:
                add(x)
            return
        if not isinstance(v, dict):
            return
        lists = [x for x in v.values() if isinstance(x, list) and any(isinstance(y, dict) and 'label' in y for y in x)]
        if 'label' not in v and 'blocked' not in v and lists:
            for x in lists:
                add(x)
            return
        out.append(v)

    for value in json_values_in(text):
        add(value)
    return out


def _as_js(value: Any) -> Any:
    """Numbers as JavaScript writes them: a whole-number float ("78050.00" in the answer) prints as
    78050, so the ledger reads the same as the plugin's."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _as_js(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_as_js(v) for v in value]
    return value


def actions_in(text: str) -> list[dict]:
    """The messages {"label", "payload"[, "to"]} of the answer, payload as text."""
    actions = []
    for obj in objects_in(text):
        if not obj.get('label'):
            continue
        p = obj.get('payload')
        payload = '' if p is None else p if isinstance(p, str) else json.dumps(_as_js(p), ensure_ascii=False, separators=(',', ':'))
        # "to" is optional: the protocol state says where a label goes (runtime.resolve_to)
        action = {'to': str(obj['to']) if obj.get('to') else None, 'label': str(obj['label']), 'payload': payload}
        if 'confidence' in obj:
            action['confidence'] = obj['confidence']
        actions.append(action)
    return actions


def blocked_in(text: str) -> str | None:
    """{"blocked": "<reason>"} (or {"blocked": true, "reason": "..."}) in the answer, else None."""
    for obj in objects_in(text):
        b = obj.get('blocked')
        if b is None or b is False:
            continue
        reason = b if isinstance(b, str) else obj.get('reason')
        return str(reason or 'no reason given').strip() or 'no reason given'
    return None
