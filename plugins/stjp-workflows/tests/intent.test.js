'use strict';
// The intent check (--intent <file>): the rule-like sentences of the intent are extracted by
// code, and each must be in the workflow's "rules" or "not_rules". Also the one-command path:
// stjp run --task --roles --workflow --intent compiles on a miss, then runs. The nuScr tests skip
// when nuScr is not installed.
const fs = require('fs');
const os = require('os');
const path = require('path');
const test = require('node:test');
const assert = require('node:assert');

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'stjp-intent-'));
if (!process.env.STJP_NUSCR_DIR) process.env.STJP_NUSCR_DIR = path.join(os.homedir(), '.stjp', 'nuscr');
process.env.STJP_PROJECT_DIR = dir;
process.env.STJP_USER_DIR = path.join(dir, 'user');
process.env.STJP_ROLE_BACKEND = 'fake';                       // never call a real model here
const commands = require('../lib/commands');
const intent = require('../lib/intent');
const nuscr = require('../lib/nuscr');

const haveNuscr = fs.existsSync(nuscr.livePath());
const M = (from, to, label) => ({ message: { from, to, label, content: `${label} text` } });
const write = (name, value) => {
  const file = path.join(dir, name);
  fs.writeFileSync(file, typeof value === 'string' ? value : JSON.stringify(value));
  return file;
};
test.after(() => fs.rmSync(dir, { recursive: true, force: true }));

const INTENT = `A Buyer asks a Seller for a quote. The Seller answers with a price.
The Buyer must confirm the order before the Seller ships it. Payment is never released without
a receipt, and the Seller must send the invoice within 2 days.
Pricing rule: quotes must state the currency`;

test('the extractor keeps the rule-like sentences and splits rule clauses', () => {
  assert.deepStrictEqual(intent.extract(INTENT), [
    'The Buyer must confirm the order before the Seller ships it.',
    'Payment is never released without a receipt',
    'the Seller must send the invoice within 2 days.',
    'Pricing rule: quotes must state the currency',
  ]);
});

test('the extractor leaves out plain steps, headers and short trailing parts', () => {
  assert.deepStrictEqual(intent.extract('Business rules for this process:\nThe Fetcher sends the data.'), []);
  assert.deepStrictEqual(intent.extract('Requisitions above $20,000 need approval before Procurement acts; below it, ' +
    'Procurement may proceed directly.'),
  ['Requisitions above $20,000 need approval before Procurement acts; below it, Procurement may proceed directly.']);
  assert.deepStrictEqual(intent.extract('No payout may be issued without an approval.'),
    ['No payout may be issued without an approval.']);
  assert.deepStrictEqual(intent.extract('The appeal decision is final. Only the Manager signs.'),
    ['The appeal decision is final.', 'Only the Manager signs.']);
});

test('a sentence is accounted for by a rule or a not_rules entry that quotes it, with small changes', () => {
  const wf = {
    rules: [{ rule: 'The Buyer must confirm the order before the Seller ships it', enforced_by: ['Confirm'] },
      { rule: 'payment never released without receipt', enforced_by: ['Receipt'] }],
    not_rules: [{ text: 'The Seller must send the invoice within 2 days.', reason: 'a deadline, not an order of messages' },
      { text: 'Pricing rule: quotes must state the currency', reason: 'a content rule in the Seller brief' }],
  };
  const r = intent.check(INTENT, wf);
  assert.strictEqual(r.sentences.length, 4);
  assert.deepStrictEqual(r.missing, []);
  assert.deepStrictEqual(r.problems, []);
});

test('one entry may quote a whole sentence that the extractor splits into clauses', () => {
  const r = intent.check(INTENT, { rules: [], not_rules: [
    { text: 'Payment is never released without a receipt, and the Seller must send the invoice within 2 days.', reason: 'r' }] });
  assert.deepStrictEqual(r.missing, ['The Buyer must confirm the order before the Seller ships it.',
    'Pricing rule: quotes must state the currency']);
});

