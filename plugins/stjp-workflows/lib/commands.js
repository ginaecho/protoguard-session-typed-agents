'use strict';
// The stjp commands. Each takes parsed arguments and returns { lines, code }.
const fs = require('fs');
const path = require('path');
const bounds = require('./bounds');
const { compile, roleView, withHonestOptions } = require('./compile');
const config = require('./config');
const confidence = require('./confidence');
const engine = require('./engine');
const format = require('./format');
const intent = require('./intent');
const facts = require('./facts');
const needs = require('./needs');
const knowledge = require('./knowledge');
const checker = require('./checker');
const input = require('./input');
const { projectRoot } = require('./paths');
const programRoles = require('./program-roles');
const { createBackend } = require('./roles');
const runtime = require('./runtime');
const sessions = require('./sessions');
const workflows = require('./workflows');
const { validateWorkflow } = require('./validation');

const ok = (...lines) => ({ lines, code: 0 });
const refuse = (code, ...lines) => ({ lines, code });
const roleList = (value) => String(value || '').split(',').map((r) => r.trim()).filter(Boolean);
const sameRoles = (a, b) => [...a].sort().join() === [...b].sort().join();
const staticProblems = (workflow, roles) => {
  const result = compile(workflow, roles);
  return result.ok ? [] : result.errors;
};

function help() {
  return ok(
    'stjp — session-typed workflows for a group of subagents (nuScr-validated, cached, gated).',
    '',
    '  stjp setup [--from live.bc.js]          install nuScr (checksum-verified) and Node deps',
    '  stjp workflows                          list cached validated workflows',
    '  stjp plan --task "<kind>" --roles A,B --workflow w.json [--scope project|user|both]',
    '      [--replace]   only to replace a stored workflow that does not fit the task',
    '                                          one step: look up the cache; on a miss, compile the',
    '                                          workflow to nuScr in code, validate it and cache it',
    '      [--intent intent.txt]               every rule-like sentence of the intent must be in the',
    '                                          JSON\'s "rules" or "not_rules" (with a reason); a stored',
    '                                          workflow is a hit only when its JSON accounts for them',
    '  stjp sentences --intent intent.txt      the intent\'s rule-like sentences, numbered, to account',
    '                                          for in "rules" / "not_rules" before writing the workflow',
    '  stjp plan --task "<kind>" --roles A,B   look up the cache only',
    '  stjp plan --task "<kind>" --roles A,B --file p.nuscr   hand-written nuScr: validate and cache',
    '  stjp check <file.nuscr|yaml|json> | --workflow w.yaml   validate only (JSON also supported)',
    '                                          ACS policies: structure/references only; external checks unresolved',
    '      [--feedback full|compact]           compact compiler output keeps exact diagnostics on disk',
    '                                          also available through STJP_FEEDBACK (default full)',
    '  stjp diagnostic <id>                    retrieve an exact diagnostic; verify its content hash',
    '  stjp code-check --file <code> --reading reading.json    a program in any language: tie your reading of its',
    '                                          interaction to the code line by line, then check and repair it',
    '  stjp code-rewrite --file <code> --edits edits.json      apply your line edits to a copy; only the notices may be added',
    '  stjp code-confirm --file <code> --reading readback.json [--write]   compare a second reading with the accepted',
    '                                          workflow; --write (after the user agrees) changes the file',
    '  stjp analyze --workflow w.json --intent intent.txt   structured static validation evidence (JSON)',
    '  stjp preflight <workflow-id>             check real tool connections without starting agents',
    '  stjp link                               list the links, and the MCP servers this project declares',
    '  stjp link <name> --mcp <server|url> [--tool <tool>] [--tools Label=tool,...]',
    '  stjp link <name> --script <file> | --function <file>:<function>',
    '                                          link the tool or process a workflow names in "via" to a real',
    '                                          MCP tool, script or function, and check it at once',
    '  stjp start <workflow-id>                start a session: contracts + who may act now',
    '  stjp run <workflow-id> --briefs <f.json> [--model <id>]',
    '  stjp run --task "<kind>" --roles A,B [--workflow w.json] [--intent intent.txt] --briefs <f.json>',
    '                                          looks the workflow up first; on a miss, compiles w.json',
    '                                          (checked against the intent, as in plan) and stores it',
    '      [--use <id>]                         when two or more stored workflows fit, they are shown first;',
    '                                          --use <id> picks the one that fits this case, and it runs',
    '      [--replace]                          it does not fit: compile --workflow instead',
    '                                          run the whole session in code (scheduler, gate,',
    '                                          ledger); an LLM is called only to act as a role',
    '      [--again "<reason>"]                a completed session is final: a new run of the same',
    '                                          workflow in this project is refused unless it says why',
    '      [--confidence on|off] [--confidence-threshold 0.7] [--confidence-retries 2]',
    '                                          optional confidence gate (off by default): a',
    '                                          decision below the threshold is made again; if it',
    '                                          stays low, the run stops UNDECIDED',
    '  stjp next                               scheduler: who may act now, what each may send',
    '  stjp send <From> <To> <Label> [payload] gate: admit or reject one message',
    '  stjp history <Role> | status | sessions | end [--force]',
    '  stjp config [enforcement hard|advisory] [--user]',
    '  stjp config [confidence on|off | confidence_threshold <0-1> | confidence_retries <n>] [--user]',
    '  stjp config escape on|off [--user]      a role may answer {"blocked": "<reason>"} (on by default)',
    '',
    'With several active sessions, add --session <id>.');
}

async function setup(args) {
  const { target, sha, already } = await require('./setup').setup(
    { from: args.from, force: args.force, allowOtherBuild: args['allow-other-build'] },
    (line) => process.stdout.write(`${line}\n`));
  return ok(already ? `nuScr ready: ${target} (sha256 ${sha.slice(0, 12)}…); already set up, nothing to do.`
    : `nuScr ready: ${target} (sha256 ${sha.slice(0, 12)}…); self-test passed.`);
}

async function check(args) {
  const file = args.workflow || args._[0];
  if (!file) return refuse(1, 'usage: stjp check <protocol or YAML/JSON file> | --workflow <file>');
  let parsed;
  try { parsed = input.read(fs.readFileSync(file, 'utf8')); }
  catch (e) { return refuse(1, `Cannot read ${file}: ${e.message}`); }
  if (!parsed.ok) return refuse(1, ...parsed.errors);
  if (parsed.kind === 'policy') {
    const r = input.validatePolicy(parsed);
    return { code: r.ok ? 0 : 1, lines: input.policyLines(r) };
  }
  if (parsed.kind === 'workflow' && !args.workflow) return check({ ...args, workflow: file });
  if (args.workflow) {
    const { c, r } = await compileChecked(args.workflow, roleList(args.roles));
    if (!c.ok) {
      return refuse(1, 'REJECTED: the workflow has problems; fix them and run the same command again:',
        ...c.errors.map((e) => `  - ${e}`));
    }
    if (!r.ok) return refuse(1, 'REJECTED by the ProtoGuard checker (the compiled protocol; please report this as a plugin bug):', r.error, '', c.source);
    return ok(`ACCEPTED by the ProtoGuard checker: the workflow compiles to protocol ${r.protocol}, roles ${r.roles.join(', ')}.`, '', c.source);
  }
  const r = await checker.validate(fs.readFileSync(file, 'utf8'));
  if (!r.ok) return refuse(1, 'REJECTED:', r.error);
  return ok(`ACCEPTED by the ProtoGuard checker${r.repaired ? ` (${r.repaired} branch notices added)` : ''}: protocol ${r.protocol}, roles ${r.roles.join(', ')}`, '', format.contracts(r));
}

