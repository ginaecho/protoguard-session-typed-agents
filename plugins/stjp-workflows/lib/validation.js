'use strict';

const { compile } = require('./compile');
const bounds = require('./bounds');
const checker = require('./checker');

const loopProblems = (c) => bounds.checkSource(c.source, c.bounds) || [];

async function checkedForm(workflow, roles, { requireRules = false, repairRules = false,
  keepIndependent = false, light = true, checkCompiled = () => [], bindings } = {}) {
  const options = { requireRules, repairRules, keepIndependent, light, stopChecks: requireRules, bindings };
  let c = { workflow, ...compile(workflow, roles, options) };
  if (!c.ok) return { c };
  const problemsBeforeProjection = checkCompiled(c);
  if (problemsBeforeProjection.length) return { c: { ...c, ok: false, errors: problemsBeforeProjection } };
  // the ProtoGuard checker decides (a rejection is repaired by code), nuScr projects (lib/checker.js)
  let r = await checker.validate(c.source, c.notices);
  if (r.ok && r.repaired) c = { ...c, source: r.source, notices: { ...c.notices, ...r.notices } };
  let problems = r.ok ? loopProblems(c) : [];
  if ((!r.ok || problems.length) && c.unrolledBy) {
    const other = { workflow, ...compile(workflow, roles,
      { ...options, unroll: c.unrolledBy === 'inner' ? 'outer' : 'inner' }) };
    if (other.ok) {
      const r2 = await checker.validate(other.source, other.notices);
      if (r2.ok && r2.repaired) Object.assign(other, { source: r2.source, notices: { ...other.notices, ...r2.notices } });
      const p2 = r2.ok ? loopProblems(other) : [];
      if (r2.ok && !p2.length) { c = other; r = r2; problems = []; }
    }
  }
  if (r.ok && problems.length) {
    return { c: { ok: false, errors: [...problems.map((p) => `the workflow may never end: ${p}`),
      'Give every loop a path that leaves it (a branch without repeat), or let "not decided" end the process.'] } };
  }
  return { c, r };
}

async function validateWorkflow(workflow, roles = [], options = {}) {
  const first = await checkedForm(workflow, roles, { ...options, light: true });
  if (first.c.ok && first.r && first.r.ok) return first;
  return checkedForm(workflow, roles, { ...options, light: false });
}

module.exports = { validateWorkflow };
