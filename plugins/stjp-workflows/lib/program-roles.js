'use strict';
// Tools and processes as protocol roles, played by the program (ProtoGuard v0.2).
//
// In multiparty session types a role is any participant that sends and receives; nothing says
// it must be a model. A tool an agent uses (a data source, a Python runner, an HTTP API) is a
// role of the protocol: the agent's request is one message (A -> Python: Run), the tool's
// answer another (Python -> A: Result). The compiler and nuScr treat such a role like any
// other, so the gate admits the use only at the legal point, loop bounds cap retries on a
// failing tool, and the honest stop covers a tool that returns nothing.
//
// A process is a long job an agent starts (a pipeline run, a batch job) whose outcome the
// environment chooses. Its shape: the request, the process's immediate acceptance (with the
// job id), then a decision at the process role whose branches each begin with a message from
// the process to the asker labelled with one of its declared outcomes, success first. A job
// that does not finish in time takes the compiler's own "not decided" branch (the honest stop).
//
// The workflow JSON declares role kinds in an optional top-level "roles" object (the same
// shape as ProtoGuard Studio v0.2):
//
//   "roles": {"SalesDB":  {"kind": "tool", "via": "mock"},
//             "Pipeline": {"kind": "process", "via": "local_process", "command": "demo_pipeline",
//                          "outcomes": ["Completed", "Failed"]}}
//
// At run time such a role answers by code, with no model call: its sends are marked by_code in
// the ledger. Executors that run code (python, local_process) are opt-in by the operator.
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn, spawnSync } = require('child_process');

const ROLE_KINDS = ['agent', 'tool', 'process'];
const EXECUTORS = ['mock', 'echo', 'python', 'connection'];
const PROCESS_EXECUTORS = ['mock_process', 'local_process', 'connection'];
const IDENT = /^[A-Z][A-Za-z0-9_]*$/;
const RESOURCE = /^[a-z][a-z0-9_]*$/;
const KEYS = ['kind', 'via', 'needs', 'executor', 'description', 'outcomes', 'command'];
const PYTHON_TIMEOUT_MS = 30000;
const PROCESS_POLL_MS = 250;
const TIMEOUT_OUTCOME = 'timeout';

const processTimeoutMs = () => Number(process.env.STJP_PROCESS_TIMEOUT || 120) * 1000;
const pythonEnabled = () => /^(1|true|yes)$/i.test(String(process.env.STJP_TOOL_PYTHON || '').trim());

// The programs a local_process role may run, by name: the shipped demo pipeline, plus the
// operator's own from STJP_PROCESS_COMMANDS (a JSON object name -> argv list). A model only
// names an entry; it never supplies a program or an argument.
function processCommands() {
  const out = { demo_pipeline: [process.execPath, path.join(__dirname, 'processes', 'demo_pipeline.js')] };
  const raw = String(process.env.STJP_PROCESS_COMMANDS || '').trim();
  if (raw) {
    try {
      const extra = JSON.parse(raw);
      for (const [name, argv] of Object.entries(extra && typeof extra === 'object' ? extra : {})) {
        if (RESOURCE.test(name) && Array.isArray(argv) && argv.length && argv.every((a) => typeof a === 'string')) out[name] = [...argv];
      }
    } catch (e) { /* an unreadable allow-list grants nothing */ }
  }
  return out;
}

