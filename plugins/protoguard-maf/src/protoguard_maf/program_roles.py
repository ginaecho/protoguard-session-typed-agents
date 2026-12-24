"""Tools and processes as protocol roles, played by code (ProtoGuard v0.2).

In multiparty session types a role is any participant that sends and receives; nothing says it
must be a model. A tool an agent uses (a database, a Python runner, an API) is a role of the
protocol: the agent's request is one message, the tool's reply another. nuScr checks it like any
role, so the gate admits the use only at the legal point, loop bounds cap retries on a failing
tool, and the honest stop covers a tool that returns nothing. A process is a long job an agent
starts: it accepts at once with a job id, then reports one of its declared outcomes; a job that
does not finish in time takes the protocol's honest "not decided" branch.

Such a role is played by this module, with no model call: a :class:`ToolRole` or a
:class:`ProcessRole` stands in `ProtoGuardBuilder.participants()` where an agent would:

    ProtoGuardBuilder(stored).participants({
        'Analyst': analyst_agent,                                   # a MAF agent
        'SalesDB': ToolRole('SalesDB', executor=query_sales),       # your own function plays the tool
        'Pipeline': ProcessRole('Pipeline', outcomes=['Completed', 'Failed'], command=['python', 'run.py']),
    })

A role the stored workflow declares as a tool or process and that gets no participant is played
from its declaration: a scripted tool (its case material from the briefs, else a marked
simulated result) or a scripted process. Executors that run code (`python`, a local command) are
opt-in: `STJP_TOOL_PYTHON=1`, and a command either given in code by the user or named from the
operator's allow-list (`STJP_PROCESS_COMMANDS`). A model never chooses the program that runs.

Every reply of such a role is marked `by_code` in the ledger and costs no tokens. Its output is
scanned for interaction hazards (instructions in tool output, exfiltration) with skillc when
skillc is installed; the hazards are recorded on the role, never acted on.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Sequence

from .runtime import Reply

ROLE_KINDS = ('agent', 'tool', 'process')
EXECUTORS = ('mock', 'echo', 'python', 'connection')
PROCESS_EXECUTORS = ('mock_process', 'local_process', 'connection')
_IDENT = re.compile(r'[A-Z][A-Za-z0-9_]*')
_RESOURCE = re.compile(r'[a-z][a-z0-9_]*')
_KEYS = ('kind', 'via', 'needs', 'executor', 'description', 'outcomes', 'command')
PYTHON_TIMEOUT_S = 30.0
TIMEOUT_OUTCOME = 'timeout'
SILENT = Reply('', {})


def process_timeout_s() -> float:
    return float(os.environ.get('STJP_PROCESS_TIMEOUT', '120'))


def python_enabled() -> bool:
    return os.environ.get('STJP_TOOL_PYTHON', '').strip().lower() in ('1', 'true', 'yes')


class RoleSpecError(ValueError):
    """A "roles" declaration to repair."""


@dataclass(frozen=True)
class RoleSpec:
    name: str
    kind: str = 'agent'
    via: str = ''
    needs: tuple[str, ...] = ()
    executor: str = 'mock'
    description: str = ''
    outcomes: tuple[str, ...] = ()
    command: str = ''

    @property
    def program_played(self) -> bool:
        return self.kind in ('tool', 'process')

    def to_dict(self) -> dict:
        d: dict[str, Any] = {'kind': self.kind}
        if self.program_played:
            d.update(via=self.via, needs=list(self.needs), executor=self.executor)
        if self.kind == 'process':
            d['outcomes'] = list(self.outcomes)
            if self.command:
                d['command'] = self.command
        if self.description:
            d['description'] = self.description
        return d


def process_commands() -> dict[str, list[str]]:
    """The programs a local_process role may run, by name: the shipped demo pipeline plus the
    operator's own from STJP_PROCESS_COMMANDS (a JSON object name -> argv list)."""
    here = Path(__file__).resolve().parent
    out = {'demo_pipeline': [sys.executable, '-I', str(here / 'processes' / 'demo_pipeline.py')]}
    raw = os.environ.get('STJP_PROCESS_COMMANDS', '').strip()
    if raw:
        try:
            extra = json.loads(raw)
        except json.JSONDecodeError:
            extra = {}
        for name, argv in (extra.items() if isinstance(extra, dict) else []):
            if isinstance(name, str) and _RESOURCE.fullmatch(name) and isinstance(argv, list) and argv \
                    and all(isinstance(a, str) for a in argv):
                out[name] = list(argv)
    return out


