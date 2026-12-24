'use strict';
// Session persistence (per project): <project>/.stjp/sessions/<id>.json, plus the ids of
// the active sessions in <project>/.stjp/active.json.
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { projectRoot, readJson, writeJson } = require('./paths');
const { slug } = require('./workflows');

const fileOf = (id) => path.join(projectRoot(), 'sessions', `${id}.json`);
const activeFile = () => path.join(projectRoot(), 'active.json');

const active = () => readJson(activeFile(), []);

function newId(task) {
  const stamp = new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14);
  return `${slug(task).slice(0, 24)}-${stamp}-${crypto.randomBytes(2).toString('hex')}`;
}

// the given session, or the only active one
function load(id) {
  const ids = active();
  const chosen = id || (ids.length === 1 ? ids[0] : null);
  if (!chosen) {
    throw new Error(ids.length
      ? `several sessions are active (${ids.join(', ')}); pass --session <id>`
      : 'no active STJP session; start one with: stjp start <workflow-id>');
  }
  const session = readJson(fileOf(chosen), null);
  if (!session) throw new Error(`unknown session ${chosen}`);
  return session;
}

const save = (session) => writeJson(fileOf(session.id), session);
const activate = (id) => writeJson(activeFile(), [...active().filter((x) => x !== id), id]);
const deactivate = (id) => writeJson(activeFile(), active().filter((x) => x !== id));

const LOCK_WAIT_MS = 15000;
const LOCK_STALE_MS = 30000;
const pause = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);

// run fn(session) under an exclusive lock and save the result: parallel subagents' hooks
// may update the same session at the same moment
function update(id, fn) {
  const target = load(id);
  const lock = `${fileOf(target.id)}.lock`;
  const deadline = Date.now() + LOCK_WAIT_MS;
  for (;;) {
    try {
      fs.writeFileSync(lock, String(process.pid), { flag: 'wx' });
      break;
    } catch (e) {
      if (e.code !== 'EEXIST') throw e;
      const age = Date.now() - fs.statSync(lock, { throwIfNoEntry: false })?.mtimeMs;
      if (age > LOCK_STALE_MS) fs.rmSync(lock, { force: true });
      else if (Date.now() > deadline) throw new Error(`session ${target.id} is locked`);
      else pause(25);
    }
  }
  try {
    const session = load(target.id);   // re-read under the lock
    const result = fn(session);
    save(session);
    return result;
  } finally {
    fs.rmSync(lock, { force: true });
  }
}

// the code-run sessions of this project that ran the workflow to the end (outcome "complete"),
// oldest first
function completed(workflowId, outcomes = ['complete']) {
  const dir = path.join(projectRoot(), 'sessions');
  const files = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith('.json')) : [];
  return files.map((f) => readJson(path.join(dir, f), null))
    .filter((s) => s && s.mode === 'runtime' && s.workflow === workflowId && outcomes.includes(s.outcome))
    .sort((a, b) => String(a.started).localeCompare(String(b.started)));
}

module.exports = { activate, active, completed, deactivate, load, newId, save, update };