// The validated "roles" object of a workflow: { Role: spec } (an empty object when absent).
// Throws an Error whose message says what to repair.
function parseRoleKinds(workflow) {
  const raw = workflow && workflow.roles;
  if (raw === undefined || raw === null) return {};
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('"roles" must be an object {"<Role>": {"kind": "agent" | "tool" | "process", ...}}');
  }
  const out = {};
  for (const [name, given] of Object.entries(raw)) {
    const spec = typeof given === 'string' ? { kind: given } : given;
    if (!IDENT.test(name)) throw new Error(`roles.${name}: a role name is a PascalCase identifier`);
    if (!spec || typeof spec !== 'object' || Array.isArray(spec)) throw new Error(`roles.${name} must be an object such as {"kind": "tool", "via": "python"}`);
    const kind = String(spec.kind === undefined ? 'agent' : spec.kind);
    if (!ROLE_KINDS.includes(kind)) throw new Error(`roles.${name}.kind must be "agent", "tool" or "process", not ${JSON.stringify(spec.kind)}`);
    const extra = Object.keys(spec).filter((k) => !KEYS.includes(k));
    if (extra.length) throw new Error(`roles.${name}: unknown keys ${extra.join(', ')}; allowed: ${KEYS.join(', ')}`);
    const description = spec.description === undefined ? '' : String(spec.description);
    if (kind === 'agent') {
      if (['via', 'needs', 'executor', 'outcomes', 'command'].some((k) => k in spec)) throw new Error(`roles.${name}: via/needs/executor/outcomes/command belong to a tool or process role only`);
      out[name] = { name, kind, description };
      continue;
    }
    const via = String(spec.via || '').trim();
    if (!RESOURCE.test(via)) throw new Error(`roles.${name}: a ${kind} role needs "via": the runtime tool that performs it, a lowercase name such as "mock", "python" or "local_process"`);
    const needs = spec.needs === undefined ? [] : spec.needs;
    if (!Array.isArray(needs) || !needs.every((n) => typeof n === 'string' && RESOURCE.test(n))) throw new Error(`roles.${name}.needs must be a list of lowercase resource names`);
    if (kind === 'process') {
      const outcomes = spec.outcomes;
      if (!Array.isArray(outcomes) || outcomes.length < 2 || !outcomes.every((o) => typeof o === 'string' && IDENT.test(o)) || new Set(outcomes).size !== outcomes.length) {
        throw new Error(`roles.${name}: a process role needs "outcomes": at least two distinct PascalCase labels it may report, the success outcome first (for example ["Completed", "Failed"])`);
      }
      const executor = String(spec.executor || (PROCESS_EXECUTORS.includes(via) ? via : 'connection'));
      if (!PROCESS_EXECUTORS.includes(executor)) throw new Error(`roles.${name}.executor must be one of ${PROCESS_EXECUTORS.join(', ')}`);
      const command = String(spec.command || '').trim();
      if (executor === 'local_process' && (!command || !processCommands()[command])) {
        throw new Error(`roles.${name}: local_process needs "command": a name from the operator's allow-list (${Object.keys(processCommands()).join(', ')}); a model never chooses the program that runs`);
      }
      out[name] = { name, kind, via, needs: [...needs], executor, description, outcomes: [...outcomes], command };
      continue;
    }
    if ('outcomes' in spec || 'command' in spec) throw new Error(`roles.${name}: outcomes/command belong to a process role only`);
    const executor = String(spec.executor || (EXECUTORS.includes(via) ? via : 'connection'));
    if (!EXECUTORS.includes(executor)) throw new Error(`roles.${name}.executor must be one of ${EXECUTORS.join(', ')}`);
    out[name] = { name, kind, via, needs: [...needs], executor, description };
  }
  return out;
}

// whether the operator bound this role to a command connector, which answers a request but reports no outcome
// (bindings: the operator's links when the caller holds them; otherwise the connection file is read)
function requestReplyOnly(spec, bindings) {
  try { return ((bindings || require('./connections').readBindings())[spec.via] || {}).type === 'command'; } catch (e) { return false; }
}

const programPlayed = (specs) => Object.fromEntries(Object.entries(specs || {}).filter(([, s]) => s.kind === 'tool' || s.kind === 'process'));

function resolveRoleKinds(source, analysis = {}) {
  if (source) return parseRoleKinds(source);
  const kinds = analysis.roleKinds || {};
  if (Object.values(kinds).some((s) => (s.executor === 'mock' && s.via !== 'mock') ||
      (s.executor === 'mock_process' && s.via !== 'mock_process'))) {
    throw new Error('The cached external mock binding has no source declaration. Re-plan from workflow.json before connecting to real tools.');
  }
  return kinds;
}

