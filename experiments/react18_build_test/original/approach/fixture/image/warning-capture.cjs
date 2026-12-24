'use strict';
// Trusted preload (node --require). Installed before any candidate code loads.
// Counts console.warn / console.error calls and process 'warning' events and
// writes them to PROTOGUARD_CAPTURE_OUT on exit. Not proof against hostile JS.
const fs = require('node:fs');
const util = require('node:util');

const outPath = process.env.PROTOGUARD_CAPTURE_OUT;
const state = { console_warn: 0, console_error: 0, node_warnings: 0, messages: [], tamper: [] };
const writeWarn = console.warn.bind(console);
const writeError = console.error.bind(console);

function record(kind, line) {
  state[kind] += 1;
  if (state.messages.length < 200) state.messages.push(`${kind}: ${line.slice(0, 600)}`);
}

const warnFn = function warn(...args) {
  record('console_warn', util.format(...args));
  writeWarn(...args);
};
const errorFn = function error(...args) {
  record('console_error', util.format(...args));
  writeError(...args);
};

// Accessors (configurable so React's own temporary log patching still works);
// any plain assignment is recorded as tampering, and identity is re-checked on exit.
for (const [name, fn] of [['warn', warnFn], ['error', errorFn]]) {
  Object.defineProperty(console, name, {
    configurable: true,
    enumerable: true,
    get() { return fn; },
    set() { state.tamper.push(`assignment to console.${name}`); },
  });
}

function onWarning(warning) {
  record('node_warnings', `${warning.name}: ${warning.message}`);
}
process.on('warning', onWarning);

Object.defineProperty(globalThis, Symbol.for('protoguard.capture'), {
  value: Object.freeze(() => state.messages.slice()),
  writable: false,
  configurable: false,
  enumerable: false,
});

process.on('exit', () => {
  const intact = console.warn === warnFn && console.error === errorFn &&
    process.listeners('warning').includes(onWarning) && state.tamper.length === 0;
  if (!outPath) return;
  fs.writeFileSync(outPath, JSON.stringify({
    console_warn: state.console_warn,
    console_error: state.console_error,
    node_warnings: state.node_warnings,
    messages: state.messages,
    tamper: state.tamper,
    instrumentation_intact: intact,
  }));
});
