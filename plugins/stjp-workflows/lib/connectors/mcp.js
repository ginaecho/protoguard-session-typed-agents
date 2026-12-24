'use strict';
// A tool or process role linked to a tool of an MCP server (Model Context Protocol).
//
// The operator's link names the server and the tool; a model never chooses either:
//   {"type": "mcp", "server": "github", "tool": "search_issues"}          a server the project already declares
//   {"type": "mcp", "command": ["node", "server.js"], "tool": "lookup"}   a local server, started for the run
//   {"type": "mcp", "url": "https://host/mcp", "tool": "lookup",
//    "headers": {"Authorization": "Bearer ${MY_TOKEN}"}}                  a remote server; secrets stay in the environment
// "tools": {"<request label>": "<tool>"} links several request labels to different tools of one server.
// "server" is looked up in the project's .mcp.json ("mcpServers") and .vscode/mcp.json ("servers").
//
// The client speaks JSON-RPC 2.0 over stdio (one JSON object per line) or over HTTP (a POST per
// message, the answer as JSON or as a server-sent event stream). It needs no package.
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');
const { ConnectionError, providerError } = require('../connections');

const PROTOCOL = '2025-06-18';
const CLIENT = { name: 'protoguard', version: '0.2.0' };
const RESULT_LIMIT = 20000;
const projectDir = () => process.env.STJP_PROJECT_DIR || process.cwd();

const invalid = (spec, reason) => new ConnectionError('INVALID_CONNECTION_CONFIGURATION', spec.name, spec.via, reason,
  'Correct this link in the connection file (stjp link shows the form). Never put credentials in that file.');

// "${VAR}" and "${env:VAR}" are read from the environment, so no secret is written in a file
function expand(value, spec) {
  return String(value).replace(/\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\}/g, (all, name) => {
    if (process.env[name] === undefined) throw new ConnectionError('AUTHENTICATION_REQUIRED', spec.name, spec.via,
      `The environment variable ${name} is not set.`, `Set ${name} in the environment that runs stjp.`);
    return process.env[name];
  });
}
const expandAll = (object, spec) => Object.fromEntries(Object.entries(object || {}).map(([k, v]) => [k, expand(v, spec)]));

// The MCP servers the project already declares: { name: {command: [...], env} | {url, headers} }.
function declaredServers(dir = projectDir()) {
  const out = {};
  for (const [file, key] of [['.mcp.json', 'mcpServers'], [path.join('.vscode', 'mcp.json'), 'servers']]) {
    let servers;
    try { servers = JSON.parse(fs.readFileSync(path.join(dir, file), 'utf8').replace(/^﻿/, ''))[key]; } catch (e) { continue; }
    for (const [name, s] of Object.entries(servers && typeof servers === 'object' ? servers : {})) {
      if (out[name] || !s || typeof s !== 'object') continue;
      if (typeof s.url === 'string') out[name] = { url: s.url, headers: s.headers || {}, from: file };
      else if (typeof s.command === 'string') out[name] = { command: [s.command, ...(Array.isArray(s.args) ? s.args.map(String) : [])], env: s.env || {}, from: file };
    }
  }
  return out;
}

