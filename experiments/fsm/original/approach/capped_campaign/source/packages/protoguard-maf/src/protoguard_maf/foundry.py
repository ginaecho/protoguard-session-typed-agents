"""Small dependency-free Foundry Agent Service client. Keep conversations for portal audit."""
from __future__ import annotations

import json
import hashlib
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request

_tokens: dict[tuple, tuple[str, float]] = {}
_lock = threading.Lock()
VERSION = 'v1'


class FoundryHTTPError(RuntimeError):
    def __init__(self, status: int, route: str, *, request_id: str | None = None,
                 details: str = ''):
        super().__init__(f'Foundry Agent Service HTTP {status}')
        self.status = status
        self.route = route
        self.request_id = request_id
        self.details = details


def azure_token(resource: str = 'https://ai.azure.com') -> str:
    config = os.environ.get('STJP_AZURE_CONFIG_DIR') or os.environ.get('AZURE_CONFIG_DIR', '')
    key = (resource, config)
    with _lock:
        cached = _tokens.get(key)
        if cached and time.monotonic() - cached[1] < 20 * 60:
            return cached[0]
        env = dict(os.environ)
        if config:
            env['AZURE_CONFIG_DIR'] = config
        result = subprocess.run(
            f'az account get-access-token --resource {resource} --query accessToken -o tsv',
            shell=True, capture_output=True, text=True, timeout=60, env=env)
        if result.returncode or not result.stdout.strip():
            raise RuntimeError('Azure CLI token acquisition failed; check az login')
        value = result.stdout.strip()
        _tokens[key] = (value, time.monotonic())
        return value


class FoundryClient:
    def __init__(self, model: str | None = None, *, timeout_seconds: float = 180,
                 reasoning_effort: str | None = None, max_output_tokens: int | None = None,
                 http_attempts: int = 3, response_schema: dict | None = None):
        if timeout_seconds <= 0:
            raise ValueError('Foundry timeout_seconds must be positive')
        if type(http_attempts) is not int or http_attempts < 1:
            raise ValueError('Foundry http_attempts must be a positive integer')
        if max_output_tokens is not None and (type(max_output_tokens) is not int or max_output_tokens < 1):
            raise ValueError('Foundry max_output_tokens must be a positive integer')
        self.timeout_seconds = timeout_seconds
        self.reasoning_effort = reasoning_effort
        self.max_output_tokens = max_output_tokens
        self.http_attempts = http_attempts
        if response_schema is not None and (
                not isinstance(response_schema, dict) or response_schema.get('type') != 'object'):
            raise ValueError('Foundry response_schema must describe a JSON object')
        self.response_schema = (json.loads(json.dumps(response_schema, allow_nan=False))
                                if response_schema is not None else None)
        self.endpoint = os.environ.get('AZURE_AI_PROJECT_ENDPOINT', '').rstrip('/')
        if not re.fullmatch(r'https://[^/]+/api/projects/[^/?#]+', self.endpoint):
            raise ValueError('Foundry needs AZURE_AI_PROJECT_ENDPOINT=https://<resource>.services.ai.azure.com/api/projects/<project>')
        self.model = model or os.environ.get('STJP_REFEREE_MODEL') or os.environ.get('AZURE_OPENAI_DEPLOYMENT')
        if not self.model:
            raise ValueError('Foundry needs a model deployment')
        self.agent_name: str | None = None
        self._system: str | None = None

    def _request(self, route: str, method: str = 'GET', body: dict | None = None) -> dict:
        url = f"{self.endpoint}{route}{'&' if '?' in route else '?'}api-version={VERSION}"
        for attempt in range(self.http_attempts):
            request = urllib.request.Request(url, method=method,
                data=json.dumps(body).encode('utf-8') if body is not None else None,
                headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {azure_token()}'})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    return json.loads(response.read().decode('utf-8'))
            except urllib.error.HTTPError as error:
                if error.code == 401:
                    with _lock:
                        _tokens.clear()
                if error.code not in (401, 429, 500, 502, 503, 504) or attempt == self.http_attempts - 1:
                    details = error.read(8192).decode('utf-8', errors='replace') if error.fp is not None else ''
                    headers = error.headers or {}
                    request_id = headers.get('x-ms-request-id') or headers.get('x-request-id') or headers.get('apim-request-id')
                    raise FoundryHTTPError(error.code, route, request_id=request_id, details=details) from None
                time.sleep(0.5 * 2 ** attempt)
        raise RuntimeError('Foundry request exhausted retries')

    def generate(self, system: str, prompt: str, *, conversation_id: str | None = None) -> dict:
        if conversation_id is not None and (not isinstance(conversation_id, str) or not conversation_id):
            raise ValueError('Foundry conversation_id must be a nonempty string')
        if not self.agent_name or system != self._system:
            identity = system if self.reasoning_effort is None else json.dumps([system, self.reasoning_effort])
            if self.response_schema is not None:
                identity = json.dumps([identity, self.response_schema], sort_keys=True, allow_nan=False)
            digest = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:12]
            name = re.sub(r'[^a-zA-Z0-9-]', '-', f'stjp-check-{self.model}-{digest}')
            definition = {'kind': 'prompt', 'model': self.model,
                          'instructions': system, 'tools': []}
            if self.reasoning_effort is not None:
                definition['reasoning'] = {'effort': self.reasoning_effort}
            if self.response_schema is not None:
                definition['text'] = {'format': {
                    'type': 'json_schema', 'name': 'structured_response',
                    'strict': True, 'schema': self.response_schema}}
            try:
                agent = self._request('/agents', 'POST', {'name': name, 'definition': definition})
            except FoundryHTTPError as error:
                if error.status not in (409, 500, 502, 503, 504):
                    raise
                try:
                    agent = self._request(f'/agents/{name}')
                except FoundryHTTPError as lookup_error:
                    if lookup_error.status == 404:
                        raise error from None
                    raise
                if agent['versions']['latest']['definition'] != definition:
                    raise ValueError('Existing Foundry agent differs from requested definition')
            self.agent_name = agent['name']
            self._system = system
        base = f'/agents/{self.agent_name}/endpoint/protocols/openai'
        conversation = ({'id': conversation_id} if conversation_id is not None
                        else self._request(f'{base}/conversations', 'POST', {}))
        body = {
            'conversation': conversation['id'],
            'input': [{'role': 'user', 'content': prompt}]}
        if self.max_output_tokens is not None:
            body['max_output_tokens'] = self.max_output_tokens
        response = self._request(f'{base}/responses', 'POST', body)
        if response['status'] != 'completed':
            raise RuntimeError(f"Foundry response {response['status']}; conversation={conversation['id']}, response={response['id']}")
        text = '\n'.join(c['text'] for m in response.get('output', []) if m.get('type') == 'message'
                         for c in m.get('content', []) if c.get('type') == 'output_text')
        if not text:
            raise RuntimeError(f"Foundry completed without text; conversation={conversation['id']}, response={response['id']}")
        return {'text': text, 'usage': response.get('usage') or {}, 'conversation_id': conversation['id'],
                'response_id': response['id'], 'model': self.model}
