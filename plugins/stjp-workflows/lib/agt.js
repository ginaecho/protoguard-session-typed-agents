'use strict';
// YAML workflows in the style of microsoft/agent-governance-toolkit, read as ProtoGuard workflows (steps).
//   GitHub Actions workflows (.github/workflows/*.yml: on, jobs, needs, if, strategy.matrix, steps)
//   agent-sre incident runbooks (runbooks[]: steps, requires_approval, rollback_action)
// The mapping is a model of the coordination, not an execution: jobs and runbook steps become roles and messages,
// and every choice the file leaves open (a job's "if", an approval, a step that can roll back) becomes a decision.
// Jobs that GitHub may run in parallel are written in one dependency order; the notes say so.

const MAX_MATRIX = 8;
const MAX_DECISIONS = 4;
const MAX_CONTENT = 400;
const object = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

function pascal(text, fallback) {
  const words = String(text ?? '').replace(/\$\{\{[^}]*\}\}/g, ' ').split(/[^A-Za-z0-9]+/).filter(Boolean);
  let out = words.map((w) => w[0].toUpperCase() + w.slice(1)).join('');
  if (!out) out = fallback;
  return /^[0-9]/.test(out) ? `N${out}` : out;
}

const clip = (text) => {
  const s = String(text ?? '').replace(/\s+/g, ' ').trim();
  return s.length > MAX_CONTENT ? `${s.slice(0, MAX_CONTENT - 1)}…` : s;
};

function namer(taken) {
  return (base) => {
    let name = base;
    for (let i = 2; taken.has(name); i++) name = `${base}${i}`;
    taken.add(name);
    return name;
  };
}

const msg = (from, to, label, content) => ({ message: { from, to, label, content: clip(content) } });
const when = (expr) => clip(String(expr).replace(/^\s*\$\{\{\s*|\s*\}\}\s*$/g, ''));

function detect(doc) {
  if (!object(doc) || Array.isArray(doc.steps)) return null;
  if (object(doc.jobs)) return 'github-actions';
  if (Array.isArray(doc.runbooks) && doc.runbooks.some((r) => object(r) && Array.isArray(r.steps))) return 'agent-sre-runbook';
  return null;
}

// ---------------------------------------------------------------- GitHub Actions

function triggers(on) {
  if (typeof on === 'string') return [on];
  if (Array.isArray(on)) return on.map(String);
  if (object(on)) return Object.keys(on);
  return [];
}

// the job's instances: one, or one per matrix entry (the AI PR review runs one agent per matrix.include entry)
function instances(id, job, notes) {
  const matrix = object(job.strategy) && object(job.strategy.matrix) ? job.strategy.matrix : null;
  if (!matrix) return [{ base: pascal(id, 'Job'), vars: null }];
  const axes = Object.entries(matrix).filter(([k, v]) => k !== 'include' && k !== 'exclude' && Array.isArray(v));
  let combos = axes.reduce((acc, [k, vals]) => acc.flatMap((c) => vals.map((v) => ({ ...c, [k]: v }))), [{}]);
  if (!axes.length) combos = [];
  const include = Array.isArray(matrix.include) ? matrix.include.filter(object) : [];
  if (!axes.length) combos = include;
  else if (include.length) notes.push(`jobs.${id}: matrix "include" entries are merged by GitHub; only the axes are modelled`);
  if (!combos.length) return [{ base: pascal(id, 'Job'), vars: null }];
  if (combos.length > MAX_MATRIX) {
    notes.push(`jobs.${id}: ${combos.length} matrix combinations are modelled as one role`);
    return [{ base: pascal(id, 'Job'), vars: null }];
  }
  const tag = (c) => {
    for (const k of ['agent-type', 'agent', 'name', 'label', 'id']) if (typeof c[k] === 'string' && c[k]) return c[k];
    return Object.values(c).filter((v) => typeof v === 'string' || typeof v === 'number').join(' ');
  };
  return combos.map((c, i) => ({ base: pascal(`${id} ${tag(c)}`, `${pascal(id, 'Job')}${i + 1}`), vars: c }));
}