// The shape rules, checked on the workflow JSON before it is compiled (errors as strings):
// a tool never decides and never starts: every message it sends answers a message it received
// on the same path from the same peer; a process does not decide either, but it reports an
// outcome: the one decision it holds has every branch begin with a message from the process to
// the role that asked it, labelled with one of its outcomes, and no hand-written "not decided"
// branch (that branch is the code's timeout stop).
function checkProgramRoleSteps(workflow, specs, bindings) {
  const played = programPlayed(specs);
  const errors = [];
  if (!Object.keys(played).length) return errors;
  const walk = (steps, lastRequest, where) => {
    const seen = { ...lastRequest };
    (Array.isArray(steps) ? steps : []).forEach((step, i) => {
      if (!step || typeof step !== 'object') return;
      const at = `${where}[${i}]`;
      if (step.message && typeof step.message === 'object') {
        const m = step.message; const from = String(m.from || ''); const to = String(m.to || '');
        if (played[from] && seen[from] !== to) {
          errors.push(`${at}: ${from} is a ${played[from].kind} role: it may only reply to the role that asked it (${m.label} to ${to} has no earlier request from ${to} on this path)`);
        }
        if (played[to]) seen[to] = from;
        if (Array.isArray(m.not_yet)) walk(m.not_yet, seen, `${at}.not_yet`);
      } else if (step.decision && typeof step.decision === 'object') {
        const d = step.decision; const by = String(d.by || '');
        if (played[by] && played[by].kind === 'tool') errors.push(`${at}: ${by} is a tool role: a tool does not decide; let the agent that reads its result decide`);
        if (played[by] && played[by].kind === 'process') {
          const spec = played[by]; const asker = seen[by];
          if (spec.executor === 'connection' && requestReplyOnly(spec, bindings)) errors.push(`${at}: ${by} uses a request/reply connection: asynchronous outcome decisions need a local_process executor or a link to an MCP tool, a function or a script (stjp link)`);
          for (const b of Array.isArray(d.branches) ? d.branches : []) {
            const first = b && Array.isArray(b.steps) ? b.steps[0] : null;
            const msg = first && first.message;
            if (!(msg && String(msg.from) === by && String(msg.to) === asker && spec.outcomes.includes(String(msg.label)))) {
              errors.push(`${at}: ${by} is a process role: each branch of its outcome must begin with a message from ${by} to the role that asked it, labelled with one of its outcomes ${spec.outcomes.join(', ')} (branch ${JSON.stringify(b && b.when)})`);
            }
          }
          // [] is the compiler's own mark (compile.js markProcessDecisions): the plain timeout stop, no steps of its
          // own. The stored workflow keeps it, since the runtime builds its views from that copy, so it is accepted;
          // steps written there, or false, are refused
          const mark = Array.isArray(d.not_decided) && d.not_decided.length === 0;
          if (d.not_decided !== undefined && d.not_decided !== null && !mark) {
            errors.push(`${at}: ${by} is a process role: its "not decided" branch is the code's timeout stop; do not write one`);
          }
        }
        for (const b of Array.isArray(d.branches) ? d.branches : []) walk(b && b.steps, seen, `${at}.branch`);
        if (Array.isArray(d.not_decided)) walk(d.not_decided, seen, `${at}.not_decided`);
      } else if (step.loop && typeof step.loop === 'object') {
        walk(step.loop.steps, seen, `${at}.loop`);
      }
    });
  };
  walk(workflow.steps, {}, 'steps');
  return errors;
}

// The brief of a program-played role (shown to no model; written in the contracts for people).
function programBrief(spec) {
  if (spec.kind === 'process') {
    return `${spec.name} is a process, played by the program (executor ${spec.executor}, via ${spec.via}` +
      `${spec.command ? `, command ${spec.command}` : ''}${spec.needs && spec.needs.length ? `, needs ${spec.needs.join(', ')}` : ''}): ` +
      'it accepts each request at once with the job id, runs the job, and then reports the outcome the job had, one of ' +
      `${spec.outcomes.join(', ')}; a job that does not finish within the time limit ends on the code's honest-stop branch. ` +
      `It never decides. No model call.${spec.description ? ` ${spec.description}` : ''}`;
  }
  return `${spec.name} is a tool, played by the program (executor ${spec.executor}, via ${spec.via}` +
    `${spec.needs && spec.needs.length ? `, needs ${spec.needs.join(', ')}` : ''}): it answers each request it receives ` +
    `with the tool's result and never decides. No model call.${spec.description ? ` ${spec.description}` : ''}`;
}

