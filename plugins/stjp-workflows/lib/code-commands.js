'use strict';
// stjp code-check / code-rewrite / code-confirm: a coding agent validates the interaction of a program in any
// language and changes the file to the validated version. The agent reads the code and writes the edits; these
// commands do every check in code (lib/code-validate.js) and write the user's file only after all of them hold.
// State between the commands is kept per file in .stjp/code/<name>/.
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const cv = require('./code-validate');
const paths = require('./paths');

const ok = (...lines) => ({ lines, code: 0 });
const refuse = (...lines) => ({ lines, code: 1 });
const hash = (text) => crypto.createHash('sha256').update(text).digest('hex');
const workDir = (file) => path.join(paths.projectRoot(), 'code',
  `${path.basename(file).replace(/[^A-Za-z0-9._-]/g, '_')}-${hash(path.resolve(file)).slice(0, 8)}`);
const eol = (text) => (text.includes('\r\n') ? '\r\n' : '\n');
const unix = (text) => text.replace(/\r\n/g, '\n');

function load(file, what) {
  if (!file) throw new Error(`name ${what}`);
  try { return fs.readFileSync(file, 'utf8'); } catch (e) { throw new Error(`cannot read ${what} ${file}: ${e.message}`); }
}
function json(file, what) {
  const text = load(file, what);
  try { return JSON.parse(text); } catch (e) { throw new Error(`${what} ${file} is not JSON: ${e.message}`); }
}
const workflowOf = (reading) => (reading && reading.workflow && reading.workflow.steps ? reading.workflow : reading);

function table(m) {
  return [...[...m.rows].sort((a, b) => (a.line || 0) - (b.line || 0))
    .map((r) => `  line ${String(r.line ?? '?').padStart(4)}  ${r.from} -> ${r.to}: ${r.label}  |  ${r.text}${r.ok ? '' : `   <-- ${r.problem}`}`),
  ...m.uncovered.map((u) => `  line ${String(u.line).padStart(4)}  (not in your reading)  |  ${u.text}   <-- this line sends a message that the reading leaves out`)];
}

function codeCheck(args) {
  const file = args.file || args._[0];
  let raw; let reading;
  try { raw = load(file, 'the code file (--file)'); reading = json(args.reading, 'the reading (--reading)'); } catch (e) {
    return refuse(e.message, 'usage: stjp code-check --file <code file> --reading <reading.json>');
  }
  const code = unix(raw);
  const workflow = workflowOf(reading);
  const map = (workflow && Array.isArray(workflow.steps)) ? cv.mapping(code, workflow) : null;
  const verdict = cv.check(workflow);
  if (!verdict.ok && verdict.stage === 'parse') return refuse('NOT READ: the reading is not a workflow the checker can use:', ...verdict.errors.map((e) => `  - ${e}`));
  if (!map.ok) {
    return refuse('NOT MATCHED: the reading does not match the code line by line, so it may not be the code\'s workflow. Nothing was changed.',
      ...table(map), '',
      'Read the code again and correct reading.json: every message carries the "line" of the call that sends it, and every',
      'line that sends a message between participants is a message of the workflow. Then run the same command again.');
  }
  const head = [`MATCHED: all ${map.rows.length} messages are tied to the line that sends them, and the code has no other sending line (sending call: ${map.calls.join(', ')}).`, ...table(map), ''];
  if (!verdict.ok) {
    return refuse(...head, 'REJECTED by the ProtoGuard checker, and it has no repair for this workflow:', ...verdict.errors.map((e) => `  - ${e}`), '',
      'Nothing was changed. Report this to the user as the result: the interaction of this code has a problem that adding branch notices does not fix.');
  }
  const dir = workDir(file);
  fs.mkdirSync(dir, { recursive: true });
  const state = { file: path.resolve(file), hash: hash(raw), calls: map.calls, notices: verdict.notices, body: verdict.body, steps: verdict.steps,
    names: { roles: [...new Set(cv.messageSteps(verdict.steps).flatMap((m) => [m.from, m.to]))].sort(), labels: [...new Set(cv.messageSteps(verdict.steps).map((m) => m.label))].sort() } };
  paths.writeJson(path.join(dir, 'state.json'), state);
  if (verdict.acceptedAsWritten) {
    return ok(...head, 'ACCEPTED as written by the ProtoGuard checker: the interaction of this code needs no change. Nothing was changed. Tell the user.');
  }
  fs.writeFileSync(path.join(dir, 'numbered.txt'), cv.numbered(code));
  return ok(...head,
    `REPAIRED by the ProtoGuard checker: some roles cannot tell which branch was taken. The fix is ${verdict.notices.length} branch notice message(s):`,
    ...verdict.notices.map((n) => `  - ${n.by} -> ${n.to}: ${n.label}   (on the branch: ${n.when})`), '',
    'The accepted workflow (the code must have exactly this interaction after your edit):', JSON.stringify(verdict.steps), '',
    'Next: write edits.json, the line edits that make the code send and receive exactly those notices (format and rules:',
    `reference/code.md, step 3). The code with line numbers is in ${path.join(dir, 'numbered.txt')}. Do not edit the code file yourself. Then run:`,
    `  stjp code-rewrite --file ${file} --edits edits.json`);
}

