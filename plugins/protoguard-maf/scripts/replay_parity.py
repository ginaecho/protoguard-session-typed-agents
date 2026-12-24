"""Parity with the Node plugin: replay recorded plugin sessions through this package's runtime.

Each recorded session (<project>/.stjp/sessions/<id>.json, written by `stjp run`) keeps the
analysis it ran on and every role reply in the order the replies arrived. Here every role answers
with exactly those replies, in that order; the runtime must then write the same ledger (sender,
receiver, label, payload of every message, the program's notices included) and reach the same
outcome as the plugin did. No model is called.

    python scripts/replay_parity.py <folder with recorded sessions> [...]
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import engine, runtime  # noqa: E402

KEYS = ('protocol', 'roles', 'projections', 'efsms', 'bounds', 'notices', 'descriptions', 'views',
        'boundGroups', 'relays', 'stopMarks', 'facts', 'checks', 'conditions')


class Diverged(Exception):
    pass


class Scripted:
    """Roles that give the recorded replies, released in the order they arrived in the real run."""

    def __init__(self, turns: list[dict]):
        self.turns = turns
        self.next = 0
        self.cond = asyncio.Condition()

    async def open(self, role: str, system: str) -> 'Scripted.Chat':
        return Scripted.Chat(self, role)

    class Chat:
        def __init__(self, script: 'Scripted', role: str):
            self.script, self.role = script, role

        async def ask(self, text: str) -> runtime.Reply:
            sc = self.script
            async with sc.cond:
                if not any(t['role'] == self.role for t in sc.turns[sc.next:]):
                    raise Diverged(f'{self.role} was asked once more than in the recorded run')
                try:
                    await asyncio.wait_for(sc.cond.wait_for(lambda: sc.turns[sc.next]['role'] == self.role), 5)
                except asyncio.TimeoutError:
                    raise Diverged(f"{self.role} was asked, but the recorded run asked {sc.turns[sc.next]['role']} next") from None
                reply = sc.turns[sc.next]['reply']
                sc.next += 1
                sc.cond.notify_all()
            await asyncio.sleep(0)
            return runtime.Reply(reply, {})

        async def close(self) -> None:
            pass


def sends(log: list[dict]) -> list[tuple]:
    return [(e['from'], e['to'], e['label'], str(e['payload']), bool(e.get('auto')), str(e.get('note') or ''))
            for e in log if e['kind'] == 'send']


async def replay(path: Path) -> tuple[str, str]:
    rec = json.loads(path.read_text(encoding='utf-8-sig'))
    if rec.get('mode') != 'runtime' or not rec.get('run'):
        return 'skipped', 'not a finished code-run session'
    if rec.get('confidence') or rec.get('stopLabels'):
        return 'skipped', 'uses the confidence gate (not in this package yet)'
    analysis = {k: rec.get(k) for k in KEYS}
    s = engine.new_session(analysis, id=rec['id'], workflow=str(rec.get('workflow')), task=rec.get('task') or '',
                           escape=rec.get('escape', True) is not False)
    script = Scripted(rec.get('turns') or [])
    # the briefs are not in the session; the project's briefs.json (next to .stjp) holds each role's
    # material, which the source checks of typed fields read
    briefs_file = path.parent.parent.parent / 'briefs.json'
    briefs = json.loads(briefs_file.read_text(encoding='utf-8-sig')) if briefs_file.is_file() else {}
    if rec.get('facts') and not briefs:
        return 'skipped', 'typed facts, but no briefs.json next to .stjp (the source checks need the material)'
    result = await runtime.run(s, script, briefs={k: v for k, v in briefs.items() if k != '_shared'},
                               shared=str(briefs.get('_shared') or ''), max_steps=(rec['run'] or {}).get('maxSteps'))
    want, got = sends(rec['log']), sends(s.log)
    if result['outcome'] == 'role_failed' and 'asked' in (result['error'] or ''):
        # the plugin's run ended when a role's model call failed: the recording stops at the point
        # where this runtime asks that role too, so the same ledger up to there is parity
        if want == got and (rec['run'] or {}).get('outcome') == 'role_failed':
            return 'same', 'role_failed'
        return 'differ', result['error']
    if want != got:
        i = next((k for k, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
        return 'differ', f'message #{i + 1}: plugin {want[i] if i < len(want) else None} | here {got[i] if i < len(got) else None}'
    if script.next != len(script.turns):
        return 'differ', f'{len(script.turns) - script.next} recorded replies were never asked for'
    if result['outcome'] != rec['run']['outcome']:
        return 'differ', f"outcome: plugin {rec['run']['outcome']} | here {result['outcome']}"
    return 'same', result['outcome']


async def main(folders: list[str]) -> int:
    files = sorted(p for f in folders for p in Path(f).rglob('*.json') if p.parent.name == 'sessions' and p.parent.parent.name == '.stjp')
    tally: dict[str, int] = {}
    outcomes: dict[str, int] = {}
    skipped: dict[str, int] = {}
    for p in files:
        verdict, detail = await replay(p)
        tally[verdict] = tally.get(verdict, 0) + 1
        if verdict == 'same':
            outcomes[detail] = outcomes.get(detail, 0) + 1
        elif verdict == 'differ':
            print(f'DIFFER {p}: {detail}')
        else:
            skipped[detail] = skipped.get(detail, 0) + 1
    print(f'{len(files)} recorded sessions: {tally}; outcomes of the same ones: {outcomes}')
    for reason, n in skipped.items():
        print(f'  skipped {n}: {reason}')
    return 1 if tally.get('differ') else 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main(sys.argv[1:])))
