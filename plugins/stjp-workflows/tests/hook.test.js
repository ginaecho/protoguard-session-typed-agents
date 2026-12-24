'use strict';
// The hook entry point reads the subagent's answer from each host's field name.
const test = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { parseFsm } = require('../lib/nuscr');

const HOOK = path.join(__dirname, '..', 'bin', 'stjp-hook.js');
const FSM = {
  A: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="B!Hi(x: String)", ];\n }',
  B: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="A?Hi(x: String)", ];\n }',
};

function project() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-hook-'));
  process.env.STJP_PROJECT_DIR = dir;
  const engine = require('../lib/engine');
  const sessions = require('../lib/sessions');
  const s = engine.newSession({ id: 's1', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: 'P', roles: ['A', 'B'], projections: {}, efsms: { A: parseFsm(FSM.A), B: parseFsm(FSM.B) } } });
  sessions.save(s);
  sessions.activate('s1');
  return dir;
}

function post(dir, resultField) {
  const input = { hook_event_name: 'PostToolUse', cwd: dir, tool_name: 'Agent',
    tool_input: { description: '[stjp:A] hi', prompt: 'say hi' },
    [resultField]: { result_type: 'success', text_result_for_llm: '{"to": "B", "label": "Hi", "payload": "x"}' } };
  const r = spawnSync(process.execPath, [HOOK, 'post'], { input: JSON.stringify(input), encoding: 'utf8',
    env: { ...process.env, STJP_PROJECT_DIR: dir } });
  return JSON.parse(r.stdout);
}

for (const field of ['tool_response', 'tool_result']) {   // Claude Code, GitHub Copilot CLI
  test(`post hook gates the answer passed as ${field}`, () => {
    const out = post(project(), field);
    assert.strictEqual(out.decision, undefined);
    assert.match(out.hookSpecificOutput.additionalContext, /ADMITTED #1 A -> B : Hi/);
  });
}