def parse_role_kinds(roles: Any) -> dict[str, RoleSpec]:
    """The validated "roles" object of a workflow (or the plugin's stored roleKinds): {} when absent."""
    if roles is None:
        return {}
    if not isinstance(roles, Mapping):
        raise RoleSpecError('"roles" must be an object {"<Role>": {"kind": "agent" | "tool" | "process", ...}}')
    out: dict[str, RoleSpec] = {}
    for name, given in roles.items():
        spec = {'kind': given} if isinstance(given, str) else given
        if not isinstance(name, str) or not _IDENT.fullmatch(name):
            raise RoleSpecError(f'roles.{name!r}: a role name is a PascalCase identifier')
        if not isinstance(spec, Mapping):
            raise RoleSpecError(f'roles.{name} must be an object such as {{"kind": "tool", "via": "python"}}')
        kind = str(spec.get('kind', 'agent'))
        if kind not in ROLE_KINDS:
            raise RoleSpecError(f'roles.{name}.kind must be "agent", "tool" or "process", not {kind!r}')
        extra = sorted(set(spec) - set(_KEYS) - {'name'})
        if extra:
            raise RoleSpecError(f'roles.{name}: unknown keys {extra}; allowed: {", ".join(_KEYS)}')
        description = str(spec.get('description', '') or '')
        if kind == 'agent':
            if any(k in spec for k in ('via', 'needs', 'executor', 'outcomes', 'command')):
                raise RoleSpecError(f'roles.{name}: via/needs/executor/outcomes/command belong to a tool or process role only')
            out[name] = RoleSpec(name, 'agent', description=description)
            continue
        via = str(spec.get('via', '') or '').strip()
        if not _RESOURCE.fullmatch(via):
            raise RoleSpecError(f'roles.{name}: a {kind} role needs "via": the runtime tool that performs it, '
                                'a lowercase name such as "mock", "python" or "local_process"')
        needs = spec.get('needs', []) or []
        if not isinstance(needs, list) or not all(isinstance(n, str) and _RESOURCE.fullmatch(n) for n in needs):
            raise RoleSpecError(f'roles.{name}.needs must be a list of lowercase resource names')
        if kind == 'process':
            outcomes = spec.get('outcomes')
            if not isinstance(outcomes, list) or len(outcomes) < 2 or not all(
                    isinstance(o, str) and _IDENT.fullmatch(o) for o in outcomes) or len(set(outcomes)) != len(outcomes):
                raise RoleSpecError(f'roles.{name}: a process role needs "outcomes": at least two distinct PascalCase '
                                    'labels it may report, the success outcome first (for example ["Completed", "Failed"])')
            executor = str(spec.get('executor') or (via if via in PROCESS_EXECUTORS else 'connection'))
            if executor not in PROCESS_EXECUTORS:
                raise RoleSpecError(f'roles.{name}.executor must be one of {", ".join(PROCESS_EXECUTORS)}')
            command = str(spec.get('command', '') or '').strip()
            if executor == 'local_process' and (not command or command not in process_commands()):
                raise RoleSpecError(f'roles.{name}: local_process needs "command": a name from the operator\'s allow-list '
                                    f'({", ".join(sorted(process_commands()))}); a model never chooses the program that runs')
            out[name] = RoleSpec(name, 'process', via=via, needs=tuple(needs), executor=executor, description=description,
                                 outcomes=tuple(outcomes), command=command)
            continue
        if 'outcomes' in spec or 'command' in spec:
            raise RoleSpecError(f'roles.{name}: outcomes/command belong to a process role only')
        executor = str(spec.get('executor') or (via if via in EXECUTORS else 'connection'))
        if executor not in EXECUTORS:
            raise RoleSpecError(f'roles.{name}.executor must be one of {", ".join(EXECUTORS)}')
        out[name] = RoleSpec(name, 'tool', via=via, needs=tuple(needs), executor=executor, description=description)
    return out


