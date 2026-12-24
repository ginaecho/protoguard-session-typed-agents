'use strict';
// Calls one exported function of a JavaScript file for a linked tool or process role (connectors/local.js).
//
//   node call_function.js check <file> <function>    the file exports the function
//   node call_function.js call  <file> <function>    stdin: {"role", "label", "payload"}
//
// The function receives the request payload (parsed when it is JSON) and the request {role, label}.
// The last line of stdout is the reply, {"ok": true, "result": ...} or {"ok": false, "error": ...};
// what the function prints goes to stderr.
const { pathToFileURL } = require('url');

const [mode, file, name] = process.argv.slice(2);
const out = process.stdout.write.bind(process.stdout);
const reply = (value) => out(`\n${JSON.stringify(value)}\n`);
process.stdout.write = process.stderr.write.bind(process.stderr);

async function main() {
  const module = await import(pathToFileURL(file).href);
  const fn = module[name] || (module.default && module.default[name]);
  if (typeof fn !== 'function') return reply({ ok: false, error: `exported: ${Object.keys(module.default && typeof module.default === 'object' ? module.default : module).join(', ')}` });
  if (mode === 'check') return reply({ ok: true });
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  const request = JSON.parse(input);
  let argument = request.payload;
  try { argument = JSON.parse(request.payload); } catch (e) { /* plain text */ }
  const result = await fn(argument, { role: request.role, label: request.label });
  return reply({ ok: true, result: result === undefined ? null : result });
}

main().catch((e) => reply({ ok: false, error: `${e.name || 'Error'}: ${e.message}` }));
