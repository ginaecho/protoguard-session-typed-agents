'use strict';
// Outcome conservativity: the simplest example of the Coq development,
// checked on the compiled protocols. A deliberation (R5 a sample, R6 an advisor) is accepted; each mutation that breaks a
// condition of the theorem is refused; the strict check (every business message of G kept) refuses the deliberation too.
const fs = require('fs');
const path = require('path');
const test = require('node:test');
const assert = require('node:assert');
const extend = require('../lib/extend');
const nuscr = require('../lib/nuscr');

const haveNuscr = fs.existsSync(nuscr.livePath());
const PILOT = path.join(__dirname, 'fixtures', 'data', 'outcome_pilot', 'workflow.json');
const W = JSON.parse(fs.readFileSync(PILOT, 'utf8'));
const site = extend.decisionKey(W.steps[2].decision);
const ext = (rules = ['R5', 'R6']) => extend.apply(W, [{ site, type: 'decision', by: 'Buyer', rules, fact: 'sample', holder: 'Seller',
  advisor: 'Advisor', because: [] }]);
const M = (from, to, label) => ({ message: { from, to, label, content: label } });
const mutated = (fn) => { const w = ext().workflow; fn(w.steps[2].loop.steps[0].decision.branches.find((b) => b.deliberation === 'R5')); return w; };

test('R5 and R6 put the decision in a bounded loop with a sample and an opinion branch', () => {
  const x = ext();
  assert.deepStrictEqual(x.applied.map((a) => a.rule), ['R5+R6']);
  const loop = x.workflow.steps[2].loop;
  assert.strictEqual(loop.max, 2);
  const labels = JSON.stringify(loop);
  for (const l of ['SampleRequest', 'Sample', 'OpinionRequest', 'Opinion']) assert.ok(labels.includes(`"${l}"`), l);
});

test('the deliberation is within the line in outcome mode, and only there', { skip: !haveNuscr }, async () => {
  const v = await extend.verify(W, ext().workflow);
  assert.strictEqual(v.mode, 'outcome');
  assert.ok(v.ok, JSON.stringify(v.findings || v.errors));
  const strict = await extend.verify(W, ext().workflow, { outcomes: null });
  assert.ok(!strict.ok && strict.findings.some((f) => f.kind === 'C1' && /SampleRequest/.test(f.message)));
});

test('each broken condition is refused: an outcome inside, another continuation, no outcome, a new outcome', { skip: !haveNuscr }, async () => {
  const n1 = await extend.verify(W, mutated((b) => b.steps.splice(1, 0, M('Buyer', 'Seller', 'Buy'))));
  assert.ok(!n1.ok && n1.findings.some((f) => f.kind === 'C1' && /Buyer->Seller:Buy/.test(f.message)), 'N1');
  const n2 = await extend.verify(W, mutated((b) => { b.steps.pop(); b.steps.push(M('Seller', 'Buyer', 'Delivered')); }));
  assert.ok(!n2.ok && n2.findings.some((f) => /Delivered/.test(f.message)), 'N2');
  const n3 = await extend.verify(W, mutated((b) => { b.steps.pop(); }));
  assert.ok(!n3.ok && n3.findings.some((f) => f.kind === 'C2'), 'N3');
  const n4 = await extend.verify(W, mutated((b) => b.steps.splice(2, 0, M('Seller', 'Buyer', 'Discount'))), { outcomes: [...W.outcomes, 'Discount'] });
  assert.ok(!n4.ok && n4.findings.some((f) => /Discount is an outcome the intent's protocol never produces/.test(f.message)), 'N4');
});

test('a declaration that misses an outcome is refused (Declaration.v: declaring fewer is not safe)', { skip: !haveNuscr }, async () => {
  const under = { ...W, outcomes: W.outcomes.filter((l) => l !== 'Buy') };
  const v = await extend.verify(under, ext().workflow, { outcomes: under.outcomes });
  assert.strictEqual(v.stage, 'declaration');
  assert.match(v.errors.join('\n'), /Buy must be declared an outcome \(its name acts on the world\)/);
  // a reasoned override is accepted and reported
  const over = { ...under, not_outcomes: [{ label: 'Buy', reason: 'test only' }] };
  const v2 = await extend.verify(over, ext().workflow, { outcomes: over.outcomes });
  assert.notStrictEqual(v2.stage, 'declaration');
  // over-declaring is safe: an extra declared outcome changes nothing for this deliberation
  const v3 = await extend.verify(W, ext().workflow, { outcomes: [...W.outcomes, 'Offer'] });
  assert.ok(v3.ok, JSON.stringify(v3.findings || v3.errors));
});

test('C7: the outcome keeps its value checks (Values.v: value_constraint_preserved)', { skip: !haveNuscr }, async () => {
  // Buy carries the total, checked against the budget by the gate
  const priced = JSON.parse(JSON.stringify(W));
  priced.steps[1].message.fields = { total: 'Money' };
  const buy = priced.steps[2].decision.branches[0].steps[0].message;
  buy.fields = { total: 'Money' }; buy.checks = ['Buy.total <= 900', 'Buy.total == Offer.total'];
  const site2 = extend.decisionKey(priced.steps[2].decision);
  const x = extend.apply(priced, [{ site: site2, type: 'decision', by: 'Buyer', rules: ['R5'], fact: 'sample', holder: 'Seller', because: [] }]).workflow;
  const ok = await extend.verify(priced, x);
  assert.ok(ok.ok, JSON.stringify(ok.findings || ok.errors));
  // the same extension with the budget check dropped from Buy is refused by C7
  const weak = JSON.parse(JSON.stringify(x));
  (function strip(steps) {
    for (const st of steps) {
      if (st.message && st.message.label === 'Buy') st.message.checks = ['Buy.total == Offer.total'];
      if (st.loop) strip(st.loop.steps);
      if (st.decision) st.decision.branches.forEach((b) => strip(b.steps));
    }
  })(weak.steps);
  const bad = await extend.verify(priced, weak);
  assert.ok(!bad.ok && bad.findings.some((f) => f.kind === 'C7' && /Buy/.test(f.message)), JSON.stringify(bad.findings || bad.errors));
});