function stateOf(file) {
  const dir = workDir(file);
  const state = paths.readJson(path.join(dir, 'state.json'), null);
  if (!state) throw new Error(`no checked reading for ${file}; run first: stjp code-check --file ${file} --reading reading.json`);
  const raw = load(file, 'the code file (--file)');
  if (hash(raw) !== state.hash) throw new Error(`${file} changed since stjp code-check; read it again and run stjp code-check again`);
  return { dir, state, raw, code: unix(raw) };
}

function codeRewrite(args) {
  const file = args.file || args._[0];
  let s; let edits;
  try { s = stateOf(file); edits = json(args.edits, 'the edits (--edits)'); } catch (e) {
    return refuse(e.message, 'usage: stjp code-rewrite --file <code file> --edits <edits.json>');
  }
  if (!s.state.notices.length) return refuse('The checker accepted this code as written: there is nothing to rewrite.');
  let rewritten;
  try { rewritten = cv.applyEdits(s.code, edits && edits.edits ? edits.edits : edits); } catch (e) {
    return refuse(`REFUSED: ${e.message}. Nothing was changed. Correct edits.json and run the same command again.`);
  }
  const problems = cv.rewriteCheck(s.code, rewritten, s.state.calls, s.state.notices);
  const change = cv.diff(s.code, rewritten);
  if (problems.length) {
    return refuse('REFUSED: the rewrite is not "the original code plus the notice sends". Nothing was changed.', ...problems.map((p) => `  - ${p}`), '',
      'Leave every original sending line exactly as it is, send each notice with the same call on a line of its own, and add no other send.',
      'Correct edits.json (line numbers are those of the original code) and run the same command again.');
  }
  const candidate = path.join(s.dir, `candidate${path.extname(file)}`);
  fs.writeFileSync(candidate, rewritten);
  fs.rmSync(path.join(s.dir, 'verified.json'), { force: true });
  const prompt = path.join(s.dir, 'readback-prompt.md');
  fs.writeFileSync(prompt, [
    `Read the source file ${candidate} and report ONLY its interaction: the messages that participants (agents, services,`,
    'actors, executors) send to each other, in the order the code makes them happen, who decides between alternatives, and',
    'what repeats. Leave out everything else. Judge only from the code in that file; read no other file, and none of the',
    'other files in its folder.', '',
    'An earlier reading of a close variant of this code used these names. Use the same name where the code has the same role',
    'or message. The lists are alphabetical and say nothing about order, branches or whether the code still has each one.',
    `Roles: ${s.state.names.roles.join(', ')}`, `Messages: ${s.state.names.labels.join(', ')}`, '',
    `Write your answer as JSON to ${path.join(s.dir, 'readback.json')}, in this form ("workflow_name" may be any name):`,
    '{"workflow": {"workflow_name": "...", "steps": [',
    '  {"message": {"from": "A", "to": "B", "label": "Name", "line": 12}},',
    '  {"decision": {"by": "A", "branches": [{"when": "...", "steps": [...]}, {"when": "...", "steps": [...], "end": true}]}},',
    '  {"loop": {"name": "L", "steps": [..., {"repeat": "L"}]}}]}}', '',
    '"line" is the line of the call that sends the message. "end": true on a branch means the whole process ends there.',
    'A message one role sends to several receivers is one message step per receiver. A step that happens once before a',
    'loop starts is written before the loop, not inside it. Answer with the file only.'].join('\n'));
  return ok(`REWRITE CHECKED: ${change.added} line(s) added, ${change.removed} removed; every original sending line is kept and the only new sends are the notices.`,
    `The rewritten code is in ${candidate}; the user's file is not changed yet.`, '',
    'Next: the rewritten code is read once more by a reader that has not seen your reading or the accepted workflow.',
    `Start a fresh subagent and give it only the text of ${prompt} as its task (do not tell it anything else).`,
    'If you cannot start a subagent, read the candidate file yourself as if for the first time and write that file. Then run:',
    `  stjp code-confirm --file ${file} --reading ${path.join(s.dir, 'readback.json')}`);
}