def program_played(specs: Mapping[str, RoleSpec]) -> dict[str, RoleSpec]:
    return {n: s for n, s in specs.items() if s.program_played}


def scan_output_for_hazards(text: str) -> list[dict]:
    """skillc's interaction-hazard scan over a tool or process output; [] without skillc."""
    try:
        from skillc.frontend.interaction import scan_action
    except ImportError:
        return []
    try:
        return [{'id': h.id, 'class': h.cls, 'text': str(h.text)[:200]} for h in scan_action(str(text or ''))]
    except Exception:  # noqa: BLE001 - a scan failure never breaks a run
        return []


async def _call(fn: Callable[..., Any], *args: Any) -> Any:
    """Call a user function, sync or async, with as many of the arguments as it takes."""
    try:
        n = len(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        n = len(args)
    out = fn(*args[:n])
    if inspect.isawaitable(out):
        out = await out
    return out


def _text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


# ----------------------------------------------------------------------------- tool executors

def mock_executor(request: str, label: str, material: str) -> str:
    """A deterministic result: the tool's case material when the briefs give some, else a marked
    simulated result that echoes what was asked (never an invented figure)."""
    if material.strip():
        return material.strip()
    return json.dumps({'request': label, 'status': 'simulated result (no case material for this tool)',
                       'input': request[:400], 'simulated_fields': []}, ensure_ascii=False)


def echo_executor(request: str, label: str, material: str) -> str:
    return request


def python_executor(request: str, label: str, material: str) -> str:
    """Run the request as a Python script in an isolated interpreter (opt-in: STJP_TOOL_PYTHON=1)."""
    if not python_enabled():
        return json.dumps({'error': 'the python executor is disabled here (STJP_TOOL_PYTHON is not set)', 'simulated_fields': []})
    script = request
    try:
        body = json.loads(request)
        if isinstance(body, dict):
            script = str(body.get('script') or body.get('code') or body.get('payload') or request)
    except (json.JSONDecodeError, RecursionError):
        pass
    try:
        done = subprocess.run([sys.executable, '-I', '-c', script], capture_output=True, text=True, timeout=PYTHON_TIMEOUT_S,
                              env={'PATH': os.environ.get('PATH', ''), 'SYSTEMROOT': os.environ.get('SYSTEMROOT', '')})
    except subprocess.TimeoutExpired:
        return json.dumps({'error': f'script did not finish within {PYTHON_TIMEOUT_S:.0f} s'})
    out: dict[str, Any] = {'exit_code': done.returncode, 'stdout': (done.stdout or '')[-4000:]}
    if done.stderr:
        out['stderr'] = done.stderr[-1500:]
    return json.dumps(out, ensure_ascii=False)


EXECUTOR_FUNCTIONS: dict[str, Callable[[str, str, str], str]] = {'mock': mock_executor, 'echo': echo_executor, 'python': python_executor}


# ----------------------------------------------------------------------------- the roles

class ProgramRole:
    """What a program-played role has in common: it answers a turn as data (act), never a prompt
    (ask); the runtime marks its sends by_code and counts no tokens."""
    by_code = True

    def __init__(self, name: str):
        self.name = name
        self.calls = 0
        self.hazards: list[dict] = []
        self._answered: set[int] = set()

    def spec_dict(self) -> dict:
        raise NotImplementedError

    async def ask(self, text: str) -> Reply:        # the runtime never asks a program role in prose
        raise RuntimeError(f'{self.name} is played by code: the runtime calls act(), not ask()')

    async def act(self, inbox: list[dict], allowed: list[dict], notices: Mapping[str, dict] | None = None,
                  rejection: str | None = None) -> Reply:
        raise NotImplementedError

    async def close(self) -> None:
        pass

    def _request(self, inbox: list[dict]) -> dict | None:
        for m in reversed(inbox):
            if m['step'] not in self._answered:
                self._answered.add(m['step'])
                return m
        return None

    def _note_hazards(self, label: str, payload: str) -> None:
        found = scan_output_for_hazards(payload)
        if found:
            self.hazards.append({'label': label, 'hazards': found})

    @staticmethod
    def _answer(to: str, label: str, payload: str) -> Reply:
        return Reply(json.dumps({'to': to, 'label': label, 'payload': payload}, ensure_ascii=False), {})


class ToolRole(ProgramRole):
    """A tool as a role: on each turn it answers the latest request it received with the executor's
    result, through its send to the role that asked (else its only legal send). The executor is
    your function `f(request, label, material)` (sync or async, any prefix of those arguments,
    returning text or JSON), or one of the built-in ones by name: 'mock', 'echo', 'python'."""

    def __init__(self, name: str, executor: Callable[..., Any] | str = 'mock', *, material: str = '',
                 via: str = '', needs: Sequence[str] = (), description: str = ''):
        super().__init__(name)
        self.material = material or ''
        self.fallback = ''
        if isinstance(executor, str):
            if executor == 'connection':
                raise ValueError(f'CONNECTION_NOT_CONFIGURED: {name}: supply a real ToolRole function as a participant, '
                                 'or run the connection with the Node plugin. No mock was substituted.')
            if executor not in EXECUTOR_FUNCTIONS:
                raise ValueError(f'{name}: executor must be a function or one of {", ".join(EXECUTORS)}')
            self.executor_name = executor
            if executor == 'python' and not python_enabled():
                raise ValueError(f'CONNECTOR_DISABLED: {name}: the Python executor is disabled. '
                                 'Enable STJP_TOOL_PYTHON=1 explicitly, or select mock for a simulation.')
            self.executor = EXECUTOR_FUNCTIONS[executor]
        else:
            if not callable(executor):
                raise ValueError(f'{name}: executor must be a function or one of {", ".join(EXECUTORS)}')
            self.executor_name = getattr(executor, '__name__', 'function')
            self.executor = executor
        self.via = via or (self.executor_name if self.executor_name in EXECUTORS else 'function')
        self.needs = tuple(needs)
        self.description = description
        self.last: dict | None = None

    @classmethod
    def from_spec(cls, spec: RoleSpec, material: str = '') -> 'ToolRole':
        return cls(spec.name, spec.executor, material=material, via=spec.via, needs=spec.needs, description=spec.description)

    def spec_dict(self) -> dict:
        return {'kind': 'tool', 'via': self.via, 'needs': list(self.needs), 'executor': self.executor_name,
                **({'description': self.description} if self.description else {})}

    async def act(self, inbox: list[dict], allowed: list[dict], notices: Mapping[str, dict] | None = None,
                  rejection: str | None = None) -> Reply:
        if not allowed:
            return SILENT
        req = self._request(inbox) or self.last
        self.last = req
        chosen = next((a for a in allowed if req and a['to'] == req['from']), allowed[0])
        payload = _text(await _call(self.executor, req['payload'] if req else '', req['label'] if req else '', self.material))
        self.calls += 1
        self._note_hazards(chosen['label'], payload)
        return self._answer(chosen['to'], chosen['label'], payload)


class ProcessJob:
    """One submitted job: `wait(timeout)` returns (outcome label, result text), or raises
    asyncio.TimeoutError. The handle is the executor's own; nothing in a message can change which
    job is reported."""
    counter = 0

    def __init__(self, role: str, kind: str):
        ProcessJob.counter += 1
        self.job_id = f'job-{role.lower()}-{kind}{ProcessJob.counter:04d}'
        self.started = time.monotonic()

    async def wait(self, timeout: float) -> tuple[str, str]:
        raise NotImplementedError

    def cancel(self) -> None:
        pass


class _MockJob(ProcessJob):
    """A scripted job: the case material may say "outcome: Failed" (or "outcome: timeout", which
    never finishes); otherwise the job completes with a marked simulated result."""

    def __init__(self, role: ProcessRole, request: str, label: str):
        super().__init__(role.name, 'mock')
        self.role, self.request, self.label = role, request, label
        m = re.search(r'outcome\s*[:=]\s*([A-Za-z_]+)', role.material or '')
        self.outcome = m.group(1) if m and m.group(1) in (*role.outcomes, TIMEOUT_OUTCOME) else role.outcomes[0]

    async def wait(self, timeout: float) -> tuple[str, str]:
        if self.outcome == TIMEOUT_OUTCOME:
            await asyncio.sleep(timeout)
            raise asyncio.TimeoutError
        return self.outcome, json.dumps({'job_id': self.job_id, 'process': self.role.name, 'outcome': self.outcome,
                                         'request': self.label, 'status': 'simulated result' + (' from the case material' if self.role.material.strip() else ''),
                                         'material': self.role.material.strip()[:1500], 'input': self.request[:400], 'simulated_fields': []},
                                        ensure_ascii=False)


class _CommandJob(ProcessJob):
    """A real OS process; the request is its stdin. Exit code 0 is the first declared outcome,
    any other the second; a job past the time limit is killed."""

    def __init__(self, role: ProcessRole, request: str, label: str, argv: list[str]):
        self.role, self.request, self.argv = role, request, argv
        self.proc: asyncio.subprocess.Process | None = None
        super().__init__(role.name, 'pid')

    async def start(self) -> None:
        """Spawn the process now, so the acceptance carries the id of the job that will be reported."""
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={'PATH': os.environ.get('PATH', ''), 'SYSTEMROOT': os.environ.get('SYSTEMROOT', '')})
        self.job_id = f'job-{self.role.name.lower()}-pid{self.proc.pid}'
        self.started = time.monotonic()

    async def wait(self, timeout: float) -> tuple[str, str]:
        if self.proc is None:
            await self.start()
        assert self.proc is not None
        try:
            out, err = await asyncio.wait_for(self.proc.communicate(self.request.encode('utf-8')), timeout)
        except asyncio.TimeoutError:
            self.cancel()
            # reap it: a killed process keeps returncode None (a zombie) until it is waited for, and the run reports
            # the job as killed only once it is gone (a busy machine showed the gap in test_program_roles)
            try:
                await asyncio.wait_for(self.proc.wait(), 5)
            except (asyncio.TimeoutError, ProcessLookupError):
                pass
            raise
        code = self.proc.returncode
        result: dict[str, Any] = {'job_id': self.job_id, 'process': self.role.name, 'exit_code': code,
                                  'stdout': out.decode('utf-8', 'replace')[-4000:]}
        if err:
            result['stderr'] = err.decode('utf-8', 'replace')[-1500:]
        return (self.role.outcomes[0] if code == 0 else self.role.outcomes[1]), json.dumps(result, ensure_ascii=False)

    def cancel(self) -> None:
        if self.proc and self.proc.returncode is None:
            try:
                self.proc.kill()
            except ProcessLookupError:
                pass


