'use strict';
// The order rules in the order the run really follows: each role follows only its own part, so a
// message comes after an event only if its sender has heard of that event (it sent or received it,
// or later received a message from a role that had heard of it). A rule that holds in the written
// order but not in that order is refused with an example path.
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');

const M = (from, to, label) => ({ message: { from, to, label, content: '' } });
const D = (by, branches, extra = {}) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })), ...extra } });
const run = (steps, rules) => compile({ workflow_name: 'W', steps, rules }, [], { honest: false });

test('"E before Y": refused when the sender of Y never hears of E, although E is written first', () => {
  const c = run([M('Matcher', 'Procurement', 'MatchPassed'), M('AccountsPayable', 'Supplier', 'Pay')],
    [{ rule: 'pay only after the match passed', enforced_by: ['MatchPassed'], before: 'Pay' }]);
  assert.strictEqual(c.ok, false);
  assert.match(c.errors.join(' '), /can be broken at run time: AccountsPayable can send Pay before it hears of MatchPassed/);
  assert.match(c.errors.join(' '), /Example path: MatchPassed \(Matcher to Procurement\) > Pay \(AccountsPayable to Supplier\)/);
});

test('"E before Y": accepted when a chain of messages brings the news of E to the sender of Y', () => {
  const c = run([M('Matcher', 'Procurement', 'MatchPassed'), M('Procurement', 'AccountsPayable', 'Release'),
    M('AccountsPayable', 'Supplier', 'Pay')],
  [{ rule: 'pay only after the match passed', enforced_by: ['MatchPassed'], before: 'Pay' }]);
  assert.ok(c.ok, c.errors && c.errors.join(' '));
});

test('"after X, E": refused when the sender of E never hears of X', () => {
  const c = run([M('Supplier', 'Receiving', 'Delivery'), M('Receiving', 'AccountsPayable', 'GoodsReceipt'),
    M('Procurement', 'Requester', 'GoodsArrived')],
  [{ rule: 'tell the Requester once the goods are received', enforced_by: ['GoodsArrived'], after: 'GoodsReceipt' }]);
  assert.strictEqual(c.ok, false);
  assert.match(c.errors.join(' '), /after GoodsReceipt, GoodsArrived can be sent by a role that has not heard of GoodsReceipt/);
  const ok = run([M('Supplier', 'Receiving', 'Delivery'), M('Receiving', 'AccountsPayable', 'GoodsReceipt'),
    M('Receiving', 'Requester', 'GoodsArrived')],
  [{ rule: 'tell the Requester once the goods are received', enforced_by: ['GoodsArrived'], after: 'GoodsReceipt' }]);
  assert.ok(ok.ok, ok.errors && ok.errors.join(' '));
});

test('a branch notice sent by the program carries the news: no race when the decider had heard of E', () => {
  // Approver hears of Check, then decides; AccountsPayable pays or holds by the branch, so it must
  // learn the branch: the program's notice from Approver brings it the news of Check
  const c = run([M('Checker', 'Approver', 'Check'),
    D('Approver', [['approve', [M('Approver', 'Clerk', 'Approved'), M('AccountsPayable', 'Supplier', 'Pay')]],
      ['reject', [M('Approver', 'Clerk', 'Rejected'), M('AccountsPayable', 'Supplier', 'Hold')]]])],
  [{ rule: 'pay only after the check', enforced_by: ['Check'], before: 'Pay' }]);
  assert.ok(c.ok, c.errors && c.errors.join(' '));
  assert.ok(Object.values(c.notices).length > 0, 'the compiler added a notice for AccountsPayable');
  // the same without the branch: AccountsPayable gets no notice, and the race is real
  const race = run([M('Checker', 'Approver', 'Check'),
    D('Approver', [['approve', [M('Approver', 'Clerk', 'Approved')]], ['reject', [M('Approver', 'Clerk', 'Rejected')]]]),
    M('AccountsPayable', 'Supplier', 'Pay')],
  [{ rule: 'pay only after the check', enforced_by: ['Check'], before: 'Pay' }]);
  assert.strictEqual(race.ok, false);
});

test('only order rules are checked again: a rule without "before" / "after" is unchanged', () => {
  const c = run([M('A', 'B', 'X'), M('C', 'D', 'Y')], [{ rule: 'Y happens', enforced_by: ['Y'] }]);
  assert.ok(c.ok, c.errors && c.errors.join(' '));
});
