'use strict';
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const test = require('node:test');

const cli = path.resolve(__dirname, '../bin/stjp.js');

function fixture() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-feedback-'));
  const workflow = { workflow_name: 'Broken', steps: Array.from({ length: 30 }, (_, i) => ({
    message: { from: i % 2 ? 'Reviewer' : 'Author', to: i % 2 ? 'Reviewer' : 'Author',
      label: `Draft${i}`, content: 'a draft' },
  })) };
  fs.writeFileSync(path.join(dir, 'workflow.json'), JSON.stringify(workflow));
  const env = { ...process.env, STJP_PROJECT_DIR: dir, STJP_USER_DIR: path.join(dir, 'user'),
    STJP_FEEDBACK: 'full', STJP_NUSCR_DIR: process.env.STJP_NUSCR_DIR || path.join(os.homedir(), '.stjp', 'nuscr') };
  return { dir, env };
}

function run(f, ...args) {
  const result = spawnSync(process.execPath, [cli, ...args], {
    cwd: f.dir, env: f.env, encoding: 'utf8', timeout: 30000,
  });
  assert.ifError(result.error);
  return result;
}

test('compact rejection preserves the exit code and retrieves the exact full diagnostic', () => {
  const f = fixture();
  const full = run(f, 'check', '--workflow', 'workflow.json');
  const compact = run(f, 'check', '--workflow', 'workflow.json', '--feedback', 'compact');
  assert.equal(full.status, 1);
  assert.equal(compact.status, full.status);
  assert.match(compact.stdout, /REJECTED/);
  assert.match(compact.stdout, /sends to itself/);
  const id = /stjp diagnostic ([a-f0-9]{64})/.exec(compact.stdout)?.[1];
  assert.ok(id, compact.stdout);
  assert.ok(compact.stdout.length < full.stdout.length / 2);
  assert.equal(id, crypto.createHash('sha256').update(full.stdout).digest('hex'));
  const retrieved = run(f, 'diagnostic', id);
  assert.equal(retrieved.status, 0);
  assert.equal(retrieved.stdout, full.stdout);
});

test('compact acceptance retains the exact compiled protocol for retrieval', {
  skip: !fs.existsSync(path.join(process.env.STJP_NUSCR_DIR || path.join(os.homedir(), '.stjp', 'nuscr'), 'live.bc.js')),
}, () => {
  const f = fixture();
  fs.writeFileSync(path.join(f.dir, 'workflow.json'), JSON.stringify({
    workflow_name: 'Review', steps: Array.from({ length: 40 }, (_, i) => ({
      message: { from: i % 2 ? 'Reviewer' : 'Author', to: i % 2 ? 'Author' : 'Reviewer',
        label: `Draft${i}`, content: 'the draft and its review evidence' },
    })),
  }));
  const full = run(f, 'check', '--workflow', 'workflow.json');
  const compact = run(f, 'check', '--workflow', 'workflow.json', '--feedback', 'compact');
  assert.equal(full.status, 0, full.stderr + full.stdout);
  assert.equal(compact.status, full.status, compact.stderr);
  assert.match(compact.stdout, /^ACCEPTED by the ProtoGuard checker/);
  assert.doesNotMatch(compact.stdout, /global protocol/);
  const id = /stjp diagnostic ([a-f0-9]{64})/.exec(compact.stdout)?.[1];
  assert.ok(id, compact.stdout);
  assert.equal(run(f, 'diagnostic', id).stdout, full.stdout);
});

test('short diagnostics and default output stay unchanged', () => {
  const f = fixture();
  const full = run(f, 'plan', '--roles', 'Author,Reviewer');
  const compact = run(f, 'plan', '--roles', 'Author,Reviewer', '--feedback', 'compact');
  assert.equal(compact.status, full.status);
  assert.equal(compact.stdout, full.stdout);
  assert.equal(run(f, 'check', '--workflow', 'workflow.json', '--feedback', 'full').stdout,
    run(f, 'check', '--workflow', 'workflow.json').stdout);
});

test('missing, malformed and corrupted diagnostic references fail explicitly', () => {
  const f = fixture();
  for (const id of ['..\\workflow.json', 'a'.repeat(64)]) {
    const missing = run(f, 'diagnostic', id);
    assert.equal(missing.status, 1);
    assert.equal(missing.stdout, '');
    assert.ok(missing.stderr.startsWith('stjp: '));
  }
  const compact = run(f, 'check', '--workflow', 'workflow.json', '--feedback', 'compact');
  const id = /stjp diagnostic ([a-f0-9]{64})/.exec(compact.stdout)[1];
  fs.writeFileSync(path.join(f.dir, '.stjp', 'diagnostics', `${id}.txt`), 'changed');
  const corrupted = run(f, 'diagnostic', id);
  assert.equal(corrupted.status, 1);
  assert.match(corrupted.stderr, /content-hash check/);
});

test('invalid feedback modes fail before a command writes a workflow cache', () => {
  const f = fixture();
  const result = run(f, 'plan', '--task', 'review', '--roles', 'Author,Reviewer',
    '--workflow', 'workflow.json', '--feedback', 'tiny');
  assert.equal(result.status, 1);
  assert.match(result.stderr, /--feedback must be full or compact/);
  assert.equal(fs.existsSync(path.join(f.dir, '.stjp')), false);
});