// where the link's server is: its own "command" or "url", or the declared server it names
function transportOf(spec, binding, dir) {
  let t = binding;
  if (binding.server !== undefined) {
    t = declaredServers(dir)[binding.server];
    if (!t) throw invalid(spec, `No MCP server named "${binding.server}" is declared in .mcp.json or .vscode/mcp.json of ${dir}.`);
  }
  if (typeof t.url === 'string') {
    if (!/^https?:\/\//.test(t.url)) throw invalid(spec, 'url must be an http or https address.');
    return { url: t.url, headers: t.headers || {} };
  }
  if (Array.isArray(t.command) && t.command.length && t.command.every((v) => typeof v === 'string' && v.length)) {
    return { command: t.command, env: t.env || {} };
  }
  throw invalid(spec, 'An MCP link needs "server" (a declared server), "command" (an array: executable and arguments) or "url".');
}

function stdioClient(spec, transport, timeout) {
  let [exe, ...args] = transport.command;
  let shell = false;
  if (process.platform === 'win32' && !/\.(exe|com)$/i.test(exe)) {
    // npx, uvx and the like are .cmd files on Windows, which only run through the shell
    const all = String(require('child_process').spawnSync('where', [exe], { encoding: 'utf8' }).stdout || '').split(/\r?\n/).filter(Boolean);
    const found = all.find((f) => /\.(exe|com)$/i.test(f)) || all.find((f) => /\.(cmd|bat)$/i.test(f));
    if (found && /\.(exe|com)$/i.test(found)) exe = found;
    else if (found) { shell = true; exe = [found, ...args].map((a) => `"${a.replace(/"/g, '""')}"`).join(' '); args = []; }
  }
  const child = spawn(exe, args, { shell, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true,
    env: { ...process.env, ...expandAll(transport.env, spec) } });
  const waiting = new Map();
  let next = 1; let buffer = ''; let stderr = ''; let dead = null;
  const fail = (error) => { dead = dead || error; for (const w of waiting.values()) w.reject(dead); waiting.clear(); };
  child.on('error', (e) => fail(e.code === 'ENOENT'
    ? new ConnectionError('CONNECTOR_NOT_INSTALLED', spec.name, spec.via, `The MCP server executable "${transport.command[0]}" was not found.`,
      'Install the MCP server or correct its command.')
    : providerError(spec, spec.via, e.message)));
  child.on('close', () => fail(providerError(spec, spec.via, `The MCP server stopped. ${stderr.slice(-600)}`.trim())));
  child.stdin.on('error', () => {});
  child.stderr.on('data', (d) => { stderr = (stderr + d).slice(-4000); });
  child.stdout.on('data', (d) => {
    buffer += d;
    let end;
    while ((end = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, end).trim();
      buffer = buffer.slice(end + 1);
      let message;
      try { message = JSON.parse(line); } catch (e) { continue; }        // a server may log to stdout; not a message
      const w = message && waiting.get(message.id);
      if (w && (Object.hasOwn(message, 'result') || message.error)) { waiting.delete(message.id); w.resolve(message); }
    }
  });
  const write = (message) => child.stdin.write(`${JSON.stringify(message)}\n`);
  return {
    request(method, params) {
      if (dead) return Promise.reject(dead);
      const id = next++;
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => { waiting.delete(id); reject(new ConnectionError('CONNECTION_TIMEOUT', spec.name, spec.via,
          `The MCP server did not answer ${method} within ${timeout / 1000} s.`, 'Check the server, then retry the preflight.')); }, timeout);
        waiting.set(id, { resolve: (m) => { clearTimeout(timer); resolve(m); }, reject: (e) => { clearTimeout(timer); reject(e); } });
        write({ jsonrpc: '2.0', id, method, ...(params ? { params } : {}) });
      });
    },
    notify(method) { if (!dead) write({ jsonrpc: '2.0', method }); },
    close() { dead = dead || new Error('closed'); try { child.stdin.end(); child.kill(); } catch (e) { /* already gone */ } },
  };
}

function httpClient(spec, transport, timeout) {
  let next = 1; let session = null; let version = null;
  const post = async (message) => {
    let response;
    try {
      response = await fetch(transport.url, { method: 'POST', signal: AbortSignal.timeout(timeout), body: JSON.stringify(message),
        headers: { ...expandAll(transport.headers, spec), 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream',
          ...(session ? { 'Mcp-Session-Id': session } : {}), ...(version ? { 'MCP-Protocol-Version': version } : {}) } });
    } catch (e) {
      if (e.connectionFailure) throw e;
      if (e.name === 'TimeoutError') throw new ConnectionError('CONNECTION_TIMEOUT', spec.name, spec.via,
        `The MCP server did not answer within ${timeout / 1000} s.`, 'Check the server address and the network route.');
      throw providerError(spec, spec.via, `The MCP server could not be reached: ${e.cause?.code || e.message}`);
    }
    if (!response.ok) throw providerError(spec, spec.via, `The MCP server answered HTTP ${response.status}.`);
    session = response.headers.get('mcp-session-id') || session;
    if (message.id === undefined) return null;
    const text = await response.text();
    const bodies = /text\/event-stream/.test(response.headers.get('content-type') || '')
      ? text.split(/\r?\n\r?\n/).map((event) => event.split(/\r?\n/).filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trim()).join('\n')).filter(Boolean)
      : [text];
    for (const body of bodies) {
      let parsed;
      try { parsed = JSON.parse(body); } catch (e) { continue; }
      if (parsed && parsed.id === message.id) return parsed;
    }
    throw new ConnectionError('INVALID_CONNECTOR_RESPONSE', spec.name, spec.via, 'The MCP server sent no answer to the request.',
      'Check that the address is the server\'s MCP endpoint.');
  };
  return {
    request: (method, params) => post({ jsonrpc: '2.0', id: next++, method, ...(params ? { params } : {}) }),
    notify: (method) => post({ jsonrpc: '2.0', method }).catch(() => {}),
    negotiated(v) { version = v; },
    close() {},
  };
}

