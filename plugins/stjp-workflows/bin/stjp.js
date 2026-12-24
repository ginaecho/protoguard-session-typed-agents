#!/usr/bin/env node
'use strict';
// stjp — command-line entry point. See `stjp help`; the logic lives in ../lib.
const commands = require('../lib/commands');
const feedback = require('../lib/feedback');

function parseArgs(argv) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    if (!argv[i].startsWith('--')) { args._.push(argv[i]); continue; }
    const key = argv[i].slice(2);
    const hasValue = i + 1 < argv.length && !argv[i + 1].startsWith('--');
    args[key] = hasValue ? argv[++i] : true;
  }
  return args;
}

async function main() {
  const [name = 'help', ...rest] = process.argv.slice(2);
  if (name === 'diagnostic') {
    try {
      if (rest.length !== 1) throw new Error('usage: stjp diagnostic <64-character diagnostic id>');
      process.stdout.write(feedback.retrieve(rest[0]));
      return 0;
    } catch (e) {
      process.stderr.write(`stjp: ${e.message}\n`);
      return 1;
    }
  }
  const command = commands[name];
  if (!command) {
    process.stderr.write(`stjp: unknown command ${name}; run: stjp help\n`);
    return 1;
  }
  try {
    const args = parseArgs(rest);
    const selected = feedback.mode(args);
    const result = await command(args);
    process.stdout.write(feedback.render(name, result, selected));
    return result.code;
  } catch (e) {
    process.stderr.write(`stjp: ${e.message}\n`);
    return 1;
  }
}

main().then((code) => { process.exitCode = code; });
