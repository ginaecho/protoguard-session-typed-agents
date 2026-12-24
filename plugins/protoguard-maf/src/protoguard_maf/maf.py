"""ProtoGuard as a Microsoft Agent Framework (MAF) orchestration.

Each role is an ordinary MAF agent (any SupportsAgentRun: an Agent on any chat client, a Foundry
agent, an agent with tools). ProtoGuard decides who acts, admits only the messages the role's
contract allows, delivers each message only to its receiver, and keeps the ledger:

    from protoguard_maf import ProtoGuardBuilder, load_workflow

    team = (ProtoGuardBuilder(load_workflow('insurance-claim--3ed9c3f2'))
            .participants({'Claimant': claimant, 'IntakeAgent': intake, ...})   # or .chat_client(client)
            .briefs({'Claimant': '...', ...}, shared='...')
            .build())                                   # a MAF Workflow
    result = await team.run('start')                    # outputs: ledger lines, then the result
    agent = ProtoGuardBuilder(...).build_agent()        # the same team as one MAF agent (hosting)

The workflow is built on MAF's stable core (WorkflowBuilder, Executor); the design side (compile,
nuScr validation, store) stays in the ProtoGuard plugin, whose stored workflow is loaded here.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Awaitable, Callable, Mapping

import agent_framework as af

from . import engine, program_roles, prompts, runtime, schemamode
from .store import StoredWorkflow


def _usage(response: Any) -> dict:
    u = getattr(response, 'usage_details', None) or {}
    get = u.get if isinstance(u, Mapping) else (lambda k, d=None: getattr(u, k, d))
    # cached: the part of the input the provider served from its prompt cache (billed at its lower price)
    return {'input': get('input_token_count', 0) or 0, 'output': get('output_token_count', 0) or 0,
            'cached': get('cache_read_input_token_count', None) or get('prompt/cached_tokens', 0) or 0}


AS_USER_TURN = ('The following are your instructions for this process. They add to the instructions you '
                'already have; where they say how to answer, they come first.\n\n')


def drops_system_messages(agent: Any) -> bool:
    """Whether the agent's client discards system messages. The MAF client for agents that already
    exist in Foundry (prompt agents, hosted agents: FoundryAgent) takes system and developer messages
    out as "instructions" and does not send them (agent_framework 1.13, RawFoundryAgentChatClient).
    A ProtoGuard brief sent that way would be lost, so it goes as a user turn for such agents."""
    client = getattr(agent, 'client', None) or getattr(agent, 'chat_client', None)
    return hasattr(client, '_prepare_messages_for_azure_ai')


class MafRoles:
    """The roles as MAF agents. Each role keeps one agent session for the whole run: the
    ProtoGuard system text (its brief and contract) is sent once, then each turn adds only the new
    messages, so the conversation grows append-only as in the plugin's role sessions.

    `instructions_role` is how that text is sent: 'system' (the default for an agent on a chat
    client), 'user' (a first user turn, for agents whose client drops system messages), or None to
    choose per agent (see drops_system_messages)."""

    def __init__(self, agents: Mapping[str, af.SupportsAgentRun], instructions_role: str | None = None):
        if instructions_role not in (None, 'system', 'user'):
            raise ValueError(f"instructions_role must be 'system', 'user' or None, not {instructions_role!r}")
        self.agents = dict(agents)
        self.instructions_role = instructions_role

    def role_for_instructions(self, agent: Any) -> str:
        if self.instructions_role is not None:
            return self.instructions_role
        return 'user' if drops_system_messages(agent) else 'system'

    async def open(self, role: str, system: str) -> Any:
        if role not in self.agents:
            raise KeyError(f'no agent for role {role}')
        agent = self.agents[role]
        if program_roles.is_program_role(agent):     # a tool or a process: played by code, no brief to send
            return agent
        return MafRoles.Chat(agent, system, self.role_for_instructions(agent))

    class Chat:
        """One role. By default (STJP_ROLE_MEMORY=turn) every call is stateless: the role's text (its
        brief and contract) plus the turn, which brings what the ledger holds for the role, so no chat
        history is resent. With STJP_ROLE_MEMORY=session the role keeps one chat session instead and
        the text is sent once."""

        def __init__(self, agent: af.SupportsAgentRun, system: str, instructions_role: str = 'system'):
            self.agent = agent
            self.system = system
            self.instructions_role = instructions_role
            self.keep_session = not prompts.stateless()
            self.session = agent.create_session() if self.keep_session and hasattr(agent, 'create_session') else None
            self.sent_system = False
            self.strict = True             # the provider takes a strict JSON schema (the schema form)

        async def ask(self, text: str, schema: dict | None = None) -> runtime.Reply:
            """schema: the answer's JSON schema (the schema form), enforced by the provider as a strict
            response_format; a client that refuses it gets the form as a line of text from then on."""
            if schema is not None and not self.strict:
                text = f'{text}\n\n{schemamode.skeleton_of(schema)}'
            messages: list[af.Message] = []
            if self.system is not None and (not self.keep_session or not self.sent_system):
                if self.instructions_role == 'user':
                    messages.append(af.Message('user', [AS_USER_TURN + self.system]))
                else:
                    messages.append(af.Message('system', [self.system]))
                self.sent_system = True
            messages.append(af.Message('user', [text]))
            if schema is not None and self.strict:
                try:
                    response = await self.agent.run(messages, session=self.session, options={'response_format': schema})
                    return runtime.Reply(response.text or '', _usage(response))
                except Exception as e:  # noqa: BLE001 - a provider without strict JSON schemas: the form goes as text
                    if not schema_refused(e):
                        raise
                    self.strict = False
                    messages[-1] = af.Message('user', [f'{text}\n\n{schemamode.skeleton_of(schema)}'])
            response = await self.agent.run(messages, session=self.session)
            return runtime.Reply(response.text or '', _usage(response))

        async def close(self) -> None:
            pass


def schema_refused(e: Exception) -> bool:
    """The provider refused the response_format itself (a model without structured outputs), not the request."""
    text = f'{type(e).__name__}: {e}'.lower()
    return any(w in text for w in ('response_format', 'json_schema', 'structured output', 'not supported'))


def ledger_line(e: dict) -> str:
    return f"#{e['step']} {e['from']} -> {e['to']} : {e['label']}({e['payload']})"


class ProtoGuardExecutor(af.Executor):
    """Runs one ProtoGuard session per request. Input: a text that every role knows (or a JSON
    object {"shared": "...", "briefs": {role: brief}}). Outputs: one line per admitted message,
    as it is admitted, then the result as JSON."""

    def __init__(self, stored: StoredWorkflow, roles: MafRoles, *, briefs: Mapping[str, str] | None = None,
                 shared: str = '', escape: bool = True, max_steps: int | None = None, id: str | None = None,
                 on_step: Callable[[engine.Session], Awaitable[None] | None] | None = None):
        super().__init__(id=id or f'protoguard-{stored.id}')
        self.stored = stored
        self.roles = roles
        self.briefs = dict(briefs or {})
        self.shared = shared
        self.escape = escape
        self.max_steps = max_steps
        self.last_session: engine.Session | None = None
        self.last_result: dict | None = None   # the run's result (Studio reads it after the workflow ends)
        self.on_step = on_step                 # an observer called after each wave (Studio's live view)

    def _request(self, text: str) -> tuple[dict, str]:
        text = (text or '').strip()
        try:
            obj = json.loads(text) if text.startswith('{') else None
        except ValueError:
            obj = None
        if isinstance(obj, dict) and ('briefs' in obj or 'shared' in obj):
            return {**self.briefs, **(obj.get('briefs') or {})}, '\n\n'.join(x for x in (self.shared, obj.get('shared') or '') if x)
        return self.briefs, '\n\n'.join(x for x in (self.shared, text) if x and x.lower() != 'start')

    async def _run(self, text: str, ctx: af.WorkflowContext[Any, str]) -> None:
        briefs, shared = self._request(text)
        session = engine.new_session(self.stored.analysis, id=f'{self.stored.id}-{uuid.uuid4().hex[:8]}',
                                     workflow=self.stored.id, task=self.stored.task, escape=self.escape)
        self.last_session = session
        self.last_result = None
        reported = 0

        async def on_step(s: engine.Session) -> None:
            nonlocal reported
            sends = [e for e in s.log if e['kind'] == 'send']
            for e in sends[reported:]:
                await ctx.yield_output(ledger_line(e))
            reported = len(sends)
            if self.on_step:
                callback = self.on_step(s)
                if callback is not None:
                    await callback

        result = await runtime.run(session, self.roles, briefs=briefs, shared=shared,
                                   max_steps=self.max_steps, on_step=on_step)
        self.last_result = result
        await on_step(session)
        await ctx.yield_output(json.dumps({'protoguard_result': {
            'workflow': self.stored.id, 'session': session.id, **result,
            'messages': sum(1 for e in session.log if e['kind'] == 'send'), 'rejected': session.rejected}},
            ensure_ascii=False, default=str))

    @af.handler
    async def handle_text(self, text: str, ctx: af.WorkflowContext[Any, str]) -> None:
        await self._run(text, ctx)

    @af.handler
    async def handle_messages(self, messages: list[af.Message], ctx: af.WorkflowContext[Any, str]) -> None:
        await self._run('\n'.join(m.text or '' for m in messages if m.text), ctx)


class ProtoGuardBuilder:
    """Builds a MAF workflow that runs a stored ProtoGuard workflow with MAF agents as its roles."""

    def __init__(self, stored: StoredWorkflow):
        self.stored = stored
        self._agents: dict[str, af.SupportsAgentRun] = {}
        self._client: Any = None
        self._briefs: dict[str, str] = {}
        self._shared = ''
        self._escape = True
        self._max_steps: int | None = None
        self._instructions_role: str | None = None
        self._on_step: Callable[[engine.Session], Awaitable[None] | None] | None = None

    def instructions_role(self, role: str | None) -> 'ProtoGuardBuilder':
        """How each role's brief and contract are sent: 'system', 'user', or None (the default) to
        choose per agent: a user turn for agents whose client drops system messages (FoundryAgent)."""
        self._instructions_role = role
        return self

    def participants(self, agents: Mapping[str, Any]) -> 'ProtoGuardBuilder':
        """One participant per role, by role name: a MAF agent, or a ToolRole / ProcessRole played
        by code (your own function or process behind a role the protocol declares)."""
        self._agents.update(agents)
        return self

    def chat_client(self, client: Any) -> 'ProtoGuardBuilder':
        """Roles without their own agent become plain agents on this chat client."""
        self._client = client
        return self

    def briefs(self, briefs: Mapping[str, str], shared: str = '') -> 'ProtoGuardBuilder':
        """What each role holds (its goal, rules, material), and what every role knows."""
        self._briefs.update({k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in briefs.items()
                             if k != '_shared'})
        self._shared = shared or str(briefs.get('_shared') or self._shared)
        return self

    def escape(self, on: bool) -> 'ProtoGuardBuilder':
        """A role with no honest message may answer {"blocked": "<reason>"} (on by default)."""
        self._escape = on
        return self

    def max_steps(self, n: int) -> 'ProtoGuardBuilder':
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ValueError('max_steps must be a positive integer')
        self._max_steps = n
        return self

    def on_step(self, callback: Callable[[engine.Session], Awaitable[None] | None]) -> 'ProtoGuardBuilder':
        """Observe the actual session after each wave without replacing its scheduler or gate."""
        self._on_step = callback
        return self

    def program_roles(self) -> dict[str, program_roles.ProgramRole]:
        """The tool and process roles of this team: the ones given as participants, and the ones the
        stored workflow declares that got none (played from their declaration, with the role's brief
        as case material)."""
        specs = program_roles.parse_role_kinds(self.stored.role_kinds)
        given = {r: a for r, a in self._agents.items() if program_roles.is_program_role(a)}
        defaults = program_roles.default_roles({n: s for n, s in specs.items() if n not in given}, self._briefs)
        return {**defaults, **given}

    def _roles(self) -> MafRoles:
        agents = dict(self._agents)
        unknown = [r for r in agents if r not in self.stored.roles]
        if unknown:
            raise ValueError(f"agents for roles the workflow does not have: {', '.join(unknown)}; "
                             f"roles: {', '.join(self.stored.roles)}")
        for r, played in self.program_roles().items():
            agents.setdefault(r, played)
        missing = [r for r in self.stored.roles if r not in agents]
        if missing and self._client is None:
            raise ValueError(f"no agent for {', '.join(missing)}: give participants() or a chat_client()")
        for r in missing:
            agents[r] = af.Agent(self._client, name=r)
        return MafRoles(agents, instructions_role=self._instructions_role)

    def build_executor(self) -> ProtoGuardExecutor:
        return ProtoGuardExecutor(self.stored, self._roles(), briefs=self._briefs, shared=self._shared,
                                  escape=self._escape, max_steps=self._max_steps, on_step=self._on_step)

    def build(self) -> af.Workflow:
        executor = self.build_executor()
        return af.WorkflowBuilder(start_executor=executor, output_executors=[executor],
                                  name=f'protoguard-{self.stored.id}',
                                  description=f'ProtoGuard team: {self.stored.task}').build()

    def build_agent(self, name: str | None = None) -> af.WorkflowAgent:
        """The whole team as one MAF agent, for example to host it as a Foundry hosted agent."""
        return af.WorkflowAgent(self.build(), name=name or f'protoguard-{self.stored.id}',
                                description=f'ProtoGuard team: {self.stored.task}')