function codeConfirm(args) {
  const file = args.file || args._[0];
  let s;
  try { s = stateOf(file); } catch (e) { return refuse(e.message, 'usage: stjp code-confirm --file <code file> [--reading <readback.json>] [--write]'); }
  const candidate = path.join(s.dir, `candidate${path.extname(file)}`);
  if (!fs.existsSync(candidate)) return refuse(`no checked rewrite for ${file}; run first: stjp code-rewrite --file ${file} --edits edits.json`);
  const rewritten = fs.readFileSync(candidate, 'utf8');
  const change = cv.diff(s.code, rewritten);
  const verified = path.join(s.dir, 'verified.json');
  if (args.write) {
    const mark = paths.readJson(verified, null);
    if (!mark || mark.candidate !== hash(rewritten) || mark.original !== s.state.hash) {
      return refuse(`NOT WRITTEN: the rewrite of ${file} is not verified. Run first: stjp code-confirm --file ${file} --reading <readback.json>`);
    }
    fs.writeFileSync(file, rewritten.replace(/\n/g, eol(s.raw)));
    fs.rmSync(s.dir, { recursive: true, force: true });
    return ok(`WRITTEN: ${file} now holds the validated code (${change.added} line(s) added, ${change.removed} removed).`,
      'The ProtoGuard checker verified the workflow; code checked which messages exist, where they are sent, and that only the notices were added.',
      'The order of the messages and their branches rest on two readings of the code. How each role RECEIVES a notice is your edit and is',
      'not checked by code, and the code was not compiled or run: build it and run every branch once before relying on it.');
  }
  let reading;
  try { reading = json(args.reading, 'the second reading (--reading)'); } catch (e) { return refuse(e.message); }
  const workflow = workflowOf(reading);
  const parsed = cv.parse(workflow);
  if (!parsed.ok) return refuse('NOT VERIFIED: the second reading is not a workflow the checker can use. Nothing was changed.', ...parsed.errors.map((e) => `  - ${e}`));
  const map = cv.mapping(rewritten, workflow);
  if (!map.ok) {
    return refuse('NOT VERIFIED: the second reading does not match the rewritten code line by line. Nothing was changed.', ...table(map), '',
      'Have the rewritten code read again (same task text), then run the same command again.');
  }
  const problems = cv.difference(s.state.body, parsed.body);
  if (problems.length) {
    return refuse('NOT VERIFIED: the workflow read back from the rewritten code is not the accepted workflow. Nothing was changed.',
      ...problems.map((p) => `  - ${p}`), '',
      'Correct edits.json (edits to the original code) so that the code has exactly the accepted workflow, and run stjp code-rewrite again.',
      `After three failed rewrites stop and tell the user that no validated code could be produced for ${file}, and why.`);
  }
  paths.writeJson(verified, { candidate: hash(rewritten), original: s.state.hash });
  return ok(`VERIFIED: the workflow read back from the rewritten code is the accepted workflow, and all ${map.rows.length} of its messages are tied to their lines.`,
    `The user's file ${file} is not changed yet. The change (${change.added} line(s) added, ${change.removed} removed).`,
    'Columns: line in the file now, line after the change, "+" added or "-" removed, the line:', '',
    ...change.lines, '',
    'Next: show the user this change and ask whether to apply it. Only after the user agrees, run:',
    `  stjp code-confirm --file ${file} --write`);
}

module.exports = { 'code-check': codeCheck, 'code-rewrite': codeRewrite, 'code-confirm': codeConfirm };