// ------------------------------------------------------------------ executors (tools)

// a deterministic result: the tool's case material when the brief gives some, else a marked
// simulated result that echoes what was asked (never an invented figure)
function mock(spec, requestLabel, request, material) {
  if (String(material || '').trim()) return String(material).trim();
  return JSON.stringify({ tool: spec.name, via: spec.via, request: requestLabel,
    status: 'simulated result (no case material for this tool)', input: String(request).slice(0, 400), simulated_fields: [] });
}
const echo = (spec, requestLabel, request) => String(request);

// the request as a Python script in an isolated interpreter (opt-in: STJP_TOOL_PYTHON=1)
function python(spec, requestLabel, request) {
  if (!pythonEnabled()) {
    return JSON.stringify({ tool: spec.name, error: 'the python executor is disabled here (STJP_TOOL_PYTHON is not set)', simulated_fields: [] });
  }
  let script = String(request);
  try {
    const body = JSON.parse(request);
    if (body && typeof body === 'object' && !Array.isArray(body)) script = String(body.script || body.code || body.payload || request);
  } catch (e) { /* the request is the script */ }
  const exe = process.env.STJP_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  const done = spawnSync(exe, ['-I', '-c', script], { encoding: 'utf8', timeout: PYTHON_TIMEOUT_MS,
    env: { PATH: process.env.PATH || '', SYSTEMROOT: process.env.SYSTEMROOT || '' } });
  if (done.error && done.error.code === 'ETIMEDOUT') return JSON.stringify({ tool: spec.name, error: `script did not finish within ${PYTHON_TIMEOUT_MS / 1000} s` });
  if (done.error) return JSON.stringify({ tool: spec.name, error: `${done.error.code || 'error'}: ${done.error.message}` });
  const out = { tool: spec.name, exit_code: done.status, stdout: String(done.stdout || '').slice(-4000) };
  if (done.stderr) out.stderr = String(done.stderr).slice(-1500);
  return JSON.stringify(out);
}
const EXECUTOR_FUNCTIONS = { mock, echo, python };

// ------------------------------------------------------------------ jobs (processes)

// A scripted job: the case material may say "outcome: Failed" and "polls: 3"; otherwise the job
// completes at the second poll with a marked simulated result.
class MockJob {
  constructor(spec, requestLabel, request, material) {
    MockJob.counter = (MockJob.counter || 0) + 1;
    this.jobId = `job-${spec.name.toLowerCase()}-${String(MockJob.counter).padStart(4, '0')}`;
    this.spec = spec; this.requestLabel = requestLabel; this.request = String(request); this.material = String(material || '');
    const outcome = /outcome\s*[:=]\s*([A-Za-z_]+)/.exec(this.material);
    const polls = /polls\s*[:=]\s*(\d+)/.exec(this.material);
    this.outcome = outcome && [...spec.outcomes, TIMEOUT_OUTCOME].includes(outcome[1]) ? outcome[1] : spec.outcomes[0];
    this.remaining = polls ? Number(polls[1]) : 2;
    if (this.outcome === TIMEOUT_OUTCOME) this.remaining = Infinity;   // never finishes: the time limit decides
  }

  poll() { this.remaining -= 1; return this.remaining > 0 ? null : this.outcome; }

  result() {
    return JSON.stringify({ job_id: this.jobId, process: this.spec.name, via: this.spec.via, outcome: this.outcome,
      request: this.requestLabel, status: `simulated result${this.material.trim() ? ' from the case material' : ''}`,
      material: this.material.trim().slice(0, 1500), input: this.request.slice(0, 400), simulated_fields: [] });
  }

  cancel() {}
}

