#!/usr/bin/env node
'use strict';
// Live demo: the same deep-research task run by Claude Code twice, at the same time —
// with the stjp-workflows plugin and without it — streamed to the browser side by side.
//   node demo/server.js [--port 8790]   then open http://127.0.0.1:8790
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');
const { run } = require('./lib/arm');
const { ROLES, researchPrompt } = require('./lib/task');

const PORT = Number(process.argv[process.argv.indexOf('--port') + 1]) || 8790;
const PUBLIC = path.join(__dirname, 'public');
// outside any repository: Claude Code reads CLAUDE.md files from its folder and its parents.
// realpath: Windows short names (C:\Users\ABCDEF~1) make Claude Code ask before writing files
const RUNS = process.env.STJP_DEMO_RUNS || path.join(fs.realpathSync.native(os.tmpdir()), 'stjp-demo-runs');
const TIMEOUT_MS = 30 * 60 * 1000;
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css' };

const clients = new Set();   // open event streams
let current = null;          // { id, topic, events[], running }

// show the latest recorded run after a restart
function loadLatest() {
  if (!fs.existsSync(RUNS)) return null;
  const id = fs.readdirSync(RUNS).filter((d) => fs.existsSync(path.join(RUNS, d, 'events.jsonl'))).sort().pop();
  if (!id) return null;
  const events = fs.readFileSync(path.join(RUNS, id, 'events.jsonl'), 'utf8').trim().split('\n').map((l) => JSON.parse(l));
  return { id, topic: events[0] && events[0].topic, events, running: false };
}
current = loadLatest();

function broadcast(event) {
  current.events.push(event);
  fs.appendFileSync(path.join(RUNS, current.id, 'events.jsonl'), `${JSON.stringify(event)}\n`);
  for (const res of clients) res.write(`data: ${JSON.stringify(event)}\n\n`);
}

async function startRun(topic) {
  const id = new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14);
  current = { id, topic, events: [], running: true };
  fs.mkdirSync(path.join(RUNS, id), { recursive: true });
  const prompt = researchPrompt(topic);
  broadcast({ arm: 'all', kind: 'run', id, topic, roles: ROLES, prompt, at: Date.now() });
  const arms = [
    { arm: 'with', withPlugin: true },
    { arm: 'without', withPlugin: false },
  ].map((a) => run({ ...a, prompt, timeoutMs: TIMEOUT_MS, workDir: path.join(RUNS, id, a.arm) }, broadcast));
  await Promise.all(arms);
  current.running = false;
  broadcast({ arm: 'all', kind: 'finished', at: Date.now() });
}

function readBody(req) {
  return new Promise((resolve) => {
    let body = '';
    req.on('data', (c) => { body += c; });
    req.on('end', () => { try { resolve(JSON.parse(body || '{}')); } catch (e) { resolve({}); } });
  });
}

function serveStatic(res, urlPath) {
  const file = path.join(PUBLIC, urlPath === '/' ? 'index.html' : path.normalize(urlPath));
  if (!file.startsWith(PUBLIC) || !fs.existsSync(file)) { res.writeHead(404).end('not found'); return; }
  res.writeHead(200, { 'Content-Type': `${TYPES[path.extname(file)] || 'text/plain'}; charset=utf-8` });
  fs.createReadStream(file).pipe(res);
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://localhost');
  if (url.pathname === '/api/events') {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive' });
    for (const event of current ? current.events : []) res.write(`data: ${JSON.stringify(event)}\n\n`);
    clients.add(res);
    req.on('close', () => clients.delete(res));
    return;
  }
  if (url.pathname === '/api/run' && req.method === 'POST') {
    if (current && current.running) { res.writeHead(409).end('a run is in progress'); return; }
    const { topic } = await readBody(req);
    if (!topic || !String(topic).trim()) { res.writeHead(400).end('topic required'); return; }
    startRun(String(topic).trim());
    res.writeHead(202).end('started');
    return;
  }
  serveStatic(res, url.pathname);
});

server.listen(PORT, '127.0.0.1', () => process.stdout.write(`STJP plugin demo: http://127.0.0.1:${PORT}\n`));
