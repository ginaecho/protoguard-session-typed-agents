'use strict';
// One arm's numbers, computed from its recorded events (the same events the demo page shows).

const drafted = (e) => e.some((x) => x.kind === 'tool' && x.name === 'Bash' && /stjp\.js"?\s+plan\b[^\n]*--file/.test(x.detail));

// token usage per model response, keeping the last report of each response id
function usageBefore(events, until) {
  const byId = new Map();
  for (const x of events) if (x.kind === 'usage' && !x.inSubagent && x.at <= until) byId.set(x.messageId, x.tokens);
  const sum = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
  for (const t of byId.values()) for (const k of Object.keys(sum)) sum[k] += t[k];
  return sum;
}

function combineResults(results) {
  const tokens = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
  let turns = 0;
  let cost = 0;
  for (const r of results) {
    for (const k of Object.keys(tokens)) tokens[k] += r.tokens[k];
    turns += r.turns;
    cost = Math.max(cost, r.costUsd || 0);   // reported cumulatively
  }
  return { tokens, turns, costUsd: cost, segments: results.length };
}

const total = (t) => t.input + t.output + t.cacheRead + t.cacheWrite;

function armMetrics(events) {
  const started = events.find((x) => x.kind === 'started');
  const done = events.find((x) => x.kind === 'done');
  const launches = events.filter((x) => x.kind === 'launch');
  const launchIds = new Set(launches.map((l) => l.id));
  const firstLaunchAt = launches.length ? launches[0].at : (done ? done.at : Date.now());
  const results = combineResults(events.filter((x) => x.kind === 'result'));
  const setup = usageBefore(events, firstLaunchAt);
  const stjp = done && done.stjp;
  const brief = (done && done.brief) || '';
  return {
    ok: Boolean(done && done.code === 0 && brief),
    wallS: started && done ? (done.at - started.at) / 1000 : null,
    setupS: started ? (firstLaunchAt - started.at) / 1000 : null,
    launches: launches.length,
    webSearches: events.filter((x) => x.kind === 'tool' && x.name === 'WebSearch').length,
    webFetches: events.filter((x) => x.kind === 'tool' && x.name === 'WebFetch').length,
    blockedLaunches: events.filter((x) => x.kind === 'returned' && x.isError && launchIds.has(x.id)).length,
    turns: results.turns,
    tokens: total(results.tokens),
    outputTokens: results.tokens.output,
    setupTokens: total(setup),
    costUsd: results.costUsd,
    briefChars: brief.length,
    briefLinks: (brief.match(/https?:\/\/[^\s)|>]+/g) || []).length,
    stjp: stjp ? { workflow: stjp.workflow, admitted: stjp.admitted, rejected: stjp.rejected,
      complete: stjp.complete, drafted: drafted(events) } : null,
  };
}

module.exports = { armMetrics };