class _FunctionJob(ProcessJob):
    """Your own job: `run(request, label)` (sync or async) returns the outcome label, or
    (outcome, result)."""

    def __init__(self, role: ProcessRole, request: str, label: str, run: Callable[..., Any]):
        super().__init__(role.name, 'fn')
        self.role, self.request, self.label, self.run = role, request, label, run

    async def wait(self, timeout: float) -> tuple[str, str]:
        out = await asyncio.wait_for(_call(self.run, self.request, self.label), timeout)
        outcome, result = (out if isinstance(out, tuple) and len(out) == 2 else (out, ''))
        outcome = str(outcome)
        if outcome not in self.role.outcomes:
            raise ValueError(f'{self.role.name}: the job reported {outcome!r}, not one of {", ".join(self.role.outcomes)}')
        return outcome, _text(result) or json.dumps({'job_id': self.job_id, 'process': self.role.name, 'outcome': outcome})


class ProcessRole(ProgramRole):
    """A process as a role, three turns per request: the request arrives and the job starts, the
    acceptance (with the job id) goes out at once; at the outcome decision the role waits for the
    job within the time limit and sends the branch of the outcome the job had; on its next turn
    it sends the outcome message with the job's result. A job that does not finish answers
    {"blocked": ...}, which the runtime plays as the protocol's honest "not decided" branch.

    The job is your `run(request, label)` function, or your `command` (an argv list, run with the
    request on stdin: exit code 0 is the first outcome, any other the second), or a scripted job
    from the case material (the default, and the only one a stored declaration can ask for apart
    from a command named in the operator's allow-list)."""

    def __init__(self, name: str, outcomes: Sequence[str], *, run: Callable[..., Any] | None = None,
                 command: Sequence[str] | str | None = None, material: str = '', via: str = '',
                 needs: Sequence[str] = (), description: str = '', timeout: float | None = None):
        super().__init__(name)
        if len(outcomes) < 2 or len(set(outcomes)) != len(outcomes) or not all(_IDENT.fullmatch(str(o)) for o in outcomes):
            raise ValueError(f'{name}: outcomes must be at least two distinct PascalCase labels, the success outcome first')
        self.outcomes = tuple(str(o) for o in outcomes)
        self.material = material or ''
        self.run = run
        self.timeout = timeout
        self.argv: list[str] | None = None
        self.command_name = ''
        if isinstance(command, str):
            if command not in process_commands():
                raise ValueError(f'{name}: command {command!r} is not in the allow-list ({", ".join(sorted(process_commands()))}); '
                                 'give the argv list in code, or add it to STJP_PROCESS_COMMANDS')
            self.command_name = command
            self.argv = process_commands()[command]
        elif command is not None:
            self.argv = [str(a) for a in command]
            if not self.argv:
                raise ValueError(f'{name}: command must be a non-empty argv list')
            self.command_name = Path(self.argv[0]).name
        if self.argv is not None and not shutil.which(self.argv[0]):
            raise ValueError(f'CONNECTOR_NOT_INSTALLED: {name}: the local process executable is unavailable. '
                             'Install it or correct the operator command before starting the workflow.')
        if run is not None and not callable(run):
            raise ValueError(f'{name}: run must be a function')
        self.executor_name = 'function' if run else 'local_process' if self.argv else 'mock_process'
        self.via = via or self.executor_name
        self.needs = tuple(needs)
        self.description = description
        self.jobs: list[ProcessJob] = []
        self.current: ProcessJob | None = None
        self.reported: tuple[ProcessJob, str, str] | None = None
        self.asker = ''
        self.outcome: str | None = None

    @classmethod
    def from_spec(cls, spec: RoleSpec, material: str = '') -> 'ProcessRole':
        if spec.executor == 'connection':
            raise ValueError(f'CONNECTION_NOT_CONFIGURED: {spec.name}: supply a real ProcessRole function or command '
                             'as a participant. No mock was substituted.')
        return cls(spec.name, spec.outcomes, command=spec.command if spec.executor == 'local_process' else None,
                   material=material, via=spec.via, needs=spec.needs, description=spec.description)

    def spec_dict(self) -> dict:
        return {'kind': 'process', 'via': self.via, 'needs': list(self.needs), 'executor': self.executor_name,
                'outcomes': list(self.outcomes), **({'command': self.command_name} if self.command_name else {}),
                **({'description': self.description} if self.description else {})}

    async def _start(self, request: str, label: str) -> ProcessJob:
        if self.run is not None:
            return _FunctionJob(self, request, label, self.run)
        if self.argv is not None:
            job = _CommandJob(self, request, label, self.argv)
            await job.start()
            return job
        return _MockJob(self, request, label)

    async def act(self, inbox: list[dict], allowed: list[dict], notices: Mapping[str, dict] | None = None,
                  rejection: str | None = None) -> Reply:
        if not allowed:
            return SILENT
        notices = notices or {}
        req = self._request(inbox)
        # 3. the outcome message itself, with the job's result
        if self.reported:
            job, outcome, result = self.reported
            report = next((a for a in allowed if a['label'] == outcome and a['to'] == self.asker), None)
            if report:
                self.reported = None
                self.calls += 1
                self._note_hazards(report['label'], result)
                return self._answer(report['to'], report['label'], result)
        # 2. the outcome decision: the notices whose branches open with one of the outcomes
        decision = [a for a in allowed if (notices.get(a['label']) or {}).get('first') in self.outcomes]
        if decision:
            job = self.current
            if job is None:
                return Reply(json.dumps({'blocked': f'{self.name} has no job to report an outcome for'}), {})
            self.current = None
            self.calls += 1
            limit = process_timeout_s() if self.timeout is None else self.timeout
            try:
                outcome, result = await job.wait(limit)
            except asyncio.TimeoutError:
                self.outcome = TIMEOUT_OUTCOME
                return Reply(json.dumps({'blocked': f'job {job.job_id} did not finish within {limit:g} s'}), {})
            except Exception as e:  # noqa: BLE001 - a job that crashes is a failure outcome, with the error
                outcome, result = self.outcomes[1], json.dumps({'job_id': job.job_id, 'process': self.name,
                                                                'error': f'{type(e).__name__}: {str(e)[:500]}'})
            chosen = next((a for a in decision if notices[a['label']]['first'] == outcome), None)
            if chosen is None:
                return Reply(json.dumps({'blocked': f'job {job.job_id} reported {outcome}, which this decision does not offer'}), {})
            self.outcome = outcome
            self.reported = (job, outcome, result)
            return self._answer(chosen['to'], chosen['label'], f'job {job.job_id} reported {outcome}')
        # 1. a request: start the job, accept at once with the job id
        if req is not None:
            self.current = await self._start(req['payload'], req['label'])
            self.jobs.append(self.current)
            self.asker = req['from']
            chosen = next((a for a in allowed if a['to'] == req['from']), allowed[0])
            self.calls += 1
            return self._answer(chosen['to'], chosen['label'], json.dumps({'job_id': self.current.job_id, 'process': self.name,
                                                                          'status': 'accepted', 'request': req['label']}))
        chosen = allowed[0]
        return self._answer(chosen['to'], chosen['label'], json.dumps({'process': self.name, 'note': 'no request pending'}))

    async def close(self) -> None:
        if self.current:
            self.current.cancel()


