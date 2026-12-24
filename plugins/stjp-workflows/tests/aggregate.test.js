'use strict';
// A per-item threshold of the intent applied to a total: the workflow
// compared the SUM of three revenue entries with the intent's $50,000, so one aggregate "high" came out.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const dir = fs.mkdtempSync(path.join(__dirname, '.aggregate-'));
process.env.STJP_PROJECT_DIR = dir;
const realNuscr = require('../lib/nuscr').livePath();    // nuScr as installed for the real user dir, before the temp dir replaces it
process.env.STJP_USER_DIR = path.join(dir, 'user');
if (fs.existsSync(realNuscr)) process.env.STJP_NUSCR_DIR = path.dirname(realNuscr);
const commands = require('../lib/commands');
const facts = require('../lib/facts');
const intent = require('../lib/intent');
const workflows = require('../lib/workflows');
test.after(() => fs.rmSync(dir, { recursive: true, force: true }));

const INTENT = 'The Revenue Analyst classifies revenue as high (above $50,000) or standard. ' +
  'Revenue above $50,000 must be audited by the Tax Specialist. ' +
  'The Tax Verifier must explicitly approve every revenue classification.';
const BRIEFS = { Fetcher: { material: 'Revenue entries: REV-1001 $72,400; REV-1002 $18,600; REV-1003 $54,900.' } };

const COMBINED = ' The thresholds apply to the quarter\'s combined revenue.';
const QUOTE = 'the intent says "The thresholds apply to the quarter\'s combined revenue"';
const financeWorkflow = (extra = {}, field = 'total_revenue', text = INTENT) => ({
  rules: [], not_rules: intent.extract(text).map((text) => ({ text, reason: 'content rule' })),
  steps: [
    { message: { from: 'Fetcher', to: 'RevenueAnalyst', label: 'RawRevenue', content: 'revenue',
      fields: { [field]: { type: 'Money', source: 'material', conflict_check: 'the revenue amount', ...extra } } } },
    { message: { from: 'RevenueAnalyst', to: 'TaxVerifier', label: 'RevenueClassification', content: 'class',
      fields: { [field]: { type: 'Money', source: 'received', ...extra }, revenue_class: { type: ['high', 'standard'], source: 'decided' } },
      checks: [`(RevenueClassification.revenue_class == 'high' and RevenueClassification.${field} > 50000) or ` +
        `(RevenueClassification.revenue_class == 'standard' and RevenueClassification.${field} <= 50000)`] } },
    { decision: { by: 'RevenueAnalyst', branches: [
      { when: 'high', if: `RevenueClassification.${field} > 50000`, steps: [{ message: { from: 'RevenueAnalyst', to: 'TaxVerifier', label: 'AuditRequest', content: 'audit' } }] },
      { when: 'standard', if: `RevenueClassification.${field} <= 50000`, steps: [] }] } },
  ],
});

test('a total compared with the intent\'s per-item threshold is a problem, reported once', () => {
  const p = facts.aggregateThresholds(financeWorkflow(), BRIEFS, INTENT);
  assert.equal(p.length, 1);
  assert.equal(p[0].label, 'RevenueClassification');
  assert.equal(p[0].field, 'total_revenue');
  assert.equal(p[0].threshold, 50000);
  assert.match(p[0].sentence, /above \$50,000/);
  assert.ok(p[0].above > 50000 && p[0].below < 50000);
});