// an open session with the server: initialized, and its tools listed
async function open(spec, transport, timeout) {
  const client = transport.url ? httpClient(spec, transport, timeout) : stdioClient(spec, transport, timeout);
  const call = async (method, params) => {
    const answer = await client.request(method, params);
    if (answer.error) throw Object.assign(new Error(String(answer.error.message || 'request refused')), { rpc: answer.error });
    return answer.result || {};
  };
  try {
    const hello = await call('initialize', { protocolVersion: PROTOCOL, capabilities: {}, clientInfo: CLIENT });
    if (client.negotiated) client.negotiated(hello.protocolVersion || PROTOCOL);
    await client.notify('notifications/initialized');
    const tools = [];
    let cursor;
    do {
      const page = await call('tools/list', cursor ? { cursor } : undefined);
      tools.push(...(Array.isArray(page.tools) ? page.tools : []));
      cursor = page.nextCursor;
    } while (cursor && tools.length < 2000);
    return { call, tools, server: hello.serverInfo || {}, close: () => client.close() };
  } catch (e) {
    client.close();
    throw e.connectionFailure ? e : providerError(spec, spec.via, `The MCP server refused the session: ${e.message}`);
  }
}

// the request an agent wrote, as the tool's arguments: a JSON object as it is; any other text
// goes into the tool's only input field when it has exactly one
function argumentsOf(tool, payload) {
  let value = payload;
  try { value = JSON.parse(payload); } catch (e) { /* plain text */ }
  if (value && typeof value === 'object' && !Array.isArray(value)) return { args: value };
  const fields = Object.keys((tool.inputSchema && tool.inputSchema.properties) || {});
  if (!fields.length && (payload === '' || value === null)) return { args: {} };
  if (fields.length === 1) return { args: { [fields[0]]: value } };
  return { error: `The request must be a JSON object with the tool's input fields: ${fields.join(', ') || '(none)'}.` };
}

function create(spec, binding, dir = projectDir()) {
  const transport = transportOf(spec, binding, dir);
  const byLabel = binding.tools === undefined ? {} : binding.tools;
  if (!byLabel || typeof byLabel !== 'object' || Array.isArray(byLabel) || !Object.values(byLabel).every((t) => typeof t === 'string' && t)) {
    throw invalid(spec, '"tools" must map request labels to tool names, such as {"Search": "search_issues"}.');
  }
  if (binding.tool !== undefined && (typeof binding.tool !== 'string' || !binding.tool)) throw invalid(spec, '"tool" must be the name of one tool of the server.');
  const linked = [...new Set([...(binding.tool ? [binding.tool] : []), ...Object.values(byLabel)])];
  if (!linked.length) throw invalid(spec, 'An MCP link needs "tool": the one tool of the server this role may call (or "tools" per request label).');
  const timeout = Number(binding.timeout_seconds || 60) * 1000;
  let live = null;
  const session = async () => { live = live || await open(spec, transport, timeout); return live; };
  const close = () => { if (live) live.close(); live = null; };
  return {
    // connects, lists the server's tools and confirms every linked tool is offered; then disconnects
    async preflight() {
      try {
        const s = await session();
        const offered = s.tools.map((t) => t.name);
        const missing = linked.filter((t) => !offered.includes(t));
        if (missing.length) throw new ConnectionError('RESOURCE_NOT_VISIBLE', spec.name, spec.via,
          `The MCP server does not offer: ${missing.join(', ')}. It offers: ${offered.join(', ') || '(no tools)'}.`,
          'Correct the tool name in the link, or check the identity the server runs under.');
        return { ok: true, capabilities: [], resources: linked.map((t) => `${s.server.name || 'mcp'}:${t}`), offered: s.tools };
      } finally { close(); }
    },
    async run(label, payload) {
      const name = byLabel[label] || binding.tool;
      if (!name) return { failed: true, result: { error: `No tool is linked for the request ${label}. Linked: ${Object.keys(byLabel).join(', ')}.` } };
      const s = await session();
      const given = argumentsOf(s.tools.find((t) => t.name === name) || {}, String(payload));
      if (given.error) return { failed: true, result: { tool: name, error: given.error } };
      let answer;
      try { answer = await s.call('tools/call', { name, arguments: given.args }); } catch (e) {
        if (!e.rpc) { close(); throw e; }
        return { failed: true, result: { tool: name, error: String(e.message).slice(0, 1500) } };   // the server refused the request: data for the asker
      }
      const text = (Array.isArray(answer.content) ? answer.content : []).map((c) => (c && c.type === 'text' ? c.text : `[${c && c.type}]`)).join('\n').slice(0, RESULT_LIMIT);
      if (answer.isError) {
        // a refused login or permission stops the run; any other tool error is data for the asker
        const refused = providerError(spec, `${spec.via}:${name}`, text);
        if (['ACCESS_DENIED', 'AUTHENTICATION_REQUIRED'].includes(refused.code)) throw refused;
        return { failed: true, result: { tool: name, error: text || 'The tool reported an error.' } };
      }
      let result = answer.structuredContent;
      if (result === undefined) { try { result = JSON.parse(text); } catch (e) { result = text; } }
      return { failed: false, result: { tool: name, result } };
    },
    close,
  };
}

module.exports = { create, declaredServers };
