'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const pr = require('../lib/program-roles');
const fs = require('fs');
const path = require('path');
const connections = require('../lib/connections');
const databricks = require('../lib/connectors/databricks');
const runtime = require('../lib/runtime');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const { compile } = require('../lib/compile');
const spec = { name: 'Database', kind: 'tool', via: 'database', executor: 'connection', needs: ['read'] };
const binding = { type: 'databricks', host: 'https://test.azuredatabricks.net', profile: 'test',
  warehouse_id: 'abcdef', tables: ['hive_metastore.example.first', 'hive_metastore.example.second'],
  profile_columns: { 'hive_metastore.example.first': ['amount'] } };
const jsonCommand = (value) => [process.execPath, '-e', `process.stdout.write(${JSON.stringify(JSON.stringify(value))})`];

test('a real named tool never silently selects the mock executor', () => {
  const spec = pr.parseRoleKinds({ roles: { Database: { kind: 'tool', via: 'databricks' } } }).Database;
  assert.equal(spec.executor, 'connection');
});

test('explicit mocks remain explicit, including a named simulated resource', () => {
  assert.equal(pr.parseRoleKinds({ roles: { Database: { kind: 'tool', via: 'databricks', executor: 'mock' } } }).Database.executor, 'mock');
  assert.equal(pr.parseRoleKinds({ roles: { Pipeline: { kind: 'process', via: 'remote_job', outcomes: ['Done', 'Failed'] } } }).Pipeline.executor, 'connection');
});

test('unconfigured connections fail with an actionable diagnostic', () => {
  assert.throws(() => connections.connect(spec, {}), (e) => {
    assert.equal(e.code, 'CONNECTION_NOT_CONFIGURED');
    assert.match(e.diagnostic.remediation, /connections.json/);
    return true;
  });

});

test('an older cached implicit mock cannot bypass a real connection', () => {
  const old = { roleKinds: { Database: { name: 'Database', kind: 'tool', via: 'database', executor: 'mock' } } };
  assert.equal(pr.resolveRoleKinds({ roles: { Database: { kind: 'tool', via: 'database' } } }, old).Database.executor, 'connection');
  assert.throws(() => pr.resolveRoleKinds(null, old), /cached external mock binding/);
});

test('an operator command is gated by preflight and receives only the typed request', async () => {
  const command = [process.execPath, '-e',
    "let s='';process.stdin.on('data',c=>s+=c);process.stdin.on('end',()=>process.stdout.write(JSON.stringify({ok:true,result:JSON.parse(s)})))"];
  const connection = connections.connect(spec, { database: { type: 'command', command,
    preflight: jsonCommand({ ok: true, capabilities: ['read'] }) } });
  await assert.rejects(connection.execute('Query', 'x'), /PREFLIGHT_REQUIRED/);
  await connection.preflight();
  assert.deepEqual(await connection.execute('Query', 'x'), { role: 'Database', label: 'Query', payload: 'x' });
});

test('command preflight cannot invent a missing capability or hide denial', async () => {
  const command = jsonCommand({ ok: true, result: [] });
  const missing = connections.connect(spec, { database: { type: 'command', command,
    preflight: jsonCommand({ ok: true, capabilities: [] }) } });
  await assert.rejects(missing.preflight(), /CAPABILITY_UNAVAILABLE/);
  const denied = connections.connect(spec, { database: { type: 'command', command,
    preflight: jsonCommand({ ok: false, code: 'ACCESS_DENIED', reason: 'Read denied', remediation: 'Ask the table owner for SELECT.' }) } });
  await assert.rejects(denied.preflight(), /ACCESS_DENIED.*Read denied.*SELECT/);
});

test('malformed responses and credentials are not presented as successful tool data', async () => {
  const connection = connections.connect(spec, { database: { type: 'command',
    command: jsonCommand({ ok: true }), preflight: jsonCommand({ ok: true, capabilities: ['read'] }) } });
  await connection.preflight();
  await assert.rejects(connection.execute('Query', '{}'), /INVALID_CONNECTOR_RESPONSE/);
  assert.doesNotMatch(connections.redact('Bearer abc123 access_token="secret-value" dapi0123456789abcdef'), /abc123|secret-value|dapi012/);
});

