'use strict';
// Demo page: folds the server's events into one state per arm and redraws.
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const fmt = (n) => (typeof n === 'number' ? n.toLocaleString() : '—');
  const secs = (ms) => (ms ? `${Math.round(ms / 1000)} s` : '—');

  // a session that runs subagents in the background reports several result segments:
  // turns and tokens add up; the cost is already cumulative
  function combine(total, seg) {
    if (!total) return { ...seg, segments: 1 };
    const tokens = {};
    for (const k of Object.keys(seg.tokens)) tokens[k] = total.tokens[k] + seg.tokens[k];
    return { ...seg, segments: total.segments + 1, turns: total.turns + seg.turns, tokens,
      costUsd: Math.max(total.costUsd || 0, seg.costUsd || 0) };
  }

  const blankArm = () => ({ started: 0, launches: {}, order: [], tools: { WebSearch: 0, WebFetch: 0, Bash: 0, other: 0 },
    denied: 0, toolErrors: 0, timeline: [], stjp: null, result: null, brief: '', done: false });
  let arms = { with: blankArm(), without: blankArm() };
  let running = false;

  // ---- reducing events into state ----
  function apply(e) {
    if (e.kind === 'run') { arms = { with: blankArm(), without: blankArm() }; running = true; $('#prompt').textContent = e.prompt; $('#topic').value = e.topic; return; }
    if (e.kind === 'finished') { running = false; return; }
    const a = arms[e.arm];
    if (!a) return;
    const add = (cls, text) => a.timeline.push({ at: e.at, cls, text });
    switch (e.kind) {
      case 'started': a.started = e.at; add('note', `session started in ${e.workDir}`); break;
      case 'launch':
        a.launches[e.id] = { role: e.role, description: e.description, marked: e.marked, status: 'running' };
        a.order.push(e.id);
        add('launch', `▶ ${e.role}${e.marked ? ' [stjp]' : ''}: ${e.description}`);
        break;
      case 'returned': {
        const l = a.launches[e.id];
        if (!l) {   // a tool result of the main session (e.g. a stjp command)
          if (e.isError) { a.toolErrors += 1; add('denied', `✖ ${e.text}`); }
          break;
        }
        l.status = e.isError ? 'blocked' : 'returned';
        if (e.isError) { a.denied += 1; add('denied', `✖ ${l.role} blocked: ${e.text}`); } else add('return', `◀ ${l.role} returned`);
        break;
      }
      case 'tool':
        a.tools[e.name in a.tools ? e.name : 'other'] += 1;
        if (e.name === 'WebSearch') add('tool', `🔎 ${e.detail}`);
        else if (e.name === 'Bash' && /stjp/.test(e.detail)) add('stjpcmd', `$ ${e.detail.replace(/^node\s+\S+stjp\.js/, 'stjp')}`);
        break;
      case 'stjp': a.stjp = e.state; break;
      case 'result': a.result = combine(a.result, e); break;
      case 'done': a.done = true; a.doneAt = e.at; a.brief = e.brief; if (e.stjp) a.stjp = e.stjp; add('note', 'session finished'); break;
      case 'note': add('note', e.text); break;
      default: break;
    }
  }

  // ---- rendering ----
  function metrics(a) {
    const r = a.result;
    const tokens = r ? r.tokens.input + r.tokens.output + r.tokens.cacheRead + r.tokens.cacheWrite : null;
    const elapsed = a.started ? (a.doneAt || Date.now()) - a.started : 0;   // wall-clock time
    return { elapsed, launches: a.order.length, searches: a.tools.WebSearch, fetches: a.tools.WebFetch,
      denied: a.denied, cost: r ? r.costUsd : null, tokens, output: r ? r.tokens.output : null, turns: r ? r.turns : null,
      briefChars: a.brief.length };
  }

  function stjpPanel(s) {
    if (!s) return '<div class="stjp muted">no STJP session yet</div>';
    return `<div class="stjp"><div><b>STJP session</b> ${esc(s.id)} · workflow <code>${esc(s.workflow)}</code> · enforcement ${esc(s.enforcement)}</div>
      <div>${s.complete ? '<span class="ok">✓ protocol complete</span>' : `may act now: <b>${esc(s.mayAct.join(', ') || '—')}</b>`}
        · admitted <b>${s.admitted}</b> · rejected <b class="${s.rejected ? 'bad' : ''}">${s.rejected}</b></div>
      <ul class="log">${s.log.map((l) => `<li class="${l.ok ? 'ok' : 'bad'}">${esc(l.text)}</li>`).join('')}</ul></div>`;
  }

  function renderArm(name) {
    const a = arms[name];
    const m = metrics(a);
    const roles = a.order.map((id) => a.launches[id]);
    $(`#arm-${name}`).innerHTML = `<h2>${name === 'with' ? 'With the plugin (STJP)' : 'Without the plugin'}
        <span class="pill ${a.done ? 'done' : a.started ? 'run' : ''}">${a.done ? 'finished' : a.started ? 'running' : 'idle'}</span></h2>
      <div class="metrics">
        <div><span>time</span><b>${secs(m.elapsed)}</b></div><div><span>subagents</span><b>${m.launches}</b></div>
        <div><span>web searches</span><b>${m.searches}</b></div><div><span>blocked</span><b>${m.denied}</b></div>
        <div><span>tokens</span><b>${fmt(m.tokens)}</b></div><div><span>cost</span><b>${m.cost != null ? '$' + m.cost.toFixed(2) : '—'}</b></div>
      </div>
      ${name === 'with' ? stjpPanel(a.stjp) : ''}
      <div class="roles">${roles.map((l) => `<span class="role ${l.status}">${esc(l.role)}</span>`).join('')}</div>
      <ul class="timeline">${a.timeline.slice(-120).map((t) => `<li class="${t.cls}">${esc(t.text)}</li>`).join('')}</ul>
      ${a.brief ? `<details open><summary>brief.md (${fmt(a.brief.length)} characters)</summary><pre class="brief">${esc(a.brief)}</pre></details>` : ''}`;
    const tl = $(`#arm-${name} .timeline`);
    tl.scrollTop = tl.scrollHeight;
  }

  function renderCompare() {
    if (!arms.with.done || !arms.without.done) { $('#compare').innerHTML = ''; return; }
    const w = metrics(arms.with), o = metrics(arms.without);
    const rows = [['time', secs(w.elapsed), secs(o.elapsed)], ['subagent launches', w.launches, o.launches],
      ['web searches', w.searches, o.searches], ['web fetches', w.fetches, o.fetches], ['subagent launches blocked by hooks', w.denied, o.denied],
      ['other tool errors (e.g. nuScr rejected a draft)', arms.with.toolErrors, arms.without.toolErrors],
      ['turns (main session)', w.turns, o.turns], ['tokens (incl. cache)', fmt(w.tokens), fmt(o.tokens)], ['output tokens', fmt(w.output), fmt(o.output)],
      ['cost', w.cost != null ? '$' + w.cost.toFixed(2) : '—', o.cost != null ? '$' + o.cost.toFixed(2) : '—'],
      ['brief length (characters)', fmt(w.briefChars), fmt(o.briefChars)],
      ['protocol followed', arms.with.stjp ? (arms.with.stjp.complete ? 'yes (nuScr-validated, gated)' : 'incomplete') : 'no STJP session', 'not checked (no protocol)']];
    $('#compare').innerHTML = `<h2>Comparison</h2><table><tr><th></th><th>with plugin</th><th>without</th></tr>${rows.map((r) => `<tr><th>${r[0]}</th><td>${r[1]}</td><td>${r[2]}</td></tr>`).join('')}</table>`;
  }

  function render() {
    renderArm('with');
    renderArm('without');
    renderCompare();
    $('#go').disabled = running;
    $('#status').textContent = running ? 'running… (several minutes)' : '';
  }

  // ---- wiring ----
  new EventSource('/api/events').onmessage = (msg) => { apply(JSON.parse(msg.data)); render(); };
  setInterval(() => { if (running) render(); }, 1000);
  $('#start').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const r = await fetch('/api/run', { method: 'POST', body: JSON.stringify({ topic: $('#topic').value }) });
    if (!r.ok) $('#status').textContent = await r.text();
  });
  render();
})();
