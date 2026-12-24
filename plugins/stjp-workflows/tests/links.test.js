'use strict';
// Links (v0.2): a tool or process role linked to an MCP tool, a script or a function the project already has.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');
const connections = require('../lib/connections');
const commands = require('../lib/commands');
const pr = require('../lib/program-roles');
const runtime = require('../lib/runtime');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { compile } = require('../lib/compile');

const FIX = path.join(__dirname, 'fixtures', 'links');
const SERVER = [process.execPath, path.join(FIX, 'mcp_server.js')];
const tool = { name: 'Stock', kind: 'tool', via: 'stock', executor: 'connection', needs: [] };
const haveNuscr = fs.existsSync(nuscr.livePath());
const python = require('../lib/roles').which(process.env.STJP_PYTHON || (process.platform === 'win32' ? 'python' : 'python3'));

// runs body with the project folder set to dir (links and declared servers are read from it)
async function inProject(dir, body) {
  const before = { p: process.env.STJP_PROJECT_DIR, c: process.env.STJP_CONNECTIONS_FILE };
  process.env.STJP_PROJECT_DIR = dir; delete process.env.STJP_CONNECTIONS_FILE;
  try { return await body(); } finally {
    for (const [k, v] of [['STJP_PROJECT_DIR', before.p], ['STJP_CONNECTIONS_FILE', before.c]]) { if (v === undefined) delete process.env[k]; else process.env[k] = v; }
  }
}
const linked = async (binding, spec = tool) => { const c = connections.connect(spec, { [spec.via]: binding }); await c.preflight(); return c; };

test('an MCP tool is called with the request as its arguments, and only the linked tool', async () => {
  const c = await linked({ type: 'mcp', command: SERVER, tool: 'lookup' });
  try {
    assert.deepEqual(await c.execute('Check', '{"item":"bolt"}'), { tool: 'lookup', result: { item: 'bolt', in_stock: 12 } });
    // plain text goes into the tool's only input field
    assert.deepEqual(await c.execute('Check', 'nut'), { tool: 'lookup', result: { item: 'nut', in_stock: 0 } });
  } finally { c.close(); }
});

test('request labels can be linked to different tools of one server', async () => {
  const c = await linked({ type: 'mcp', command: SERVER, tools: { Check: 'lookup', Sum: 'add' } });
  try {
    assert.deepEqual((await c.execute('Sum', '{"a":2,"b":3}')).result, { sum: 5 });
    const other = await c.run('Delete', '{}');
    assert.equal(other.failed, true);
    assert.match(other.result.error, /No tool is linked for the request Delete/);
  } finally { c.close(); }
});

test('preflight refuses a tool the server does not offer and says what it offers', async () => {
  const c = connections.connect(tool, { stock: { type: 'mcp', command: SERVER, tool: 'drop_everything' } });
  await assert.rejects(c.preflight(), /RESOURCE_NOT_VISIBLE.*does not offer: drop_everything.*offers: lookup, add/);
  assert.throws(() => connections.connect(tool, { stock: { type: 'mcp', command: SERVER } }), /needs "tool"/);
  await assert.rejects(connections.connect(tool, { stock: { type: 'mcp', command: ['no-such-mcp-server-exe'], tool: 'x' } }).preflight(), /CONNECTOR_NOT_INSTALLED/);
});

test('a tool error is data for the asker; a refused permission stops the run', async () => {
  const c = await linked({ type: 'mcp', command: SERVER, tools: { A: 'broken', B: 'locked', C: 'add' } });
  try {
    assert.deepEqual(await c.run('A', '{}'), { failed: true, result: { tool: 'broken', error: 'the warehouse is closed' } });
    await assert.rejects(c.run('B', '{}'), /ACCESS_DENIED/);
    const bad = await c.run('C', 'not an object');
    assert.match(bad.result.error, /JSON object with the tool's input fields: a, b/);
  } finally { c.close(); }
});

test('a server the project already declares is linked by its name', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-link-'));
  fs.writeFileSync(path.join(dir, '.mcp.json'), JSON.stringify({ mcpServers: { stock: { command: SERVER[0], args: [SERVER[1]] } } }));
  fs.mkdirSync(path.join(dir, '.vscode'));
  fs.writeFileSync(path.join(dir, '.vscode', 'mcp.json'), JSON.stringify({ servers: { other: { type: 'stdio', command: SERVER[0], args: [SERVER[1]] } } }));
  await inProject(dir, async () => {
    for (const server of ['stock', 'other']) {
      const c = await linked({ type: 'mcp', server, tool: 'lookup' });
      try { assert.equal((await c.execute('Check', 'bolt')).result.in_stock, 12); } finally { c.close(); }
    }
    assert.throws(() => connections.connect(tool, { stock: { type: 'mcp', server: 'absent', tool: 'lookup' } }), /No MCP server named "absent"/);
  });
});

