'use strict';
// Role backends: how the runtime asks an LLM to act as one role. The runtime (scheduler,
// gate, ledger) is code; a backend is called only when the scheduler says a role must act.
// By default a role is called without a chat session (each call: its text plus the turn, which brings
// what the ledger holds for it); STJP_ROLE_MEMORY=session keeps one session per role instead.
//   copilot — GitHub Copilot's SDK (the user's Copilot login and subscription), no tools
//   claude  — Claude Code headless (`claude -p`), no tools, resumed per role
//   fake    — scripted replies, for tests
// Every reply comes back as { text, usage: { calls, input, output, cacheRead, cacheWrite } }.
const childProcess = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

const zeroUsage = () => ({ calls: 0, input: 0, output: 0, cacheRead: 0, cacheWrite: 0 });

function addUsage(total, part) {
  for (const k of Object.keys(total)) total[k] += part[k] || 0;
  return total;
}

function which(cmd) {
  if (path.isAbsolute(cmd) || cmd.includes(path.sep)) {
    try {
      fs.accessSync(cmd, fs.constants.X_OK);
      return fs.statSync(cmd).isFile() ? path.resolve(cmd) : null;
    } catch (e) {
      if (['ENOENT', 'ENOTDIR', 'EACCES', 'EPERM'].includes(e.code)) return null;
      throw e;
    }
  }
  const r = childProcess.spawnSync(process.platform === 'win32' ? 'where' : 'which', [cmd], { encoding: 'utf8' });
  return r.status === 0 ? r.stdout.split(/\r?\n/).find(Boolean) : null;
}

function githubToken() {
  for (const k of ['COPILOT_GITHUB_TOKEN', 'GH_TOKEN', 'GITHUB_TOKEN']) if (process.env[k]) return process.env[k];
  const r = childProcess.spawnSync('gh', ['auth', 'token'], { encoding: 'utf8' });
  return r.status === 0 ? r.stdout.trim() : undefined;   // undefined: the SDK uses the logged-in user
}

// ------------------------------------------------------------------ GitHub Copilot

// the SDK and the CLI entry of the installed Copilot; the CLI path keeps the SDK on the
// current CLI version (the SDK's own bundled CLI may lag behind and lack newer models)
function copilotPaths() {
  const sdk = process.env.STJP_COPILOT_SDK;
  const cli = process.env.STJP_COPILOT_CLI;
  if (sdk && cli) return { sdk, cli };
  const shim = which('copilot');
  if (!shim) throw new Error('GitHub Copilot CLI not found on PATH (set STJP_COPILOT_SDK and STJP_COPILOT_CLI)');
  const pkg = path.join(path.dirname(shim), 'node_modules', '@github', 'copilot');
  const found = { sdk: sdk || path.join(pkg, 'copilot-sdk', 'index.js'), cli: cli || path.join(pkg, 'npm-loader.js') };
  if (!fs.existsSync(found.sdk)) throw new Error(`Copilot SDK not found at ${found.sdk} (set STJP_COPILOT_SDK)`);
  return found;
}

async function copilotBackend({ model, cwd }) {
  const paths = copilotPaths();
  const { CopilotClient, approveAll } = await import(pathToFileURL(paths.sdk).href);
  const client = new CopilotClient({ cliPath: paths.cli, cwd, logLevel: 'error', githubToken: githubToken() });
  await client.start();
  const keepSession = !require('./role-prompts').stateless();
  return {
    async open(role, system) {
      let usage = zeroUsage();
      const newSession = async () => {
        const session = await client.createSession({
          model, onPermissionRequest: approveAll, availableTools: [], workingDirectory: cwd,
          systemMessage: { mode: 'replace', content: system },
        });
        session.on((e) => {
          if (e.type !== 'assistant.usage') return;
          addUsage(usage, { calls: 1, input: e.data.inputTokens, output: e.data.outputTokens,
            cacheRead: e.data.cacheReadTokens, cacheWrite: e.data.cacheWriteTokens });
        });
        return session;
      };
      // one session for the run (STJP_ROLE_MEMORY=session), or a fresh one per call: the role's text
      // plus the turn, no history resent
      let session = keepSession ? await newSession() : null;
      return {
        async ask(prompt) {
          usage = zeroUsage();
          const current = session || await newSession();
          const reply = await current.sendAndWait({ prompt }, 15 * 60 * 1000);
          if (!session) await current.disconnect();
          return { text: (reply && reply.data && reply.data.content) || '', usage };
        },
        close: () => (session ? session.disconnect() : Promise.resolve()),
      };
    },
    close: () => client.stop(),
  };
}