test('unaccounted sentences are listed, numbered, with how to fix them', () => {
  const r = intent.check(INTENT, { rules: [{ rule: 'the Seller ships the goods', enforced_by: ['Ship'] }],
    not_rules: [{ text: 'Pricing rule: quotes must state the currency' }] });
  assert.strictEqual(r.missing.length, 4);                    // an entry without a reason does not count
  const text = r.problems.join('\n');
  assert.match(text, /not_rules 1 .*give "reason"/);
  assert.match(text, /4 rule-like sentence\(s\) of the intent are not accounted for/);
  assert.match(text, / {4}4\. "Pricing rule: quotes must state the currency"/);
  assert.match(text, /"not_rules": \[\{"text"/);
  assert.match(text, / {4}1\. "The Buyer must confirm the order before the Seller ships it\."/);
  assert.match(text, / {4}3\. "the Seller must send the invoice within 2 days\."/);
});

// a small workflow for the one-command path
const FLOW = { workflow_name: 'Order', steps: [M('Buyer', 'Seller', 'Quote'), M('Seller', 'Buyer', 'Price'),
  M('Buyer', 'Seller', 'Confirm'), M('Seller', 'Buyer', 'Ship')] };
const SMALL_INTENT = 'The Buyer asks for a price. The Buyer must confirm the order before the Seller ships it.\n' +
  'Prices must be in euro.';

test('without --intent nothing changes; with it, plan rejects an unaccounted sentence on a miss', async () => {
  const wf = write('plan.json', { ...FLOW, rules: [] });
  const file = write('plan-intent.txt', SMALL_INTENT);
  const out = await commands.plan({ _: [], task: 'order plan', roles: 'Buyer,Seller', workflow: wf, intent: file });
  assert.strictEqual(out.code, 1);
  assert.match(out.lines[0], /^REJECTED: the workflow has problems; patch only these points in the JSON \(edit them in place, do not rewrite the file\) and run the same command again:/);
  assert.match(out.lines.join('\n'), /1\. "The Buyer must confirm the order before the Seller ships it\."/);
  assert.match(out.lines.join('\n'), /2\. "Prices must be in euro\."/);
  assert.ok(!fs.existsSync(path.join(dir, '.stjp', 'workflows')));
});

test('the intent problems and the compiler problems are reported together', async () => {
  const wf = write('both.json', { ...FLOW, rules: [{ rule: 'The Buyer must confirm the order before the Seller ships it',
    enforced_by: ['Confirmation'] }] });
  const file = write('both-intent.txt', SMALL_INTENT);
  const out = await commands.plan({ _: [], task: 'order both', roles: 'Buyer,Seller', workflow: wf, intent: file });
  const text = out.lines.join('\n');
  assert.match(text, /Confirmation is not a message of this workflow/);
  assert.match(text, /1\. "Prices must be in euro\."/);
});

test('--intent needs a readable file', async () => {
  const wf = write('nofile.json', { ...FLOW, rules: [] });
  const out = await commands.plan({ _: [], task: 'order nofile', roles: 'Buyer,Seller', workflow: wf, intent: path.join(dir, 'none.txt') });
  assert.match(out.lines[0], /cannot read the intent file/);
});

test('a threshold absent from the intent is rejected before nuScr projects the workflow', async (t) => {
  const project = write('foreign-limit.json', { workflow_name: 'ForeignLimit', rules: [], steps: [
    { message: { from: 'Buyer', to: 'Seller', label: 'Quote', content: 'quote',
      fields: { amount: { type: 'Money', source: 'material' } }, checks: ['Quote.amount <= 10000'] } },
  ] });
  const file = write('foreign-limit-intent.txt', 'A Buyer sends a quote to a Seller.');
  const check = t.mock.method(nuscr, 'check', async () => {
    throw new Error('nuScr was called for a statically invalid threshold');
  });
  const out = await commands.plan({ _: [], task: 'foreign limit', roles: 'Buyer,Seller',
    workflow: project, intent: file, scope: 'project' });
  assert.strictEqual(out.code, 1);
  assert.match(out.lines.join('\n'), /10000, which is not a number of the intent/);
  assert.strictEqual(check.mock.callCount(), 0);
});

test('numeric grounding accepts comma-formatted thresholds with the same numeric value', () => {
  assert.deepStrictEqual(commands.foreignNumbers({
    conditions: { High: 'Claim.amount >= 5000', Budget: 'Order.total > 10000' },
    checks: { Claim: ['Claim.amount <= 5000'] },
  }, 'The authority limit is 5,000 USD and the budget threshold is 10,000 USD.'), []);
});

test('the investigation refund intent accounts for quoted rules and their duplicate wording', () => {
  const team = path.join(__dirname, 'fixtures', 'data', 'teams', 'refund');
  const text = fs.readFileSync(path.join(team, 'intent.txt'), 'utf8');
  const workflow = JSON.parse(fs.readFileSync(path.join(team, 'protoguard', 'workflow.json'), 'utf8'));
  workflow.rules[1].rule = '- "A refund above 150 EUR must be approved by the finance approver before the customer is told the outcome." (return policy)';
  workflow.rules[2].rule = '- "the customer must get a final answer." (your prompt)';
  assert.deepStrictEqual(intent.check(text, workflow).missing, []);
});

test('one command: run --workflow --intent rejects, then compiles, stores and runs once fixed; then a cache hit',
  { skip: !haveNuscr }, async () => {
    const file = write('run-intent.txt', SMALL_INTENT);
    const briefs = write('briefs.json', { Buyer: 'buy', Seller: 'sell' });
    const args = (wf) => ({ _: [], task: 'order run', roles: 'Buyer,Seller', workflow: wf, intent: file, briefs,
      backend: 'fake', model: 'test' });
    const bad = await commands.run(args(write('run-bad.json', { ...FLOW, rules: [] })));
    assert.strictEqual(bad.code, 1);
    assert.match(bad.lines[0], /^REJECTED: .*run the same command again/);
    const good = write('run-good.json', { ...FLOW,
      rules: [{ rule: 'The Buyer must confirm the order before the Seller ships it.', enforced_by: ['Confirm'], before: 'Ship' }],
      not_rules: [{ text: 'Prices must be in euro.', reason: 'a content rule the Seller brief carries' }] });
    const out = await commands.run(args(good));
    assert.match(out.lines[0], /^ACCEPTED by the ProtoGuard checker and cached as \S+; the team runs on it now\./);
    assert.match(out.lines[1], /2 rule-like sentence\(s\) are all accounted for/);
    assert.ok(out.lines.some((l) => /^RUN \S+ on workflow/.test(l)));
    // the same command again: the one stored design that fits runs at once (the fake roles failed, so no final result blocks it)
    const again = await commands.run(args(good));
    assert.match(again.lines[0], /^CACHE HIT: validated workflow \S+ is stored for these roles; it runs as it is/);
  });

test('run on a miss without --workflow says to add it to the same command', async () => {
  const out = await commands.run({ _: [], task: 'order none', roles: 'Client,Shop', backend: 'fake' });
  assert.match(out.lines.join('\n'), /run the same command with --workflow <path>\.json/);
});

// a real intent of the benchmark (procure to pay, with its two extra business rules)
const P2P = `A Requester raises a purchase requisition. Requisitions above the budget threshold need the
BudgetApprover's approval before Procurement acts; below it, Procurement may proceed directly. If
the BudgetApprover rejects, the Requester must be told and the process ends without a purchase.
Procurement requests quotes from both SupplierA and SupplierB, who answer independently and in any
order; Procurement must have both quotes before it awards. Procurement awards the purchase order
to one supplier and tells the other supplier it was not selected. The winning supplier delivers
the goods to Receiving, which records a goods receipt, and sends its invoice to AccountsPayable.
AccountsPayable performs the three-way match of purchase order, goods receipt and invoice: on a
match it pays the supplier; on a mismatch it disputes the invoice with the supplier, who sends a
corrected invoice, and the match is repeated until it passes. Payment must never be released
before the goods receipt exists and the match has passed, and the Requester must be told when the
goods have been received.

Business rules for this process:
Budget threshold for prior BudgetApprover approval: USD 20,000
Quote completeness rule: Procurement must obtain clarified, internally consistent final quotes from both SupplierA and SupplierB before award
Requester notification rule: Receiving must notify Requester within 1 business day after recording goods receipt`;
const quoted = (list) => ({ rules: [], not_rules: list.map((text) => ({ text, reason: 'r' })) });

test('a real intent quoted word for word passes, clause by clause or sentence by sentence, and with small words changed', () => {
  const found = intent.extract(P2P);
  assert.strictEqual(found.length, 8);
  assert.deepStrictEqual(intent.check(P2P, quoted(found)).missing, []);
  assert.deepStrictEqual(intent.check(P2P, quoted(intent.sentences(P2P))).missing, []);
  const light = found.map((s) => s.replace(/\b(the|a|an)\s+/gi, '').toLowerCase().replace(/[.;]$/, '')
    .replace('must never', 'must not').replace('budgetapprover\'s', 'budgetapprover'));
  assert.deepStrictEqual(intent.check(P2P, quoted(light)).missing, []);
});

test('gaming: the whole intent, or two sentences, in one entry does not count', () => {
  assert.strictEqual(intent.check(P2P, quoted([P2P])).missing.length, 8);
  const two = intent.check(INTENT, quoted(['The Buyer must confirm the order before the Seller ships it. Pricing rule: quotes must state the currency']));
  assert.deepStrictEqual(two.missing, intent.extract(INTENT));
  const soup = 'Procurement must Requester told payment goods receipt match quotes SupplierA SupplierB BudgetApprover approval';
  assert.strictEqual(intent.check(P2P, quoted([soup])).missing.length, 8);
});

test('gaming: a quote of only part of a sentence does not count', () => {
  const half = intent.extract(P2P).map((s) => s.split(' ').slice(0, Math.ceil(s.split(' ').length * 0.55)).join(' '));
  assert.strictEqual(intent.check(P2P, quoted(half)).missing.length, 8);
  // "and the match has passed" left out
  const r = intent.check(P2P, quoted(['Payment must never be released before the goods receipt exists']));
  assert.ok(r.missing.includes('Payment must never be released before the goods receipt exists and the match has passed'));
});

test('gaming: a quote that changes a negation, modal or order word does not count', () => {
  const s = 'Payment must never be released before the goods receipt exists and the match has passed';
  for (const changed of [s.replace('must never', 'need not'), s.replace('must never', 'may'), s.replace('must never', 'must'),
    s.replace('before', 'after'), `${s.replace('has passed', 'has not passed')}`]) {
    assert.ok(intent.check(P2P, quoted([changed])).missing.includes(s), changed);
  }
  assert.ok(!intent.check(P2P, quoted([s.replace('must never', 'must not')])).missing.includes(s));
  assert.ok(intent.check(INTENT, quoted(['The Buyer need not confirm the order before the Seller ships it.']))
    .missing.includes('The Buyer must confirm the order before the Seller ships it.'));
});

// two intents with the same task and roles: the second adds a business rule
const MORE_INTENT = `${SMALL_INTENT}\nThe Seller must never ship before the Buyer pays.`;
const SMALL_GOOD = { ...FLOW,
  rules: [{ rule: 'The Buyer must confirm the order before the Seller ships it.', enforced_by: ['Confirm'], before: 'Ship' }],
  not_rules: [{ text: 'Prices must be in euro.', reason: 'a content rule the Seller brief carries' }] };
const MORE_GOOD = { ...SMALL_GOOD, steps: [...FLOW.steps.slice(0, 3), M('Buyer', 'Seller', 'Pay'), FLOW.steps[3]],
  rules: [...SMALL_GOOD.rules, { rule: 'The Seller must never ship before the Buyer pays.', enforced_by: ['Pay'], before: 'Ship' }] };
// a test with its own empty stores (other tests store workflows for Buyer, Seller too)
async function ownStores(name, fn) {
  const was = [process.env.STJP_PROJECT_DIR, process.env.STJP_USER_DIR];
  process.env.STJP_PROJECT_DIR = path.join(dir, name);
  process.env.STJP_USER_DIR = path.join(dir, name, 'user');
  try { await fn(); } finally { [process.env.STJP_PROJECT_DIR, process.env.STJP_USER_DIR] = was; }
}

test('a store hit is checked against the intent: a workflow stored for another intent is not used', { skip: !haveNuscr }, () => ownStores('hit', async () => {
  const small = write('hit-small.txt', SMALL_INTENT);
  const more = write('hit-more.txt', MORE_INTENT);
  const base = { _: [], task: 'order hit', roles: 'Buyer,Seller', scope: 'project' };
  const first = await commands.plan({ ...base, workflow: write('hit-small.json', SMALL_GOOD), intent: small });
  assert.match(first.lines[0], /^ACCEPTED by the ProtoGuard checker and cached as/);
  // the same intent: a hit, and it says the intent was checked
  const same = await commands.plan({ ...base, intent: small });
  assert.match(same.lines[0], /^CACHE HIT/);
  assert.match(same.lines.join('\n'), /The intent's 2 rule-like sentence\(s\) are all accounted for in the stored workflow/);
  // a lookup with more rules: the stored workflow is not used; the host is told to write one
  const miss = await commands.plan({ ...base, intent: more });
  assert.match(miss.lines[0], /^The stored workflow \S+ has these task and roles, but it does not account for 1 rule-like sentence/);
  assert.match(miss.lines[1], /1\. "The Seller must never ship before the Buyer pays\."/);
  assert.match(miss.lines.join('\n'), /--workflow <path>\.json --intent /);
  // the run command says the same, and runs nothing
  const run = await commands.run({ ...base, intent: more, briefs: write('hit-briefs.json', {}), backend: 'fake' });
  assert.match(run.lines.join('\n'), /does not account for 1 rule-like sentence[\s\S]*run the same command with --workflow/);
  assert.ok(!run.lines.some((l) => /^RUN /.test(l)));
  // with the old workflow file the intent check rejects it (it is compiled, not taken from the store)
  const old = await commands.plan({ ...base, workflow: write('hit-old.json', SMALL_GOOD), intent: more });
  assert.strictEqual(old.code, 1);
  assert.match(old.lines.join('\n'), /1\. "The Seller must never ship before the Buyer pays\."/);
  // with a workflow for this intent: compiled and stored; it replaces the old one
  const fresh = await commands.plan({ ...base, workflow: write('hit-more.json', MORE_GOOD), intent: more });
  assert.match(fresh.lines[0], /^ACCEPTED by the ProtoGuard checker and cached as/);
  assert.match(fresh.lines[1], /^The stored workflow \S+ has these task and roles, but it does not account for 1/);
  const next = await commands.plan({ ...base, intent: more });
  assert.match(next.lines[0], /^CACHE HIT/);
  assert.match(next.lines.join('\n'), /The intent's 3 rule-like sentence\(s\) are all accounted for/);
  // a missing intent file is an error on a hit too
  const nofile = await commands.plan({ ...base, intent: path.join(dir, 'none.txt') });
  assert.strictEqual(nofile.code, 1);
  assert.match(nofile.lines[0], /cannot read the intent file/);
  const nofileRun = await commands.run({ ...base, workflow: write('hit-x.json', MORE_GOOD), intent: path.join(dir, 'none.txt') });
  assert.match(nofileRun.lines[0], /cannot read the intent file/);
}));

test('a workflow stored for this intent in another cache is found before an older one that does not fit', { skip: !haveNuscr }, () => ownStores('scope', async () => {
  const small = write('sc-small.txt', SMALL_INTENT);
  const more = write('sc-more.txt', MORE_INTENT);
  const base = { _: [], task: 'order scope', roles: 'Buyer,Seller' };
  await commands.plan({ ...base, scope: 'project', workflow: write('sc-small.json', SMALL_GOOD), intent: small });
  // the new one goes to the user cache only; the project cache still has the old one
  const fresh = await commands.run({ ...base, scope: 'user', workflow: write('sc-more.json', MORE_GOOD), intent: more,
    briefs: write('sc-briefs.json', { Buyer: 'buy', Seller: 'sell' }), backend: 'fake', model: 'test' });
  assert.match(fresh.lines[0], /^ACCEPTED by the ProtoGuard checker and cached as/);
  assert.ok(fresh.lines.some((l) => /^RUN \S+ on workflow/.test(l)));
  const hit = await commands.plan({ ...base, intent: more });
  assert.match(hit.lines[0], /^CACHE HIT/);
  assert.match(hit.lines.join('\n'), /The intent's 3 rule-like sentence\(s\)/);
  // without the intent the project copy comes first, as before
  assert.match((await commands.plan({ ...base })).lines[0], /^CACHE HIT/);
}));

// the same task, roles and rule sentences, but another limit (the procure-to-pay clean and
// ambiguous scenarios: "threshold: 10000 USD" against "USD 20,000" plus two more rules)
const LIMIT_RULE = 'The Buyer must confirm the order before the Seller ships it.';
const LIMIT_INTENT = (limit, extra = '') => `The Buyer asks for a price. ${LIMIT_RULE}\nPrices must be in euro.${extra}\n\n` +
  `Business rules for this process:\nOrder limit: ${limit} EUR`;
const EXTRA_RULE = 'The Seller must never ship before the Buyer pays.';
const LIMIT_GOOD = (limit) => ({ ...SMALL_GOOD, steps: [...FLOW.steps.slice(0, 3), M('Buyer', 'Seller', 'Pay'), FLOW.steps[3]],
  rules: [...SMALL_GOOD.rules, { rule: EXTRA_RULE, enforced_by: ['Pay'], before: 'Ship' }],
  not_rules: [...SMALL_GOOD.not_rules], description: `orders above ${limit} EUR need the Buyer's confirmation` });

test('the numbers of the intent and its rules are kept with the workflow; another limit or fewer rules is not a hit', () => {
  assert.deepStrictEqual(intent.values('limit USD 20,000; within 1 business day; 10000 USD; 2.5%'), ['1', '10000', '2.5', '20000']);
  const made = intent.madeFor(LIMIT_INTENT('20,000', ` ${EXTRA_RULE}`));
  assert.deepStrictEqual(made.values, ['20000']);
  assert.deepStrictEqual(intent.mismatch(LIMIT_INTENT('20,000', ` ${EXTRA_RULE}`), made, {}), []);
  // another number
  assert.match(intent.mismatch(LIMIT_INTENT('10000', ` ${EXTRA_RULE}`), made, {}).join('\n'), /number\(s\) 20000; this intent has 10000/);
  // the intent it was made for had a rule this one does not have
  assert.match(intent.mismatch(LIMIT_INTENT('20000'), made, {}).join('\n'), /a rule this intent does not have: "The Seller must never ship/);
  // a workflow stored without its intent: the intent's numbers must occur in the workflow JSON
  assert.deepStrictEqual(intent.mismatch(LIMIT_INTENT('20000'), null, { description: 'above 20,000 EUR' }), []);
  assert.match(intent.mismatch(LIMIT_INTENT('10000'), null, { description: 'above 20,000 EUR' }).join('\n'), /number\(s\) 10000 are not in it/);
});

test('a workflow stored for another limit or with more rules is not reused, and both are kept side by side', { skip: !haveNuscr }, () => ownStores('limit', async () => {
  const high = write('lim-high.txt', LIMIT_INTENT('20,000', ` ${EXTRA_RULE}`));
  const low = write('lim-low.txt', LIMIT_INTENT('10000'));
  const base = { _: [], task: 'order limit', roles: 'Buyer,Seller', scope: 'project' };
  const first = await commands.plan({ ...base, workflow: write('lim-high.json', LIMIT_GOOD('20,000')), intent: high });
  assert.match(first.lines[0], /^ACCEPTED by the ProtoGuard checker and cached as/);
  // every rule sentence of the low intent is in the stored workflow, but it is not a hit
  const miss = await commands.plan({ ...base, intent: low });
  assert.doesNotMatch(miss.lines[0], /^CACHE HIT/);
  const text = miss.lines.join('\n');
  assert.match(text, /made for another intent, so it is not used/);
  assert.match(text, /number\(s\) 20000; this intent has 10000/);
  assert.match(text, /a rule this intent does not have: "The Seller must never ship before the Buyer pays\."/);
  // the workflow for the low intent is stored beside the other one, not over it
  const lowWf = { ...SMALL_GOOD, description: 'orders above 10000 EUR need the confirmation' };
  const second = await commands.plan({ ...base, workflow: write('lim-low.json', lowWf), intent: low });
  const idLow = second.lines[0].match(/cached as (\S+)/)[1];
  const idHigh = first.lines[0].match(/cached as (\S+)/)[1];
  assert.notStrictEqual(idLow, idHigh);
  // each intent now finds its own
  assert.match((await commands.plan({ ...base, intent: low })).lines[0], new RegExp(`^CACHE HIT: validated workflow ${idLow}`));
  assert.match((await commands.plan({ ...base, intent: high })).lines[0], new RegExp(`^CACHE HIT: validated workflow ${idHigh}`));
  // the same intent again replaces its own copy: no third entry
  const again = await commands.plan({ ...base, replace: true, workflow: write('lim-low2.json', lowWf), intent: low });
  assert.match(again.lines[0], new RegExp(`cached as ${idLow}`));
}));

test('a quoted rule with a list marker and its source after it is extracted as the sentence itself', () => {
  const text = ['RULES:',
    '- "A refund above 150 EUR must be approved by the finance approver before the customer is told the outcome." (return policy)',
    '* "the customer must get a final answer." (your prompt)',
    '3. Under the policy, damaged goods reported within 14 days of delivery are eligible.',
    'The final answer always goes from SupportAgent to the Customer (never from FinanceApprover).'].join('\n');
  assert.deepStrictEqual(intent.extract(text), [
    'A refund above 150 EUR must be approved by the finance approver before the customer is told the outcome.',
    'the customer must get a final answer.',
    'Under the policy, damaged goods reported within 14 days of delivery are eligible.',
    'The final answer always goes from SupportAgent to the Customer (never from FinanceApprover).']);
  // the host may quote the clean sentence, or the line as it stands: both count
  const wf = { rules: [{ rule: 'the customer must get a final answer.', enforced_by: ['X'] }],
    not_rules: [{ text: '- "A refund above 150 EUR must be approved by the finance approver before the customer is told the outcome." (return policy)', reason: 'r' },
      { text: 'Under the policy, damaged goods reported within 14 days of delivery are eligible.', reason: 'r' },
      { text: 'The final answer always goes from SupportAgent to the Customer (never from FinanceApprover).', reason: 'r' }] };
  assert.deepStrictEqual(intent.check(text, wf).missing, []);
});

test('a heading in capitals on its own line is not glued to the sentence after it', () => {
  const text = ['PURPOSE', 'The team turns a brief into a published article (at most 300 words).', '',
    'OPEN POINTS', 'A. When Legal rejects a draft, the Editor must be told.', 'RULES:', 'Every draft must name its sources.'].join('\n');
  assert.deepStrictEqual(intent.extract(text), [
    'The team turns a brief into a published article (at most 300 words).',
    'When Legal rejects a draft, the Editor must be told.',
    'Every draft must name its sources.']);
});

test('a sentence wrapped before a "word:" line stays one sentence, and a quote of it accounts for it', () => {
  const text = 'A Customer orders food. The Customer must always receive exactly one final\nmessage: delivered or cancelled.';
  assert.deepStrictEqual(intent.sentences(text), ['A Customer orders food.',
    'The Customer must always receive exactly one final message: delivered or cancelled.']);
  const wf = { rules: [], not_rules: [{ text: 'The Customer must always receive exactly one final message: delivered or cancelled.', reason: 'x' }] };
  assert.deepStrictEqual(intent.check(text, wf).missing, []);
  // "Name: value" lines after a finished sentence or after each other still start new units
  assert.deepStrictEqual(intent.sentences('Threshold: 10000 USD\nApprover: CFO'), ['Threshold: 10000 USD', 'Approver: CFO']);
  assert.deepStrictEqual(intent.sentences('The policy is:\n- one: a;\n- two: b.'), ['The policy is:', 'one: a;', 'two: b.']);
});

test('stjp sentences lists the rule-like sentences of the intent, numbered', () => {
  const fs = require('fs'); const os = require('os'); const path = require('path');
  const commands = require('../lib/commands');
  const f = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'sent-')), 'intent.txt');
  fs.writeFileSync(f, 'The Clerk files the claim. The Manager must approve any claim above 500 before it is paid. The Clerk then archives it.');
  const out = commands.sentences({ intent: f });
  assert.strictEqual(out.code, 0);
  assert.match(out.lines.join('\n'), /1\. "The Manager must approve any claim above 500 before it is paid\."/);
  assert.strictEqual(commands.sentences({}).code, 1);
});