function jobOrder(jobs, notes) {
  const ids = Object.keys(jobs);
  const needs = Object.fromEntries(ids.map((id) => {
    const n = jobs[id] && jobs[id].needs;
    const list = (Array.isArray(n) ? n : n === undefined || n === null ? [] : [n]).map(String);
    const unknown = list.filter((x) => !Object.hasOwn(jobs, x));
    if (unknown.length) throw new Error(`jobs.${id}.needs: unknown job ${unknown.join(', ')}`);
    return [id, list];
  }));
  const order = [];
  const state = {};
  const visit = (id, trail) => {
    if (state[id] === 'done') return;
    if (state[id] === 'open') throw new Error(`jobs: the needs of ${[...trail, id].join(' -> ')} form a cycle`);
    state[id] = 'open';
    for (const n of needs[id]) visit(n, [...trail, id]);
    state[id] = 'done';
    order.push(id);
  };
  ids.forEach((id) => visit(id, []));
  if (order.some((id, i) => ids[i] !== id)) notes.push('jobs are written in dependency (needs) order');
  return { order, needs };
}

function stepSummary(steps) {
  if (!Array.isArray(steps)) return '';
  return steps.filter(object).map((s, i) => s.name || s.uses || (typeof s.run === 'string' ? s.run.split('\n')[0] : `step ${i + 1}`)).join('; ');
}

function fromGitHubActions(doc, notes) {
  const jobs = doc.jobs;
  const ids = Object.keys(jobs);
  if (!ids.length) throw new Error('jobs: a GitHub Actions workflow needs at least one job');
  for (const id of ids) if (!object(jobs[id])) throw new Error(`jobs.${id}: a job must be a mapping`);
  const { order, needs } = jobOrder(jobs, notes);
  const RUNNER = 'Runner';
  const roleName = namer(new Set([RUNNER]));
  const labelName = namer(new Set());
  const steps = [];
  const on = triggers(doc.on);
  const condOf = (job) => {
    const c = job.if;
    if (c === undefined || c === null || c === true) return null;
    const text = when(c);
    return /^(always\(\)|true)$/.test(text) ? null : text;
  };
  // consecutive jobs with the same "if" share one decision
  const groups = [];
  for (const id of order) {
    const cond = condOf(jobs[id]);
    const last = groups[groups.length - 1];
    if (last && cond !== null && last.cond === cond) last.ids.push(id);
    else groups.push({ cond, ids: [id] });
  }
  // each decision copies the rest of the process into both branches, so many of them outgrow the compiler
  const branching = groups.filter((g) => g.cond !== null).length <= MAX_DECISIONS;
  if (!branching) notes.push(`${groups.filter((g) => g.cond !== null).length} job conditions (if) are more than ${MAX_DECISIONS} decisions; they are recorded in the messages and a skipped job still reports`);
  let parallel = 0;
  const jobBody = (id, inline) => {
    const job = jobs[id];
    const runs = instances(id, job, notes).map((inst) => ({ ...inst, role: roleName(inst.base) }));
    if (runs.length > 1) parallel++;
    const what = job.uses ? `reusable workflow ${job.uses}` : `runs-on ${JSON.stringify(job['runs-on'] ?? 'default')}: ${stepSummary(job.steps)}`;
    const after = needs[id].length ? `after ${needs[id].join(', ')}; ` : '';
    const only = inline && condOf(job) !== null ? `only when ${condOf(job)}; ` : '';
    const body = [];
    for (const r of runs) {
      const vars = r.vars ? ` with ${Object.entries(r.vars).filter(([, v]) => typeof v !== 'object').map(([k, v]) => `${k}=${v}`).join(', ')}` : '';
      body.push(msg(RUNNER, r.role, labelName(`Start${r.role}`), `${after}${only}${typeof job.name === 'string' ? `${job.name}: ` : ''}${what}${vars}`));
      const outcome = `conclusion success${only ? ', skipped' : ''} or failure${job['continue-on-error'] === true ? '; failure does not fail the workflow' : ''}`;
      body.push(msg(r.role, RUNNER, labelName(`${r.role}Done`), `${outcome}${object(job.outputs) ? `; outputs ${Object.keys(job.outputs).join(', ')}` : ''}`));
    }
    return { body, runs };
  };
  for (const g of groups) {
    const built = g.ids.map((id) => ({ id, ...jobBody(id, !branching) }));
    const body = built.flatMap((b) => b.body);
    if (g.cond === null || !branching) { steps.push(...body); continue; }
    steps.push({ decision: { by: RUNNER, branches: [
      { when: g.cond, steps: body },
      { when: `not (${g.cond})`, steps: built.flatMap((b) => b.runs.map((r) => msg(RUNNER, r.role, labelName(`Skip${r.role}`), `job ${b.id} skipped: its if is false`))) },
    ] } });
  }
  if (parallel || order.length > 1) notes.push('jobs and matrix entries that GitHub may run in parallel are checked in one sequential order');
  const name = pascal(doc.name, 'GitHubWorkflow');
  return {
    workflow_name: name,
    description: clip(`GitHub Actions workflow "${doc.name ?? name}"${on.length ? `, triggered on ${on.join(', ')}` : ''}. Runner is GitHub Actions; every other role is a job.`),
    steps,
  };
}

