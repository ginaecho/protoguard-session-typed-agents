#!/usr/bin/env node
'use strict';
// A real process a process role can run: a mock of an extraction and validation pipeline
// (invoice extraction, timesheet extraction, validation, classification), as one OS process.
//
// Input: a JSON config on stdin, written by the agent that asked for the run (for example
// {"prompt_version": "v3", "model": "gpt-5.4", "fail": false, "seconds": 1}).
// Output: one JSON object on stdout with the stage results and the quality metrics; exit code 0
// when the pipeline completed, 1 when it failed (config "fail": true, or model "broken").
//
// The metrics are deterministic for a config (a hash of its text), so an evaluation agent can
// compare two configs and a run can be replayed. Nothing here reads the network or the disk.
const crypto = require('crypto');

function metricsFor(config) {
  const keys = Object.keys(config).sort();
  const seed = parseInt(crypto.createHash('sha256').update(JSON.stringify(config, keys)).digest('hex').slice(0, 8), 16);
  const score = (offset, low, high) => Math.round((low + ((seed >>> offset) % 1000) / 1000 * (high - low)) * 1000) / 1000;
  return {
    extraction_quality: { invoice_header_accuracy: score(0, 0.85, 0.99), invoice_line_accuracy: score(4, 0.80, 0.98),
      timesheet_extraction_accuracy: score(8, 0.82, 0.99) },
    compliance_quality: { validation_precision: score(12, 0.86, 0.99), false_positive_rate: score(16, 0.005, 0.08),
      false_negative_rate: score(20, 0.005, 0.09) },
  };
}

async function main() {
  let raw = '';
  for await (const chunk of process.stdin) raw += chunk;
  let config;
  try {
    config = raw.trim() ? JSON.parse(raw) : {};
    if (!config || typeof config !== 'object' || Array.isArray(config)) config = { config };
  } catch (e) {
    config = { config_text: raw.slice(0, 500) };
  }
  const seconds = Number(config.seconds === undefined ? 0.5 : config.seconds) || 0;
  const stages = ['invoice_extraction', 'timesheet_extraction', 'validation', 'classification'];
  const done = [];
  for (const stage of stages) {
    await new Promise((r) => setTimeout(r, Math.min(seconds / stages.length, 5) * 1000));
    done.push(stage);
    if (config.fail === true || String(config.model || '').toLowerCase() === 'broken') {
      process.stdout.write(`${JSON.stringify({ status: 'failed', stage, stages_done: done.slice(0, -1),
        error: `${stage} failed: the configured model produced no output`, config })}\n`);
      return 1;
    }
  }
  process.stdout.write(`${JSON.stringify({ status: 'completed', stages_done: done, metrics: metricsFor(config), config })}\n`);
  return 0;
}

main().then((code) => { process.exitCode = code; });
