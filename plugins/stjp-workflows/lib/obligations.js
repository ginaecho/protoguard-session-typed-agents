'use strict';
// What the intent requires of a stop, read from the workflow by code (no LLM). Used by the compiler's stop check
// (compile option stopChecks, on in `stjp plan` / `stjp run`) and by the extension check (lib/extend.js).
//
// An honest stop ("not decided", "not yet") is exempt from the intent's goals, never from what the intent requires on
// every ending of the process. A rule is such an every-ending rule when
//   - it says so: "every_ending": true (and "every_ending": false says it is not), or
//   - its text says so: "always", "in every case", "in all cases", "whatever", "every ending", "even if", "never be
//     left", "must not leave", "must not be left", or
//   - it cites a label written only inside "not decided" / "not yet" steps (the author wrote what a stop must do).
// A label written only inside those steps is a compensation when an every-ending rule cites it: business behaviour the
// intent sanctions on a stop path only (release the reservation, return the passport). Any other label written only
// there is not sanctioned (the conservativity check refuses it as new behaviour).
// A rule about telling the final recipient (its words say told / informed / notified / reply / answer, and every label
// it cites goes to that recipient) is also met on a stop by the interim result to that recipient (markOk). A rule about
// handing something over ("returns the passport") is not: the interim result does not return a passport.
// A label an every-ending rule cites may be sent after a stop (a compensation), whether or not the main steps have it.
// So may a label the author wrote into a "not decided" / "not yet" list that any rule cites, also when a main branch
// sends it too (refund_authorization: "if the amount is missing, Intake must tell the Customer that the refund remains
// open" is RefundOpen both on the branch where the amounts differ and on the stop where one is missing): the rule
// sanctions it on that stop. It is allowed after a stop, not required on every stop (that takes an every-ending rule).
const { kindOf, pascal, resultOf } = require('./compile');

const lab = (l) => (/^[A-Za-z][A-Za-z0-9_]*$/.test(String(l || '')) ? String(l) : pascal(l));
const EVERY_ENDING = /\b(always|in every case|in all cases|whatever (?:happens|the outcome|the result)|every ending|even if|never be left|must not leave|must not be left|in any case|no matter)\b/i;

const TELLS = /\b(told|tell|tells|inform\w*|notif\w*|repl\w*|answer\w*|hears?|learns?|kept up to date|receives? (?:\w+ ){0,3}(?:decision|answer|message|result|reply|notice|outcome|verdict)s?)\b/i;
const citesOf = (r) => (Array.isArray(r.enforced_by) ? r.enforced_by : [r.enforced_by]).filter(Boolean).map(lab);

function obligations(workflow) {
  const main = new Set(); const honestOnly = new Set(); const inHonestLists = new Set(); const receivers = new Map();
  (function walk(steps, inHonest) {
    for (const s of Array.isArray(steps) ? steps : []) {
      const k = kindOf(s);
      if (k === 'message') {
        const l = lab(s.message.label);
        (inHonest ? honestOnly : main).add(l);
        if (inHonest) inHonestLists.add(l);
        if (!receivers.has(l)) receivers.set(l, new Set());
        receivers.get(l).add(s.message.to);
        walk(s.message.not_yet, true);
      }
      if (k === 'loop') walk(s.loop.steps, inHonest);
      if (k === 'decision') { (s.decision.branches || []).forEach((b) => walk(b.steps, inHonest)); walk(s.decision.not_decided, true); }
    }
  })(workflow.steps, false);
  for (const l of main) honestOnly.delete(l);
  const result = resultOf(workflow);
  const rules = Array.isArray(workflow.rules) ? workflow.rules : [];
  const onStop = [];
  rules.forEach((r, index) => {
    if (!r || typeof r !== 'object') return;
    const labels = citesOf(r);
    if (!labels.length || r.before || r.after) return;   // an order rule is about order, not about every ending
    const stated = r.every_ending === true || (r.every_ending !== false && EVERY_ENDING.test(String(r.rule || '')));
    const written = labels.some((l) => honestOnly.has(l));
    if (r.every_ending === false || (!stated && !written)) return;   // said not to hold on every stop: only where it is written
    const markOk = Boolean(result) && TELLS.test(String(r.rule || '')) && labels.every((l) => [...(receivers.get(l) || [])].every((to) => to === result.to));
    onStop.push({ index, rule: String(r.rule || ''), labels, markOk, why: written ? 'written' : 'stated' });
  });
  const sanctioned = rules.filter((r) => r && typeof r === 'object').flatMap(citesOf).filter((l) => inHonestLists.has(l));
  const compensations = [...new Set([...onStop.flatMap((r) => r.labels), ...sanctioned])];
  // the intent's protocol: no honest steps, and no rule that cites a label only they have
  const base = JSON.parse(JSON.stringify(workflow));
  base.rules = rules.filter((r) => !(r && citesOf(r).some((l) => honestOnly.has(l))));
  (function strip(steps) {
    for (const s of Array.isArray(steps) ? steps : []) {
      if (s.message) { delete s.message.can_fail; delete s.message.not_yet; }
      if (s.loop) strip(s.loop.steps);
      if (s.decision) { delete s.decision.not_decided; delete s.decision.recheck; (s.decision.branches || []).forEach((b) => strip(b.steps)); }
    }
  })(base.steps);
  return { base, onStop, compensations, unsanctioned: [...honestOnly].filter((l) => !compensations.includes(l)), final: result && result.to,
    honestOnly: [...honestOnly] };
}

module.exports = { EVERY_ENDING, obligations };
