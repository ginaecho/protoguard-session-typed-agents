'use strict';
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { projectRoot } = require('./paths');

const digest = (text) => crypto.createHash('sha256').update(text, 'utf8').digest('hex');
const textOf = (result) => `${result.lines.filter((line) => line !== undefined).join('\n')}\n`;
const diagnosticPath = (id) => path.join(projectRoot(), 'diagnostics', `${id}.txt`);

function mode(args, env = process.env) {
  const value = args.feedback === undefined ? env.STJP_FEEDBACK || 'full' : args.feedback;
  if (!['full', 'compact'].includes(value)) throw new Error('--feedback must be full or compact');
  return value;
}

function render(command, result, selected = 'full') {
  const full = textOf(result);
  if (selected !== 'compact' || !['check', 'plan', 'run'].includes(command)) return full;
  const lines = result.lines.filter((line) => line !== undefined && String(line).trim());
  const rejected = result.code !== 0 && /^REJECTED/.test(lines[0] || '');
  const acceptedCheck = command === 'check' && result.code === 0 && /^ACCEPTED/.test(lines[0] || '');
  if (!rejected && !acceptedCheck) return full;
  const id = digest(full);
  const shown = rejected ? lines.slice(1, 4) : [];
  const hidden = rejected ? Math.max(0, lines.length - 1 - shown.length) : 0;
  const compact = [
    lines[0], ...shown,
    ...(hidden ? [`${hidden} further diagnostic item(s) stored; retrieve before fixing omitted issues.`] : []),
    `Full diagnostic: stjp diagnostic ${id}`,
  ].join('\n') + '\n';
  // This is a conservative byte-size filter, not a tokenizer or a whole-task cost guarantee.
  if (Buffer.byteLength(compact) * 2 >= Buffer.byteLength(full)) return full;
  const file = diagnosticPath(id);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, full, { encoding: 'utf8', flag: 'w', mode: 0o600 });
  return compact;
}

function retrieve(id) {
  if (typeof id !== 'string' || !/^[a-f0-9]{64}$/.test(id)) {
    throw new Error('usage: stjp diagnostic <64-character diagnostic id>');
  }
  const file = diagnosticPath(id);
  const text = fs.readFileSync(file, 'utf8');
  if (digest(text) !== id) throw new Error(`diagnostic ${id} failed its content-hash check`);
  return text;
}

module.exports = { mode, render, retrieve };
