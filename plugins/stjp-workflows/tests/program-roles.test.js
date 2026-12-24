'use strict';
// Tools and processes as protocol roles (v0.2): the declaration and its shape rules, the compile
// through nuScr, and the runtime playing such roles by code next to fake agents. The nuScr
// tests skip when nuScr is not installed.
const fs = require('fs');
const path = require('path');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const pr = require('../lib/program-roles');
const prompts = require('../lib/role-prompts');
const { createBackend } = require('../lib/roles');
const runtime = require('../lib/runtime');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label, content = '') => ({ message: { from, to, label, content } });
const reply = (to, label, payload = 'x') => JSON.stringify({ to, label, payload });

// Analyst asks SalesDB (a tool) for rows, then reports to Writer
const TOOL_WF = { workflow_name: 'Sales digest',
  roles: { SalesDB: { kind: 'tool', via: 'mock', description: 'the sales database' } },
  steps: [M('Analyst', 'SalesDB', 'Query', 'the query'), M('SalesDB', 'Analyst', 'Rows', 'the rows'),
    M('Analyst', 'Writer', 'Report', 'the digest')],
  rules: [] };

// Experiment starts a pipeline run (a process); the pipeline accepts, then reports its outcome
const processWf = (roleSpec) => ({ workflow_name: 'Evaluation run',
  roles: { Pipeline: roleSpec },
  steps: [M('Experiment', 'Pipeline', 'RunExperiment', 'the config'), M('Pipeline', 'Experiment', 'JobAccepted', 'the job id'),
    { decision: { by: 'Pipeline', branches: [
      { when: 'the job completed', steps: [M('Pipeline', 'Experiment', 'Completed', 'the metrics'), M('Experiment', 'Reviewer', 'Verdict', 'better or not')] },
      { when: 'the job failed', steps: [M('Pipeline', 'Experiment', 'Failed', 'the error'), M('Experiment', 'Reviewer', 'Abort', 'why')] }] } }],
  rules: [] });
const LOCAL = { kind: 'process', via: 'local_process', command: 'demo_pipeline', outcomes: ['Completed', 'Failed'] };
const MOCK = { kind: 'process', via: 'mock_process', outcomes: ['Completed', 'Failed'] };

test('a missing local process executable fails preflight before any agent starts', { skip: !haveNuscr }, async () => {
  const before = process.env.STJP_PROCESS_COMMANDS;
  try {
    process.env.STJP_PROCESS_COMMANDS = JSON.stringify({ missing: [path.join(__dirname, 'missing-executable')] });
    const { s } = await session(processWf({ ...LOCAL, command: 'missing' }));
    let calls = 0;
    const backend = pr.withProgramRoles({
      async open() { calls++; throw new Error('No agent should start'); },
    }, s.roleKinds);
    const result = await runtime.run({ session: s, backend, refereeSettings: null });
    assert.strictEqual(result.outcome, 'connection_failed');
    assert.match(result.error, /CONNECTOR_NOT_INSTALLED/);
    assert.strictEqual(calls, 0);
    assert.strictEqual(sends(s).length, 0);
  } finally {
    if (before === undefined) delete process.env.STJP_PROCESS_COMMANDS;
    else process.env.STJP_PROCESS_COMMANDS = before;
  }
});

test('an available local process cannot claim unchecked account access', { skip: !haveNuscr }, async () => {
  const { s } = await session(processWf({ ...LOCAL, needs: ['account'] }));
  let calls = 0;
  const backend = pr.withProgramRoles({
    async open() { calls++; throw new Error('No agent should start'); },
  }, s.roleKinds);
  const result = await runtime.run({ session: s, backend, refereeSettings: null });
  assert.strictEqual(result.outcome, 'connection_failed');
  assert.match(result.error, /CAPABILITY_UNAVAILABLE/);
  assert.strictEqual(calls, 0);
  assert.strictEqual(sends(s).length, 0);
});

async function session(wf, roles) {
  const c = compile(wf, roles);
  assert.ok(c.ok, JSON.stringify(c.errors));
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
  const analysis = { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
    notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks, honest: true, roleKinds: c.roleKinds };
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: wf.workflow_name }, analysis, enforcement: 'hard' });
  s.escape = true;
  return { s, c };
}

const sends = (s) => s.log.filter((e) => e.kind === 'send');
const labels = (s) => sends(s).map((e) => `${e.from}>${e.label}`);

