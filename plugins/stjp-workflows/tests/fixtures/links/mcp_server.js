'use strict';
// A small MCP server for the tests: stdio by default, HTTP with `--http` (prints its port).
const TOOLS = [
  { name: 'lookup', description: 'the stock of one item', inputSchema: { type: 'object', properties: { item: { type: 'string' } }, required: ['item'] } },
  { name: 'add', description: 'adds two numbers', inputSchema: { type: 'object', properties: { a: { type: 'number' }, b: { type: 'number' } } } },
  { name: 'broken', description: 'always fails', inputSchema: { type: 'object', properties: {} } },
  { name: 'locked', description: 'always denied', inputSchema: { type: 'object', properties: {} } },
];
const STOCK = { bolt: 12, nut: 0 };

function answer(message) {
  const { id, method, params } = message;
  const result = (value) => ({ jsonrpc: '2.0', id, result: value });
  if (method === 'initialize') return result({ protocolVersion: params.protocolVersion, capabilities: { tools: {} }, serverInfo: { name: 'stock', version: '1' } });
  if (method === 'tools/list') return result({ tools: TOOLS });
  if (method === 'tools/call') {
    const a = params.arguments || {};
    if (params.name === 'lookup') return result({ content: [{ type: 'text', text: JSON.stringify({ item: a.item, in_stock: STOCK[a.item] ?? null }) }] });
    if (params.name === 'add') return result({ content: [{ type: 'text', text: String(a.a + a.b) }], structuredContent: { sum: a.a + a.b } });
    if (params.name === 'broken') return result({ content: [{ type: 'text', text: 'the warehouse is closed' }], isError: true });
    if (params.name === 'locked') return result({ content: [{ type: 'text', text: '403 permission denied for this account' }], isError: true });
    return { jsonrpc: '2.0', id, error: { code: -32602, message: `Unknown tool: ${params.name}` } };
  }
  if (id === undefined) return null;
  return { jsonrpc: '2.0', id, error: { code: -32601, message: 'Method not found' } };
}

if (process.argv.includes('--http')) {
  const http = require('http');
  const server = http.createServer((req, res) => {
    let body = '';
    req.on('data', (c) => { body += c; });
    req.on('end', () => {
      if (req.headers.authorization !== 'Bearer test-token') { res.writeHead(401); return res.end(); }
      const out = answer(JSON.parse(body));
      if (!out) { res.writeHead(202); return res.end(); }
      // the answer as a server-sent event stream, as a streaming server sends it
      res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Mcp-Session-Id': 's1' });
      res.end(`event: message\ndata: ${JSON.stringify(out)}\n\n`);
    });
  });
  server.listen(0, '127.0.0.1', () => process.stdout.write(`${server.address().port}\n`));
} else {
  let buffer = '';
  process.stdin.on('data', (d) => {
    buffer += d;
    let end;
    while ((end = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, end); buffer = buffer.slice(end + 1);
      if (!line.trim()) continue;
      const out = answer(JSON.parse(line));
      if (out) process.stdout.write(`${JSON.stringify(out)}\n`);
    }
  });
}
