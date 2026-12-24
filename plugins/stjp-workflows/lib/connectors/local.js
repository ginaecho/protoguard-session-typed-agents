'use strict';
// A tool or process role linked to a script or a function the project already has.
//
//   {"type": "script", "path": "tools/lookup.py"}                         the request on stdin, the reply on stdout
//   {"type": "function", "path": "tools/pricing.py", "function": "quote"} the request as the function's argument
//
// The operator's link names the file; a model never chooses a program or an argument. A path is
// relative to the project folder. A .py file runs with Python (STJP_PYTHON, else python), a .js,
// .cjs or .mjs file with Node; "interpreter" (an array) overrides this for a script. The file runs
// as the operator's own code, with the environment of the run.
//
// A failed call (a nonzero exit, an exception) is data for the role that asked: {"error": ...}.
// For a process role it selects the second declared outcome; see connections.js.
const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');
const { ConnectionError } = require('../connections');

const OUTPUT_LIMIT = 20000;
const projectDir = () => process.env.STJP_PROJECT_DIR || process.cwd();
const pythonExe = () => process.env.STJP_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const isPython = (file) => /\.py$/i.test(file);
const isNode = (file) => /\.(js|cjs|mjs)$/i.test(file);

const invalid = (spec, reason) => new ConnectionError('INVALID_CONNECTION_CONFIGURATION', spec.name, spec.via, reason,
  'Correct this link in the connection file (stjp link shows the form).');

function fileOf(spec, binding, dir) {
  if (typeof binding.path !== 'string' || !binding.path.trim()) throw invalid(spec, 'The link needs "path": the file to run.');
  return path.resolve(dir, binding.path);
}

// runs argv with the given stdin; never rejects for the program's own failure
function runFile(spec, argv, input, timeout, signal, dir) {
  return new Promise((resolve, reject) => {
    const child = execFile(argv[0], argv.slice(1), { timeout, signal, encoding: 'utf8', windowsHide: true, cwd: dir,
      maxBuffer: 8 * 1024 * 1024, env: { ...process.env, STJP_ROLE: spec.name } }, (error, stdout, stderr) => {
      if (error && error.code === 'ENOENT') return reject(new ConnectionError('CONNECTOR_NOT_INSTALLED', spec.name, spec.via,
        `The executable "${argv[0]}" was not found.`, 'Install it, or set "interpreter" in the link.'));
      if (error && error.name === 'AbortError') return resolve({ code: -1, stdout: '', stderr: 'cancelled' });
      if (error && error.killed) return resolve({ code: -1, stdout: String(stdout || ''), stderr: `did not finish within ${timeout / 1000} s` });
      resolve({ code: error ? (typeof error.code === 'number' ? error.code : 1) : 0, stdout: String(stdout || ''), stderr: String(stderr || '') });
    });
    child.stdin.on('error', () => {});
    child.stdin.end(input);
  });
}

const parsed = (text) => { try { return JSON.parse(text); } catch (e) { return text; } };

function available(spec, file, argv) {
  if (!fs.existsSync(file) || !fs.statSync(file).isFile()) throw new ConnectionError('RESOURCE_NOT_VISIBLE', spec.name, spec.via,
    `The linked file does not exist: ${file}.`, 'Correct "path" in the link; it is relative to the project folder.');
  if (!require('../roles').which(argv[0])) throw new ConnectionError('CONNECTOR_NOT_INSTALLED', spec.name, spec.via,
    `The executable "${argv[0]}" was not found.`, 'Install it, or set "interpreter" in the link.');
}

function script(spec, binding, dir = projectDir()) {
  const file = fileOf(spec, binding, dir);
  const extra = binding.args === undefined ? [] : binding.args;
  if (!Array.isArray(extra) || !extra.every((a) => typeof a === 'string')) throw invalid(spec, '"args" must be an array of strings.');
  if (binding.interpreter !== undefined && !(Array.isArray(binding.interpreter) && binding.interpreter.length &&
      binding.interpreter.every((a) => typeof a === 'string' && a))) throw invalid(spec, '"interpreter" must be an array: executable and arguments.');
  const argv = [...(binding.interpreter || (isPython(file) ? [pythonExe()] : isNode(file) ? [process.execPath] : [])), file, ...extra];
  const timeout = Number(binding.timeout_seconds || 120) * 1000;
  return {
    async preflight() { available(spec, file, argv); return { ok: true, capabilities: [], resources: [path.relative(dir, file)] }; },
    async run(label, payload, signal) {
      const done = await runFile(spec, argv, String(payload), timeout, signal, dir);
      if (done.code !== 0) return { failed: true, result: { error: done.stderr.slice(-1500) || 'The script failed.', exit_code: done.code,
        ...(done.stdout ? { stdout: done.stdout.slice(-4000) } : {}) } };
      return { failed: false, result: parsed(done.stdout.trim().slice(0, OUTPUT_LIMIT)) };
    },
  };
}

function fn(spec, binding, dir = projectDir()) {
  const file = fileOf(spec, binding, dir);
  if (!isPython(file) && !isNode(file)) throw invalid(spec, 'A function link needs a .py, .js, .cjs or .mjs file.');
  if (typeof binding.function !== 'string' || !/^[A-Za-z_$][A-Za-z0-9_$]*$/.test(binding.function)) throw invalid(spec, 'The link needs "function": the name of a function in the file.');
  const runner = isPython(file) ? [pythonExe(), path.join(__dirname, 'call_function.py')] : [process.execPath, path.join(__dirname, 'call_function.js')];
  const argv = (mode) => [...runner, mode, file, binding.function];
  const timeout = Number(binding.timeout_seconds || 120) * 1000;
  const reply = (done) => {
    const last = parsed(done.stdout.trim().split(/\r?\n/).pop() || '');
    if (last && typeof last === 'object' && typeof last.ok === 'boolean') return last;
    return { ok: false, error: done.stderr.slice(-1500) || 'The function runner returned nothing.' };
  };
  return {
    // confirms the file defines the function; a Python file is read, not run
    async preflight() {
      available(spec, file, argv('check'));
      const found = reply(await runFile(spec, argv('check'), '', 30000, undefined, dir));
      if (!found.ok) throw new ConnectionError('RESOURCE_NOT_VISIBLE', spec.name, spec.via,
        `${path.relative(dir, file)} has no function "${binding.function}": ${found.error}`, 'Correct "function" or "path" in the link.');
      return { ok: true, capabilities: [], resources: [`${path.relative(dir, file)}:${binding.function}`] };
    },
    async run(label, payload, signal) {
      const answer = reply(await runFile(spec, argv('call'), JSON.stringify({ role: spec.name, label, payload: String(payload) }), timeout, signal, dir));
      if (!answer.ok) return { failed: true, result: { error: String(answer.error).slice(0, 1500) } };
      return { failed: false, result: answer.result === undefined ? null : answer.result };
    },
  };
}

module.exports = { function: fn, script };