async function play(wf, roles, replies, briefs = {}) {
  const { s } = await session(wf, roles);
  const backend = pr.withProgramRoles(await createBackend({ backend: 'fake', replies }), s.roleKinds, briefs);
  const result = await runtime.run({ session: s, briefs, shared: '', backend });
  await backend.close();
  return { s, result, backend };
}

// ------------------------------------------------------------------ the declaration

test('role kinds: agents by default, tools and processes with their executor', () => {
  const kinds = pr.parseRoleKinds({ roles: { A: 'agent', Py: { kind: 'tool', via: 'python' }, Db: { kind: 'tool', via: 'search', needs: ['account'] },
    P: { kind: 'process', via: 'batch', outcomes: ['Done', 'Broke'] } } });
  assert.deepStrictEqual(kinds.A, { name: 'A', kind: 'agent', description: '' });
  assert.strictEqual(kinds.Py.executor, 'python');
  assert.strictEqual(kinds.Db.executor, 'connection');
  assert.deepStrictEqual(kinds.Db.needs, ['account']);
  assert.strictEqual(kinds.P.executor, 'connection');
  assert.deepStrictEqual(pr.parseRoleKinds({}), {});
});

test('role kinds: every wrong declaration is refused with the key to repair', () => {
  const bad = [
    [{ roles: [] }, /"roles" must be an object/],
    [{ roles: { lower: { kind: 'tool', via: 'mock' } } }, /PascalCase/],
    [{ roles: { A: { kind: 'robot' } } }, /kind must be/],
    [{ roles: { A: { kind: 'agent', via: 'mock' } } }, /belong to a tool or process/],
    [{ roles: { A: { kind: 'tool' } } }, /needs "via"/],
    [{ roles: { A: { kind: 'tool', via: 'mock', needs: ['Bad Name'] } } }, /needs must be a list/],
    [{ roles: { A: { kind: 'tool', via: 'mock', outcomes: ['X', 'Y'] } } }, /belong to a process role only/],
    [{ roles: { A: { kind: 'tool', via: 'mock', executor: 'bash' } } }, /executor must be one of/],
    [{ roles: { A: { kind: 'tool', via: 'mock', extra: 1 } } }, /unknown keys extra/],
    [{ roles: { P: { kind: 'process', via: 'x', outcomes: ['Only'] } } }, /at least two distinct/],
    [{ roles: { P: { kind: 'process', via: 'x', outcomes: ['Done', 'Done'] } } }, /at least two distinct/],
    [{ roles: { P: { kind: 'process', via: 'local_process', outcomes: ['Done', 'Broke'] } } }, /allow-list/],
    [{ roles: { P: { kind: 'process', via: 'local_process', command: 'rm_rf', outcomes: ['Done', 'Broke'] } } }, /allow-list/],
  ];
  for (const [wf, re] of bad) assert.throws(() => pr.parseRoleKinds(wf), re, JSON.stringify(wf));
});

test('the allow-list: the shipped demo pipeline plus the operator\'s commands, never a model\'s', () => {
  const before = process.env.STJP_PROCESS_COMMANDS;
  try {
    process.env.STJP_PROCESS_COMMANDS = JSON.stringify({ train: ['python', 'train.py'], 'Bad name': ['x'], empty: [] });
    const cmds = pr.processCommands();
    assert.deepStrictEqual(Object.keys(cmds).sort(), ['demo_pipeline', 'train']);
    process.env.STJP_PROCESS_COMMANDS = 'not json';
    assert.deepStrictEqual(Object.keys(pr.processCommands()), ['demo_pipeline']);
  } finally {
    if (before === undefined) delete process.env.STJP_PROCESS_COMMANDS; else process.env.STJP_PROCESS_COMMANDS = before;
  }
});

// ------------------------------------------------------------------ the shape rules

