'use strict';
// A value the workflow says a role decides itself (an offer, a verdict) is the role's to give. Found in the long-case
// benchmark: suppliers with no material refused to quote, because the prompt said every figure must come from messages.
const test = require('node:test');
const assert = require('node:assert');
const engine = require('../lib/engine');
const prompts = require('../lib/role-prompts');
const { parseFsm } = require('../lib/nuscr');

const FSM = {
  Buyer: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="Seller!QuoteRequest()", ];\n 1 -> 2 [label="Seller?Quote()", ];\n }',
  Seller: 'digraph G {\n 0;\n 1;\n 2;\n 0 -> 1 [label="Buyer?QuoteRequest()", ];\n 1 -> 2 [label="Buyer!Quote()", ];\n }',
};
const session = () => engine.newSession({ id: 's', workflow: { id: 'w', task: 'buying' }, enforcement: 'hard', analysis: {
  protocol: 'P', roles: ['Buyer', 'Seller'], projections: {},
  efsms: Object.fromEntries(Object.entries(FSM).map(([r, f]) => [r, parseFsm(f)])),
  facts: { Quote: { total: { type: 'Money', source: 'decided' }, delivery_date: { type: 'Date', source: 'decided' } },
    QuoteRequest: { quantity: { type: 'Int', source: 'material' } } } } });

test('a role without material is told that the values it decides are its own', () => {
  const text = prompts.system(session(), 'Seller', { goal: 'Answer the quote request.', material: '' }, '');
  assert.match(text, /YOUR MATERIAL: none/);
  assert.match(text, /The values you decide yourself are yours to give and come from no document: Quote\.total, Quote\.delivery_date/);
});

test('a role that decides nothing gets no such line; material roles get it after their material', () => {
  assert.doesNotMatch(prompts.system(session(), 'Buyer', { goal: 'Buy.', material: 'need 25 chairs' }, ''), /decide yourself/);
  const s = session();
  s.facts.QuoteRequest.note = { type: 'Text', source: 'decided' };
  assert.match(prompts.system(s, 'Buyer', { goal: 'Buy.', material: 'need 25 chairs' }, ''), /need 25 chairs\nThe values you decide yourself are yours to give and come from no document: QuoteRequest\.note/);
});
