'use strict';
// Plain-text output, written for the host LLM to read and act on.
const engine = require('./engine');

const action = (a) => `${a.label}(${a.payload}) to ${a.to}`;
const message = (m) => `#${m.step} ${m.from} -> ${m.to} : ${m.label}(${m.payload})`;

function contracts(analysis) {
  return analysis.roles
    .map((role) => `--- ${role} (local type, nuScr projection) ---\n${analysis.projections[role] || '(none)'}`)
    .join('\n');
}

// who may act now, what each may send, and what each has seen
function frontier(session) {
  const st = engine.status(session);
  if (st.complete) return ['COMPLETE: every role reached a final state. Close it with: stjp end'];
  if (st.stuck) return ['STUCK: no role can act (unexpected for a nuScr-validated protocol).'];
  const lines = ['Scheduler: launch ONLY these subagents now:'];
  for (const { role, allowed } of st.frontier) {
    const seen = engine.history(session, role);
    lines.push(`  - ${role}: send exactly one of: ${allowed.map(action).join(' | ')}`,
      `      its messages so far: ${seen.length ? seen.map(message).join('; ') : '(none)'}`);
  }
  if (st.waiting.length) lines.push(`  waiting for a message: ${st.waiting.join(', ')}`);
  return lines;
}

module.exports = { action, contracts, frontier, message };
