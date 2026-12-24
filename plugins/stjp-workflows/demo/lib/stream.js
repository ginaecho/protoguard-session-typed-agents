'use strict';
// Turns Claude Code's headless event stream (--output-format stream-json) into the few
// events the demo shows: subagent launches and returns, tool calls, denials, the result.

const ROLE_MARKER = /\[stjp:(\w+)/;

function textOf(content) {
  if (typeof content === 'string') return content;
  if (Array.isArray(content)) return content.map((c) => c.text || textOf(c.content) || '').join('\n');
  return '';
}

// a launched subagent's role: the STJP marker if present, else the description's first word
function roleOf(input = {}) {
  const marked = ROLE_MARKER.exec(`${input.description || ''} ${input.prompt || ''}`);
  return marked ? marked[1] : String(input.description || 'subagent').split(/\s+/)[0];
}

function normalize(msg) {
  const events = [];
  const fromSubagent = Boolean(msg.parent_tool_use_id);
  if (msg.type === 'assistant' && msg.message?.usage && msg.message.id) {
    const u = msg.message.usage;   // one per model response (a response may span several stream lines)
    events.push({ kind: 'usage', messageId: msg.message.id, inSubagent: fromSubagent,
      tokens: { input: u.input_tokens || 0, output: u.output_tokens || 0,
        cacheRead: u.cache_read_input_tokens || 0, cacheWrite: u.cache_creation_input_tokens || 0 } });
  }
  if (msg.type === 'assistant') {
    for (const block of msg.message?.content || []) {
      if (block.type !== 'tool_use') continue;
      if (block.name === 'Agent' || block.name === 'Task') {
        events.push({ kind: 'launch', id: block.id, role: roleOf(block.input),
          description: block.input?.description || '', marked: ROLE_MARKER.test(JSON.stringify(block.input || {})) });
      } else {
        events.push({ kind: 'tool', name: block.name, inSubagent: fromSubagent,
          detail: block.input?.query || block.input?.url || block.input?.command || block.input?.file_path || '' });
      }
    }
  } else if (msg.type === 'user' && !fromSubagent) {
    for (const block of msg.message?.content || []) {
      if (block.type !== 'tool_result') continue;
      const text = textOf(block.content);
      events.push({ kind: 'returned', id: block.tool_use_id, isError: Boolean(block.is_error), text: text.slice(0, 600) });
    }
  } else if (msg.type === 'result') {
    const u = msg.usage || {};
    events.push({
      kind: 'result', ok: msg.subtype === 'success', costUsd: msg.total_cost_usd, turns: msg.num_turns,
      durationMs: msg.duration_ms,
      tokens: { input: u.input_tokens || 0, output: u.output_tokens || 0,
        cacheRead: u.cache_read_input_tokens || 0, cacheWrite: u.cache_creation_input_tokens || 0 },
      text: (msg.result || '').slice(0, 2000),
    });
  }
  return events;
}

module.exports = { normalize };