def is_program_role(obj: Any) -> bool:
    return isinstance(obj, ProgramRole)


def default_roles(specs: Mapping[str, RoleSpec], briefs: Mapping[str, Any] | None = None) -> dict[str, ProgramRole]:
    """The program roles a stored workflow declares, played from their declarations (the case
    material is the role's brief, when the briefs give one)."""
    briefs = briefs or {}
    out: dict[str, ProgramRole] = {}
    for name, spec in program_played(specs).items():
        material = briefs.get(name, '')
        material = material if isinstance(material, str) else _text(material)
        out[name] = ProcessRole.from_spec(spec, material) if spec.kind == 'process' else ToolRole.from_spec(spec, material)
    return out


def program_brief(spec: RoleSpec) -> str:
    if spec.kind == 'process':
        return (f'{spec.name} is a process, played by the program (executor {spec.executor}, via {spec.via}'
                f'{", command " + spec.command if spec.command else ""}{", needs " + ", ".join(spec.needs) if spec.needs else ""}): '
                'it accepts each request at once with the job id, runs the job, and then reports the outcome the job had, one of '
                f'{", ".join(spec.outcomes)}; a job that does not finish within the time limit ends on the code\'s honest-stop branch. '
                f'It never decides. No model call.{" " + spec.description if spec.description else ""}')
    return (f'{spec.name} is a tool, played by the program (executor {spec.executor}, via {spec.via}'
            f'{", needs " + ", ".join(spec.needs) if spec.needs else ""}): it answers each request it receives with the tool\'s '
            f'result and never decides. No model call.{" " + spec.description if spec.description else ""}')
