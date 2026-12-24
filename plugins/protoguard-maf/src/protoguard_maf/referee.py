"""The checking model (Microsoft Decision 1 on Azure AI Foundry): one narrow yes/no question about a
text at a time, answered as a probability. The same request the plugin's referee.js sends
("systemone": a state text and one typed question).

Settings (environment): STJP_DECISION_ENDPOINT (the .../providers/microsoft/v1/systemone address),
STJP_DECISION_DEPLOYMENT (default Decision-1), STJP_REFEREE_THRESHOLD (default 0.7), and the Azure CLI
sign-in for the token (STJP_AZURE_CONFIG_DIR or AZURE_CONFIG_DIR when the sign-in is not the default one).
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import urllib.request
from dataclasses import dataclass

DEFAULT_THRESHOLD = 0.7
_token: dict = {'value': None, 'at': 0.0}


def threshold() -> float:
    v = os.environ.get('STJP_REFEREE_THRESHOLD')
    return float(v) if v else DEFAULT_THRESHOLD


def configured() -> bool:
    return bool(os.environ.get('STJP_DECISION_ENDPOINT'))


def _azure_token() -> str:
    if _token['value'] and time.time() - _token['at'] < 20 * 60:
        return _token['value']
    env = dict(os.environ)
    if env.get('STJP_AZURE_CONFIG_DIR'):
        env['AZURE_CONFIG_DIR'] = env['STJP_AZURE_CONFIG_DIR']
    last = ''
    for attempt in range(6):
        if attempt:
            time.sleep(min(30, 2 ** attempt))
        r = subprocess.run('az account get-access-token --resource https://cognitiveservices.azure.com --query accessToken -o tsv',
                           shell=True, capture_output=True, text=True, env=env, timeout=90)
        v = (r.stdout or '').strip()
        if r.returncode == 0 and v:
            _token.update(value=v, at=time.time())
            return v
        last = (r.stderr or '').strip()[:200]
    raise RuntimeError(f'no Azure token (az: {last})')


@dataclass
class Answer:
    p: float            # the probability of "yes"
    tokens: int         # input tokens the checking model counted


def _post(body: bytes) -> dict:
    url = os.environ['STJP_DECISION_ENDPOINT']
    req = urllib.request.Request(url, data=body, method='POST', headers={
        'Content-Type': 'application/json', 'Authorization': f'Bearer {_azure_token()}'})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.loads(res.read().decode('utf-8'))


def ask_sync(state: str, instructions: str, true_means: str, false_means: str) -> Answer:
    """One yes/no question about a text. Retries on the usual transient errors; raises when it cannot answer."""
    body = json.dumps({'model': os.environ.get('STJP_DECISION_DEPLOYMENT') or 'Decision-1', 'state': str(state)[:24000],
                       'questions': {'q': {'type': 'noul', 'instructions': instructions,
                                           'criteria': {'true': true_means, 'false': false_means}}}}).encode('utf-8')
    last = ''
    for attempt in range(5):
        if attempt:
            time.sleep(2 * 2 ** attempt)
        try:
            out = _post(body)
            a = (out.get('answers') or {}).get('q') or {}
            if not isinstance(a.get('noul'), (int, float)):
                raise RuntimeError(f'no answer in {json.dumps(out)[:200]}')
            return Answer(p=float(a['noul']), tokens=int((out.get('usage') or {}).get('input_tokens') or 0))
        except urllib.error.HTTPError as e:  # type: ignore[attr-defined]
            if e.code == 401:
                _token.update(value=None, at=0.0)
            if e.code in (401, 429, 500, 502, 503, 529):
                last = f'HTTP {e.code}'
                continue
            raise
        except Exception as e:  # noqa: BLE001 - network: try again
            last = str(e)[:200]
    raise RuntimeError(f'the checking model did not answer: {last}')


async def ask(state: str, instructions: str, true_means: str, false_means: str) -> Answer:
    return await asyncio.to_thread(ask_sync, state, instructions, true_means, false_means)