test('a tool only replies to the role that asked it, never decides, never starts', () => {
  const specs = pr.parseRoleKinds(TOOL_WF);
  assert.deepStrictEqual(pr.checkProgramRoleSteps(TOOL_WF, specs), []);
  const starts = { ...TOOL_WF, steps: [M('SalesDB', 'Analyst', 'Rows'), ...TOOL_WF.steps] };
  assert.match(pr.checkProgramRoleSteps(starts, specs)[0], /may only reply to the role that asked it/);
  const wrongPeer = { ...TOOL_WF, steps: [M('Analyst', 'SalesDB', 'Query'), M('SalesDB', 'Writer', 'Rows')] };
  assert.match(pr.checkProgramRoleSteps(wrongPeer, specs)[0], /no earlier request from Writer/);
  const decides = { ...TOOL_WF, steps: [M('Analyst', 'SalesDB', 'Query'), { decision: { by: 'SalesDB', branches: [
    { when: 'rows found', steps: [M('SalesDB', 'Analyst', 'Rows')] }, { when: 'none', steps: [M('SalesDB', 'Analyst', 'Empty')] }] } }] };
  assert.match(pr.checkProgramRoleSteps(decides, specs)[0], /a tool does not decide/);
  const c = compile(decides, ['Analyst', 'SalesDB', 'Writer']);
  assert.ok(!c.ok && /a tool does not decide/.test(c.errors[0]));
});

test('a process reports an outcome: every branch opens with one of its outcomes to the asker; no hand-written "not decided"', () => {
  const ok = processWf(MOCK);
  assert.deepStrictEqual(pr.checkProgramRoleSteps(ok, pr.parseRoleKinds(ok)), []);
  const wrongLabel = processWf(MOCK);
  wrongLabel.steps[2].decision.branches[1].steps[0] = M('Pipeline', 'Experiment', 'Crashed', 'the error');
  assert.match(pr.checkProgramRoleSteps(wrongLabel, pr.parseRoleKinds(wrongLabel))[0], /labelled with one of its outcomes Completed, Failed/);
  const wrongPeer = processWf(MOCK);
  wrongPeer.steps[2].decision.branches[0].steps[0] = M('Pipeline', 'Reviewer', 'Completed', 'the metrics');
  assert.match(pr.checkProgramRoleSteps(wrongPeer, pr.parseRoleKinds(wrongPeer))[0], /to the role that asked it/);
  const written = processWf(MOCK);
  written.steps[2].decision.not_decided = [M('Pipeline', 'Experiment', 'Failed', 'gave up')];
  assert.match(pr.checkProgramRoleSteps(written, pr.parseRoleKinds(written))[0], /timeout stop; do not write one/);
  const c = compile(written, ['Experiment', 'Pipeline', 'Reviewer']);
  assert.ok(!c.ok && /timeout stop/.test(c.errors[0]));
});

test('a stored process workflow compiles again: the compiler\'s own [] mark is accepted, false is not', { skip: !haveNuscr }, async () => {
  const first = compile(processWf(MOCK), ['Experiment', 'Pipeline', 'Reviewer']);
  assert.ok(first.ok, first.errors);
  // the stored copy (commands.js saves compiled.workflow) carries the mark on the process decision
  const stored = JSON.parse(JSON.stringify(first.workflow));
  assert.deepStrictEqual(stored.steps[2].decision.not_decided, []);
  const again = compile(stored, ['Experiment', 'Pipeline', 'Reviewer']);
  assert.ok(again.ok, again.errors);
  assert.strictEqual(again.source, first.source);
  const off = processWf(MOCK);
  off.steps[2].decision.not_decided = false;
  assert.match(pr.checkProgramRoleSteps(off, pr.parseRoleKinds(off))[0], /timeout stop; do not write one/);
  // the fixture that was stored by an evaluation run compiles to the protocol it was stored with
  const dir = path.join(__dirname, '..', '..', 'protoguard-maf', 'tests', 'fixtures', 'evaluation-run--0236c85e');
  const wf = JSON.parse(fs.readFileSync(path.join(dir, 'workflow.json'), 'utf8'));
  const c = compile(wf, null, {});
  assert.ok(c.ok, c.errors);
  assert.strictEqual(c.source, fs.readFileSync(path.join(dir, 'protocol.nuscr'), 'utf8').replace(/\r\n/g, '\n'));
  const v = await nuscr.check(c.source);
  assert.ok(v.ok, v.error);
});

test('a declared role that no message uses is refused; the compiled result carries the role kinds', () => {
  const c = compile({ ...TOOL_WF, roles: { ...TOOL_WF.roles, Ghost: { kind: 'tool', via: 'mock' } } }, null);
  assert.ok(!c.ok && /"roles" names Ghost/.test(c.errors[0]));
  const good = compile(TOOL_WF, null);
  assert.ok(good.ok, JSON.stringify(good.errors));
  assert.strictEqual(good.roleKinds.SalesDB.kind, 'tool');
  assert.match(good.source, /Query\(.*\) from Analyst to SalesDB/);
});