// ---------------------------------------------------------------- agent-sre runbooks

function runbookSteps(rb, at, labelName, roles) {
  const out = [];
  const steps = rb.steps.filter(object);
  if (!steps.length) throw new Error(`${at}.steps: a runbook needs at least one step`);
  steps.forEach((s, i) => {
    const step = labelName(pascal(s.name, `Step${i + 1}`));
    const action = `${s.action ?? s.name ?? ''}${s.timeout_seconds ? ` (timeout ${s.timeout_seconds} s)` : ''}`;
    const run = [msg('Responder', 'AgentSre', step, action)];
    if (s.rollback_action) {
      run.push({ decision: { by: 'AgentSre', branches: [
        { when: `${step} succeeded`, steps: [msg('AgentSre', 'Responder', labelName(`${step}Succeeded`), 'step result')] },
        { when: `${step} failed`, end: true, steps: [
          msg('AgentSre', 'Responder', labelName(`${step}Failed`), 'step error'),
          msg('Responder', 'AgentSre', labelName(`Rollback${step}`), s.rollback_action),
          msg('AgentSre', 'Responder', labelName(`${step}RolledBack`), 'rollback result; the runbook stops'),
        ] },
      ] } });
    } else {
      run.push(msg('AgentSre', 'Responder', labelName(`${step}Result`), 'step result'));
    }
    if (s.requires_approval === true) {
      roles.add('Approver');
      out.push(msg('Responder', 'Approver', labelName(`Approve${step}Request`), `approval needed: ${action}`));
      out.push({ decision: { by: 'Approver', branches: [
        { when: `${step} approved`, steps: [msg('Approver', 'Responder', labelName(`${step}Approved`), 'go ahead'), ...run] },
        { when: `${step} rejected`, end: true, steps: [msg('Approver', 'Responder', labelName(`${step}Rejected`), 'the runbook stops')] },
      ] } });
    } else {
      out.push(...run);
    }
  });
  return out;
}

function fromRunbooks(doc) {
  const books = doc.runbooks.filter((r) => object(r) && Array.isArray(r.steps));
  const labelName = namer(new Set());
  const roles = new Set(['Responder', 'AgentSre']);
  const bodies = books.map((rb, i) => runbookSteps(rb, `runbooks[${i}]`, labelName, roles));
  const trig = (rb) => (Array.isArray(rb.trigger_conditions) ? rb.trigger_conditions : [])
    .map((t) => (object(t) ? [t.type, t.severity].filter(Boolean).join(' ') : String(t))).join(' or ');
  const steps = books.length === 1 ? bodies[0] : [{ decision: { by: 'Responder', branches: books.map((rb, i) => ({
    when: clip(`${rb.id || rb.name || `runbook ${i + 1}`}${trig(rb) ? ` on ${trig(rb)}` : ''}`), steps: bodies[i] })) } }];
  const first = books[0];
  const name = pascal(books.length === 1 ? (first.name || first.id) : 'Runbooks', 'Runbook');
  return {
    workflow_name: name,
    description: clip(`agent-sre runbook${books.length > 1 ? 's' : ''} ${books.map((b) => b.id || b.name).join(', ')}. ${first.description || ''} ` +
      `Responder runs the runbook, AgentSre executes each action${roles.has('Approver') ? ', Approver approves the steps marked requires_approval' : ''}.`),
    steps,
  };
}

// nuScr has no join after a choice: the rest of the process goes into every branch that does not end
function tailForm(steps) {
  const i = steps.findIndex((s) => s.decision);
  if (i < 0) return steps;
  const rest = steps.slice(i + 1);
  const d = steps[i].decision;
  const branches = d.branches.map((b) => ({ ...b, steps: tailForm([...b.steps, ...(b.end ? [] : structuredClone(rest))]) }));
  return [...steps.slice(0, i), { decision: { ...d, branches } }];
}

// a ProtoGuard workflow for a recognised toolkit-style document, or null when the document is not one
function adapt(doc) {
  const format = detect(doc);
  if (!format) return null;
  const notes = [];
  const workflow = format === 'github-actions' ? fromGitHubActions(doc, notes) : fromRunbooks(doc);
  workflow.steps = tailForm(workflow.steps);
  return { format, workflow, notes };
}

module.exports = { adapt, detect, pascal };