test('a remote MCP server is reached over HTTP; its token comes from the environment', async () => {
  const child = spawn(SERVER[0], [SERVER[1], '--http'], { stdio: ['ignore', 'pipe', 'inherit'] });
  try {
    const port = await new Promise((resolve) => child.stdout.once('data', (d) => resolve(String(d).trim())));
    const binding = { type: 'mcp', url: `http://127.0.0.1:${port}/mcp`, tool: 'add', headers: { Authorization: 'Bearer ${STJP_TEST_MCP_TOKEN}' } };
    delete process.env.STJP_TEST_MCP_TOKEN;
    await assert.rejects(connections.connect(tool, { stock: binding }).preflight(), /AUTHENTICATION_REQUIRED.*STJP_TEST_MCP_TOKEN is not set/);
    process.env.STJP_TEST_MCP_TOKEN = 'wrong';
    await assert.rejects(connections.connect(tool, { stock: binding }).preflight(), /AUTHENTICATION_REQUIRED.*HTTP 401/);
    process.env.STJP_TEST_MCP_TOKEN = 'test-token';
    const c = await linked(binding);
    assert.deepEqual((await c.execute('Sum', '{"a":1,"b":1}')).result, { sum: 2 });
  } finally { delete process.env.STJP_TEST_MCP_TOKEN; child.kill(); }
});

test('an existing script is linked as it is: request on stdin, reply from stdout', { skip: !python }, async () => {
  await inProject(FIX, async () => {
    const c = await linked({ type: 'script', path: 'pricing.py' });
    assert.equal(await c.execute('Ask', 'hello'), 'script saw: hello');
    const failed = await c.run('Ask', 'please fail');
    assert.equal(failed.failed, true);
    assert.match(failed.result.error, /failed on purpose/);
    await assert.rejects(connections.connect(tool, { stock: { type: 'script', path: 'absent.py' } }).preflight(), /RESOURCE_NOT_VISIBLE.*absent\.py/);
  });
});

test('an existing Python function is linked by file and name', { skip: !python }, async () => {
  await inProject(FIX, async () => {
    const c = await linked({ type: 'function', path: 'pricing.py', function: 'quote' });
    // a JSON object that fits the parameters is passed as keyword arguments; the function's own print is not the reply
    assert.deepEqual(await c.execute('Quote', '{"weight":3,"service":"express"}'), { price: 15, service: 'express' });
    const text = await linked({ type: 'function', path: 'pricing.py', function: 'shout' });
    assert.equal(await text.execute('Say', 'hello'), 'HELLO');
    const failed = await c.run('Quote', '{"weight":3,"service":"teleport"}');
    assert.equal(failed.failed, true);
    assert.match(failed.result.error, /KeyError/);
    await assert.rejects(connections.connect(tool, { stock: { type: 'function', path: 'pricing.py', function: 'absent' } }).preflight(),
      /has no function "absent".*deploy, quote, shout/);
  });
});

test('an existing JavaScript function is linked by file and name', async () => {
  await inProject(FIX, async () => {
    const c = await linked({ type: 'function', path: 'helpers.js', function: 'total' });
    assert.deepEqual(await c.execute('Sum', '[1,2,3]'), { total: 6 });
    await assert.rejects(connections.connect(tool, { stock: { type: 'function', path: 'helpers.js', function: 'absent' } }).preflight(), /exported: total/);
  });
});

test('a process cannot be linked to a type that does not report failure', () => {
  const p = { name: 'Pipeline', kind: 'process', via: 'pipeline', executor: 'connection', needs: [], outcomes: ['Completed', 'Failed'] };
  assert.throws(() => connections.connect(p, { pipeline: { type: 'command', command: ['x'], preflight: ['x'] } }), /UNSUPPORTED_PROCESS_CONNECTION.*mcp, script, function/);
});

test('stjp link shows what a server offers, then writes a checked link', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-link-'));
  fs.writeFileSync(path.join(dir, '.mcp.json'), JSON.stringify({ mcpServers: { stock: { command: SERVER[0], args: [SERVER[1]] } } }));
  fs.copyFileSync(path.join(FIX, 'helpers.js'), path.join(dir, 'helpers.js'));
  await inProject(dir, async () => {
    const file = path.join(dir, '.stjp', 'connections.json');
    const ask = await commands.link({ _: ['stock_lookup'], mcp: 'stock' });
    assert.equal(ask.code, 1);
    assert.match(ask.lines.join('\n'), /offers these tools: lookup, add, broken, locked/);
    assert.ok(!fs.existsSync(file));
    const done = await commands.link({ _: ['stock_lookup'], mcp: 'stock', tool: 'lookup' });
    assert.equal(done.code, 0, done.lines.join('\n'));
    assert.match(done.lines[0], /LINKED stock_lookup: mcp stock:lookup/);
    assert.equal((await commands.link({ _: ['sum'], function: 'helpers.js:total' })).code, 0);
    assert.equal((await commands.link({ _: ['bad'], function: 'helpers.js:absent' })).code, 1);
    assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), {
      stock_lookup: { type: 'mcp', server: 'stock', tool: 'lookup' }, sum: { type: 'function', path: 'helpers.js', function: 'total' } });
    const list = (await commands.link({ _: [] })).lines.join('\n');
    assert.match(list, /stock_lookup: mcp stock lookup/);
    assert.match(list, /stock: .*mcp_server\.js {2}\(\.mcp\.json\)/);
  });
});

