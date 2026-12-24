'use strict';
// The intent check (stjp plan / stjp run with --intent <file>): by code, with no LLM.
//   1. extract the rule-like sentences of the intent: those with must, shall, required, only,
//      never, before, after, at least, no ... without, and the like. A sentence with several
//      such clauses ("..., and the Requester must be told ...") is split into its clauses.
//   2. every extracted sentence must be accounted for in the workflow JSON: quoted in a rule's
//      "rule" (a message-order rule the compiler checks), or listed in "not_rules" with the
//      reason it is not one (for example a content rule the role's brief carries):
//        "not_rules": [{"text": "<the sentence>", "reason": "<why it is not a message-order rule>"}]
//   Matching is tolerant of small words only: words are compared after dropping case,
//   punctuation and small words. A sentence counts as quoted when one entry has at least 85% of
//   its words and keeps its negation, modal and order words (not, never, must, need, only, may,
//   before, ...): "must" turned into "need not" is another rule. An entry quotes one sentence of
//   the intent (or the clauses of one sentence): most of its words must come from that sentence,
//   so pasting the whole intent, or several sentences, into one entry does not count.

// words that make a sentence a rule (whole words, any case)
const TRIGGERS = [
  'must', 'shall', 'should', 'required', 'requires', 'require', 'need', 'needs', 'mandatory',
  'only', 'never', 'always', 'before', 'after', 'until', 'unless', 'cannot', 'forbidden', 'prohibited',
  'at least', 'at most', 'no later than', 'not allowed', 'not permitted', 'may not', 'is not to', 'is final', 'are final',
];
const TRIGGER = new RegExp(`\\b(${TRIGGERS.map((t) => t.replace(/ /g, '\\s+')).join('|')})\\b`, 'i');
// "no X ... without / unless / until / before", and a deadline "within <number>"
const NO_WITHOUT = /\bno\b[^.;]*\b(without|unless|until|before|except)\b/i;
const WITHIN = /\bwithin\s+(\d|one|two|three|a\b)/i;
const isRuleLike = (s) => TRIGGER.test(s) || NO_WITHOUT.test(s) || WITHIN.test(s);

// small words left out when sentences are compared
const SMALL = new Set(['a', 'an', 'the', 'and', 'or', 'of', 'to', 'is', 'are', 'be', 'been', 'it', 'its', 'by', 'in',
  'on', 'at', 'for', 'with', 'as', 'that', 'this', 'which', 'who', 'whose', 'has', 'have', 'from', 'when', 'then',
  'also', 'there', 'their', 'they', 'any', 'all', 'one', 'each', 'every', 'was', 'were', 'will', 'can', 'may']);
const stem = (w) => (w.length > 4 && w.endsWith('ies') ? `${w.slice(0, -3)}y`
  : w.length > 3 && w.endsWith('s') && !w.endsWith('ss') ? w.slice(0, -1) : w);
