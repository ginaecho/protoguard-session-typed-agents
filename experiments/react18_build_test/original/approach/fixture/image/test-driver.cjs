'use strict';
// Trusted test driver: compile candidate modules to CommonJS (React external so
// the suite and the app share one React instance), then run each protected
// test file in its own Node process with the warning-capture preload.
const esbuild = require('esbuild');
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const BEGIN = '@@PROTOGUARD_RESULT_BEGIN@@';
const END = '@@PROTOGUARD_RESULT_END@@';
const FIXTURE = '/opt/fixture';
const APP = '/work/app';
const FILES = ['manifest.test.cjs', 'app.test.cjs', 'harness.test.cjs'];
const FILE_TIMEOUT_MS = 25000;
const MAX_LOG = 1024 * 1024;

const sanitize = value => String(value).replace(/@@PROTOGUARD/g, '@@CANDIDATE');

function compile() {
  const entries = [
    ['/input/src/root.jsx', 'root.cjs'],
    ['/input/src/stockStore.js', 'stockStore.cjs'],
    ['/input/src/sampleOrders.js', 'sampleOrders.cjs'],
    ['/input/test_support/render.cjs', 'render.cjs'],
  ];
  const errors = [];
  fs.mkdirSync(APP, { recursive: true });
  for (const [entry, out] of entries) {
    try {
      esbuild.buildSync({
        entryPoints: [entry],
        bundle: true,
        platform: 'node',
        format: 'cjs',
        jsx: 'automatic',
        loader: { '.js': 'jsx' },
        packages: 'external',
        outfile: path.join(APP, out),
        logLevel: 'silent',
      });
    } catch (error) {
      const list = error.errors || [{ text: String(error && error.message) }];
      for (const item of list) {
        const loc = item.location;
        errors.push(`${loc ? `${loc.file}:${loc.line}:${loc.column}: ` : ''}${item.text}`.slice(0, 500));
      }
    }
  }
  return errors;
}

function readJsonLines(file) {
  if (!fs.existsSync(file)) return [];
  const rows = [];
  for (const line of fs.readFileSync(file, 'utf8').split('\n')) {
    if (!line.trim()) continue;
    try { rows.push(JSON.parse(line)); } catch { /* ignore malformed line */ }
  }
  return rows;
}

function main() {
  const compileErrors = compile();
  for (const line of compileErrors) console.log(`compile error: ${line}`);
  const result = {
    compile_errors: compileErrors,
    files: [],
    tests: [],
    warnings: { console_warn: 0, console_error: 0, node_warnings: 0, messages: [], instrumentation_intact: true },
  };
  FILES.forEach((file, index) => {
    const results = `/work/results-${index}.jsonl`;
    const capture = `/work/capture-${index}.json`;
    const child = spawnSync(process.execPath, [
      '--require', `${FIXTURE}/warning-capture.cjs`,
      `--test-reporter=${FIXTURE}/reporter.mjs`, `--test-reporter-destination=${results}`,
      '--test-reporter=tap', '--test-reporter-destination=stdout',
      `${FIXTURE}/protected/${file}`,
    ], {
      cwd: '/work',
      env: { ...process.env, PROTOGUARD_CAPTURE_OUT: capture },
      timeout: FILE_TIMEOUT_MS,
      killSignal: 'SIGKILL',
      maxBuffer: 8 * MAX_LOG,
      encoding: 'utf8',
    });
    const timedOut = Boolean(child.error && child.error.code === 'ETIMEDOUT');
    console.log(`----- ${file} (exit ${child.status}${timedOut ? ', TIMEOUT' : ''}) -----`);
    process.stdout.write(sanitize((child.stdout || '').slice(0, MAX_LOG)));
    process.stdout.write(sanitize((child.stderr || '').slice(0, MAX_LOG)));
    result.files.push({ file, exit_code: child.status, timed_out: timedOut });
    for (const row of readJsonLines(results)) result.tests.push({ ...row, file });
    if (fs.existsSync(capture)) {
      try {
        const data = JSON.parse(fs.readFileSync(capture, 'utf8'));
        for (const key of ['console_warn', 'console_error', 'node_warnings']) {
          result.warnings[key] += Number.isInteger(data[key]) ? data[key] : 0;
        }
        result.warnings.messages.push(...(data.messages || []).slice(0, 50).map(m => `[${file}] ${m}`));
        if (data.instrumentation_intact !== true) result.warnings.instrumentation_intact = false;
      } catch {
        result.warnings.instrumentation_intact = false;
      }
    } else {
      result.warnings.instrumentation_intact = false;
    }
  });
  const ok = result.files.every(f => f.exit_code === 0 && !f.timed_out);
  console.log(BEGIN);
  console.log(JSON.stringify(result));
  console.log(END);
  process.exitCode = ok ? 0 : 1;
}

main();
