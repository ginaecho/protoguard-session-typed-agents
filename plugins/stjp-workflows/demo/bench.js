#!/usr/bin/env node
'use strict';
// Repeated benchmark: N trials of the demo task, each running both arms (with and without
// the plugin) at the same time; trials run one after another. The plugin arm keeps the
// user workflow cache (~/.stjp), so after the first validated workflow it should reuse it.
//   node demo/bench.js --trials 10 [--topic "..."] [--out <dir>]
const fs = require('fs');
const os = require('os');
const path = require('path');
const { run } = require('./lib/arm');
const { armMetrics } = require('./lib/metrics');
const { researchPrompt } = require('./lib/task');

const arg = (name, fallback) => {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 ? process.argv[i + 1] : fallback;
};
const TRIALS = Number(arg('trials', 10));
const TOPIC = arg('topic', 'create a natural language compiler for detect achievability');
const OUT = arg('out', path.join(fs.realpathSync.native(os.tmpdir()), 'stjp-bench',
  new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14)));
const TIMEOUT_MS = 30 * 60 * 1000;
const ARMS = [{ arm: 'with', withPlugin: true }, { arm: 'without', withPlugin: false }];

async function trial(n) {
  const dir = path.join(OUT, `trial-${String(n).padStart(2, '0')}`);
  fs.mkdirSync(dir, { recursive: true });
  const log = path.join(dir, 'events.jsonl');
  const events = { with: [], without: [] };
  const record = (e) => {
    events[e.arm].push(e);
    fs.appendFileSync(log, `${JSON.stringify(e)}\n`);
  };
  const prompt = researchPrompt(TOPIC);
  await Promise.all(ARMS.map((a) => run({ ...a, prompt, timeoutMs: TIMEOUT_MS, workDir: path.join(dir, a.arm) }, record)));
  return { trial: n, with: armMetrics(events.with), without: armMetrics(events.without) };
}

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  process.stdout.write(`benchmark: ${TRIALS} trials -> ${OUT}\n`);
  const summary = { topic: TOPIC, started: new Date().toISOString(), trials: [] };
  for (let n = 1; n <= TRIALS; n++) {
    const t = await trial(n);
    summary.trials.push(t);
    fs.writeFileSync(path.join(OUT, 'summary.json'), JSON.stringify(summary, null, 2));
    const line = (m) => `${Math.round(m.wallS)}s $${(m.costUsd || 0).toFixed(2)} ${m.launches} launches` +
      (m.stjp ? ` stjp:${m.stjp.drafted ? 'drafted' : 'reused'} ${m.stjp.admitted}/${m.stjp.rejected} ${m.stjp.complete ? 'complete' : 'incomplete'}` : '');
    process.stdout.write(`trial ${n}: with [${line(t.with)}] | without [${line(t.without)}]\n`);
  }
  summary.finished = new Date().toISOString();
  fs.writeFileSync(path.join(OUT, 'summary.json'), JSON.stringify(summary, null, 2));
  process.stdout.write(`done: ${path.join(OUT, 'summary.json')}\n`);
}

main().catch((e) => { process.stderr.write(`${e.stack}\n`); process.exitCode = 1; });