// the compared words of a text (a set)
function words(text) {
  return new Set(String(text || '').toLowerCase().replace(/[’']s\b/g, '').split(/[^a-z0-9$]+/)
    .filter((w) => w && !SMALL.has(w)).map(stem));
}

// a line that starts a new item: a list marker, a short "Name: ..." label, or a heading written
// in capitals on its own line (PURPOSE, OPEN POINTS)
const HEADING = /^\s*[A-Z][A-Z0-9 /&'’-]{1,40}:?\s*$/;
const LIST_LINE = /^\s*([-*•]|\d+[.)])/;
const NAME_LINE = /^\s*[A-Za-z][A-Za-z0-9 '’/()-]{0,60}:\s/;
const isHeading = (line) => HEADING.test(line) && !/[.!?]/.test(line);
// the intent split into sentences: wrapped lines are joined; a blank line, a list item or a
// "Name: value" line starts a new one; a sentence ends at . ! ? before a capital letter
function sentences(text) {
  const units = [];
  let cur = '';
  const flush = () => { if (cur.trim()) units.push(cur.trim()); cur = ''; };
  for (const line of String(text || '').replace(/\r/g, '').split('\n')) {
    if (!line.trim()) { flush(); continue; }
    if (isHeading(line)) { flush(); continue; }          // a heading is not part of the sentence after it
    // a "Name: value" line starts a new unit only after a finished sentence or another such line:
    // inside a sentence wrapped across lines ("... exactly one final\nmessage: delivered or ...")
    // the next line merely continues it
    const nameLine = NAME_LINE.test(line) && (!cur || /[.!?:;]\s*$/.test(cur) || NAME_LINE.test(cur));
    if (LIST_LINE.test(line) || nameLine || /[.!?:]\s*$/.test(cur)) flush();
    cur += `${cur ? ' ' : ''}${line.trim()}`;
  }
  flush();
  return units.flatMap((u) => u.split(/(?<=[.!?])\s+(?=["“(]?[A-Z0-9])/))
    .map((s) => clean(s.replace(/\s+/g, ' ').trim())).filter(Boolean);
}

// a sentence without the list marker in front of it and, when it is written as a quotation with
// its source after it (- "The customer must get a final answer." (the return policy)), without
// the quotation marks and the source: the host quotes the sentence itself, not the markup
const QUOTED = /^["“](.+?)["”]\s*(?:\((?:[^()]|\([^()]*\))*\))?\s*[.;,]?$/;
function clean(sentence) {
  const s = sentence.replace(/^([-*•]|\d+[.)])\s+/, '').trim();
  const m = QUOTED.exec(s);
  return m ? m[1].trim() : s;
}

// a sentence with several rule-like clauses, split into those clauses: it splits at ";" and at
// a comma before and / but / no / never / whose / while; a part without a rule word (or a very
// short one) stays with the part before it
function clauses(sentence) {
  const pieces = sentence.split(/(;\s+|,\s+(?=(?:and|but|no|never|whose|while)\s))/i);   // text, separator, text, ...
  const out = [pieces[0]];
  for (let i = 1; i < pieces.length; i += 2) {
    const part = pieces[i + 1].replace(/^(and|but)\s+/i, '');
    const prev = out[out.length - 1];
    if (!isRuleLike(part) || !isRuleLike(prev) || part.split(/\s+/).length < 4) out[out.length - 1] = prev + pieces[i] + pieces[i + 1];
    else out.push(part);
  }
  return out.map((c) => c.trim());
}

// the rule-like sentences of an intent text (header lines ending with ":" are left out), each
// with the whole sentence it comes from: [{ text, sentence }]
function extractWithSentence(text) {
  return sentences(text).filter((s) => !/:\s*$/.test(s) && isRuleLike(s))
    .flatMap((s) => clauses(s).filter(isRuleLike).map((c) => ({ text: c, sentence: s })));
}
const extract = (text) => extractWithSentence(text).map((c) => c.text);

// negation, modal and order words: a quote must keep the ones of its sentence and add none from
// elsewhere. Words of one group count as the same word ("must never" = "must not").
const KEEP = new Map(Object.entries({
  not: 'not', no: 'not', never: 'not', none: 'not', nor: 'not', neither: 'not', nothing: 'not', nobody: 'not',
  must: 'must', shall: 'must', need: 'must', needs: 'must', needed: 'must', required: 'must', require: 'must',
  requires: 'must', mandatory: 'must', should: 'should', may: 'may', can: 'may', could: 'may', might: 'may',
  allowed: 'may', permitted: 'may', optional: 'may', forbidden: 'forbidden', prohibited: 'forbidden',
  only: 'only', solely: 'only', always: 'always', without: 'without', unless: 'unless', except: 'unless',
  before: 'before', prior: 'before', after: 'after', until: 'until', least: 'least', most: 'most', within: 'within',
}));
// how often each group occurs (a second "not" added to "must never" says something else)
function keepWords(text) {
  const out = new Map();
  for (const w of String(text || '').toLowerCase().replace(/n[’']t\b/g, ' not').replace(/\bcannot\b/g, 'can not').split(/[^a-z]+/)) {
    if (KEEP.has(w)) out.set(KEEP.get(w), (out.get(KEEP.get(w)) || 0) + 1);
  }
  return out;
}
// a has each group at most as often as b
const subset = (a, b) => [...a].every(([w, n]) => (b.get(w) || 0) >= n);

// when an entry counts for a sentence: it has at least 85% of the sentence's words, keeps its
// negation / modal / order words, and at least 75% of the entry's words are from the sentence
// (or the whole sentence the clause comes from)
const COVER = 0.85;
const OWN = 0.75;
function shared(a, b) { let n = 0; for (const w of a) if (b.has(w)) n++; return n; }

// the entries of a workflow that can account for a sentence, and the format problems
function entriesOf(workflow) {
  const entries = [];
  const problems = [];
  for (const r of Array.isArray(workflow && workflow.rules) ? workflow.rules : []) {
    if (r && typeof r === 'object' && r.rule) entries.push({ text: clean(String(r.rule)), kind: 'rules' });
  }
  const nr = workflow && workflow.not_rules;
  if (nr !== undefined && !Array.isArray(nr)) problems.push('"not_rules" must be a list of {"text": ..., "reason": ...}');
  (Array.isArray(nr) ? nr : []).forEach((e, i) => {
    if (!e || typeof e !== 'object' || !String(e.text || '').trim()) {
      problems.push(`not_rules ${i + 1}: give "text" (the sentence of the intent) and "reason"`);
    } else if (!String(e.reason || '').trim()) {
      problems.push(`not_rules ${i + 1} ("${String(e.text).slice(0, 80)}"): give "reason": why it is not a message-order rule`);
    } else entries.push({ text: clean(String(e.text)), kind: 'not_rules' });
  });
  return { entries, problems };
}

// how well one entry quotes a clause of a sentence: null when it does not count, else the
// share of the entry's words that are from the sentence
function quotes(clause, sentence, entry) {
  const cw = words(clause); const sw = words(sentence); const ew = words(entry);
  if (!ew.size) return null;
  if (cw.size && shared(cw, ew) / cw.size < COVER) return null;
  if (!subset(keepWords(clause), keepWords(entry)) || !subset(keepWords(entry), keepWords(sentence))) return null;
  const own = shared(ew, sw) / ew.size;
  return own >= OWN ? own : null;
}

// is a sentence accounted for by the entries? (sentence: the whole sentence a clause comes from)
function accounted(clause, entries, sentence = clause) {
  if (!words(clause).size) return true;
  return entries.some((e) => quotes(clause, sentence, e.text) !== null);
}

// check a workflow against the intent: { sentences, missing, problems } (problems: the texts
// to show the host; empty when every rule-like sentence is accounted for)
function check(intentText, workflow) {
  const items = extractWithSentence(intentText);
  const found = items.map((c) => c.text);
  const { entries, problems } = entriesOf(workflow);
  // an entry counts for the clauses of one sentence only: the one it quotes best; between two that it quotes
  // equally well (two sentences with the same words, "a finance approver" and "the finance approver"), the one it
  // quotes letter for letter
  const exact = (a, b) => String(a).toLowerCase().replace(/\s+/g, ' ').trim() === String(b).toLowerCase().replace(/\s+/g, ' ').trim();
  const owner = entries.map((e) => {
    let best = null;
    for (const c of items) {
      const q = quotes(c.text, c.sentence, e.text);
      const own = q === null ? null : q + (exact(e.text, c.text) || exact(e.text, c.sentence) ? 1 : 0);
      if (own !== null && (!best || own > best.own)) best = { own, sentence: c.sentence };
    }
    return best && best.sentence;
  });
  const missing = items.filter((c) => words(c.text).size &&
    !entries.some((e, i) => owner[i] === c.sentence && quotes(c.text, c.sentence, e.text) !== null)).map((c) => c.text);
  if (missing.length) {
    problems.push(`${missing.length} rule-like sentence(s) of the intent are not accounted for. Put each one ` +
      'in "rules" when it says which messages must happen or in what order: quote it in "rule" and name the ' +
      'message(s) that carry it out in "enforced_by" (with "after"/"before" for an order). Otherwise list it in ' +
      '"not_rules": [{"text": "<the sentence>", "reason": "<why it is not a message-order rule, for example a ' +
      'content rule the role\'s brief carries>"}]. Quote the sentence word for word:',
    ...missing.map((s, i) => `    ${i + 1}. "${s}"`));
  }
  // a sentence that says the process ends, or that nothing may follow, is a rule the compiler can check ("ends"): it
  // is refused as a non-rule, since a branch that falls through into the other outcome's steps would go unseen
  for (const e of entries) {
    if (e.kind === 'not_rules' && ENDS.test(e.text)) {
      problems.push(`not_rules: "${e.text.slice(0, 120)}" says the process ends there, or that nothing may follow: write it in "rules" ` +
        'with "ends": true and the message after which nothing more is sent in "enforced_by" ("ends": ["Label"] when only some of ' +
        'them end it); the compiler then refuses a path that goes on after it');
    }
  }
  return { sentences: found, missing, problems };
}
const ENDS = /\bprocess ends\b|\bends without\b|\bnothing (?:more )?may\b|\bno\b[^.;]{0,60}\bmay (?:follow|be (?:shipped|charged|issued|paid))\b|\bmust not follow\b/i;

// The intent a stored workflow was made for (kept with it): its numbers and its rule-like
// sentences. Two intents with the same task, roles and rule sentences can still differ in a
// limit ("threshold: 10000 USD" against "USD 20,000"), and a workflow made for an intent with
// more rules enforces rules this intent does not have; neither may be reused.
// the numbers of a text, thousands separators dropped ("USD 20,000" -> "20000"), sorted
function values(text) {
  return [...new Set((String(text || '').match(/\d[\d,]*(?:\.\d+)?/g) || [])
    .map((n) => n.replace(/,/g, '')).filter(Boolean))].sort();
}
const madeFor = (intentText) => ({ values: values(intentText), rules: extractWithSentence(intentText) });

// why a stored workflow does not fit this intent, beyond check(): [] when it fits. made: the
// intent it was made for (madeFor), or null for one stored without it; then every number of
// this intent must at least occur in the workflow JSON
function mismatch(intentText, made, workflow) {
  const now = values(intentText);
  const out = [];
  if (made && Array.isArray(made.values)) {
    if (made.values.join(' ') !== now.join(' ')) {
      out.push(`it was made for an intent with the number(s) ${made.values.join(', ') || '(none)'}; ` +
        `this intent has ${now.join(', ') || '(none)'}`);
    }
  } else {
    const text = JSON.stringify(workflow || {}).replace(/(\d),(?=\d{3}(?!\d))/g, '$1');
    const absent = now.filter((v) => !new RegExp(`(^|[^0-9.])${v.replace('.', '\\.')}(?![0-9]|\\.[0-9])`).test(text));
    if (absent.length) out.push(`this intent's number(s) ${absent.join(', ')} are not in it`);
  }
  if (made && Array.isArray(made.rules)) {
    const here = extract(intentText);
    for (const r of made.rules) {
      if (words(r.text).size && !here.some((e) => quotes(r.text, r.sentence, e) !== null)) {
        out.push(`it was made for an intent with a rule this intent does not have: "${r.text}"`);
      }
    }
  }
  return out;
}

module.exports = { extract, sentences, clauses, words, accounted, check, values, madeFor, mismatch };
