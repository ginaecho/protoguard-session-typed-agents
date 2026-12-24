'use strict';
// Hook decisions for a subagent launch (before) and its result (after). A launch takes part
// in STJP only if its description or prompt carries a marker: [stjp:<Role>] (or
// [stjp:<Role>@<session-id>] when several sessions are active); other subagents are
// left alone. With enforcement "hard" the scheduler and the gate block; with "advisory"
// they only report.
const config = require('./config');
const engine = require('./engine');
const format = require('./format');
const sessions = require('./sessions');

const MARKER = /\[stjp:(\w+)(?:@([\w.-]+))?\]/;

function markerOf(toolInput = {}) {
  const text = [toolInput.description, toolInput.prompt].filter(Boolean).join('\n');
  const m = MARKER.exec(text);
  return m && { role: m[1], session: m[2] };
}

// every piece of text in a tool response, whatever its shape
function textOf(value) {
  if (value == null) return '';
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) return value.map(textOf).join('\n');
  if (typeof value === 'object') return Object.values(value).map(textOf).join('\n');
  return String(value);
}

// every top-level JSON value ({...} or [...]) in a text, in order: a small scanner that matches
// brackets outside strings, so a payload may itself hold objects, arrays or braces in text
function jsonValuesIn(text) {
  const out = [];
  const s = String(text || '');
  for (let i = 0; i < s.length; i++) {
    if (s[i] !== '{' && s[i] !== '[') continue;
    let depth = 0; let inStr = false; let esc = false; let end = -1;
    for (let j = i; j < s.length; j++) {
      const c = s[j];
      if (inStr) {
        if (esc) esc = false; else if (c === '\\') esc = true; else if (c === '"') inStr = false;
        continue;
      }
      if (c === '"') inStr = true;
      else if (c === '{' || c === '[') depth++;
      else if (c === '}' || c === ']') { depth--; if (depth === 0) { end = j; break; } }
    }
    if (end < 0) continue;
    try { out.push(JSON.parse(s.slice(i, end + 1))); i = end; } catch (e) { /* not JSON: try the next bracket */ }
  }
  return out;
}

// the objects of a text, arrays flattened, in order
// the objects of a text, arrays flattened, in order; an object that only wraps a list of actions
// (for example {"actions": [...]}) gives the objects in that list
function objectsIn(text) {
  const out = [];
  const add = (v) => {
    if (Array.isArray(v)) { v.forEach(add); return; }
    if (!v || typeof v !== 'object') return;
    const lists = Object.values(v).filter((x) => Array.isArray(x) && x.some((y) => y && typeof y === 'object' && 'label' in y));
    if (!('label' in v) && !('blocked' in v) && lists.length) { lists.forEach(add); return; }
    out.push(v);
  };
  jsonValuesIn(text).forEach(add);
  return out;
}

// every {"label": ...[, "to": ...]} object in the subagent's answer, in order (with its
// "confidence" when it gives one); a payload that is not text is kept as JSON text
function actionsIn(text) {
  const actions = [];
  for (const obj of objectsIn(text)) {
    if (!obj.label) continue;
    const p = obj.payload;
    const payload = p === undefined || p === null ? '' : typeof p === 'string' ? p : JSON.stringify(p);
    // "to" is optional: the protocol state says where a label goes (runtime resolveTo)
    const action = { to: obj.to ? String(obj.to) : null, label: String(obj.label), payload };
    if (obj.confidence !== undefined) action.confidence = obj.confidence;
    actions.push(action);
  }
  return actions;
}

// the last action in the answer (kept for callers that expect one)
const actionIn = (text) => actionsIn(text).pop() || null;

// What to do before a subagent launch: null (not an STJP launch) or { allow, message }.
function beforeLaunch(toolInput) {
  const marker = markerOf(toolInput);
  if (!marker) return null;
  const hard = config.get().enforcement === 'hard';
  if (toolInput.run_in_background) {
    // a background subagent's answer never reaches the post-launch hook, so the gate could not check it
    return { allow: !hard, message: `STJP: run ${marker.role} in the foreground (no run_in_background), ` +
      'so the gate can check its answer.' + (hard ? '' : ' (advisory: not blocked)') };
  }
  const session = sessions.load(marker.session);
  const front = engine.frontier(session);
  const mine = front.find((f) => f.role === marker.role);
  if (mine) {
    return { allow: true, message: `STJP scheduler: ${marker.role} may act now; it must send exactly one of: ` +
      `${mine.allowed.map(format.action).join(' | ')}. Its answer must be one JSON object {"to","label","payload"}.` };
  }
  const now = front.map((f) => f.role).join(', ') || 'nobody';
  return { allow: !hard, message: `STJP scheduler: ${marker.role} may not act now; roles that may act: ${now}.` +
    (hard ? ' Launch one of those instead.' : ' (advisory: not blocked)') };
}

// What to do after a subagent returns: null or { block, message }. Every action in the answer
// goes through the gate in order (a role may have several sends in a row); the first rejection
// stops the rest.
function afterResult(toolInput, toolResponse) {
  const marker = markerOf(toolInput);
  if (!marker) return null;
  const hard = config.get().enforcement === 'hard';
  const actions = actionsIn(textOf(toolResponse));
  if (!actions.length) {
    return { block: hard, message: `STJP gate: ${marker.role}'s answer has no {"to","label","payload"} object, ` +
      'so nothing was delivered. Re-launch it and ask for its JSON action(s).' };
  }
  return sessions.update(marker.session, (session) => {
    const admitted = [];
    for (const action of actions) {
      const verdict = engine.send(session, marker.role, action.to, action.label, action.payload);
      if (!verdict.admitted) {
        return { block: hard, message: [...admitted, `STJP gate: REJECTED ${marker.role} -> ${action.to} : ${action.label}: ` +
          `${verdict.reason}. Do not pass this message on. ` + (verdict.allowed.length
          ? `Re-launch ${marker.role}; it may send: ${verdict.allowed.map(format.action).join(' | ')}.` : '') +
          (hard ? '' : ' (advisory: not blocked)')].join('\n') };
      }
      admitted.push(`STJP gate: ADMITTED #${verdict.step} ${marker.role} -> ${action.to} : ${action.label}(${action.payload}).`);
    }
    return { block: false, message: [...admitted, 'Pass each admitted message to its receiver when you launch it.',
      ...format.frontier(session)].join('\n') };
  });
}

module.exports = { actionIn, actionsIn, afterResult, beforeLaunch, markerOf, objectsIn };