async function analyze(args) {
  let text;
  let checked;
  if (args.input === '-') {
    const input = JSON.parse(fs.readFileSync(0, 'utf8'));
    if (input.intent !== null && typeof input.intent !== 'string') return refuse(1, 'analyze input needs intent text or explicit null for workflow-only validation');
    text = input.intent;
    checked = await validateWorkflow(input.workflow, [], { requireRules: true });
  } else {
    if (!args.workflow || !args.intent) return refuse(1, 'analyze requires --workflow and --intent');
    const it = readIntent(args);
    if (it.refusal) return it.refusal;
    text = it.text;
    checked = await compileChecked(args.workflow, roleList(args.roles), { requireRules: true });
  }
  const { c, r } = checked;
  const problems = c.ok
    ? [...intent.check(text, c.workflow).problems, ...foreignNumbers(c, text),
      ...needs.check(c.workflow, text).problems, ...redoChoices(c.redoLost)]
    : c.errors;
  const accepted = Boolean(c.ok && r && r.ok && !problems.length);
  return { code: accepted ? 0 : 1, lines: [JSON.stringify({
    ok: accepted, errors: [...problems, ...(r && !r.ok ? [r.error] : [])],
    source: c.source || '', projections: r && r.projections || {},
    protocol: r && r.protocol || null,
    runtime_verification: 'not_run', semantic_faithfulness: 'not_proven',
  })] };
}

function listWorkflows() {
  const all = workflows.list();
  if (!all.length) return ok('No cached workflows yet.');
  return ok('Cached validated workflows (reuse with: stjp start <id>):',
    ...all.map((w) => `  ${w.id}  [${w.cache}]  task: ${w.task}  roles: ${w.roles.join(', ')}  uses: ${w.uses || 0}`));
}

// The stored workflows for this task and role set, best first: the exact key (project cache,
// then user cache), then others with exactly this task and these roles. With an intent text (--intent), only
// one whose workflow JSON accounts for every rule-like sentence of the intent, and that was made
// for an intent with the same numbers and no other rules, is a hit: two intents with the same
// task and roles (a case with more business rules, or another limit) must not share one.
// Returns { hit, sentences } (sentences: how many the intent has; none without an intent), or
// { stale, missing, other } (stored, but not for this intent: the first one, the sentences it
// leaves out and the other differences), or {}.
function stored(task, roles, intentText = null, briefs = null) {
  const id = workflows.workflowId(task, roles);
  const all = [...workflows.findAll(id), ...workflows.similar(task, roles)
    .filter((w) => w.id !== id && w.task === task && sameRoles(w.roles, roles)).flatMap((w) => workflows.findAll(w.id))]
    .filter((w) => w.task === task && sameRoles(w.roles, roles));
  if (intentText === null) {
    const live = all.filter((w) => !w.unfit);
    const checked = live.map((w) => ({ w, errors: workflows.workflowJson(w) ? staticProblems(workflows.workflowJson(w), roles) : [] }));
    const one = checked.filter((x) => !x.errors.length).map((x) => x.w)
      .filter((w, i, xs) => xs.findIndex((x) => x.id === w.id) === i);
    return one.length ? { hit: one[0], hits: one } : checked.length
      ? { stale: checked[0].w, missing: [], unmet: checked[0].errors } : {};
  }
  let stale = null;
  const hits = [];
  for (const w of all) {
    const json = workflows.workflowJson(w);
    const found = json ? intent.check(intentText, json) : null;
    const other = json ? intent.mismatch(intentText, w.intent || null, json) : [];
    const unfit = json && briefs ? facts.materialMisfits(json, briefs) : [];
    const totals = json && briefs ? facts.aggregateThresholds(json, briefs, intentText) : [];
    const unmet = json ? [...staticProblems(json, roles), ...needs.check(json, intentText, briefs).problems, ...undeclaredOf(json, roles),
      ...facts.untypedMaterialFacts(json, briefs)] : [];
    if (!w.unfit && found && !found.problems.length && !other.length && !unfit.length && !totals.length && !unmet.length) {
      if (!hits.some((h) => h.id === w.id)) hits.push(w);
      continue;
    }
    if (!stale) {
      stale = { stale: w, withdrawn: w.unfit || null, other, unfit, totals, unmet, missing: found ? found.missing
        : ['(it was written by hand in nuScr, without workflow JSON, so the intent cannot be checked against it)'] };
    }
  }
  // every stored design that fits, the one that ran most first: the host chooses the one that handles this case
  // (stjp run --use <id>)
  hits.sort((a, b) => (b.uses || 0) - (a.uses || 0));
  if (hits.length) return { hit: hits[0], hits, sentences: intent.extract(intentText).length };
  return stale || {};
}

// the intent's rule-like sentences, given with a miss: a first draft that leaves one out is REJECTED, and the host
// pays a full round (its context re-read, the JSON rewritten); in our test runs 64 of 178 v0.2 runs had
// a REJECTED, most for sentences not accounted for
function ruleChecklist(intentText) {
  const items = intentText ? intent.extract(intentText) : [];
  if (!items.length) return [];
  return [`The intent has ${items.length} rule-like sentence(s). Account for each one in the workflow, quoted word for word: in ` +
    '"rules" when it says which messages must happen or in what order, else in "not_rules" with the reason:',
  ...items.map((s, i) => `    ${i + 1}. "${s}"`)];
}

// the line that says a hit was checked against the intent
const hitNote = (found) => (found.sentences === undefined ? []
  : [`The intent's ${found.sentences} rule-like sentence(s) are all accounted for in the stored workflow's "rules" / "not_rules".`]);
// the lines that say a stored workflow was not used because it does not fit the intent
const fmt = (n) => Number(n).toLocaleString('en-US', { maximumFractionDigits: 2 });
const staleLines = (found) => [...(found.missing.length ? [`The stored workflow ${found.stale.id} has these task and roles, ` +
  `but it does not account for ${found.missing.length} rule-like sentence(s) of this intent, so it is not used:`,
...found.missing.map((s, i) => `    ${i + 1}. "${s}"`)] : []),
...((found.other || []).length ? [`The stored workflow ${found.stale.id} has these task and roles, but it was made for ` +
  'another intent, so it is not used:', ...found.other.map((s) => `    - ${s}`)] : []),
...((found.unfit || []).length ? [`The stored workflow ${found.stale.id} has these task and roles, but it was made for other ` +
  'case material: these fields come from a sender\'s material that does not mention them, so it is not used:',
...found.unfit.map((u) => `    - ${u.label}.${u.field} (from ${u.from})`)] : []),
...(found.withdrawn ? [`The stored workflow ${found.stale.id} has these task and roles, but a run showed it unfit and it was withdrawn, ` +
  `so it is not used: ${found.withdrawn}`] : []),
...(found.totals || []).map((t) => `The stored workflow ${found.stale.id} has these task and roles, but it compares ` +
  `${t.label}.${t.field} once with the intent's threshold ${fmt(t.threshold)} while the case material lists items on both sides of it ` +
  `(e.g. ${fmt(t.above)} and ${fmt(t.below)}), so it is not used` +
  `${t.override_refused ? ` (${t.override_refused.slice(0, 200)})` : ''}:`),
...((found.unmet || []).length ? [`The stored workflow ${found.stale.id} has these task and roles, but a role in it acts without ` +
  'the information this intent or these briefs say it works from, so it is not used:', ...found.unmet.map((u) => `    - ${u}`)] : [])];