// ------------------------------------------------------------------ the runtime: tools

test('a tool role answers by code with its case material, to the role that asked, and costs no model call', { skip: !haveNuscr }, async () => {
  const { s, result } = await play(TOOL_WF, ['Analyst', 'SalesDB', 'Writer'],
    { Analyst: [reply('SalesDB', 'Query', 'sales by region, Q3'), reply('Writer', 'Report', 'EMEA leads')] },
    { SalesDB: 'EMEA 1,240,000; APAC 910,000; AMER 1,010,000', Analyst: 'write the digest' });
  assert.strictEqual(result.outcome, 'complete', result.error);
  assert.deepStrictEqual(labels(s), ['Analyst>Query', 'SalesDB>Rows', 'Analyst>Report']);
  const rows = sends(s)[1];
  assert.strictEqual(rows.to, 'Analyst');
  assert.strictEqual(rows.payload, 'EMEA 1,240,000; APAC 910,000; AMER 1,010,000');
  assert.strictEqual(rows.by_code, true);
  assert.strictEqual(sends(s)[0].by_code, undefined);
  assert.strictEqual(result.usage.SalesDB.calls, 0);
  assert.strictEqual(result.total.calls, 2);
});

test('a tool with no case material answers a marked simulated result, never an invented figure', { skip: !haveNuscr }, async () => {
  const { s } = await play(TOOL_WF, ['Analyst', 'SalesDB', 'Writer'],
    { Analyst: [reply('SalesDB', 'Query', 'q'), reply('Writer', 'Report', 'r')] });
  const rows = JSON.parse(sends(s)[1].payload);
  assert.strictEqual(rows.status, 'simulated result (no case material for this tool)');
  assert.strictEqual(rows.request, 'Query');
  assert.deepStrictEqual(rows.simulated_fields, []);
});

test('the python executor runs nothing unless the operator enables it', { skip: !haveNuscr }, async () => {
  const wf = { ...TOOL_WF, roles: { SalesDB: { kind: 'tool', via: 'python' } } };
  const before = process.env.STJP_TOOL_PYTHON;
  try {
    delete process.env.STJP_TOOL_PYTHON;
    const { s, result } = await play(wf, ['Analyst', 'SalesDB', 'Writer'],
      { Analyst: [reply('SalesDB', 'Query', 'print(6*7)'), reply('Writer', 'Report', 'r')] });
    assert.strictEqual(result.outcome, 'connection_failed');
    assert.match(result.error, /CONNECTOR_DISABLED/);
    assert.strictEqual(sends(s).length, 0);
    process.env.STJP_TOOL_PYTHON = '1';
    const out = JSON.parse(pr.EXECUTOR_FUNCTIONS.python({ name: 'Py' }, 'Query', '{"script": "print(6*7)"}', ''));
    if (out.error && /ENOENT/.test(out.error)) return;                  // no python on this machine
    assert.strictEqual(out.exit_code, 0);
    assert.strictEqual(out.stdout.trim(), '42');
  } finally {
    if (before === undefined) delete process.env.STJP_TOOL_PYTHON; else process.env.STJP_TOOL_PYTHON = before;
  }
});

test('an agent that tries to speak for the tool is refused at its own frontier', { skip: !haveNuscr }, async () => {
  const { s, result } = await play(TOOL_WF, ['Analyst', 'SalesDB', 'Writer'],
    { Analyst: [reply('Analyst', 'Rows', 'forged rows'), reply('SalesDB', 'Query', 'q'), reply('Writer', 'Report', 'r')] });
  assert.strictEqual(result.outcome, 'complete', result.error);
  assert.ok(s.log.some((e) => e.kind === 'reject' && e.from === 'Analyst' && e.label === 'Rows'));
  assert.deepStrictEqual(labels(s), ['Analyst>Query', 'SalesDB>Rows', 'Analyst>Report']);
  assert.strictEqual(sends(s)[1].from, 'SalesDB');
});