// A real OS process from the operator's allow-list; the request is its stdin. Exit code 0 is the
// first declared outcome, any other the second; a job past the time limit is killed and reported
// as a timeout. The handle is the process the executor started, never a value read from a message.
class LocalJob {
  constructor(spec, requestLabel, request) {
    const argv = processCommands()[spec.command];
    this.spec = spec;
    this.proc = spawn(argv[0], argv.slice(1), { stdio: ['pipe', 'pipe', 'pipe'],
      env: { PATH: process.env.PATH || '', SYSTEMROOT: process.env.SYSTEMROOT || '' } });
    this.jobId = `job-${spec.name.toLowerCase()}-pid${this.proc.pid}`;
    this.stdout = ''; this.stderr = ''; this.exitCode = null; this.started = Date.now();
    this.proc.stdout.on('data', (d) => { this.stdout += d; });
    this.proc.stderr.on('data', (d) => { this.stderr += d; });
    this.proc.on('close', (code) => { this.exitCode = code === null ? -1 : code; });
    this.proc.on('error', (e) => { this.stderr += String(e.message); this.exitCode = -1; });
    this.proc.stdin.on('error', () => {});
    this.proc.stdin.end(String(request));
  }

  poll() {
    if (this.exitCode === null) {
      if (Date.now() - this.started > processTimeoutMs()) { this.cancel(); return TIMEOUT_OUTCOME; }
      return null;
    }
    return this.exitCode === 0 ? this.spec.outcomes[0] : this.spec.outcomes[1];
  }

  result() {
    const out = { job_id: this.jobId, process: this.spec.name, command: this.spec.command, exit_code: this.exitCode,
      stdout: this.stdout.slice(-4000) };
    if (this.stderr) out.stderr = this.stderr.slice(-1500);
    return JSON.stringify(out);
  }

  cancel() { try { this.proc.kill(); } catch (e) { /* already gone */ } }
}
const JOB_CLASSES = { mock_process: MockJob, local_process: LocalJob };