const runHint = (id) => `  stjp run ${id} --briefs <briefs.json> --model <your model id>`;

function lookup(task, roles, found, intentFile, intentText = null) {
  const hit = found.hit;
  if (hit) {
    return ok(`CACHE HIT: validated workflow ${hit.id} (task "${hit.task}", validated by the ProtoGuard checker, used ${hit.uses || 0} times).`,
      ...hitNote(found), 'No drafting needed. Run the team with:', runHint(hit.id));
  }
  return ok(...(found.stale ? staleLines(found) : [`CACHE MISS: no validated workflow for "${task}" with roles ${roles.join(', ')}.`]),
    'Write the team workflow as JSON (the format in reference/workflow.md next to the skill\'s SKILL.md), then compile, validate and cache it in one step:',
    `  stjp plan --task "${task}" --roles ${roles.join(',')} --workflow <path>.json` + (intentFile ? ` --intent ${intentFile}` : ''),
    ...ruleChecklist(intentText));
}

async function validateAndCache(task, roles, file, scope) {
  const r = await checker.validate(fs.readFileSync(file, 'utf8'));
  if (r.input && r.input.kind === 'policy') return refuse(1, 'A governance policy has no MPST workflow to cache or run. Use stjp check for structure and reference checks.');
  if (!r.ok) return refuse(1, 'REJECTED; repair the protocol and run the same command again:', r.error);
  const source = r.source;
  if (!sameRoles(r.roles, roles)) {
    return refuse(1, `REJECTED: the protocol's roles (${r.roles.join(', ')}) differ from --roles (${roles.join(', ')}).`);
  }
  const loopBounds = bounds.parseBounds(source);
  const analysis = { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: loopBounds,
    boundGroups: bounds.parseBoundGroups(source), notices: r.notices || {} };
  const problems = boundProblems(source, analysis, loopBounds);
  if (problems.length) {
    return refuse(1, 'REJECTED: the ProtoGuard checker accepts the protocol, but it may never end:', ...problems.map((p) => `  - ${p}`),
      'Repair the protocol and run the same command again.');
  }
  const saved = workflows.save({ task, roles, source, analysis, scope });
  return ok(`ACCEPTED by the ProtoGuard checker and cached as ${saved.id} (${scope || 'project + user'} cache).`,
    'Run the team with:', runHint(saved.id));
}

// loop bounds of a hand-written protocol: the global check on the text; the per-role check on
// the EFSMs only when the text uses syntax the global check does not read
function boundProblems(source, analysis, loopBounds) {
  const global = bounds.checkSource(source, loopBounds);
  if (!global) return bounds.check(analysis, loopBounds);
  const labels = new Set(Object.values(analysis.efsms).flatMap((e) => e.transitions.map((t) => t.label)));
  return [...global, ...Object.keys(loopBounds).filter((l) => !labels.has(l))
    .map((l) => `@max names ${l}, which is not a message of this protocol.`)];
}

// a workflow that is stored (requireRules) also has its honest stops checked (compile option stopChecks)
function compileFile(file, roles, options) {
  if (options && options.requireRules && options.stopChecks === undefined) options = { ...options, stopChecks: true };
  let wf;
  try {
    wf = input.readWorkflow(fs.readFileSync(file, 'utf8'));
  } catch (e) {
    return { ok: false, errors: [`cannot read ${file} as a YAML/JSON workflow: ${e.message}`] };
  }
  return { workflow: wf, ...compile(wf, roles, options) };
}

// compile and validate: the ProtoGuard checker (nuScr projects), then the global loop-bound check (a checker accepts a protocol that
// can stall once its loop limits are used up). When a loop had to be unrolled and the smaller
// form fails, the other form is tried. A workflow whose loops cannot end is rejected with the
// reason, so the host can fix the JSON.
// requireRules: `stjp plan --workflow` (which stores the workflow) requires the intent's rules;
// `stjp check --workflow` only validates and checks the rules that are given
// the light form (fewer branch notices, see compile step 4) is tried first; when it does not compile
// or validate, today's form is used, and a problem that remains is reported from that form
async function compileChecked(file, roles, opts = {}) {
  let workflow;
  try {
    workflow = input.readWorkflow(fs.readFileSync(file, 'utf8'));
  } catch (e) {
    return { c: { ok: false, errors: [`cannot read ${file} as a YAML/JSON workflow: ${e.message}`] } };
  }
  return validateWorkflow(workflow, roles, { ...opts,
    checkCompiled: c => foreignNumbers(c, opts.intentText ?? null) });
}

// the workflow path: compile in code, validate once with nuScr, cache
// the numbers a condition or check names that are not numbers of the intent (0 and 1 are free)
// counts the intent writes in words ("at most twice", "the second inspection") are numbers of the intent too
const NUMBER_WORDS = { one: 1, once: 1, first: 1, two: 2, twice: 2, second: 2, three: 3, thrice: 3, third: 3, four: 4,
  fourth: 4, five: 5, fifth: 5, six: 6, sixth: 6, seven: 7, eight: 8, nine: 9, ten: 10 };