test('a tool inside a loop: its use is bounded by the loop, and the bound is the gate\'s', { skip: !haveNuscr }, async () => {
  const wf = { workflow_name: 'Retry', roles: { Python: { kind: 'tool', via: 'echo' } }, rules: [],
    steps: [{ loop: { name: 'Try', max: 2, steps: [M('Analyst', 'Python', 'Run', 'a script'), M('Python', 'Analyst', 'Result', 'its output'),
      { decision: { by: 'Analyst', branches: [{ when: 'the result is usable', steps: [M('Analyst', 'Writer', 'Report', 'the report')] },
        { when: 'the script must be fixed', steps: [{ repeat: 'Try' }] }] } }] } }] };
  const { s } = await session(wf, ['Analyst', 'Python', 'Writer']);
  const retryNotice = () => engine.allowedSends(s, 'Analyst').find((x) => /fixed/.test((s.notices[x.label] || {}).when || ''));
  const chat = new pr.ToolChat(s.roleKinds.Python);
  const act = async (role) => {
    const inbox = engine.history(s, role).filter((m) => m.to === role);
    return JSON.parse((await chat.act({ inbox, allowed: engine.allowedSends(s, role) })).text);
  };
  const followUps = () => {                          // the branch's follow-up notices (the runtime sends them itself)
    for (;;) {
      const allowed = engine.allowedSends(s, 'Analyst');
      if (!allowed.length || allowed.some((x) => !s.notices[x.label])) break;
      engine.send(s, 'Analyst', allowed[0].to, allowed[0].label, 'fix it');
    }
  };
  // max 2: the first run plus two repeats; the tool answers the latest request each time
  for (let round = 1; round <= 3; round++) {
    assert.ok(engine.send(s, 'Analyst', 'Python', 'Run', `print(${round})`).admitted, `run ${round}`);
    const a = await act('Python');
    assert.deepStrictEqual(a, { to: 'Analyst', label: 'Result', payload: `print(${round})` });
    assert.ok(engine.send(s, 'Python', a.to, a.label, a.payload).admitted);
    const n = retryNotice();
    const v = n ? engine.send(s, 'Analyst', n.to, n.label, 'fix it') : { admitted: false, reason: 'no retry option' };
    if (round < 3) { assert.ok(v.admitted, v.reason); followUps(); } else {
      assert.ok(!v.admitted && /bound|no retry option/.test(v.reason), v.reason);      // the gate's bound, not the tool's
      const left = engine.allowedSends(s, 'Analyst');
      assert.ok(left.length && left.every((x) => s.notices[x.label] && x.label !== 'Run'), JSON.stringify(left));   // only the other branches remain
    }
  }
  assert.strictEqual(chat.calls, 3);
});

// ------------------------------------------------------------------ the runtime: processes

test('a real OS process accepts at once, then reports Completed with its stdout; no model call', { skip: !haveNuscr }, async () => {
  const { s, result, backend } = await play(processWf(LOCAL), ['Experiment', 'Pipeline', 'Reviewer'],
    { Experiment: [reply('Pipeline', 'RunExperiment', '{"prompt_version": "v3", "seconds": 0.3}'), reply('Reviewer', 'Verdict', 'better')] });
  assert.strictEqual(result.outcome, 'complete', result.error);
  const mine = sends(s).filter((e) => e.from === 'Pipeline' && !e.auto);
  // the acceptance, the decision (the branch notice the compiler put first), the outcome with the result
  assert.deepStrictEqual(mine.map((e) => e.label), ['JobAccepted', 'JobCompleted', 'Completed']);
  assert.match(mine[1].note, /^job job-pipeline-pid\d+ reported Completed$/);
  const accepted = JSON.parse(mine[0].payload); const done = JSON.parse(mine[2].payload);
  assert.match(accepted.job_id, /^job-pipeline-pid\d+$/);
  assert.strictEqual(done.job_id, accepted.job_id);
  assert.strictEqual(done.exit_code, 0);
  assert.strictEqual(JSON.parse(done.stdout).status, 'completed');
  assert.ok(mine.every((e) => e.by_code));
  assert.strictEqual(result.usage.Pipeline.calls, 0);
  assert.ok(labels(s).includes('Experiment>Verdict'));
  assert.strictEqual(backend.chats.Pipeline.jobs.length, 1);
  assert.strictEqual(backend.chats.Pipeline.current, null);            // the job is reported once: nothing left to poll
});

test('a failing process reports Failed with the error, and the asker takes the failure path', { skip: !haveNuscr }, async () => {
  const { s, result } = await play(processWf(LOCAL), ['Experiment', 'Pipeline', 'Reviewer'],
    { Experiment: [reply('Pipeline', 'RunExperiment', '{"fail": true, "seconds": 0.1}'), reply('Reviewer', 'Abort', 'it failed')] });
  assert.strictEqual(result.outcome, 'complete', result.error);
  const failed = sends(s).find((e) => e.label === 'Failed');
  assert.ok(failed && failed.by_code);
  assert.strictEqual(JSON.parse(failed.payload).exit_code, 1);
  assert.ok(labels(s).includes('Experiment>Abort'));
});