// A job that is one call through an operator link (an MCP tool, a script, a function). A call
// that succeeds is the first declared outcome and one that fails the second, unless the result
// names a declared outcome itself ({"outcome": "..."}). A lost connection stops the run.
const linkedJob = (connection) => class LinkedJob {
  constructor(spec, requestLabel, request) {
    LinkedJob.counter = (LinkedJob.counter || 0) + 1;
    this.spec = spec; this.jobId = `job-${spec.name.toLowerCase()}-${String(LinkedJob.counter).padStart(4, '0')}`;
    this.abort = new AbortController(); this.done = null; this.error = null;
    connection.run(requestLabel, request, this.abort.signal).then((d) => { this.done = d; }, (e) => { this.error = e; });
  }

  poll() {
    if (this.error) throw require('./connections').failure(this.spec, this.error);
    if (!this.done) return null;
    const named = this.done.result && typeof this.done.result === 'object' ? this.done.result.outcome : undefined;
    if (this.spec.outcomes.includes(named)) return named;
    return this.done.failed ? this.spec.outcomes[1] : this.spec.outcomes[0];
  }

  result() { return JSON.stringify({ job_id: this.jobId, process: this.spec.name, via: this.spec.via, result: this.done.result }); }

  cancel() { this.abort.abort(); }
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const answer = (to, label, payload) => ({ text: JSON.stringify({ to, label, payload }), usage: { input: 0, output: 0, calls: 0 } });

// ------------------------------------------------------------------ the chats (role backends)

// A tool role's chat: act({inbox, allowed}) answers the latest request it received with the
// executor's result, through the send to the role that asked (else its only legal send).
class ToolChat {
  constructor(spec, material = '', executor = null) {
    this.spec = spec; this.material = material; this.byCode = true; this.calls = 0;
    this.fallback = '';
    if (!executor && spec.executor === 'python' && !pythonEnabled()) throw new (require('./connections').ConnectionError)(
      'CONNECTOR_DISABLED', spec.name, spec.via, 'The Python executor is disabled.',
      'Ask the operator to enable STJP_TOOL_PYTHON=1, or explicitly select mock for a simulation.');
    this.executor = executor || EXECUTOR_FUNCTIONS[spec.executor];
    this.answered = new Set();
  }

  latestRequest(inbox) {
    for (let i = inbox.length - 1; i >= 0; i--) if (!this.answered.has(inbox[i].step)) return inbox[i];
    return null;
  }

  async act({ inbox, allowed }) {
    if (!allowed.length) return { text: '', usage: { input: 0, output: 0, calls: 0 } };
    const req = this.latestRequest(inbox) || this.last || null;
    if (req) this.last = req;
    const chosen = (req && allowed.find((a) => a.to === req.from)) || allowed[0];
    let payload;
    try {
      payload = String(await this.executor(this.spec, req ? req.label : '', req ? req.payload : '', this.material));
    } catch (e) {
      if (this.spec.executor === 'connection') throw require('./connections').failure(this.spec, e);
      payload = JSON.stringify({ tool: this.spec.name, error: `${e.name || 'Error'}: ${String(e.message).slice(0, 500)}` });
    }
    if (req) this.answered.add(req.step);
    this.calls += 1;
    return answer(chosen.to, chosen.label, payload);
  }

  async close() {}
}

// A process role's chat, three turns per request: the request arrives and the job is submitted,
// the acceptance goes out at once; at the outcome decision the chat waits for the job (polling
// within the time limit) and sends the branch of the outcome the job had; a job that does not
// finish answers {"blocked": ...}, which the runtime plays as the honest "not decided" branch.
class ProcessChat {
  constructor(spec, material = '', jobClass = null) {
    this.spec = spec; this.material = material; this.byCode = true; this.calls = 0;
    this.jobClass = jobClass || JOB_CLASSES[spec.executor];
    this.jobs = []; this.current = null; this.outcome = null;
    this.answered = new Set();
  }

  // The compiled decision at the process role opens each branch with a notice to the asker, then
  // the outcome message itself: so the chat sends the notice whose branch opens with the job's
  // outcome, and on its next turn the outcome message with the job's result.
  async act({ inbox, allowed, notices = {} }) {
    const silent = { text: '', usage: { input: 0, output: 0, calls: 0 } };
    if (!allowed.length) return silent;
    const req = [...inbox].reverse().find((m) => !this.answered.has(m.step)) || null;
    if (req) this.answered.add(req.step);
    const report = this.reported && allowed.find((a) => a.label === this.outcome && a.to === this.asker);
    if (report) {                                    // 3. the outcome message, with the job's result
      const job = this.reported; this.reported = null;
      this.calls += 1;
      return answer(report.to, report.label, job.result());
    }
    const decision = allowed.filter((a) => notices[a.label] && this.spec.outcomes.includes(notices[a.label].first));
    if (decision.length) {                           // 2. the outcome decision: wait for the job
      const job = this.current;
      if (!job) return { text: JSON.stringify({ blocked: `${this.spec.name} has no job to report an outcome for` }), usage: silent.usage };
      let outcome = job.poll();
      const limit = Date.now() + processTimeoutMs();
      while (outcome === null) {
        if (Date.now() > limit) { job.cancel(); outcome = TIMEOUT_OUTCOME; break; }
        await sleep(this.jobClass === MockJob ? 0 : PROCESS_POLL_MS);
        outcome = job.poll();
      }
      this.current = null;
      this.calls += 1;
      const chosen = decision.find((a) => notices[a.label].first === outcome);
      if (!chosen) {                                 // a timeout: the code's honest "not decided" branch
        this.outcome = TIMEOUT_OUTCOME;
        return { text: JSON.stringify({ blocked: `job ${job.jobId} did not finish within ${processTimeoutMs() / 1000} s` }), usage: silent.usage };
      }
      this.outcome = outcome; this.reported = job;
      return answer(chosen.to, chosen.label, `job ${job.jobId} reported ${outcome}`);
    }
    if (req) {                                       // 1. a request: submit the job, accept at once
      this.current = new this.jobClass(this.spec, req.label, req.payload, this.material);
      this.jobs.push(this.current);
      this.asker = req.from;
      const chosen = allowed.find((a) => a.to === req.from) || allowed[0];
      this.calls += 1;
      return answer(chosen.to, chosen.label, JSON.stringify({ job_id: this.current.jobId, process: this.spec.name,
        status: 'accepted', request: req.label }));
    }
    const chosen = allowed[0];                       // nothing pending: the only legal send, as data
    return answer(chosen.to, chosen.label, JSON.stringify({ process: this.spec.name, note: 'no request pending' }));
  }

  async close() { if (this.current) this.current.cancel(); }
}

// A role backend that plays the tool and process roles itself and hands every other role to
// the given backend. material: the case material per role (its brief, or its brief's material).
function withProgramRoles(backend, specs, material = {}, { bindings, projectDir } = {}) {
  const played = programPlayed(specs);
  if (!Object.keys(played).length) return backend;
  const chats = {};
  const connected = {};
  return {
    async preflight(session) {
      for (const spec of Object.values(played)) {
        if (spec.executor === 'local_process') {
          const argv = processCommands()[spec.command];
          if (!argv || !require('./roles').which(argv[0])) throw new (require('./connections').ConnectionError)(
            'CONNECTOR_NOT_INSTALLED', spec.name, spec.command,
            'The operator-approved local process executable is not available.',
            'Install its executable or correct STJP_PROCESS_COMMANDS before running the workflow.');
        }
        if (spec.executor === 'python' && !pythonEnabled()) throw new (require('./connections').ConnectionError)(
          'CONNECTOR_DISABLED', spec.name, spec.via, 'The Python executor is disabled.',
          'Ask the operator to enable STJP_TOOL_PYTHON=1, or explicitly select mock for a simulation.');
        if (['python', 'local_process'].includes(spec.executor)) {
          const confirmed = spec.executor === 'local_process' ? ['local_process'] : [];
          const missing = (spec.needs || []).filter((n) => !confirmed.includes(n));
          if (missing.length) throw new (require('./connections').ConnectionError)(
            'CAPABILITY_UNAVAILABLE', spec.name, spec.via,
            `The local executor did not confirm: ${missing.join(', ')}.`,
            'Use an operator connection that probes the required access. Executable availability alone does not prove account or resource access.');
        }
        if (spec.executor !== 'connection' || connected[spec.name]) continue;
        const connection = require('./connections').connect(spec, bindings, { projectDir });
        const report = await connection.preflight();
        connected[spec.name] = connection;
        if (session) session.log.push({ kind: 'connection_check', role: spec.name, via: spec.via,
          status: 'ready', resources: report.resources || [],
          ...(report.authentication ? { authentication: report.authentication } : {}) });
      }
      if (backend.preflight) await backend.preflight(session);
    },
    async open(role, system) {
      const spec = played[role];
      if (!spec) return backend.open(role, system);
      const text = typeof material[role] === 'string' ? material[role] : material[role] ? (material[role].material || '') : '';
      if (spec.executor === 'connection') {
        const connection = connected[role];
        if (!connection) throw new (require('./connections').ConnectionError)('PREFLIGHT_REQUIRED', role, spec.via,
          'This connection has not passed preflight.', 'Start this workflow through stjp run.');
        const text = (value) => (typeof value === 'string' ? value : JSON.stringify(value));
        chats[role] = spec.kind === 'process' && !connection.requestReply ? new ProcessChat(spec, '', linkedJob(connection))
          : new ToolChat(spec, '', async (s, label, payload) => text(await connection.execute(label, payload)));
      } else chats[role] = spec.kind === 'process' ? new ProcessChat(spec, text) : new ToolChat(spec, text);
      return chats[role];
    },
    async close() {
      await Promise.all(Object.values(chats).map((c) => c.close()));
      for (const c of Object.values(connected)) if (c.close) c.close();
      if (backend.close) await backend.close();
    },
    chats,
  };
}

module.exports = { EXECUTORS, EXECUTOR_FUNCTIONS, JOB_CLASSES, LocalJob, MockJob, PROCESS_EXECUTORS, ProcessChat, ROLE_KINDS, TIMEOUT_OUTCOME,
  ToolChat, checkProgramRoleSteps, parseRoleKinds, processCommands, programBrief, programPlayed, pythonEnabled, resolveRoleKinds, withProgramRoles };
