'use strict';
// What each role knows, from the checked protocol, not from the host's wording (least knowledge). By code, with no LLM,
// when the workflow is compiled; stored in the analysis, so the plugin's runtime and protoguard-maf read the same.
//
//   receives / sends  the messages of the workflow the role takes part in (its projection, without the program's
//                     notices), each with its peer and what it carries ("content")
//   rules             the sentences of the intent that concern the role, word for word: a sentence that names the role,
//                     names a message the role sends or receives, or that a workflow rule quotes whose messages
//                     (enforced_by / after / before) the role sends or receives. A sentence that concerns no role
//                     goes to none and is listed in `unassigned`
//   decided           the values the role decides itself ("source": "decided": an offer, a verdict)
// The host gives each role only the material the user gave it; "_shared" holds only what every role may know (the
// case reference), never a sentence of the intent (sharedQuotes).
const intent = require('./intent');
const facts = require('./facts');

const kindOf = (s) => (s && typeof s === 'object' ? ['message', 'decision', 'loop', 'repeat', 'work'].find((k) => k in s) : null);
const split = (name) => String(name || '').replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
const stem = (w) => (w.length > 4 && w.endsWith('ies') ? `${w.slice(0, -3)}y` : w.length > 3 && w.endsWith('s') && !w.endsWith('ss') ? w.slice(0, -1) : w);
const wordsOf = (text) => new Set(String(text || '').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).map(stem));

// every message of the workflow, once per sender, receiver and label
function messagesOf(steps, out = new Map()) {
  for (const s of Array.isArray(steps) ? steps : []) {
    const k = kindOf(s);
    if (k === 'message') {
      const m = s.message;
      const key = `${m.from}>${m.to}>${m.label}`;
      if (!out.has(key)) out.set(key, { from: m.from, to: m.to, label: m.label, content: String(m.content || '').trim(), fields: m.fields || null });
      messagesOf(m.not_yet, out);
    } else if (k === 'decision') {
      (s.decision.branches || []).forEach((b) => messagesOf(b.steps, out));
      messagesOf(s.decision.not_decided, out);
    } else if (k === 'loop') messagesOf(s.loop.steps, out);
  }
  return out;
}

// does a sentence name a role (as written, RevenueAnalyst, or spaced, "Revenue Analyst")?
const names = (sentence, role) => {
  const spaced = split(role).join('\\s+');
  return new RegExp(`\\b(${role}|${spaced})\\b`, 'i').test(sentence);
};
// does a sentence name a message: every word of its label (GoodsReceipt: "goods" and "receipt")?
const mentions = (sentenceWords, label) => { const ws = split(label).map(stem); return ws.length > 0 && ws.every((w) => sentenceWords.has(w)); };

// the intent sentence a workflow rule quotes best (at least 85% of the sentence's words in the rule's text)
function quotedSentence(ruleText, sentences) {
  const rw = wordsOf(ruleText);
  let best = null;
  for (const s of sentences) {
    const sw = wordsOf(s);
    if (!sw.size) continue;
    let n = 0; for (const w of sw) if (rw.has(w)) n++;
    const cover = n / sw.size;
    if (cover >= 0.85 && (!best || cover > best.cover)) best = { sentence: s, cover };
  }
  return best && best.sentence;
}

function knowledgeOf(workflow, intentText = null, roles = null) {
  const msgs = [...messagesOf(workflow && workflow.steps).values()];
  const all = roles && roles.length ? roles : [...new Set(msgs.flatMap((m) => [m.from, m.to]))];
  const out = {};
  for (const r of all) {
    const decided = msgs.filter((m) => m.from === r && m.fields).flatMap((m) => Object.entries(m.fields)
      .filter(([, f]) => f && f.source === 'decided').map(([n]) => `${m.label}.${n}`));
    out[r] = {
      receives: msgs.filter((m) => m.to === r).map(({ from, label, content }) => ({ from, label, content })),
      sends: msgs.filter((m) => m.from === r).map(({ to, label, content }) => ({ to, label, content })),
      rules: [], decided: [...new Set(decided)],
    };
  }
  const sentences = (intentText ? intent.sentences(intentText) : (Array.isArray(workflow && workflow.rules) ? workflow.rules.map((x) => String(x.rule || '')) : []))
    .filter((x) => !/:\s*$/.test(x));      // a heading ("Business rules for this process:") is no sentence
  const touches = (r, label) => msgs.some((m) => m.label === label && (m.from === r || m.to === r));
  // the roles each sentence reaches through a workflow rule that quotes it
  const viaRules = new Map();
  for (const rule of Array.isArray(workflow && workflow.rules) ? workflow.rules : []) {
    const s = intentText ? quotedSentence(rule.rule, sentences) : String(rule.rule || '');
    if (!s) continue;
    const labels = [...(Array.isArray(rule.enforced_by) ? rule.enforced_by : [rule.enforced_by]), rule.after, rule.before].filter(Boolean);
    const reached = all.filter((r) => labels.some((l) => touches(r, l)));
    viaRules.set(s, new Set([...(viaRules.get(s) || []), ...reached]));
  }
  const unassigned = [];
  for (const s of sentences) {
    const sw = wordsOf(s);
    const to = all.filter((r) => names(s, r) || msgs.some((m) => (m.from === r || m.to === r) && mentions(sw, m.label)) ||
      (viaRules.get(s) || new Set()).has(r));
    if (!to.length) unassigned.push(s);
    for (const r of to) if (!out[r].rules.includes(s)) out[r].rules.push(s);
  }
  return { roles: out, unassigned };
}

