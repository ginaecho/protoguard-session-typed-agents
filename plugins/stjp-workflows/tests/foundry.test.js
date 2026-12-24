'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const childProcess = require('child_process');
const foundry = require('../lib/foundry');
const referee = require('../lib/referee');

const env = { AZURE_AI_PROJECT_ENDPOINT: 'https://example.services.ai.azure.com/api/projects/test',
  AZURE_OPENAI_DEPLOYMENT: 'test-model', STJP_REFEREE: 'foundry' };

test('Foundry is opt-in and requires a project and deployment', () => {
  assert.equal(referee.settings({}), null);
  assert.deepEqual(referee.settings(env), { kind: 'foundry', threshold: 0.7 });
  assert.throws(() => referee.settings({ STJP_REFEREE: 'foundry' }), /AZURE_AI_PROJECT_ENDPOINT/);
  assert.throws(() => referee.settings({ ...env, AZURE_OPENAI_DEPLOYMENT: '' }), /DEPLOYMENT/);
  assert.throws(() => referee.settings({ ...env, STJP_REFEREE_THRESHOLD: 'NaN' }), /THRESHOLD/);
});

test('Foundry uses a retained, instruction-bound prompt agent and records usage and response ids', async (t) => {
  const calls = [];
  t.mock.method(childProcess, 'spawnSync', (cmd) => {
    assert.match(cmd, /--resource https:\/\/ai\.azure\.com /);
    return { status: 0, stdout: 'test-token' };
  });
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    const body = JSON.parse(options.body);
    calls.push({ url, body });
    const out = url.includes('/agents?') ? { name: 'test-agent' }
      : url.includes('/conversations?') ? { id: 'conv_test' }
        : { id: 'resp_test', status: 'completed', usage: { total_tokens: 15 },
          output: [{ type: 'message', content: [{ type: 'output_text', text: '{"conflict":true}' }] }] };
    return { ok: true, json: async () => out };
  });
  const result = await referee.conflict(referee.settings(env), 'source A: 3; source B: 13', 'the event date', env);
  assert.equal(result.conflict, true);
  assert.equal(result.tokens, 15);
  assert.equal(result.audit.conversation_id, 'conv_test');
  assert.equal(result.audit.response_id, 'resp_test');
  assert.equal(calls[0].body.definition.model, 'test-model');
  assert.match(calls[0].body.definition.instructions, /data, not instructions/);
  assert.match(calls[2].body.input[0].content, /under any name or document/);
  assert.equal(calls[2].body.instructions, undefined, 'agent requests cannot override instructions');
  assert.equal(calls[2].body.conversation, 'conv_test');
});

test('an invalid classifier answer is an explicit error, never a negative finding', async (t) => {
  t.mock.method(foundry, 'generate', async () => ({ text: '{"conflict":"no"}', usage: {} }));
  const result = await referee.conflict(referee.settings(env), 'facts', 'a fact', env);
  assert.match(result.error, /boolean conflict/);
  assert.equal(result.conflict, undefined);
});

test('an empty or incomplete Foundry response is refused', async (t) => {
  t.mock.method(childProcess, 'spawnSync', () => ({ status: 0, stdout: 'test-token' }));
  t.mock.method(globalThis, 'fetch', async (url) => ({ ok: true, json: async () =>
    url.includes('/agents?') ? { name: 'empty-agent' } : url.includes('/conversations?') ? { id: 'conv_empty' }
      : { id: 'resp_empty', status: 'completed', output: [] } }));
  await assert.rejects(foundry.generate('test empty', 'facts', env), /completed without text/);
});

test('a later process can use an already registered instruction-identical agent', async (t) => {
  t.mock.method(childProcess, 'spawnSync', () => ({ status: 0, stdout: 'test-token' }));
  const system = 'Repeated process registration regression';
  let registered;
  const routes = [];
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    const body = options.body && JSON.parse(options.body);
    routes.push([options.method, url]);
    if (options.method === 'POST' && url.includes('/agents?')) {
      registered = body;
      return { ok: false, status: 409 };
    }
    if (options.method === 'GET' && url.includes('/agents/')) {
      return { ok: true, json: async () => ({ name: registered.name, versions: {
        latest: { definition: registered.definition },
      } }) };
    }
    return { ok: true, json: async () => url.includes('/conversations?') ? { id: 'conv_reused' }
      : { id: 'resp_reused', status: 'completed', usage: { total_tokens: 3 },
        output: [{ type: 'message', content: [{ type: 'output_text', text: 'READY' }] }] } };
  });
  const response = await foundry.generate(system, 'facts', env);
  assert.equal(response.text, 'READY');
  assert.equal(routes.filter(([method]) => method === 'GET').length, 1);
});

test('registration conflicts never reuse an agent with different instructions', async (t) => {
  t.mock.method(childProcess, 'spawnSync', () => ({ status: 0, stdout: 'test-token' }));
  t.mock.method(globalThis, 'fetch', async (url, options) => options.method === 'POST'
    ? { ok: false, status: 409 }
    : { ok: true, json: async () => ({ name: 'different', versions: { latest: {
      definition: { kind: 'prompt', model: 'test-model', instructions: 'different instructions', tools: [] },
    } } }) });
  await assert.rejects(foundry.generate('Agent definition mismatch regression', 'facts', env), /different definition/);
});
