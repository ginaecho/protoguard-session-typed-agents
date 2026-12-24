'use strict';
// Reads the STJP session a run created (<work dir>/.stjp/sessions/*.json) so the demo
// can show the protocol state: who may act, what was admitted or rejected.
const fs = require('fs');
const path = require('path');
const engine = require('../../lib/engine');

function latestSession(workDir) {
  const dir = path.join(workDir, '.stjp', 'sessions');
  if (!fs.existsSync(dir)) return null;
  const files = fs.readdirSync(dir).filter((f) => f.endsWith('.json'))
    .map((f) => path.join(dir, f)).sort((a, b) => fs.statSync(b).mtimeMs - fs.statSync(a).mtimeMs);
  try {
    return files.length ? JSON.parse(fs.readFileSync(files[0], 'utf8')) : null;
  } catch (e) {
    return null;   // being written; read it next time
  }
}

function snapshot(workDir) {
  const s = latestSession(workDir);
  if (!s) return null;
  const st = engine.status(s);
  return {
    id: s.id, workflow: s.workflow, protocol: s.protocol, enforcement: s.enforcement,
    admitted: s.step, rejected: s.rejected, complete: st.complete, outcome: s.outcome || null,
    mayAct: st.frontier.map((f) => f.role),
    log: s.log.filter((e) => e.kind !== 'deliver').slice(-40)
      .map((e) => (e.kind === 'send' ? { ok: true, text: `#${e.step} ${e.from} -> ${e.to} : ${e.label}` }
        : { ok: false, text: `${e.from} -> ${e.to} : ${e.label} (${e.reason})` })),
  };
}

module.exports = { snapshot };
