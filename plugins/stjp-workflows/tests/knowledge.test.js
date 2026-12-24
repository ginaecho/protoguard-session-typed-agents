'use strict';
// Least knowledge (lib/knowledge.js): each role knows its part of the protocol and the intent's sentences that concern
// it, from the checked workflow, not from what the host chose to share. Found in the long-case benchmark: the host put
// every business rule in "_shared", so the suppliers read the buyer's budget threshold.
const test = require('node:test');
const assert = require('node:assert');
const K = require('../lib/knowledge');
const engine = require('../lib/engine');
const prompts = require('../lib/role-prompts');
const { parseFsm } = require('../lib/nuscr');

const INTENT = 'A Requester raises a purchase requisition. Requisitions above the budget threshold need the BudgetApprover\'s ' +
  'approval before Procurement acts. Procurement requests quotes from both SupplierA and SupplierB. The Receiving Clerk ' +
  'records the goods receipt. Payment must never be released before the goods receipt exists.\n\n' +
  'Business rules for this process:\nBudget threshold for prior BudgetApprover approval: USD 20,000\n';
const msg = (from, to, label, content, fields) => ({ message: { from, to, label, content, ...(fields ? { fields } : {}) } });
const WF = { workflow_name: 'p2p',
  rules: [{ rule: 'Payment must never be released before the goods receipt exists.', enforced_by: ['Payment'], after: 'GoodsReceipt' }],
  steps: [msg('Requester', 'BudgetApprover', 'Requisition', 'the requisition'), msg('BudgetApprover', 'Procurement', 'BudgetApproval', 'approved'),
    msg('Procurement', 'SupplierA', 'QuoteRequest', 'items and date'),
    msg('SupplierA', 'Procurement', 'Quote', 'the offer', { total: { type: 'Money', source: 'decided' } }),
    msg('SupplierA', 'ReceivingClerk', 'Delivery', 'the goods'), msg('ReceivingClerk', 'Payer', 'GoodsReceipt', 'what arrived'),
    msg('Payer', 'SupplierA', 'Payment', 'the payment')] };

test('each role gets its own messages and only the sentences that concern it', () => {
  const { roles, unassigned } = K.knowledgeOf(WF, INTENT);
  assert.deepStrictEqual(roles.SupplierA.sends.map((m) => m.label), ['Quote', 'Delivery']);
  assert.deepStrictEqual(roles.SupplierA.receives.map((m) => `${m.label} from ${m.from}`), ['QuoteRequest from Procurement', 'Payment from Payer']);
  assert.deepStrictEqual(roles.SupplierA.decided, ['Quote.total']);
  // the supplier does not read the buyer's budget threshold; the approver does
  assert.ok(!roles.SupplierA.rules.some((s) => /budget/i.test(s)), roles.SupplierA.rules.join('\n'));
  assert.ok(roles.BudgetApprover.rules.includes('Budget threshold for prior BudgetApprover approval: USD 20,000'));
  // a role named with spaces in the intent ("Receiving Clerk") is found; a message named in a sentence reaches its roles
  assert.ok(roles.ReceivingClerk.rules.includes('The Receiving Clerk records the goods receipt.'));
  assert.ok(roles.Payer.rules.includes('Payment must never be released before the goods receipt exists.'));
  assert.ok(roles.SupplierA.rules.includes('Payment must never be released before the goods receipt exists.'));   // it receives the Payment
  assert.deepStrictEqual(unassigned, []);
});

test('a sentence that names no role and no message of a role goes to no one, and is listed', () => {
  const { roles, unassigned } = K.knowledgeOf(WF, `${INTENT}\nThe weather is irrelevant to everyone here.\n`);
  assert.deepStrictEqual(unassigned, ['The weather is irrelevant to everyone here.']);
  assert.ok(Object.values(roles).every((k) => !k.rules.some((s) => /weather/.test(s))));
});

test('"_shared" may not repeat the intent; a case reference may stay', () => {
  assert.deepStrictEqual(K.sharedQuotes('Case PUR-0042.', INTENT), []);
  assert.deepStrictEqual(K.sharedQuotes('Case PUR-0042. Budget threshold for prior BudgetApprover approval: USD 20,000.', INTENT),
    ['Budget threshold for prior BudgetApprover approval: USD 20,000']);
});

test('the system prompt shows the role its part of the protocol and its rules', () => {
  const FSM = { SupplierA: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="Procurement!Quote()", ];\n }',
    Procurement: 'digraph G {\n 0;\n 1;\n 0 -> 1 [label="SupplierA?Quote()", ];\n }' };
  const s = engine.newSession({ id: 's', workflow: { id: 'w', task: 'p2p' }, enforcement: 'hard', analysis: {
    protocol: 'P', roles: ['SupplierA', 'Procurement'], projections: {},
    efsms: Object.fromEntries(Object.entries(FSM).map(([r, f]) => [r, parseFsm(f)])), knowledge: K.knowledgeOf(WF, INTENT).roles } });
  const text = prompts.system(s, 'SupplierA', { material: '' }, 'Case PUR-0042.');
  assert.match(text, /YOUR PART OF THE PROCESS[\s\S]*- Quote to Procurement: the offer/);
  assert.match(text, /THE RULES OF THE PROCESS THAT CONCERN YOU[\s\S]*Procurement requests quotes from both SupplierA and SupplierB\./);
  assert.doesNotMatch(text, /20,000/);
});

test('design summaries expose fact checks and honest stops, including explicit recovery paths', () => {
  const input = msg('Source', 'Reader', 'Record', 'input', {
    event_date: { type: 'Date', source: 'material', conflict_check: 'the event date' },
    amount: 'Money',
  });
  input.message.can_fail = true;
  const workflow = { steps: [input, { decision: { by: 'Reader',
    branches: [{ when: 'accepts', steps: [msg('Reader', 'Source', 'Accepted')] }],
    not_decided: [msg('Reader', 'Source', 'Clarify', 'which fact is open')],
  } }] };
  const text = K.designSummary(workflow).join('\n');
  assert.match(text, /conflict check: "the event date"/);
  assert.match(text, /amount: Money \(from the sender's material\)/);
  assert.match(text, /Record[\s\S]*not yet: stop unresolved/);
  assert.match(text, /not decided:[\s\S]*Reader -> Source: Clarify/);
  workflow.steps[1].decision.not_decided = false;
  assert.match(K.designSummary(workflow).join('\n'), /no not-decided branch/);
  input.message.not_yet = [msg('Source', 'Reader', 'Missing', 'why it is unavailable')];
  assert.match(K.designSummary(workflow).join('\n'), /not yet:\n[\s\S]*Source -> Reader: Missing/);
});
