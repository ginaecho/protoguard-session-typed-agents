'use strict';
// One arm of the demo: a real, headless Claude Code session in its own work folder, with
// or without the stjp-workflows plugin. Emits normalized events while it runs.
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const readline = require('readline');
const { normalize } = require('./stream');
const { snapshot } = require('./stjp-state');

const PLUGIN_DIR = path.resolve(__dirname, '..', '..');
const TOOLS = 'Agent,WebSearch,WebFetch,Read,Write,Edit,Bash,Glob,Grep';   // same for both arms
const POLL_MS = 1500;

function claudeArgs(withPlugin) {
  const args = ['-p', '--output-format', 'stream-json', '--verbose', '--allowedTools', TOOLS];
  return withPlugin ? [...args, '--plugin-dir', `"${PLUGIN_DIR}"`] : args;
}

function killTree(child) {
  if (!child.pid) return;
  if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F']);
  else child.kill('SIGTERM');
}

// run({ arm, withPlugin, prompt, workDir, timeoutMs }, onEvent) -> Promise<summary>
function run({ arm, withPlugin, prompt, workDir, timeoutMs }, onEvent) {
  fs.mkdirSync(workDir, { recursive: true });
  const emit = (event) => onEvent({ arm, at: Date.now(), ...event });
  const env = { ...process.env };
  for (const key of Object.keys(env)) if (key.startsWith('STJP_')) delete env[key];

  const child = spawn('claude', claudeArgs(withPlugin), { cwd: workDir, env, shell: true });
  child.stdin.end(prompt);
  emit({ kind: 'started', withPlugin, workDir });

  let lastStjp = '';
  const poll = setInterval(() => {
    const state = withPlugin ? snapshot(workDir) : null;
    const key = JSON.stringify(state);
    if (state && key !== lastStjp) { lastStjp = key; emit({ kind: 'stjp', state }); }
  }, POLL_MS);
  const timer = setTimeout(() => { emit({ kind: 'note', text: 'time limit reached; stopping' }); killTree(child); }, timeoutMs);

  const results = [];   // a session that runs subagents in the background reports several
  readline.createInterface({ input: child.stdout }).on('line', (line) => {
    let msg;
    try { msg = JSON.parse(line); } catch (e) { return; }
    for (const event of normalize(msg)) {
      if (event.kind === 'result') results.push(event);
      emit(event);
    }
  });
  child.stderr.on('data', (buf) => emit({ kind: 'note', text: String(buf).slice(0, 300) }));

  return new Promise((resolve) => {
    child.on('close', (code) => {
      clearInterval(poll);
      clearTimeout(timer);
      const briefFile = path.join(workDir, 'brief.md');
      const brief = fs.existsSync(briefFile) ? fs.readFileSync(briefFile, 'utf8') : '';
      const summary = { arm, code, results, brief, stjp: withPlugin ? snapshot(workDir) : null };
      emit({ kind: 'done', ...summary });
      resolve(summary);
    });
  });
}

module.exports = { run };