function fakeSql({ failSecond = false, wrongHost = false, truncated = false } = {}) {
  const queries = [];
  const request = async (argv) => {
    if (argv[1] === 'auth' && argv[2] === 'describe') return { details: { auth_type: 'databricks-cli', host: binding.host } };
    if (argv[1] === 'auth') return { profiles: [{ name: 'test', host: wrongHost ? 'https://other.azuredatabricks.net' : binding.host }] };
    if (argv[1] === 'current-user') return {};
    const body = JSON.parse(argv[argv.indexOf('--json') + 1]);
    queries.push(body.statement);
    if (failSecond && body.statement.includes('`second`')) return {
      status: { state: 'FAILED', error: { error_code: 'PERMISSION_DENIED', message: 'SELECT access denied' } } };
    const columns = body.statement.includes('row_count') ? [{ name: 'row_count', type_name: 'BIGINT' }]
      : body.statement.includes('sampled_rows') ? [{ name: 'sampled_rows' }, { name: 'n0_present' },
        { name: 'n0_min' }, { name: 'n0_max' }, { name: 'n0_mean' }]
        : [{ name: 'amount', type_name: 'DOUBLE' }];
    return { status: { state: 'SUCCEEDED' }, manifest: { schema: { columns }, truncated },
      result: { data_array: body.statement.includes('row_count') ? [['1500']]
        : body.statement.includes('sampled_rows') ? [['1000', '950', '1', '10', '5.5']] : [] } };
  };
  return { queries, request };
}

test('Databricks checks both tables and returns measured shape and explicitly sampled KPIs', async () => {
  const fake = fakeSql();
  const connection = databricks.create(spec, binding, fake.request);
  const ready = await connection.preflight();
  assert.deepEqual(ready.resources, binding.tables);
  assert.equal(fake.queries.length, 4);
  assert.ok(fake.queries.every((q) => q.endsWith('LIMIT 0') || q.endsWith('LIMIT 1')));
  assert.equal(fake.queries.filter((q) => q.startsWith('SELECT 1 AS readable')).length, 2);
  const result = await connection.execute('Profile', JSON.stringify({ operation: 'profile', table: binding.tables[0] }));
  assert.equal(result.row_count, '1500');
  assert.equal(result.column_count, 1);
  assert.equal(result.sampled_rows, 1000);
  assert.equal(result.metrics[0].null_count, 50);
  assert.equal(result.sample_is_random, false);
  assert.match(result.scope, /not the full table/);
  assert.ok(fake.queries[5].includes('LIMIT 1000'));
});

test('Databricks pins an explicitly selected authentication method and reports its source', async () => {
  const fake = fakeSql();
  const connection = databricks.create(spec, { ...binding, auth_type: 'azure-cli' }, async (argv, context, options) => {
    assert.equal(options.env.DATABRICKS_AUTH_TYPE, 'azure-cli');
    if (argv[1] === 'auth' && argv[2] === 'describe') {
      return { details: { auth_type: 'azure-cli', host: binding.host } };
    }
    return fake.request(argv, context, options);
  });
  const report = await connection.preflight();
  assert.equal(report.authentication.method, 'azure-cli');
  assert.equal(report.authentication.profile, binding.profile);
});

test('Databricks refuses an unexpected authentication method before querying any table', async () => {
  const fake = fakeSql();
  const connection = databricks.create(spec, { ...binding, auth_type: 'azure-cli' }, async (argv, context, options) => {
    if (argv[1] === 'auth' && argv[2] === 'describe') {
      return { details: { auth_type: 'databricks-cli', host: binding.host } };
    }
    return fake.request(argv, context, options);
  });
  await assert.rejects(connection.preflight(), /AUTHENTICATION_METHOD_MISMATCH/);
  assert.equal(fake.queries.length, 0);
});

test('the preflight command shows the checked authentication method without printing the identity', async (t) => {
  const workflows = require('../lib/workflows');
  const commands = require('../lib/commands');
  t.mock.method(workflows, 'find', () => ({ analysis: {} }));
  t.mock.method(workflows, 'workflowJson', () => ({
    roles: { Database: { kind: 'tool', via: 'databricks' } },
  }));
  t.mock.method(connections, 'connect', () => ({
    async preflight() {
      return { resources: binding.tables, authentication: { method: 'azure-cli', profile: 'reporting' } };
    },
  }));
  const report = await commands.preflight({ _: ['test'] });
  assert.equal(report.code, 0);
  assert.match(report.lines.join('\n'), /authentication: azure-cli, profile: reporting/);
});

test('Databricks denial identifies the exact table and explains the appropriate grant', async () => {
  const fake = fakeSql({ failSecond: true });
  const connection = databricks.create(spec, binding, fake.request);
  await assert.rejects(connection.preflight(), (e) => {
    assert.equal(e.code, 'ACCESS_DENIED');
    assert.equal(e.diagnostic.resource, binding.tables[1]);
    assert.match(e.diagnostic.remediation, /SELECT/);
    assert.match(e.diagnostic.remediation, /hive_metastore/);
    return true;
  });
});

