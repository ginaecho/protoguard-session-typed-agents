'use strict';
// Translation validation of the projection (lib/validate.js): the global protocol's runs equal the runs of the product
// of nuScr's projections, with independent messages unordered. The check must find a projection that loses a message,
// adds one, or deadlocks, and must accept independent messages in either order.
const fs = require('fs');
const path = require('path');
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const nuscr = require('../lib/nuscr');
const { projectionCheck } = require('../lib/validate');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label) => ({ message: { from, to, label, content: label } });
const copy = (x) => JSON.parse(JSON.stringify(x));

async function checked(wf, opts = { honest: false }) {
  const c = compile(wf, null, opts);
  assert.ok(c.ok, c.errors);
  const v = await nuscr.check(c.source);
  assert.ok(v.ok, v.error);
  return { c, v };
}

test('a protocol and its own projections: equivalent', { skip: !haveNuscr }, async () => {
  const { c, v } = await checked({ workflow_name: 'W', steps: [M('A', 'B', 'Ask'), M('B', 'A', 'Answer')] });
  const r = projectionCheck(c.source, v.efsms);
  assert.ok(r.ok, JSON.stringify(r.findings));
});

test('a projection that loses a receive deadlocks; one that adds a message is found', { skip: !haveNuscr }, async () => {
  const { c, v } = await checked({ workflow_name: 'W', steps: [M('A', 'B', 'Ask'), M('B', 'A', 'Answer')] });
  const lost = copy(v.efsms);
  lost.B.transitions = lost.B.transitions.filter((t) => !(t.dir === 'receive' && t.label === 'Ask'));
  const r1 = projectionCheck(c.source, lost);
  assert.ok(!r1.ok);
  assert.deepStrictEqual(r1.findings[0].globalOnly, ['A>B:Ask']);
  const extra = copy(v.efsms);
  extra.A.transitions.push({ src: '1', dst: '1', dir: 'send', peer: 'B', label: 'Extra', payload: '' });
  extra.B.transitions.push({ src: '1', dst: '1', dir: 'receive', peer: 'A', label: 'Extra', payload: '' });
  const r2 = projectionCheck(c.source, extra);
  assert.ok(!r2.ok);
  assert.deepStrictEqual(r2.findings[0].projectionOnly, ['A>B:Extra']);
  const stuck = copy(v.efsms);
  stuck.A.accepting = [];
  const r3 = projectionCheck(c.source, stuck);
  assert.ok(!r3.ok && r3.findings[0].kind === 'deadlock');
});

test('independent messages may come in either order; dependent ones may not', { skip: !haveNuscr }, async () => {
  const { c, v } = await checked({ workflow_name: 'W', steps: [M('A', 'B', 'X'), M('C', 'D', 'Y'), M('B', 'C', 'Z')] });
  const r = projectionCheck(c.source, v.efsms);
  assert.ok(r.ok, JSON.stringify(r.findings));
  // a projection that lets C send Z before it received Y's turn is wrong only if Z depends on what came before: here
  // B sends Z after receiving X; a B that sends Z first is found
  const early = copy(v.efsms);
  const bz = early.B.transitions.find((t) => t.dir === 'send' && t.label === 'Z');
  const bx = early.B.transitions.find((t) => t.dir === 'receive' && t.label === 'X');
  early.B.transitions = early.B.transitions.filter((t) => t !== bz && t !== bx)
    .concat([{ ...bz, src: bx.src, dst: 'z0' }, { ...bx, src: 'z0', dst: bz.dst }]);
  const r2 = projectionCheck(c.source, early);
  assert.ok(!r2.ok);
});

test('on a team workflow, every transition removed from a projection is found', { skip: !haveNuscr }, async () => {
  const dir = path.join(__dirname, 'fixtures', 'data', 'teams', 'near_limit_expense', 'protoguard');
  const d = fs.readdirSync(dir).find((x) => fs.existsSync(path.join(dir, x, 'workflow.json')));
  const wf = JSON.parse(fs.readFileSync(path.join(dir, d, 'workflow.json'), 'utf8'));
  const { c, v } = await checked(wf, {});
  assert.ok(projectionCheck(c.source, v.efsms).ok);
  let found = 0;
  let tried = 0;
  for (const role of Object.keys(v.efsms)) {
    for (let i = 0; i < v.efsms[role].transitions.length; i++) {
      const m = copy(v.efsms);
      m[role].transitions.splice(i, 1);
      tried++;
      if (!projectionCheck(c.source, m).ok) found++;
    }
  }
  assert.strictEqual(found, tried);
});