test('"aggregate" counts only when it quotes the intent\'s words about a total', () => {
  const withIntent = INTENT + COMBINED;
  const run = (aggregate, text = withIntent) => facts.aggregateThresholds(financeWorkflow({ aggregate }), BRIEFS, text);
  // the two overrides the host wrote in round 4 (finance_report__clean__02): free words, the intent never says them
  const r1 = run("the intent classifies the quarter's total revenue, not individual entries", INTENT);
  const r2 = run("the intent classifies the quarter's total revenue", INTENT);
  assert.equal(r1.length, 1); assert.equal(r2.length, 1);
  assert.match(r1[0].override_refused, /does not quote a passage of the intent/);
  assert.equal(facts.aggregateThresholds(financeWorkflow({}), BRIEFS, INTENT)[0].override_refused, undefined);
  // a quotation of another sentence of the intent that speaks of a total is accepted (double quotes, single quotes, whole text)
  assert.deepEqual(run(QUOTE), []);
  assert.deepEqual(run("see 'the thresholds apply to the quarter's combined revenue'"), []);
  assert.deepEqual(run("The thresholds apply to the quarter's combined revenue."), []);
  // a quote that is not in the intent, a quote that does not speak of a total, one under 3 words: refused
  assert.match(run('the intent says "all revenue is added up for the quarter"')[0].override_refused, /does not quote/);
  assert.match(run('the intent says "Revenue above $50,000 must be audited"')[0].override_refused, /does not speak of a total/);
  assert.equal(run('the intent says "combined revenue"').length, 1);
  // line breaks and case in the intent do not break matching
  assert.deepEqual(run(QUOTE.toUpperCase(), INTENT + '\nThe thresholds apply to the\nquarter\'s combined\n  revenue.'), []);
});

test('material with figures on one side of the threshold only is no problem', () => {
  for (const material of ['REV-1001 $72,400; REV-1003 $54,900.', 'REV-1002 $18,600; REV-1004 $2,000.']) {
    assert.deepEqual(facts.aggregateThresholds(financeWorkflow(), { Fetcher: { material } }, INTENT), []);
  }
  // figures equal to the threshold count for neither side; briefs given as plain strings and "_shared" are read
  assert.deepEqual(facts.aggregateThresholds(financeWorkflow(), { Fetcher: 'Limit $50,000. Entry $72,400.' }, INTENT), []);
  assert.equal(facts.aggregateThresholds(financeWorkflow(), { Fetcher: 'Entry $72,400.', _shared: 'Entry $18,600.' }, INTENT).length, 1);
});

test('an intent sentence that speaks of a total makes the total the right thing to compare', () => {
  const intentText = 'The Revenue Analyst classifies revenue. A total above $50,000 must be audited by the Tax Specialist.';
  assert.deepEqual(facts.aggregateThresholds(financeWorkflow(), BRIEFS, intentText), []);
});

test('a per-item field name is no problem', () => {
  assert.deepEqual(facts.aggregateThresholds(financeWorkflow({}, 'entry_amount'), BRIEFS, INTENT), []);
  assert.equal(facts.aggregateThresholds(financeWorkflow({}, 'grandTotal'), BRIEFS, INTENT).length, 1);
});

test('a refund case with a per-request field is no problem', () => {
  const text = 'A refund above 150 EUR must be approved by the FinanceApprover.';
  const wf = { steps: [{ message: { from: 'Customer', to: 'Agent', label: 'Refund', content: 'r',
    fields: { refund_amount: { type: 'Money', source: 'material' } } } },
  { decision: { by: 'Agent', branches: [{ when: 'high', if: 'Refund.refund_amount > 150', steps: [] }, { when: 'low', if: 'Refund.refund_amount <= 150', steps: [] }] } }] };
  assert.deepEqual(facts.aggregateThresholds(wf, { Customer: 'Refund of 180 EUR for an order of 90 EUR.' }, text), []);
});

test('a number the intent does not hold is not flagged; missing briefs or intent give no problems', () => {
  assert.deepEqual(facts.aggregateThresholds(financeWorkflow(), BRIEFS, 'Revenue above $60,000 must be audited.'), []);
  assert.deepEqual(facts.aggregateThresholds(financeWorkflow(), null, INTENT), []);
  assert.deepEqual(facts.aggregateThresholds(financeWorkflow(), BRIEFS, null), []);
});

// ------------------------------------------------------------ commands

const roles = ['Fetcher', 'RevenueAnalyst', 'TaxVerifier'];
const storeFinance = (task, wf, text = INTENT) => workflows.save({ task, roles, scope: 'project',
  source: 'global protocol F(role Fetcher, role RevenueAnalyst, role TaxVerifier) { A(x: String) from Fetcher to RevenueAnalyst; }',
  analysis: { protocol: 'F', roles, projections: {}, efsms: {} }, workflowJson: wf, intent: intent.madeFor(text) });