// ---------------------------------------------------------------- whole runs, under the gate

const M = (from, to, label) => ({ message: { from, to, label } });
async function sessionOf(wf) {
  const compiled = compile(wf);
  assert.ok(compiled.ok, String(compiled.errors));
  const checked = await nuscr.check(compiled.source);
  assert.ok(checked.ok, checked.error);
  return engine.newSession({ id: `link-${Date.now()}`, workflow: { id: 'test', task: 'test' }, enforcement: 'hard',
    analysis: { ...checked, roleKinds: compiled.roleKinds, bounds: compiled.bounds, notices: compiled.notices, relays: compiled.relays, stopMarks: compiled.stopMarks } });
}
// agents that send the first thing they may, with a fixed payload per label
const agents = (payloads) => ({ async open() {
  return { async act({ allowed }) { const a = allowed[0]; return { text: JSON.stringify({ to: a.to, label: a.label, payload: payloads[a.label] || 'ok' }), usage: { calls: 1 } }; },
    async close() {} };
} });
const sends = (s) => s.log.filter((e) => e.kind === 'send');

test('a run uses a linked MCP tool at its place in the protocol, with no model call for the tool', { skip: !haveNuscr }, async () => {
  const session = await sessionOf({ workflow_name: 'Stock answer', roles: { Stock: { kind: 'tool', via: 'stock' } },
    steps: [M('Clerk', 'Stock', 'Check'), M('Stock', 'Clerk', 'Level'), M('Clerk', 'Customer', 'Answer')], rules: [] });
  const backend = pr.withProgramRoles(agents({ Check: '{"item":"bolt"}' }), session.roleKinds, {},
    { bindings: { stock: { type: 'mcp', command: SERVER, tool: 'lookup' } } });
  const result = await runtime.run({ session, backend, refereeSettings: null });
  await backend.close();
  assert.equal(result.outcome, 'complete', JSON.stringify(result.failure || result.error));
  assert.deepEqual(sends(session).map((e) => e.label), ['Check', 'Level', 'Answer']);
  const level = sends(session)[1];
  assert.deepEqual(JSON.parse(level.payload), { tool: 'lookup', result: { item: 'bolt', in_stock: 12 } });
  assert.ok(session.log.some((e) => e.kind === 'connection_check' && e.role === 'Stock' && e.resources[0] === 'stock:lookup'));
});

const pipelineWf = { workflow_name: 'Release', roles: { Pipeline: { kind: 'process', via: 'pipeline', outcomes: ['Completed', 'Failed'] } },
  steps: [M('Engineer', 'Pipeline', 'Deploy'), M('Pipeline', 'Engineer', 'Accepted'),
    { decision: { by: 'Pipeline', branches: [
      { when: 'the deployment completed', steps: [M('Pipeline', 'Engineer', 'Completed'), M('Engineer', 'Lead', 'Released')] },
      { when: 'the deployment failed', steps: [M('Pipeline', 'Engineer', 'Failed'), M('Engineer', 'Lead', 'RolledBack')] }] } }], rules: [] };

for (const [payload, outcome, last] of [['{"version":"1.2"}', 'Completed', 'Released'], ['{"fail":true}', 'Failed', 'RolledBack'],
  ['{"outcome":"Failed"}', 'Failed', 'RolledBack']]) {
  test(`a process linked to an existing function reports ${outcome} for ${payload}`, { skip: !haveNuscr || !python }, async () => {
    await inProject(FIX, async () => {
      const session = await sessionOf(pipelineWf);
      const backend = pr.withProgramRoles(agents({ Deploy: payload }), session.roleKinds, {},
        { bindings: { pipeline: { type: 'function', path: 'pricing.py', function: 'deploy' } } });
      const result = await runtime.run({ session, backend, refereeSettings: null });
      await backend.close();
      assert.equal(result.outcome, 'complete', JSON.stringify(result.failure || result.error));
      const labels = sends(session).map((e) => e.label);
      assert.ok(labels.includes(outcome) && labels.at(-1) === last, labels.join(' '));
    });
  });
}
