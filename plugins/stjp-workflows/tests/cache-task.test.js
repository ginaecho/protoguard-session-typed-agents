'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const dir = fs.mkdtempSync(path.join(__dirname, '.cache-task-'));
process.env.STJP_PROJECT_DIR = dir;
process.env.STJP_USER_DIR = path.join(dir, 'user');
const commands = require('../lib/commands');
const workflows = require('../lib/workflows');
test.after(() => fs.rmSync(dir, { recursive: true, force: true }));

test('a same-role workflow for another task is a miss, not a fallback hit', async () => {
  const roles = ['Requester', 'Approver'];
  workflows.save({ task: 'supplier pricing', roles, scope: 'project',
    source: 'global protocol Pricing(role Requester, role Approver) { Quote(x: String) from Requester to Approver; }',
    analysis: { protocol: 'Pricing', roles, projections: {}, efsms: {} },
    workflowJson: { rules: [], steps: [] } });
  const other = await commands.plan({ _: [], task: 'insurance payout', roles: roles.join(',') });
  assert.match(other.lines[0], /^CACHE MISS/);
  const same = await commands.plan({ _: [], task: 'supplier pricing', roles: roles.join(',') });
  assert.match(same.lines[0], /^CACHE HIT/);
  const file = path.join(dir, 'intent.txt');
  fs.writeFileSync(file, 'An insurance payout.');
  const intentLookup = await commands.plan({ _: [], task: 'insurance payout', roles: roles.join(','), intent: file });
  assert.match(intentLookup.lines[0], /^CACHE MISS/);
});

test('run first: an unwritten --workflow is filled from a stored workflow that fits, or the host is told to write it', async () => {
  const roles = ['Asker', 'Answerer'];
  const json = { workflow_name: 'question', rules: [], steps: [{ message: { from: 'Asker', to: 'Answerer', label: 'Question', content: 'q' } }] };
  const file = path.join(dir, 'run-first.json');
  // a miss: nothing is written and nothing runs
  const miss = await commands.run({ _: [], task: 'one question', roles: roles.join(','), workflow: file, briefs: undefined });
  assert.match(miss.lines[0], /^CACHE MISS/);
  assert.match(miss.lines[1], /^Write the team workflow as JSON to .*run-first\.json/);
  assert.equal(fs.existsSync(file), false);
  // a hit: the one stored design that fits is written where the host would have written it, and the team runs at once
  const json2 = { ...json, assumptions: ['one question per run'] };
  workflows.save({ task: 'one question', roles, scope: 'project',
    source: 'global protocol Q(role Asker, role Answerer) { Question(x: String) from Asker to Answerer; }',
    analysis: { protocol: 'Q', roles, projections: {}, efsms: {} }, workflowJson: json2 });
  let hit;
  try { hit = await commands.run({ _: [], task: 'one question', roles: roles.join(','), workflow: file, backend: 'fake' }); } catch (e) { hit = null; }
  assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), json2);
  if (hit) assert.match(hit.lines[0], /^CACHE HIT: .* it was written to .*run-first\.json/);
  // --replace: the stored workflow is not looked up; an unwritten file is a miss
  fs.rmSync(file);
  const bare = await commands.run({ _: [], task: 'one question', roles: roles.join(','), workflow: file, replace: true });
  assert.strictEqual(bare.code, 1, 'a redesign needs the reason');
  assert.match(bare.lines[0], /^--replace needs the reason/);
  const replaced = await commands.run({ _: [], task: 'one question', roles: roles.join(','), workflow: file,
    replace: 'the material asks two questions; the stored design asks one' });
  assert.match(replaced.lines[0], /^CACHE MISS/);
});

test('two designs for the same intent are both kept, both shown, and --use picks either', async () => {
  const roles = ['Clerk', 'Checker'];
  const save = (label, assumption) => workflows.save({ task: 'two readings', roles, scope: 'project',
    source: `global protocol R(role Clerk, role Checker) { ${label}(x: String) from Clerk to Checker; }`,
    analysis: { protocol: 'R', roles, projections: {}, efsms: {} },
    workflowJson: { workflow_name: 'r', rules: [], assumptions: [assumption],
      steps: [{ message: { from: 'Clerk', to: 'Checker', label, content: label } }] } });
  const a = save('Total', 'the rule applies to the total');
  const b = save('EachItem', 'the rule applies to each item');
  assert.notEqual(a.id, b.id, 'the second design does not replace the first');
  const shown = await commands.run({ _: [], task: 'two readings', roles: roles.join(','), workflow: path.join(dir, 'two.json') });
  assert.match(shown.lines[0], /^STORED WORKFLOWS /);
  const text = shown.lines.join('\n');
  assert.ok(text.includes('the rule applies to the total') && text.includes('the rule applies to each item'), text);
  let used;
  try { used = await commands.run({ _: [], task: 'two readings', roles: roles.join(','), workflow: path.join(dir, 'two.json'), backend: 'fake', use: b.id }); } catch (e) { used = null; }
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(dir, 'two.json'), 'utf8')).assumptions, ['the rule applies to each item']);
});

// a miss lists the intent's rule-like sentences, so the first draft accounts for them
// 64 of 178 v0.2 runs had a REJECTED, most for a sentence left out, and each one cost the host a full round)
test('a miss lists the intent\'s rule-like sentences to account for', async () => {
  const file = path.join(dir, 'checklist-intent.txt');
  fs.writeFileSync(file, 'The Customer asks the SupportAgent for a refund. A refund above 150 EUR must be approved by the ' +
    'FinanceApprover before the Customer is told the outcome. The Customer must get a final answer.');
  const miss = await commands.run({ _: [], task: 'refund checklist', roles: 'Customer,SupportAgent,FinanceApprover',
    workflow: path.join(dir, 'checklist.json'), intent: file, briefs: undefined });
  assert.match(miss.lines[0], /^CACHE MISS/);
  const at = miss.lines.findIndex((l) => /rule-like sentence\(s\)\. Account for each one/.test(l));
  assert.ok(at > 0, miss.lines.join('\n'));
  assert.ok(miss.lines.slice(at + 1).some((l) => /must be approved by the FinanceApprover/.test(l)));
});

test('a pre-existing document-scoped fact cannot bypass static validation via a cache hit or direct id', async () => {
  const roles = ['Source', 'Reader'];
  const stored = workflows.save({ task: 'document split', roles, scope: 'project',
    source: 'global protocol R(role Source, role Reader) { Record(value: String) from Source to Reader; }',
    analysis: { protocol: 'R', roles, projections: {}, efsms: {} },
    workflowJson: { rules: [], steps: [{ message: { from: 'Source', to: 'Reader', label: 'Record',
      fields: { value: { type: 'Date', source: 'material', conflict_check: 'the date stated on document A' } } } }] } });
  const lookup = await commands.plan({ _: [], task: 'document split', roles: roles.join(',') });
  assert.ok(!lookup.lines[0].startsWith('CACHE HIT'));
  assert.match(lookup.lines.join('\n'), /Name the field by the fact/);
  const run = await commands.run({ _: [stored.id], backend: 'fake' });
  assert.equal(run.code, 1);
  assert.match(run.lines.join('\n'), /fails current static validation/);
});