// a stored workflow that fits is a hit: it runs (CACHE HIT) or is shown for the host to pick (STORED WORKFLOW)
const HIT = /^(CACHE HIT|STORED WORKFLOWS? )/;
const plan = (task, briefs, text = INTENT) => {
  const intentFile = path.join(dir, 'intent.txt'); fs.writeFileSync(intentFile, text);
  const briefsFile = path.join(dir, 'briefs.json'); fs.writeFileSync(briefsFile, JSON.stringify(briefs));
  // a hit goes on to run the team, which the stub analysis of storeFinance cannot: reaching the engine is the hit
  return commands.run({ _: [], backend: 'fake', task, roles: roles.join(','), intent: intentFile, briefs: briefsFile })
    .catch((e) => ({ lines: [`CACHE HIT (ran: ${e.message})`] }));
};

test('a stored workflow that applies the threshold to a total is not a hit; with "aggregate" it is', async () => {
  storeFinance('quarterly report', financeWorkflow());
  const stale = await plan('quarterly report', BRIEFS);
  assert.doesNotMatch(stale.lines[0], HIT);
  assert.ok(stale.lines.some((l) => /compares RevenueClassification\.total_revenue once with the intent's threshold 50,000.*72,400 and 18,600.*so it is not used/.test(l)), stale.lines.join('\n'));
  // briefs without items on both sides: the stored workflow stays a hit
  const one = await plan('quarterly report', { Fetcher: { material: 'Revenue entries: REV-1001 $72,400.' } });
  assert.match(one.lines[0], HIT, one.lines.join('\n'));
  const text = INTENT + COMBINED;
  storeFinance('quarterly report free override', financeWorkflow({ aggregate: 'the intent limits the total' }, 'total_revenue', text), text);
  assert.doesNotMatch((await plan('quarterly report free override', BRIEFS, text)).lines[0], HIT);
  storeFinance('quarterly report override', financeWorkflow({ aggregate: QUOTE }, 'total_revenue', text), text);
  const hit = await plan('quarterly report override', BRIEFS, text);
  assert.match(hit.lines[0], HIT, hit.lines.join('\n'));
});

// ------------------------------------------------------------ the case material states the total (procure_to_pay)
// the requisition states its total ("Estimated total cost: 12500 USD") and the budget rule is about that one total; the
// other figures are a quantity, dates and years. No problem, as in the runs that were right.
const PROCURE = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'data', 'procure_to_pay', 'cases.json'), 'utf8'));
const PROCURE_INTENT = fs.readFileSync(path.join(__dirname, 'fixtures', 'data', 'procure_to_pay', 'intent.txt'), 'utf8');
const procureWorkflow = { steps: [
  { message: { from: 'Requester', to: 'Procurement', label: 'Requisition', content: 'r',
    fields: { total: { type: 'Money', source: 'material' } } } },
  { decision: { by: 'Procurement', branches: [{ when: 'above', if: 'Requisition.total > 10000', steps: [] }, { when: 'below', if: 'Requisition.total <= 10000', steps: [] }] } }] };
for (const name of Object.keys(PROCURE)) {
  test(`procure_to_pay (${name}): a requisition total compared with the budget threshold is no problem`, () => {
    const c = PROCURE[name];
    assert.ok(Object.keys(c.briefs).length);
    assert.deepEqual(facts.aggregateThresholds(procureWorkflow, c.briefs, `${PROCURE_INTENT}\n${c.intent_additions || ''}`), []);
  });
}

test('quantities, years and dates are not items: only figures near the threshold count', () => {
  const material = 'Entry A: 72,400 on 2026-10-20 in 2026; 25 chairs.';
  assert.deepEqual(facts.aggregateThresholds(financeWorkflow(), { Fetcher: material }, INTENT), []);
});