// ------------------------------------------------------------------ Claude Code

// A role call is a fresh `claude -p` that needs nothing of the project: no CLAUDE.md, no project settings, no
// skills, no MCP servers, no transcript. Without these flags every call carried the project's CLAUDE.md and
// settings: about 11,000 input tokens per call, cache-written at 1.25x the input price and never read back, on
// every role call of our test runs (13,400 input tokens per call against 2,400 with them; about $44
// of the $59 its v0.2 role calls cost). It also told every role the project's instructions, against least knowledge.
// User settings stay (an apiKeyHelper there is how some users authenticate); STJP_ROLE_SETTING_SOURCES="" drops them too.
function roleIsolation(env = process.env) {
  const sources = env.STJP_ROLE_SETTING_SOURCES === undefined ? 'user' : env.STJP_ROLE_SETTING_SOURCES;
  return ['--setting-sources', `"${sources}"`, '--no-session-persistence', '--disable-slash-commands', '--strict-mcp-config'];
}

async function claudeBackend({ model, cwd }) {
  const exe = which('claude') || 'claude';
  // the model's effort (low ... max), as STJP_CLAUDE_EFFORT sets it for the bench's Claude agents; empty: the model's default
  const effort = process.env.STJP_CLAUDE_EFFORT || '';
  const isolation = roleIsolation();
  return {
    async open(role, system) {
      const id = crypto.randomUUID();
      const systemFile = path.join(cwd, `${role}.system.txt`);   // a file, so no shell quoting is needed
      fs.writeFileSync(systemFile, system);
      let first = true;
      const keepSession = !require('./role-prompts').stateless();
      return {
        async ask(prompt) {
          // a session is resumed only with STJP_ROLE_MEMORY=session; by default every call stands alone
          // a resumed session (STJP_ROLE_MEMORY=session) needs its transcript, so it keeps persistence
          const args = ['-p', '--output-format', 'json', '--tools', '""', '--system-prompt-file', `"${systemFile}"`,
            ...(keepSession ? isolation.filter((a) => a !== '--no-session-persistence') : isolation),
            ...(model ? ['--model', model] : []), ...(effort ? ['--effort', effort] : []), ...(!keepSession ? [] : first ? ['--session-id', id] : ['--resume', id])];
          const r = childProcess.spawnSync(`"${exe}"`, args, { input: prompt, cwd, encoding: 'utf8', shell: true,
            maxBuffer: 64 * 1024 * 1024 });
          first = false;
          const out = JSON.parse(r.stdout.slice(r.stdout.indexOf('{')));
          const u = out.usage || {};
          return { text: out.result || '', usage: { calls: 1, input: u.input_tokens, output: u.output_tokens,
            cacheRead: u.cache_read_input_tokens, cacheWrite: u.cache_creation_input_tokens } };
        },
        close: async () => {},
      };
    },
    close: async () => {},
  };
}

// ------------------------------------------------------------------ fake (tests)

// replies: { Role: [text, text, ...] } — each role answers its turns in order (a function is called for its text)
function fakeBackend({ replies }) {
  return {
    async open(role) {
      const queue = [...(replies[role] || [])];
      return {
        async ask(prompt) { const r = queue.shift(); return { text: (typeof r === 'function' ? r(prompt) : r) || '', usage: { ...zeroUsage(), calls: 1 } }; },
        close: async () => {},
      };
    },
    close: async () => {},
  };
}

function detectHost() {
  if (process.env.STJP_ROLE_BACKEND) return process.env.STJP_ROLE_BACKEND;
  if (process.env.CLAUDECODE) return 'claude';
  return 'copilot';
}

async function createBackend(options) {
  const kind = options.backend || detectHost();
  if (kind === 'copilot') return copilotBackend(options);
  if (kind === 'claude') return claudeBackend(options);
  if (kind === 'fake') return fakeBackend(options);
  throw new Error(`unknown role backend ${kind} (copilot | claude | fake)`);
}

module.exports = { addUsage, createBackend, detectHost, roleIsolation, which, zeroUsage };