// the sentences of the intent that "_shared" (what every role reads) repeats: at least 85% of a sentence's words,
// for sentences of four words or more. Every role would read them, so they go to the roles they concern instead.
function sharedQuotes(shared, intentText) {
  if (!shared || !intentText) return [];
  const have = wordsOf(typeof shared === 'string' ? shared : JSON.stringify(shared));
  return intent.sentences(intentText).filter((s) => {
    const sw = wordsOf(s);
    if (sw.size < 4) return false;
    let n = 0; for (const w of sw) if (have.has(w)) n++;
    return n / sw.size >= 0.85;
  });
}

// the role's part as text for its system prompt
function render(k) {
  if (!k) return [];
  const line = (m, dir) => `- ${m.label} ${dir} ${dir === 'from' ? m.from : m.to}${m.content ? `: ${m.content}` : ''}`;
  return [
    'YOUR PART OF THE PROCESS (from the checked protocol; the program offers each message when it is due):',
    ...(k.receives.length ? ['You receive:', ...k.receives.map((m) => line(m, 'from'))] : []),
    ...(k.sends.length ? ['You send:', ...k.sends.map((m) => line(m, 'to'))] : []),
    ...(k.rules.length ? ['', 'THE RULES OF THE PROCESS THAT CONCERN YOU (word for word from the intent):', ...k.rules.map((s) => `- ${s}`)] : []),
  ];
}

// A stored workflow, as its designer built it, for whoever would reuse it on another case: every message with its typed
// fields and where each value comes from, every decision with its conditions, every loop, and the designer's own
// reading of what the intent leaves open ("assumptions"). The reuser checks it against the case material it holds: a
// workflow designed on one case may read another case wrongly (one total where the material lists several items).
function designSummary(workflow, max = 60) {
  const out = [];
  const field = ([n, f]) => `${n}: ${Array.isArray(f.type) ? f.type.join('|') : f.type} (${f.source === 'material' ? "from the sender's material"
    : f.source === 'received' ? 'from messages received' : 'decided by the sender'}${f.may_be_missing ? ', may be missing' : ''}` +
    `${f.conflict_check ? `; conflict check: ${JSON.stringify(f.conflict_check)}` : ''})`;
  (function walk(steps, ind) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') {
        const m = s.message; const fs = Object.entries(facts.fieldsOf(m) || {});
        const recovery = Array.isArray(m.not_yet) && m.not_yet.length;
        out.push(`${ind}${m.from} -> ${m.to}: ${m.label}${fs.length ? ` [${fs.map(field).join('; ')}]` : ''}` +
          `${m.can_fail && !recovery ? ' [not yet: stop unresolved]' : ''}${m.content ? ` - ${String(m.content).slice(0, 90)}` : ''}`);
        if (m.can_fail && recovery) {
          out.push(`${ind}  not yet:`);
          walk(m.not_yet, `${ind}    `);
        }
      } else if (k === 'decision') {
        const recovery = Array.isArray(s.decision.not_decided) && s.decision.not_decided.length;
        const stop = s.decision.not_decided === false ? '; no not-decided branch'
          : recovery ? '' : '; not decided: stop unresolved';
        out.push(`${ind}decision by ${s.decision.by}${(s.decision.branches || []).some((b) => b.if) ? ' (the program routes on values)' : ' (the role judges)'}${stop}:`);
        for (const b of s.decision.branches || []) {
          out.push(`${ind}  when ${b.when || '?'}${b.if ? ` [if ${b.if}]` : ''}:`);
          walk(b.steps, `${ind}    `);
        }
        if (recovery) {
          out.push(`${ind}  not decided:`);
          walk(s.decision.not_decided, `${ind}    `);
        }
      } else if (k === 'loop') {
        out.push(`${ind}loop ${s.loop.name} (at most ${s.loop.max || 3} rounds):`);
        walk(s.loop.steps, `${ind}  `);
      } else if (k === 'repeat') out.push(`${ind}repeat ${s.repeat}`);
      else if (k === 'work') out.push(`${ind}${s.work.by} works: ${String(s.work.what || '').slice(0, 90)}`);
    }
  }(workflow && workflow.steps, '  '));
  const shown = out.length > max ? [...out.slice(0, max), `  ... (${out.length - max} more lines)`] : out;
  const assumed = Array.isArray(workflow && workflow.assumptions) ? workflow.assumptions.map(String) : [];
  return ['Its steps:', ...shown,
    assumed.length ? 'How its designer read what the intent leaves open:' : 'Its designer recorded no reading of what the intent leaves open.',
    ...assumed.map((a) => `  - ${a}`)];
}

module.exports = { designSummary, knowledgeOf, render, sharedQuotes };