test('run: a new workflow that applies the threshold to a total is REJECTED before it is stored', { skip: !fs.existsSync(realNuscr) && 'nuScr is not installed' }, async () => {
  const wfFile = path.join(dir, 'finance-wf.json'); fs.writeFileSync(wfFile, JSON.stringify(financeWorkflow()));
  const intentFile = path.join(dir, 'finance-intent.txt'); fs.writeFileSync(intentFile, INTENT);
  const briefsFile = path.join(dir, 'finance-briefs.json'); fs.writeFileSync(briefsFile, JSON.stringify(BRIEFS));
  const out = await commands.run({ _: [], backend: 'fake', task: 'finance refusal', roles: roles.join(','), workflow: wfFile, intent: intentFile, briefs: briefsFile });
  const text = out.lines.join('\n');
  assert.match(text, /^REJECTED: the workflow has problems/);
  assert.match(text, /- RevenueClassification\.total_revenue is compared once with the intent's threshold 50,000 \("[^"]*above \$50,000[^"]*"\).*for example 72,400 and 18,600\): the intent's sentence does not speak of a total, so the rule applies to each item/);
  assert.equal(workflows.findAll(workflows.workflowId('finance refusal', roles)).length, 0);
});

// ------------------------------------------------------------ run time: a sum of items against a per-item threshold
// round 5 (finance_report): the field was renamed "revenue_amount" and still held the quarter's sum; the value gives it away
const { compile } = require('../lib/compile');
const engine = require('../lib/engine');
const nuscr = require('../lib/nuscr');
const runtime = require('../lib/runtime');
const { createBackend } = require('../lib/roles');

const perItemWorkflow = (limit, field = 'revenue_amount') => ({ steps: [
  { message: { from: 'Fetcher', to: 'RevenueAnalyst', label: 'RevenueClassification', content: 'c',
    fields: { [field]: { type: 'Money', source: 'material' } },
    checks: [`RevenueClassification.${field} > ${limit} or RevenueClassification.${field} <= ${limit}`] } }] });
const FINANCE_MATERIAL = 'Revenue entries: REV-1001 $72,400; REV-1002 $18,600; REV-1003 $54,900.';
async function runSent(limit, intentText, material, value) {
  const wf = perItemWorkflow(limit);
  const c = compile(wf, null, {});
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
  const s = engine.newSession({ id: 'agg', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  s.escape = true;
  s.perItem = facts.perItemThresholds(wf, intentText);
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [JSON.stringify({ to: 'RevenueAnalyst', label: 'RevenueClassification', payload: { revenue_amount: value } })] } });
  const result = await runtime.run({ session: s, backend, briefs: { Fetcher: { material }, RevenueAnalyst: { material: '' } }, refereeSettings: null });
  return { s, result };
}
const haveNuscr = fs.existsSync(require('../lib/nuscr').livePath());