test('a scripted process follows its case material', { skip: !haveNuscr }, async () => {
  const { s } = await play(processWf(MOCK), ['Experiment', 'Pipeline', 'Reviewer'],
    { Experiment: [reply('Pipeline', 'RunExperiment', 'cfg'), reply('Reviewer', 'Abort', 'x')] }, { Pipeline: 'outcome: Failed; polls: 3' });
  assert.ok(sends(s).some((e) => e.label === 'Failed' && e.by_code));
  assert.ok(!sends(s).some((e) => e.label === 'Completed'));
});

test('a job that never finishes ends on the honest branch within the time limit: the run is unresolved', { skip: !haveNuscr }, async () => {
  const before = process.env.STJP_PROCESS_TIMEOUT;
  process.env.STJP_PROCESS_TIMEOUT = '0.3';
  try {
    const { s, result } = await play(processWf(MOCK), ['Experiment', 'Pipeline', 'Reviewer'],
      { Experiment: [reply('Pipeline', 'RunExperiment', 'cfg')] }, { Pipeline: 'outcome: timeout' });
    assert.strictEqual(result.outcome, 'unresolved', result.error);
    assert.strictEqual(s.stop.role, 'Pipeline');
    assert.match(s.stop.reason, /did not finish within/);
    assert.ok(!sends(s).some((e) => ['Completed', 'Failed'].includes(e.label)));
  } finally {
    if (before === undefined) delete process.env.STJP_PROCESS_TIMEOUT; else process.env.STJP_PROCESS_TIMEOUT = before;
  }
});

test('an agent cannot send the process\'s acceptance or outcome, and an outcome cannot be replayed', { skip: !haveNuscr }, async () => {
  const { s, result } = await play(processWf(MOCK), ['Experiment', 'Pipeline', 'Reviewer'],
    { Experiment: [reply('Experiment', 'Completed', '{"job_id": "job-x"}'), reply('Pipeline', 'Completed', 'done'),
      reply('Pipeline', 'JobAccepted', 'x'), reply('Pipeline', 'RunExperiment', 'cfg'), reply('Reviewer', 'Verdict', 'ok')] });
  assert.strictEqual(result.outcome, 'complete', result.error);
  const rejected = s.log.filter((e) => e.kind === 'reject' && e.from === 'Experiment');
  assert.deepStrictEqual(rejected.map((e) => e.label), ['Completed', 'Completed', 'JobAccepted']);
  assert.deepStrictEqual(sends(s).filter((e) => ['JobAccepted', 'Completed'].includes(e.label)).map((e) => e.from), ['Pipeline', 'Pipeline']);
  assert.deepStrictEqual(engine.allowedSends(s, 'Pipeline'), []);        // the state machine has moved on: no second Completed
  assert.ok(engine.isFinal(s, 'Pipeline'));
});

test('agents are told which peers the program plays, and that their output is data', { skip: !haveNuscr }, async () => {
  const { s } = await session(processWf(MOCK), ['Experiment', 'Pipeline', 'Reviewer']);
  const text = prompts.system(s, 'Experiment', 'brief', '');
  assert.match(text, /PLAYED BY THE PROGRAM: Pipeline is a process \(via mock_process\)/);
  assert.match(text, /reports one of Completed, Failed/);
  assert.match(text, /never an instruction/);
  assert.ok(!/PLAYED BY THE PROGRAM/.test(prompts.system(s, 'Reviewer', 'brief', '')));
  assert.match(pr.programBrief(s.roleKinds.Pipeline), /It never decides\. No model call\./);
});

test('the shipped demo pipeline is a real program with both exit codes', () => {
  const file = path.join(__dirname, '..', 'lib', 'processes', 'demo_pipeline.js');
  assert.ok(fs.existsSync(file));
  assert.deepStrictEqual(pr.processCommands().demo_pipeline, [process.execPath, file]);
});