function foreignNumbers(c, intentText) {
  if (intentText === null) return [];
  const own = new Set(intent.values(intentText).map(Number));
  for (const w of String(intentText).toLowerCase().split(/[^a-z]+/)) if (NUMBER_WORDS[w]) own.add(NUMBER_WORDS[w]);
  const out = [];
  for (const src of [...Object.values(c.conditions || {}), ...Object.values(c.checks || {}).flat()]) {
    const bad = (String(src).match(/(?<![\w.'"])\d+(?:\.\d+)?(?![\w'"])/g) || []).map(Number)
      .filter((n) => n !== 0 && n !== 1 && !own.has(n));
    if (bad.length) out.push(`"${src}" uses ${[...new Set(bad)].join(', ')}, which is not a number of the intent; ` +
      'write the intent\'s own limit, or compare fields with each other');
  }
  return [...new Set(out)];
}

async function compileAndCache(task, roles, file, scope, intentText = null, briefs = null, replaceReason = null) {
  const { c, r } = await compileChecked(file, roles, { requireRules: true, intentText });
  const unmet = c.workflow ? [...needs.check(c.workflow, intentText, briefs).problems, ...facts.untypedMaterialFacts(c.workflow, briefs)] : [];
  const undeclared = c.ok ? redoChoices(c.redoLost) : [];
  // a per-item threshold applied to a total is refused before it is stored and reused
  const totals = c.workflow && briefs ? facts.aggregateThresholds(c.workflow, briefs, intentText).map((t) =>
    `${t.label}.${t.field} is compared once with the intent's threshold ${fmt(t.threshold)} ("${t.sentence}") while the case material ` +
    `lists items on both sides of it (for example ${fmt(t.above)} and ${fmt(t.below)}): the intent's sentence does not speak of a ` +
    'total, so the rule applies to each item. Decide per item: put the message (and its decision) in a loop over the items, with ' +
    'the item\'s own amount as the field, one round per item. If the intent says the threshold applies to a total, quote that ' +
    'passage of the intent in "aggregate" (an override that does not quote the intent is not accepted).' +
    (t.override_refused ? ` Refused: ${t.override_refused.slice(0, 200)}` : '')) : [];
  if (!c.ok || unmet.length || undeclared.length || totals.length) {
    return { error: refuse(1, 'REJECTED: the workflow has problems; patch only these points in the JSON (edit them in place, do not rewrite the file) and run the same command again:',
      ...(c.ok ? [] : c.errors).map((e) => `  - ${e}`), ...unmet.map((e) => `  - ${e}`), ...undeclared.map((e) => `  - ${e}`), ...totals.map((e) => `  - ${e}`)) };
  }
  if (roles.length && !sameRoles(c.roles, roles)) {
    return { error: refuse(1, `REJECTED: the workflow's roles (${c.roles.join(', ')}) differ from --roles (${roles.join(', ')}).`) };
  }
  if (!r.ok) {
    return { error: refuse(1, 'REJECTED by the ProtoGuard checker. The compiler produced a protocol it does not accept even after its repair; this is a plugin bug.',
      'Report it; meanwhile you can write the protocol by hand: stjp plan ... --file <p.nuscr>', r.error) };
  }
  const analysis = runtimeAnalysis(c, r, intentText);
  const saved = workflows.save({ task, roles: c.roles, source: c.source, analysis, scope, workflowJson: c.workflow,
    intent: intentText === null ? undefined : intent.madeFor(intentText), replaceReason });
  return { saved, compiled: c };
}

function runtimeAnalysis(c, r, intentText = null) {
  return { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
    notices: c.notices, descriptions: c.descriptions, descriptionsBy: c.descriptionsBy || {}, origin: 'workflow', honest: Boolean(c.honest),
    boundGroups: c.boundGroups || {}, relays: c.relays || {}, stopMarks: c.stopMarks || {}, restatements: c.restatements || {},
    facts: c.facts || {}, checks: c.checks || {}, conditions: c.conditions || {}, roleKinds: c.roleKinds || {},
    carries: needs.carriesOf(c.workflow),
    // what each role knows: its part of the protocol and the intent's sentences that concern it (lib/knowledge.js)
    knowledge: knowledge.knowledgeOf(c.workflow, intentText, c.roles).roles,
    views: Object.fromEntries(c.roles.map((role) => [role, roleView(c.honest ? withHonestOptions(c.workflow, { keepIndependent: c.keepIndependent !== false, ...(Number.isInteger(c.redo) ? { redo: c.redo } : {}), autoNotYet: Boolean(c.autoNotYet), restateNotYet: Boolean(c.restateNotYet), returnInput: Boolean(c.returnInput), helper: c.helper || null, redoScope: c.redoScope || undefined, redoEncoding: c.redoEncoding || undefined }) : c.workflow, role)])) };
}

// A role that cannot go on asks the role that fed it again (the redo), except for an outcome: a payment sent again
// could pay twice. A label a rule names only as its condition ("after X") counts as an outcome by default, which keeps
// it safe but stops its decider at once. Whether asking for it again changes an outcome is the intent's to say, so the
// workflow must say it: "outcomes" keeps the stop, "not_outcomes" (with the reason) lets the decider ask again.
// a stored workflow made before the workflow had to say it: the same question, so it is not reused unanswered
function undeclaredOf(json, roles) {
  try { const c = compile(json, roles, {}); return c.ok ? redoChoices(c.redoLost) : []; } catch (e) { return []; }
}
function redoChoices(lost = []) {
  const by = new Map();
  for (const x of lost) by.set(x.label, [...(by.get(x.label) || []), x]);
  return [...by.entries()].map(([label, xs]) => `${label} counts as an outcome only because a rule cites it, so ${[...new Set(xs.map((x) => x.role))].join(' and ')} cannot ask ${[...new Set(xs.map((x) => x.from))].join(' or ')} ` +
    `for it again when it cannot go on, and the process stops at once. Say which it is: a result of the process (sending it again ` +
    `would act twice, like a payment): add "${label}" to "outcomes"; or information that may be asked for again (findings, a ` +
    `report, a quote): add {"label": "${label}", "reason": "..."} to "not_outcomes".`);
}

// steps the compiler added to keep the rules (they are in the cached workflow, not in the file)
const addedSteps = (compiled, file) => ((compiled.repaired || []).length
  ? [`The compiler added ${compiled.repaired.length} step(s) to keep the rules (the cached workflow has them; ${file} does not):`,
    ...compiled.repaired.map((f) => `  - ${f.label} for rule "${f.rule}", ${f.where}`)] : []);

async function planWorkflow(task, roles, file, scope, found, intentText = null) {
  const hit = found.hit;
  if (hit) {
    return ok(`CACHE HIT: validated workflow ${hit.id} (task "${hit.task}", validated by the ProtoGuard checker, used ${hit.uses || 0} times).`,
      `Use it as it is: it passed nuScr and the plugin's checks. ${file} was not compiled; do not compile it again.`,
      ...hitNote(found), 'Run the team with:', runHint(hit.id));
  }
  const out = await compileAndCache(task, roles, file, scope, intentText);
  if (out.error) return out.error;
  const { saved, compiled } = out;
  const limits = [...new Set(Object.values(compiled.bounds))];
  const loops = Object.keys(compiled.bounds).length
    ? [`${Object.keys(compiled.bounds).length} repeat branches limited to ${limits.join(' or ')} rounds`] : [];
  return ok(`ACCEPTED by the ProtoGuard checker and cached as ${saved.id} (${scope || 'project + user'} cache).`,
    `Compiled from ${file} in code: ${compiled.lines} protocol lines; ${Object.keys(compiled.notices).length} branch notices ` +
    '(the program sends them; no role is asked)' + (loops.length ? `; ${loops[0]}` : '') + '.',
    ...addedSteps(compiled, file), 'Run the team with:', runHint(saved.id));
}

// --intent <file>: { text } (null without --intent), or { refusal } when the file cannot be read
// (on a hit too: the hit is checked against the intent)
function readIntent(args) {
  if (!args.intent) return { text: null };
  if (args.intent === true) return { refusal: refuse(1, '--intent needs a file: --intent <intent.txt>') };
  try {
    return { text: fs.readFileSync(args.intent, 'utf8').replace(/^﻿/, '') };
  } catch (e) {
    return { refusal: refuse(1, `cannot read the intent file ${args.intent}: ${e.message}`) };
  }
}

// --intent <file>: when the workflow file is compiled, every rule-like sentence of the intent
// must be in its "rules" or "not_rules" (see intent.js). Returns { refusal } listing what is not
// accounted for, with the compiler's own problems, so that one fix covers both; or { note }
// (a line for the output) when all is accounted for; {} without --intent.
function intentCheck(args, roles, briefs = null) {
  if (!args.intent || !args.workflow) return {};
  const { text, refusal } = readIntent(args);
  if (refusal) return { refusal };
  let wf;
  try {
    wf = input.readWorkflow(fs.readFileSync(args.workflow, 'utf8'));
  } catch (e) { return {}; }                                  // the compile step reports unreadable input
  const found = intent.check(text, wf);
  if (!found.problems.length) {
    return { note: `The intent's ${found.sentences.length} rule-like sentence(s) are all accounted for in "rules" / "not_rules".` };
  }
  const c = compileFile(args.workflow, roles, { requireRules: true });
  return { refusal: refuse(1, 'REJECTED: the workflow has problems; patch only these points in the JSON (edit them in place, do not rewrite the file) and run the same command again:',
    ...(c.ok ? [] : c.errors.map((e) => `  - ${e}`)),
    ...needs.check(wf, text, briefs).problems.map((e) => `  - ${e}`),
    ...found.problems.map((p) => (p.startsWith('    ') ? p : `  - ${p}`))) };
}

// the intent's rule-like sentences, numbered, before the workflow is written: each one is quoted
// word for word in a rule's "rule" or in "not_rules" (the same extraction `plan --intent` checks)
function ruleSentences(args) {
  if (!args.intent) return refuse(1, '--intent intent.txt is required: stjp sentences --intent intent.txt');
  const it = readIntent(args);
  if (it.refusal) return it.refusal;
  const list = intent.extract(it.text);
  if (!list.length) return ok('The intent has no rule-like sentence; "rules" may be an empty list.');
  return ok(`${list.length} rule-like sentence(s) of the intent. Quote each one word for word, whole, in a rule's "rule" ` +
    '(with the messages that carry it out in "enforced_by") or in "not_rules" with the reason it is not about messages:',
  ...list.map((t, i) => `  ${i + 1}. "${t}"`));
}

async function plan(args) {
  const roles = roleList(args.roles);
  if (!args.task) return refuse(1, '--task "<kind of subtask>" is required');
  const it = readIntent(args);
  if (it.refusal) return it.refusal;
  // the lookup; with --intent a stored workflow is a hit only when it accounts for the intent
  const found = !args.replace && roles.length >= 2 && (args.workflow || !args.file) ? stored(args.task, roles, it.text) : {};
  // a miss with --intent (or a stored workflow that does not fit it): the intent check comes first
  const checked = args.workflow && !found.hit ? intentCheck(args, roles) : {};
  if (checked.refusal) return checked.refusal;
  if (args.workflow) {
    const out = await planWorkflow(args.task, roles, args.workflow, args.scope, found, it.text);
    if (out.code !== 0) return out;
    return { ...out, lines: [out.lines[0], ...(found.stale ? staleLines(found) : []), ...out.lines.slice(1),
      ...(checked.note ? [checked.note] : [])] };
  }
  if (roles.length < 2) return refuse(1, '--roles needs at least two comma-separated role names');
  return args.file ? validateAndCache(args.task, roles, args.file, args.scope) : lookup(args.task, roles, found, args.intent, it.text);
}

function start(args) {
  const id = args._[0];
  const wf = id && workflows.find(id);
  if (!wf) return refuse(1, `no cached workflow ${id || '(none given)'}; see: stjp workflows`);
  const roleKinds = programRoles.resolveRoleKinds(workflows.workflowJson(wf), wf.analysis);
  if (Object.values(roleKinds).some((s) => s.executor === 'connection' || s.executor === 'python')) {
    return refuse(1, 'Connected or executable tools require stjp run, which checks access before any role starts. Manual sends do not execute these tools.');
  }
  workflows.markUsed(wf);
  const session = engine.newSession({ id: sessions.newId(wf.task), workflow: wf, analysis: wf.analysis,
    enforcement: config.get().enforcement });
  sessions.save(session);
  sessions.activate(session.id);
  return ok(`SESSION ${session.id} started for workflow ${wf.id} (task: ${wf.task}; enforcement: ${session.enforcement}).`,
    'Give each subagent ONLY its own local contract and its allowed sends. Put [stjp:<Role>] in the',
    'description of every subagent launch, and have the subagent answer with ONE JSON object:',
    '  {"to": "<Role>", "label": "<Label>", "payload": "<value>"}', '',
    format.contracts(wf.analysis), '', ...format.frontier(session));
}

async function preflight(args) {
  const wf = args._[0] && workflows.find(args._[0]);
  if (!wf) return refuse(1, 'Give a cached workflow id; see: stjp workflows');
  const roleKinds = programRoles.resolveRoleKinds(workflows.workflowJson(wf), wf.analysis);
  const backend = programRoles.withProgramRoles({}, roleKinds);
  const checked = { log: [] };
  try {
    if (backend.preflight) await backend.preflight(checked);
    return ok(`PREFLIGHT PASSED: ${checked.log.length} real external connection(s) checked; no agents were started.` +
      (checked.log.length ? '' : ' No remote access was proved.'),
      ...checked.log.map((e) => `${e.role}: ${e.via}; ${e.resources.join(', ')}` +
        (e.authentication ? `; authentication: ${e.authentication.method}, profile: ${e.authentication.profile}` : '')));
  } catch (e) { return refuse(1, e.message); } finally { if (backend.close) await backend.close().catch(() => {}); }
}

// stjp link: the operator links the name a workflow gives in "via" to a real tool or process
async function link(args) {
  const connections = require('./connections');
  const mcp = require('./connectors/mcp');
  const name = args._[0];
  const forms = ['  stjp link <name> --mcp <server|url> --tool <tool>   (or --tools Label=tool,Label2=tool2)',
    '  stjp link <name> --script <file>', '  stjp link <name> --function <file>:<function>'];
  if (!name) {
    const links = Object.entries(connections.readBindings());
    const servers = Object.entries(mcp.declaredServers());
    const what = (b) => (b.type === 'mcp' ? `${b.server || b.url || (b.command || []).join(' ')} ${b.tool || JSON.stringify(b.tools)}`
      : b.type === 'function' ? `${b.path}:${b.function}` : b.path || '');
    return ok(`LINKS in ${connections.connectionsFile()}:`,
      ...(links.length ? links.map(([n, b]) => `  ${n}: ${b.type} ${what(b)}`.trimEnd()) : ['  (none)']),
      'MCP servers this project declares (.mcp.json, .vscode/mcp.json):',
      ...(servers.length ? servers.map(([n, s]) => `  ${n}: ${s.url || s.command.join(' ')}  (${s.from})`) : ['  (none)']),
      'To link the name a workflow gives in "via":', ...forms);
  }
  if (!/^[a-z][a-z0-9_]*$/.test(name)) return refuse(1, `"${name}" is not a link name: use the lowercase name the workflow gives in "via", such as issue_search`);
  let binding;
  if (typeof args.mcp === 'string') {
    binding = /^https?:\/\//.test(args.mcp) ? { type: 'mcp', url: args.mcp } : { type: 'mcp', server: args.mcp };
    if (typeof args.tool === 'string') binding.tool = args.tool;
    if (typeof args.tools === 'string') binding.tools = Object.fromEntries(args.tools.split(',').map((p) => p.split('=').map((x) => x.trim())));
  } else if (typeof args.script === 'string') binding = { type: 'script', path: args.script };
  else if (typeof args.function === 'string' && args.function.lastIndexOf(':') > 1) {
    const at = args.function.lastIndexOf(':');
    binding = { type: 'function', path: args.function.slice(0, at), function: args.function.slice(at + 1) };
  } else return refuse(1, 'Say what to link to:', ...forms);
  const spec = { name, kind: 'tool', via: name, needs: [] };
  const chosen = binding.type !== 'mcp' || binding.tool || binding.tools;
  let connection;
  try {
    // without a tool, the link is not written: the server is asked what it offers
    connection = connections.connect(spec, { [name]: chosen ? binding : { ...binding, tool: '?' } });
    const report = await connection.preflight();
    const file = connections.saveBinding(name, binding);
    return ok(`LINKED ${name}: ${binding.type} ${report.resources.join(', ')} (checked; written to ${file}).`,
      `A workflow uses it with "roles": {"<Role>": {"kind": "tool", "via": "${name}"}} (or "kind": "process" with "outcomes").`);
  } catch (e) {
    const offers = !chosen && /It offers: (.*?)\. Next:/.exec(e.message);
    if (offers) return refuse(1, `The MCP server offers these tools: ${offers[1]}`, `Choose one: stjp link ${name} --mcp ${args.mcp} --tool <tool>`);
    return refuse(1, `NOT LINKED: ${e.message}`);
  } finally { if (connection) connection.close(); }
}

function next(args) {
  return sessions.update(args.session, (session) =>
    ok(`SESSION ${session.id} (task: ${session.task}), step ${session.step}`, ...format.frontier(session)));
}

function send(args) {
  const [from, to, label, ...rest] = args._;
  if (!label) return refuse(1, 'usage: stjp send <From> <To> <Label> [payload]');
  const payload = args.payload !== undefined ? String(args.payload) : rest.join(' ');
  return sessions.update(args.session, (session) => {
    const verdict = engine.send(session, from, to, label, payload);
    if (!verdict.admitted) {
      return refuse(2, `REJECTED by the STJP gate: ${verdict.reason}`,
        ...(verdict.allowed.length ? [`Re-prompt ${from}; it may send: ${verdict.allowed.map(format.action).join(' | ')}`] : []));
    }
    return ok(`ADMITTED #${verdict.step}: ${from} -> ${to} : ${label}(${payload})`, ...format.frontier(session));
  });
}

function history(args) {
  const role = args._[0];
  if (!role) return refuse(1, 'usage: stjp history <Role>');
  const seen = engine.history(sessions.load(args.session), role);
  return ok(...(seen.length ? seen.map(format.message) : ['(no messages)']));
}

function status(args) {
  const session = sessions.load(args.session);
  const st = engine.status(session);
  const state = st.complete ? 'complete' : st.stuck ? 'stuck' : 'in progress';
  return ok(`SESSION ${session.id}: ${state}; ${session.step} admitted, ${session.rejected} rejected`,
    ...session.roles.map((r) => `  ${r}: state ${session.states[r]}${engine.isFinal(session, r) ? ' (final)' : ''}` +
      (session.buffers[r].length ? `; buffered: ${session.buffers[r].map((m) => `${m.from}:${m.label}`).join(', ')}` : '')));
}

function listSessions() {
  const ids = sessions.active();
  return ok(...(ids.length ? ['Active sessions:', ...ids.map((id) => `  ${id}`)] : ['No active sessions.']));
}

function end(args) {
  const session = sessions.load(args.session);
  const st = engine.status(session);
  if (!st.complete && !args.force) {
    return refuse(1, `NOT COMPLETE: ${st.unfinished.join(', ')} not in a final state.`,
      'Continue with `stjp next`, or abandon with `stjp end --force`.');
  }
  session.ended = new Date().toISOString();
  session.outcome = st.complete ? 'complete' : 'abandoned';
  sessions.save(session);
  sessions.deactivate(session.id);
  return ok(`SESSION ${session.id} ended: ${session.outcome} (${session.step} admitted, ${session.rejected} rejected).`);
}

function configure(args) {
  if (!args._.length) return ok(JSON.stringify(config.get(), null, 2));
  const [key, value] = args._;
  const stored = config.set(key, value, args.user ? 'user' : 'project');
  return ok(`${key} = ${stored} (${args.user ? 'user' : 'project'} setting)`);
}

function transcript(session) {
  const run = session.run;
  const lines = [`# STJP run ${session.id}`, '', `workflow: ${session.workflow}`, `outcome: ${run.outcome}` +
    (run.error ? ` (${run.error})` : ''), `messages admitted: ${session.step}; rejected by the gate: ${session.rejected}`,
    `role LLM calls: ${run.total.calls}; tokens in ${run.total.input}, out ${run.total.output}; ${run.seconds} s`,
    ...confidenceLines(session),
    ...(session.again ? [`run again after the completed session(s) ${session.again.after.join(', ')}; ` +
      `reason: ${session.again.reason}`] : []), '',
    '## Messages (the ledger, in order)', ''];
  for (const e of session.log.filter((x) => ['send', 'low_confidence', 'stop', 'conflict_check', 'condition'].includes(x.kind))) {
    if (e.kind === 'condition') {
      lines.push(e.auto ? `(the program chose ${e.label} for ${e.role}: ${e.reason})` : `(closed for ${e.role}: ${e.label}, ${e.reason})`, '');
      continue;
    }
    if (e.kind === 'conflict_check') {
      lines.push(`(conflict check before ${e.role} sends ${e.label}: ${e.about}: ` +
        (e.error ? `no answer (${e.error}); not checked)` : `${e.conflict ? 'CONFLICT' : 'no conflict'}, p = ${e.p})`), '');
      continue;
    }
    lines.push(e.kind === 'send' ? format.message(e.own !== undefined ? { ...e, payload: e.own } : e) +
      (e.attached ? `\n(attached by the program, word for word: ${e.attached.map((a) => `${a.label} from ${a.from}` +
        (a.step ? ` (#${a.step})` : '')).join(', ')})` : '') +
      (e.by_code ? `\n(sent by the program: ${e.from} is a ${(session.roleKinds || {})[e.from] ? session.roleKinds[e.from].kind : 'program-played'} role)` : '') +
      (e.note ? `\n(${e.from}'s own reasons, kept in the ledger and not sent: ${e.note})` : '') +
      (e.confidence !== undefined ? `\n(confidence ${e.confidence})` : '')
      : e.kind === 'stop' ? `(${e.role} STOPPED the process (${e.outcome}): ${e.reason})`
        : `(${e.role} answered ${e.labels.join(', ')} with confidence ${e.score}, below ${e.threshold}: not delivered; decided again)`, '');
  }
  return `${lines.join('\n')}\n`;
}

// A completed session is final. Once this project has a session of the workflow that ended
// "complete", a new run is refused unless --again "<reason>" says why the team must run again;
// the reason goes into the new session's ledger. A session that failed, stalled or stopped
// does not block a new run. Returns { refusal } or { again } (null when this is not a repeat).
const FINAL_OUTCOMES = ['complete', 'unresolved', 'blocked', 'undecided'];

function rerunGuard(workflowId, againArg) {
  const reason = typeof againArg === 'string' ? againArg.trim() : '';
  if (againArg !== undefined && !reason) {
    return { refusal: refuse(1, '--again needs a reason: --again "<what changed since the completed session>"') };
  }
  // a result is final: complete, or an open decision the team reported honestly (unresolved,
  // blocked, undecided). A run that failed (role_failed, step_limit, livelock, stalled) is not.
  const done = sessions.completed(workflowId, FINAL_OUTCOMES);
  if (!done.length) return { again: null };
  const last = done[done.length - 1];
  if (!reason) {
    const open = last.outcome !== 'complete';
    return { refusal: refuse(1,
      `This session has a result, and it is final. Session ${last.id} ran workflow ${workflowId} ` +
      `(outcome ${String(last.outcome).toUpperCase()}${last.ended ? `, ${last.ended}` : ''}).`,
      `Report that result from its ledger: ${path.join(projectRoot(), 'runs', `${last.id}.md`)}`,
      (open ? 'An open decision is a result: report it with its reason. Do not add facts you were not given. '
        : 'Do not run the team again because you dislike the result. ') +
      'Only if the facts or the briefs changed with new information you were given, run it again with ' +
      '--again "<what changed>"; the reason is recorded in the new ledger.') };
  }
  return { again: { reason, after: done.map((s) => s.id) } };
}

// stjp run <workflow-id> | --task "<kind>" --roles A,B  --briefs <file.json> [--model <id>] [--backend copilot|claude]
//   [--again "<reason>"]   run again after a completed session (see rerunGuard)
// The code runs the whole session: scheduler, gate and ledger; LLM calls only act as roles.
async function runSession(args) {
  const id = args._[0];
  const roles = roleList(args.roles);
  const it = readIntent(args);
  if (it.refusal) return it.refusal;
  // by task and roles, with --intent: a stored workflow is a hit only when it accounts for the intent
  // the briefs, read first: a stored workflow is a hit only when its fields fit this run's case material
  let earlyBriefs = null;
  try { earlyBriefs = args.briefs ? JSON.parse(fs.readFileSync(args.briefs, 'utf8').replace(/^\uFEFF/, '')) : null; } catch (e) { earlyBriefs = null; }
  // --replace "<what in this case the stored designs do not handle>": its own workflow.json is compiled instead. A
  // redesign without a concrete misfit only adds a variant (and its cost): the reason is required and kept with it
  if (args.replace !== undefined && !id && (args.replace === true || !String(args.replace).trim())) {
    return refuse(1, '--replace needs the reason: --replace "<what in this case\'s material the stored design does not handle>"',
      '(for example: "the material lists three entries to classify one by one; the stored design classifies one total").',
      'If nothing in the material is left unhandled, run with --use <id> instead.');
  }
  const found = id || args.replace ? {} : args.task ? stored(args.task, roles, it.text, earlyBriefs) : {};
  let wf = id ? workflows.find(id) : found.hit || null;
  // two or more stored designs fit (they read the case differently: one total, or each item): before one runs, the host
  // checks which handles this case the way the material needs, and says so with --use <id>, or designs its own and runs
  // with --replace. One design that fits runs at once: the checks above (intent, material fit, static validation) already
  // passed, and an extra confirmation round cost the host about 40k tokens per reuse (Copilot test, 2026-10-26).
  const candidates = found.hits || (found.hit ? [found.hit] : []);
  const chosen = candidates.find((w) => w.id === args.use);
  if (wf && !id && chosen) wf = chosen;
  if (wf && !id && !chosen && candidates.length > 1) {
    const many = candidates.length > 1;
    return ok(`STORED WORKFLOW${many ? 'S' : ''} ${candidates.map((w) => w.id).join(', ')}: ${many ? 'they fit' : 'it fits'} this ` +
      'intent and these briefs (task, roles, rules, numbers, material fields), but ' + (many ? 'each was' : 'it was') +
      ' designed on another case. Check against the case material you hold before one runs.',
    ...candidates.flatMap((w) => [...(many ? ['', `${w.id} (ran ${w.uses || 0} times):`] : [`(it ran ${w.uses || 0} times)`]),
      ...require('./knowledge').designSummary(workflows.workflowJson(w) || {}),
      ...(w.replace_reason ? [`It was made because an earlier design did not fit: ${w.replace_reason}`] : [])]),
    '', `If ${many ? 'one of them handles' : 'it handles'} this case the way the material needs, run the same command with ` +
      `${many ? '--use <its id>' : `--use ${candidates[0].id}`}.`,
    `Only if ${many ? 'none handles' : 'it does not handle'} something this case's material holds (for example it handles one ` +
      'total where the material lists several items to handle one by one, or the other way round), write workflow.json ' +
      'yourself (reference/workflow.md, with your reading in "assumptions") and run the same command with ' +
      '--replace "<what in this material it does not handle>". A design that handles the case differently but correctly fits.');
  }
  // the one-command path (--task --roles --workflow): say first what happened to the JSON
  const first = [];
  // run first: --workflow names a file not written yet. On a hit the stored workflow is written there (the host need not
  // draft one); on a miss the host is told to write it
  const unwritten = Boolean(args.workflow && args.workflow !== true && !fs.existsSync(args.workflow));
  if (wf && !id && unwritten) {
    fs.writeFileSync(args.workflow, `${JSON.stringify(workflows.workflowJson(wf) || {}, null, 2)}\n`);
    first.push(`CACHE HIT: validated workflow ${wf.id} fits this intent, these briefs and, as you checked, this case; it was ` +
      `written to ${args.workflow} and the team runs on it now.`);
  } else if (wf && !id && args.workflow) {
    first.push(`CACHE HIT: validated workflow ${wf.id} is stored for these roles; it runs as it is ` +
      `(${args.workflow} was not compiled; do not change it to compile it again).`);
  }
  if (!wf && !id && args.task && unwritten) {
    return ok(...(found.stale ? staleLines(found) : [`CACHE MISS: no validated workflow for "${args.task}" with roles ${roles.join(', ')}.`]),
      `Write the team workflow as JSON to ${args.workflow} (read reference/workflow.md next to the skill's SKILL.md) and run the same command again:`,
      'it compiles the workflow, validates it with nuScr, stores it and runs the team.', ...ruleChecklist(it.text));
  }
  if (wf && !id) first.push(...hitNote(found));
  if (!wf && !id && args.task && args.workflow) {                // a miss (or a stored workflow not for this intent): compile
    const checked = intentCheck(args, roles, earlyBriefs);
    if (checked.refusal) return checked.refusal;
    const out = await compileAndCache(args.task, roles, args.workflow, args.scope, it.text, earlyBriefs,
      typeof args.replace === 'string' ? args.replace.trim() : null);
    if (out.error) {
      return /^REJECTED: the workflow's roles/.test(out.error.lines[0])
        ? { ...out.error, lines: [...out.error.lines, 'Use the same role names in --roles and in the JSON, then run the same command again.'] }
        : out.error;
    }
    // the copy just stored (it replaces the one with the same key and intent in that cache)
    const copies = workflows.findAll(out.saved.id);
    wf = copies.find((w) => w.cache === args.scope) || copies[0];
    first.push(`ACCEPTED by the ProtoGuard checker and cached as ${wf.id}; the team runs on it now.`, ...(found.stale ? staleLines(found) : []),
      ...(checked.note ? [checked.note] : []), ...addedSteps(out.compiled, args.workflow));
  }
  if (!wf && !id && args.task && !args.workflow) {                               // a miss: how to draft one
    return ok(...(found.stale ? staleLines(found) : [`CACHE MISS: no validated workflow for "${args.task}" with roles ${roles.join(', ')}.`]),
      'Write the team workflow as JSON (the format in reference/workflow.md next to the skill\'s SKILL.md) and run the same command with --workflow <path>.json:',
      'it compiles the workflow, validates it with nuScr, stores it and runs the team.', ...ruleChecklist(it.text));
  }
  if (!wf) return refuse(1, `no cached workflow ${id || '(give an id, or --task and --roles)'}; see: stjp workflows`);
  const storedJson = workflows.workflowJson(wf);
  const staticErrors = storedJson ? staticProblems(storedJson, wf.roles) : [];
  if (staticErrors.length) return refuse(1, 'REJECTED: the stored workflow fails current static validation:',
    ...staticErrors.map((e) => `  - ${e}`));
  const roleKinds = programRoles.resolveRoleKinds(workflows.workflowJson(wf), wf.analysis);
  const told = (r) => ({ ...r, lines: [...first, ...r.lines] });
  const briefs = args.briefs ? JSON.parse(fs.readFileSync(args.briefs, 'utf8').replace(/^\uFEFF/, '')) : {};
  // least knowledge: every role reads "_shared", so it may not repeat the intent; each role gets the intent's sentences
  // that concern it from the protocol (lib/knowledge.js)
  const leaked = knowledge.sharedQuotes(briefs._shared, it.text);
  if (leaked.length) {
    return told(refuse(1, 'REJECTED: "_shared" in the briefs repeats sentences of the intent, and every role reads "_shared":',
      ...leaked.map((x) => `    - "${x}"`),
      'Remove them from "_shared". The program gives each role the sentences of the intent that concern it (the ones that ' +
      'name it or a message it sends or receives), from the checked protocol. Keep in "_shared" only what every role may ' +
      'know, such as the case reference, and run the same command again.'));
  }
  const unknown = Object.keys(briefs).filter((r) => r !== '_shared' && !wf.roles.includes(r));
  if (unknown.length) return told(refuse(1, `briefs name unknown roles: ${unknown.join(', ')}; roles: ${wf.roles.join(', ')}`));
  const guard = rerunGuard(wf.id, args.again);
  if (guard.refusal) return told(guard.refusal);
  workflows.markUsed(wf);
  let gate;
  let escape;
  try {
    gate = confidence.settings(config.get(), process.env, args);
    escape = confidence.escapeOn(config.get(), process.env, args);
    require('./referee').settings();
  } catch (e) { return refuse(1, e.message); }
  // the run-time Undecided branches serve the confidence gate, and the escape for protocols that
  // do not have honest options in their design (hand-written ones)
  const designed = Boolean(wf.analysis && wf.analysis.honest);
  const prepared = gate || (escape && !designed) ? await confidence.prepare(wf) : null;
  const session = engine.newSession({ id: sessions.newId(wf.task), workflow: wf,
    analysis: { ...(prepared ? prepared.analysis : wf.analysis), roleKinds }, enforcement: 'hard' });
  // a workflow stored before the analysis kept what each role knows: worked out now, the same way
  if (!session.knowledge) session.knowledge = knowledge.knowledgeOf(workflows.workflowJson(wf) || {}, it.text, wf.roles).roles;
  session.mode = 'runtime';
  // the thresholds a run watches for a sum of items (facts.perItemThresholds)
  session.perItem = facts.perItemThresholds(workflows.workflowJson(wf), it.text);
  if (gate) session.confidence = { ...gate, labels: prepared.labels, fallback: prepared.fallback };
  if (prepared) session.stopLabels = prepared.labels;
  session.escape = escape;
  if (guard.again) {
    session.again = guard.again;
    session.log.push({ kind: 'again', reason: guard.again.reason, after: guard.again.after });
  }
  sessions.save(session);
  const workDir = path.join(projectRoot(), 'roles');
  fs.mkdirSync(workDir, { recursive: true });
  // tool and process roles (v0.2) are played by the program; the model backend gets the agents only
  let modelBackend;
  const backend = programRoles.withProgramRoles({
    async open(role, system) {
      modelBackend = modelBackend || await createBackend({ backend: args.backend,
        model: args.model || process.env.STJP_ROLE_MODEL, cwd: workDir });
      return modelBackend.open(role, system);
    },
    async close() { if (modelBackend) await modelBackend.close(); },
  }, roleKinds, briefs);
  let result;
  try {
    result = await runtime.run({ session, briefs, shared: briefs._shared || '', backend,
      maxSteps: args['max-steps'] ? Number(args['max-steps']) : undefined, onStep: (s) => sessions.save(s) });
  } finally {
    await backend.close().catch(() => {});
  }
  session.ended = new Date().toISOString();
  session.outcome = result.outcome;
  if (result.outcome === 'unfit_workflow') workflows.markUnfit(wf, result.error);
  sessions.save(session);
  const file = path.join(projectRoot(), 'runs', `${session.id}.md`);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, transcript(session));
  const short = (m) => `#${m.step} ${m.from} -> ${m.to} : ${m.label}(${String(m.payload).replace(/\s+/g, ' ').slice(0, 160)})` +
    (m.confidence !== undefined ? ` [confidence ${m.confidence}]` : '');
  const advice = result.outcome === 'complete' ? []
    : result.outcome === 'unresolved' || result.outcome === 'blocked' ? ['',
      `The session stopped ${result.outcome.toUpperCase()}: ${session.stop.role} had no honest message to send. ` +
      `Its reason: ${session.stop.reason}`,
      'Report this as the result: the decision is open, with that reason. Do not add facts you were not ' +
      'given, and do not change the briefs to get past it; this result is final.']
    : result.outcome === 'unfit_workflow' ? ['',
      `UNFIT WORKFLOW: ${result.error}`,
      'The stored workflow is withdrawn. Write the workflow again so the rule is decided per item (reference/workflow.md, the ' +
      'bullet on rules for each item), then run the same command with --again "workflow rewritten per item".']
    : result.outcome === 'undecided' ? ['',
      'The session stopped UNDECIDED: a role stayed below the confidence threshold. Report the decision as ' +
      'open, with the role, the options and the scores above. Do not decide it yourself and do not add facts ' +
      'you were not given; this result is final.']
    : ['',
    `The session did not complete (${result.outcome}). Do not run the same team again unchanged: report the ` +
    'outcome as unresolved from the ledger. Do not add facts you were not given, and do not change the briefs ' +
    'to get past it.'];
  const response = ok(...first, `RUN ${session.id} on workflow ${wf.id}: ${result.outcome.toUpperCase()}${result.error ? ` (${result.error})` : ''}; ` +
    `${session.step} messages admitted, ${session.rejected} rejected by the gate; ${result.total.calls} role calls.`,
  ...confidenceLines(session),
  `Full ledger (every message, full content): ${file}`, '', ...session.log.filter((x) => x.kind === 'send').map(short),
  ...lastInFull(session), ...advice);
  if (result.outcome === 'connection_failed') response.code = 1;
  return response;
}

// the last message a role wrote, in full (with what the program attached), so the host can report the result
// without reading the ledger
function lastInFull(session) {
  const sends = session.log.filter((x) => x.kind === 'send' && !(session.notices || {})[x.label]);
  const m = sends[sends.length - 1];
  if (!m) return [];
  const text = typeof m.payload === 'string' ? m.payload : JSON.stringify(m.payload, null, 1);
  return ['', `The last message in full: #${m.step} ${m.from} -> ${m.to} : ${m.label}`, text];
}

// what the confidence gate did in this run (nothing when it is off)
function confidenceLines(session) {
  const c = session.confidence;
  if (!c) return [];
  const low = session.log.filter((e) => e.kind === 'low_confidence').length;
  return [`Confidence gate: on (threshold ${c.threshold}, retries ${c.retries}); ${low} low-confidence answer(s) decided again.` +
    (c.fallback ? ` No Undecided branch (${c.fallback.split('\n')[0]}); an undecided stop ends the session without a message.` : '')];
}

module.exports = {
  analyze,
  runtimeAnalysis,
  help, setup, check, plan, sentences: ruleSentences, preflight, link, start, next, send, history, status, end, run: runSession, rerunGuard, foreignNumbers,
  workflows: listWorkflows, sessions: listSessions, config: configure,
  ...require('./code-commands'),
};