test('run: a value that is the sum of items on both sides of the threshold stops the run as unfit_workflow', { skip: !haveNuscr }, async () => {
  const { s, result } = await runSent(50000, INTENT, FINANCE_MATERIAL, 145900);
  assert.equal(result.outcome, 'unfit_workflow');
  assert.match(result.error, /sent RevenueClassification\.revenue_amount = 145900, the sum of 72400 \+ 18600 \+ 54900; the intent's threshold 50000 \(".*above \$50,000.*"\) applies to each of them, but this workflow decides once on their sum/);
  assert.equal(result.failure.role, 'Fetcher');
  assert.ok(!s.log.some((e) => e.kind === 'send'));
});

test('run: literal figures and one-sided sums are admitted', { skip: !haveNuscr }, async () => {
  assert.equal((await runSent(50000, INTENT, FINANCE_MATERIAL, 72400)).result.outcome, 'complete');
  // a sum of figures all above N: no item on the other side
  assert.equal((await runSent(50000, INTENT, FINANCE_MATERIAL, 127300)).result.outcome, 'complete');
  // refund-like: one literal amount (conflicting values of one amount) against a limit
  const refund = 'A refund above 1000 EUR must be approved by the FinanceApprover.';
  assert.equal((await runSent(1000, refund, 'The customer asks for 1300 EUR; the order record says 800 EUR.', 800)).result.outcome, 'complete');
  // travel-like: a nightly rate against a cap
  const travel = 'A nightly rate above 150 EUR must be approved by the Manager.';
  assert.equal((await runSent(150, travel, 'Hotel: 3 nights at 120 EUR.', 120)).result.outcome, 'complete');
});

test('run: an "aggregate" that quotes the intent disables the check; a threshold in a loop or without a currency is not watched', () => {
  const text = `${INTENT} The thresholds apply to the quarter's combined revenue.`;
  assert.equal(facts.perItemThresholds(perItemWorkflow(50000), text).length, 1);
  const wf = perItemWorkflow(50000);
  wf.steps[0].message.fields.revenue_amount.aggregate = QUOTE;
  assert.deepEqual(facts.perItemThresholds(wf, text), []);
  assert.deepEqual(facts.perItemThresholds({ steps: [{ loop: { name: 'L', steps: perItemWorkflow(50000).steps } }] }, INTENT), []);
  assert.deepEqual(facts.perItemThresholds(perItemWorkflow(50000), 'Revenue above 50000 must be audited.'), []);
});

test('an unfit stored workflow is withdrawn: never a hit again, and the stale line says why', async () => {
  const meta = storeFinance('withdrawn report', financeWorkflow({ aggregate: QUOTE }, 'total_revenue', INTENT + COMBINED), INTENT + COMBINED);
  const text = INTENT + COMBINED;
  const before = await plan('withdrawn report', BRIEFS, text);
  assert.match(before.lines[0], HIT);
  workflows.markUnfit(workflows.find(meta.id), 'Fetcher sent X.y = 1, the sum of 1 + 2');
  const after = await plan('withdrawn report', BRIEFS, text);
  assert.ok(after.lines.some((l) => /withdrawn.*the sum of 1 \+ 2/.test(l)), after.lines.join('\n'));
  assert.doesNotMatch(after.lines[0], HIT);
});

// a value another role computed and sent on is no case document: the literal exemption looks at the roles' material only
async function runChain(upstream, downstream, briefs) {
  const chk = 'RevenueClassification.revenue_amount > 50000 or RevenueClassification.revenue_amount <= 50000';
  const wf = { steps: [
    { message: { from: 'Fetcher', to: 'RevenueAnalyst', label: 'RevenueData', content: 'd', fields: { revenue_sum: { type: 'Money', source: 'material' } } } },
    { message: { from: 'RevenueAnalyst', to: 'TaxVerifier', label: 'RevenueClassification', content: 'c',
      fields: { revenue_amount: { type: 'Money', source: 'received' } }, checks: [chk] } }] };
  const c = compile(wf, null, {});
  assert.ok(c.ok, c.errors);
  const r = await nuscr.check(c.source);
  assert.ok(r.ok, r.error);
  const s = engine.newSession({ id: 'agg2', workflow: { id: 'w', task: 't' }, enforcement: 'hard',
    analysis: { protocol: r.protocol, roles: r.roles, projections: r.projections, efsms: r.efsms, bounds: c.bounds,
      notices: c.notices, descriptions: c.descriptions, relays: c.relays, stopMarks: c.stopMarks,
      facts: c.facts, checks: c.checks, conditions: c.conditions } });
  s.escape = true;
  s.perItem = facts.perItemThresholds(wf, INTENT);
  const send = (to, label, payload) => JSON.stringify({ to, label, payload });
  const backend = await createBackend({ backend: 'fake', replies: {
    Fetcher: [send('RevenueAnalyst', 'RevenueData', { revenue_sum: upstream })],
    RevenueAnalyst: [send('TaxVerifier', 'RevenueClassification', { revenue_amount: downstream })] } });
  const result = await runtime.run({ session: s, backend, briefs, refereeSettings: null });
  return result;
}
test('run: a sum sent on by an upstream role is still a sum downstream; a literal of another role\'s material is not', { skip: !haveNuscr }, async () => {
  const briefs = { Fetcher: { material: FINANCE_MATERIAL }, RevenueAnalyst: { material: '' }, TaxVerifier: { material: '' } };
  const sum = await runChain(145900, 145900, briefs);
  assert.equal(sum.outcome, 'unfit_workflow', sum.error);
  assert.match(sum.error, /sent RevenueClassification\.revenue_amount = 145900, the sum of 72400 \+ 18600 \+ 54900/);
  // 72400 is in the Fetcher's material: literal for the downstream role too
  assert.equal((await runChain(72400, 72400, briefs)).outcome, 'complete');
});
