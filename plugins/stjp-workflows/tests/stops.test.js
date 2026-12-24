'use strict';
// The stop check of a stored workflow (compile option stopChecks; lib/obligations.js, lib/conservative.js): an honest
// stop is exempt from the intent's goals, never from what the intent requires on every ending.
const test = require('node:test');
const assert = require('node:assert');
const { compile } = require('../lib/compile');
const { obligations } = require('../lib/obligations');

const M = (from, to, label, content = '', extra = {}) => ({ message: { from, to, label, content, ...extra } });
const D = (by, branches, extra = {}) => ({ decision: { by, branches: branches.map(([when, steps]) => ({ when, steps })), ...extra } });
const strict = (w) => compile(w, null, { stopChecks: true });

// a passport office: the Courier returns the passport in every case
const visa = (rules, notDecided) => ({ workflow_name: 'Visa', rules, steps: [
  M('Applicant', 'Officer', 'Application'),
  M('Applicant', 'Courier', 'Passport', 'the passport, held by the Courier'),
  D('Officer', [['granted', [M('Officer', 'Courier', 'Visa')]], ['refused', [M('Officer', 'Courier', 'Refusal')]]],
    notDecided ? { not_decided: notDecided } : {}),
  M('Courier', 'Applicant', 'PassportReturn', 'the passport, with the visa or the refusal'),
] });
const RETURN = { rule: 'The Courier returns the passport to the Applicant in every case', enforced_by: ['PassportReturn'] };

test('an every-ending rule is read from its words; a rule about telling the final recipient is met by the interim result', () => {
  const ob = obligations(visa([RETURN, { rule: 'The Applicant must always be told the outcome', enforced_by: ['PassportReturn'] },
    { rule: 'A visa is issued only after the application', enforced_by: ['Application'], before: 'Visa' }]));
  assert.deepStrictEqual(ob.onStop.map((r) => r.index), [0, 1]);        // the order rule is not an every-ending rule
  assert.strictEqual(ob.onStop[0].markOk, false);                         // returning a passport is not telling
  assert.strictEqual(ob.onStop[1].markOk, true);                          // being told the outcome is
  const off = obligations(visa([{ ...RETURN, every_ending: false }]));
  assert.strictEqual(off.onStop.length, 0);
});

test('a stop that keeps the passport is refused; a stop that returns it is accepted', () => {
  // the passport goes back to the Applicant, the final recipient: the interim result alone does not return it
  const rule = { rule: 'The Courier returns the passport in every case', enforced_by: ['PassportReturn'] };
  const bare = strict(visa([rule]));
  assert.ok(!bare.ok, 'the default stop keeps the passport');
  assert.match(bare.errors.join('\n'), /every ending.*returns the passport/);
  assert.match(bare.errors.join('\n'), /Example path: Application > Passport > NotDecided/);
  const kept = strict(visa([rule], [M('Courier', 'Applicant', 'PassportReturn', 'the passport, with no decision')]));
  assert.ok(kept.ok, kept.errors);
});

test('a business step on a stop path that no rule cites is refused; cited, it is a compensation', () => {
  const w = visa([], [M('Courier', 'Applicant', 'Refund', 'the fee refunded')]);
  const out = strict(w);
  assert.ok(!out.ok);
  assert.match(out.errors.join('\n'), /Refund is written only inside "not decided" \/ "not yet" steps that stop the process, and no rule cites it/);
  const cited = strict({ ...w, rules: [{ rule: 'The fee is refunded if no decision is made', enforced_by: ['PassportReturn', 'Refund'], every_ending: true }] });
  assert.ok(cited.ok, cited.errors);
});

test('without stopChecks (stjp check, the library default) nothing changes', () => {
  assert.ok(compile(visa([RETURN])).ok);
});

test('a label the author wrote into "not decided" and a rule cites is allowed after that stop, also when a branch sends it', () => {
  const { obligations } = require('../lib/obligations');
  const M = (from, to, label) => ({ message: { from, to, label, content: label } });
  const wf = { workflow_name: 'Open', steps: [M('Customer', 'Intake', 'Evidence'),
    { decision: { by: 'Intake', branches: [
      { when: 'agree', if: 'Evidence.a == Evidence.b', steps: [M('Intake', 'Customer', 'Paid')] },
      { when: 'differ', if: 'Evidence.a != Evidence.b', steps: [M('Intake', 'Customer', 'RefundOpen')] }],
      not_decided: [M('Intake', 'Customer', 'RefundOpen')] } }],
    rules: [{ rule: 'If the amount is missing, Intake must tell the Customer the refund remains open.', enforced_by: ['RefundOpen'], ends: true }] };
  const o = obligations(wf);
  assert.deepStrictEqual(o.compensations, ['RefundOpen']);   // sanctioned after the stop
  assert.deepStrictEqual(o.onStop, []);                      // but not required on every stop
});

test('"every_ending": false keeps a rule that cites stop-only steps to the stop that writes them', () => {
  // the Data stop diagnoses with a Helper; the Officer's own "not decided" stop does not, and need not
  const w = { workflow_name: 'Access', steps: [
    M('Requester', 'Analyst', 'Request'), M('Analyst', 'Source', 'Read'),
    M('Source', 'Analyst', 'Data', 'the data', { can_fail: true, not_yet: [
      M('Analyst', 'Helper', 'Diagnose'), M('Helper', 'Analyst', 'Advice'), M('Analyst', 'Requester', 'AccessUnresolved')] }),
    D('Officer', [['approves', [M('Officer', 'Analyst', 'Approval')]], ['rejects', [M('Officer', 'Analyst', 'Rejection')]]]),
    M('Analyst', 'Requester', 'Report')] };
  const rule = { rule: 'Unavailable data access triggers diagnosis with the Helper', enforced_by: ['Diagnose', 'Advice', 'AccessUnresolved'], ends: ['AccessUnresolved'] };
  const inferred = strict({ ...w, rules: [rule] });
  assert.ok(!inferred.ok, 'by default a rule citing stop-only steps holds on every stop');
  assert.match(inferred.errors.join('\n'), /every ending/);
  const off = { ...w, rules: [{ ...rule, every_ending: false }] };
  assert.deepStrictEqual(obligations(off).onStop, []);
  assert.deepStrictEqual(obligations(off).compensations.sort(), ['AccessUnresolved', 'Advice', 'Diagnose']);
  const out = strict(off);
  assert.ok(out.ok, out.errors);
});