test('Databricks rejects another workspace, arbitrary SQL, unapproved tables and truncated results', async () => {
  assert.throws(() => databricks.create(spec, { ...binding, profile_columns: false }), /INVALID_CONNECTION_CONFIGURATION/);
  await assert.rejects(databricks.create(spec, binding, fakeSql({ wrongHost: true }).request).preflight(), /profile does not belong/);
  await assert.rejects(databricks.create(spec, binding, fakeSql({ truncated: true }).request).preflight(), /RESULT_LIMIT_EXCEEDED/);
  const fake = fakeSql();
  const connection = databricks.create(spec, binding, fake.request);
  await connection.preflight();
  for (const body of [{ operation: 'drop', table: binding.tables[0] },
    { operation: 'describe', table: 'hive_metastore.other.secret' },
    { operation: 'describe', table: binding.tables[0], sql: 'DROP TABLE x' }]) {
    await assert.rejects(connection.execute('Query', JSON.stringify(body)), /TOOL_REQUEST_NOT_ALLOWED/);
  }
  assert.equal(fake.queries.length, 4);
});

async function connectionSession() {
  const wf = { workflow_name: 'Real table summary', roles: { Database: { kind: 'tool', via: 'database' } },
      steps: [{ message: { from: 'Analyst', to: 'Database', label: 'Query' } },
        { message: { from: 'Database', to: 'Analyst', label: 'Rows' } },
        { message: { from: 'Analyst', to: 'Writer', label: 'Report' } }], rules: [] };
  const compiled = compile(wf);
  assert.ok(compiled.ok, compiled.errors);
  const checked = await nuscr.check(compiled.source);
  assert.ok(checked.ok, checked.error);
  return engine.newSession({ id: 'connection-test', workflow: { id: 'test', task: 'test' },
      enforcement: 'hard', analysis: { ...checked, roleKinds: compiled.roleKinds, bounds: compiled.bounds,
        notices: compiled.notices, relays: compiled.relays, stopMarks: compiled.stopMarks } });
}

test('runtime preflight stops before the first agent call or business message', { skip: !fs.existsSync(nuscr.livePath()) }, async () => {
  const prior = process.env.STJP_CONNECTIONS_FILE;
  process.env.STJP_CONNECTIONS_FILE = path.join(__dirname, 'fixtures', 'unconfigured-connection.json');
  let modelCalls = 0;
  try {
    const session = await connectionSession();
    const backend = pr.withProgramRoles({ async open() { modelCalls++; throw new Error('Model must not start'); } }, session.roleKinds);
    const result = await runtime.run({ session, backend, refereeSettings: null });
    assert.equal(result.outcome, 'connection_failed');
    assert.equal(result.connectionFailure.code, 'CONNECTION_NOT_CONFIGURED');
    assert.equal(result.failure.role, 'Database');
    assert.equal(modelCalls, 0);
    assert.equal(session.log.filter((e) => e.kind === 'send').length, 0);
  } finally {
    if (prior === undefined) delete process.env.STJP_CONNECTIONS_FILE;
    else process.env.STJP_CONNECTIONS_FILE = prior;
  }
});

test('permission loss after preflight stops runtime without a Rows or Report message', { skip: !fs.existsSync(nuscr.livePath()) }, async (t) => {
  const session = await connectionSession();
  t.mock.method(connections, 'connect', () => ({
    async preflight() { return { resources: ['approved.table'] }; },
    async execute() {
      throw new connections.ConnectionError('ACCESS_DENIED', 'Database', 'approved.table',
        'The read privilege was revoked after preflight.', 'Ask the table owner to restore read access.');
    },
  }));
  let calls = 0;
  const backend = pr.withProgramRoles({
    async open() {
      return { async ask() { calls++; return { text: '{"label":"Query","payload":"{}"}', usage: { calls: 1 } }; },
        async close() {} };
    },
  }, session.roleKinds);
  const result = await runtime.run({ session, backend, refereeSettings: null });
  assert.equal(result.outcome, 'connection_failed');
  assert.equal(result.connectionFailure.code, 'ACCESS_DENIED');
  assert.equal(result.failure.role, 'Database');
  assert.equal(calls, 1);
  assert.deepEqual(session.log.filter((e) => e.kind === 'send').map((e) => e.label), ['Query']);
});

test('a real connection failure cannot be delivered under a successful result label', async () => {
  const spec = { name: 'Database', kind: 'tool', via: 'databricks', executor: 'connection' };
  const chat = new pr.ToolChat(spec, '', async () => {
    const error = new Error('Access denied to the requested table');
    error.code = 'ACCESS_DENIED';
    throw error;
  });
  await assert.rejects(chat.act({
    inbox: [{ step: 1, from: 'Analyst', label: 'Query', payload: '{}' }],
    allowed: [{ to: 'Analyst', label: 'Rows' }],
  }), /Access denied/);
});