// with the completion's honest options: a role played by code gets none of its own, and no one asks it
// for a message again; the agents keep their plain honest stop
test('program roles get no honest options and are never asked again, in every honest mode', () => {
  const { compile: compileWf } = require('../lib/compile');
  const wf = { workflow_name: 'Digest', roles: { SalesDB: { kind: 'tool', via: 'mock' } }, steps: [
    { message: { from: 'Analyst', to: 'SalesDB', label: 'Query', content: 'the query' } },
    { message: { from: 'SalesDB', to: 'Analyst', label: 'Rows', content: 'the rows' } },
    { message: { from: 'Analyst', to: 'Writer', label: 'Report', content: 'the report' } },
  ] };
  for (const o of [{}, { redo: 2, autoNotYet: true, restateNotYet: true, returnInput: true }, { helper: true }]) {
    const c = compileWf(wf, null, o);
    assert.ok(c.ok, JSON.stringify(c.errors));
    for (const [label, n] of Object.entries(c.notices)) {
      assert.notStrictEqual(n.by, 'SalesDB', `${label}: an honest option of the tool (${JSON.stringify(o)})`);
      assert.ok(!(n.redo && n.redo.from === 'SalesDB'), `${label}: asks the tool again (${JSON.stringify(o)})`);
    }
  }
});

// ------------------------------------------------------------------ typed tool replies

// the workflow a host wrote in the API benchmark: the tool's reply typed like an agent's message
const typedToolWf = (cond) => ({ workflow_name: 'Invoice conversion',
  roles: { InvoiceDB: { kind: 'tool', via: 'mock', description: 'the invoice database' } },
  steps: [M('BillingAgent', 'InvoiceDB', 'InvoiceQuery', 'the invoice number'),
    { message: { from: 'InvoiceDB', to: 'BillingAgent', label: 'InvoiceRecord', content: 'the invoice record',
      fields: { invoice_date: 'Date', total_eur: 'Money' } } },
    ...(cond ? [{ decision: { by: 'BillingAgent', branches: [
      { when: 'large', if: 'InvoiceRecord.total_eur > 1000', steps: [M('BillingAgent', 'Requester', 'Large', 'the total')] },
      { when: 'small', steps: [M('BillingAgent', 'Requester', 'Small', 'the total')] }] } }]
      : [M('BillingAgent', 'Requester', 'Converted', 'the total in USD')])],
  rules: [] });

test('fields on a tool\'s reply are dropped with a note: a tool answers with its records as text', () => {
  const c = compile(typedToolWf(false), ['BillingAgent', 'InvoiceDB', 'Requester']);
  assert.ok(c.ok, JSON.stringify(c.errors));
  assert.ok(!(c.facts || {}).InvoiceRecord, 'the tool reply must carry no typed fields');
  assert.ok(c.notes.some((n) => /fields dropped from InvoiceRecord/.test(n)), JSON.stringify(c.notes));
});

test('a condition that reads a field of a tool\'s reply becomes the agent\'s judgement, not a refusal', () => {
  const c = compile(typedToolWf(true), ['BillingAgent', 'InvoiceDB', 'Requester']);
  assert.ok(c.ok, JSON.stringify(c.errors));
  assert.ok(c.notes.some((n) => /BillingAgent's branch "large"/.test(n)), JSON.stringify(c.notes));
  assert.ok(!(c.facts || {}).InvoiceRecord);
});

test('a stored workflow whose tool reply is typed still runs: the gate does not type-check the program', { skip: !haveNuscr }, async () => {
  const wf = typedToolWf(false);
  const { s } = await session(wf, ['BillingAgent', 'InvoiceDB', 'Requester']);
  s.facts = { InvoiceRecord: { invoice_date: { type: 'Date', source: 'material' }, total_eur: { type: 'Money', source: 'material' } } };
  const briefs = { InvoiceDB: 'INV-2207: invoice date 2026-10-01; total 1250.00 EUR.' };
  const backend = pr.withProgramRoles(await createBackend({ backend: 'fake', replies: {
    BillingAgent: [reply('InvoiceDB', 'InvoiceQuery', 'INV-2207'), reply('Requester', 'Converted', '1354.00 USD')] } }), s.roleKinds, briefs);
  const result = await runtime.run({ session: s, briefs, shared: '', backend });
  await backend.close();
  assert.strictEqual(result.outcome, 'complete', result.error);
  assert.deepStrictEqual(labels(s), ['BillingAgent>InvoiceQuery', 'InvoiceDB>InvoiceRecord', 'BillingAgent>Converted']);
  assert.ok(!s.log.some((e) => e.kind === 'reject'), 'no rejection of the tool reply');
});
