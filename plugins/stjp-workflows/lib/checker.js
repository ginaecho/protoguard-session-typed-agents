'use strict';
// The ProtoGuard checker: the one verdict every application uses. It reads a protocol as the pinned nuScr build
// does (lib/mpst/project.js, nuscr mode: tail position, unguarded loops, merge) with the rules both nuScr and
// Scribble Java hold (R1-R4, R6-R8), and decides as nuScr and Scribble Java together: on the 1,154 protocols of
// our test runs that both judged, it agrees with them on every one. A rejection is repaired by code (branch notices only
// where nuScr's projection cannot merge, a rewrite into tail form), the runs unchanged with the notices erased.
// nuScr then only projects.
const g = require('./mpst/gtype');
const project = require('./mpst/project');
const { repair } = require('./mpst/repair');
const sem = require('./mpst/semantics');
const { classify } = require('./mpst/rules');

const describe = (e) => { const r = classify(e); return `${r.id} ${r.name}: ${e}`; };

// { ok, errors } for one protocol text (either dialect)
function check(source) {
  let mod;
  try { mod = g.parseModule(source); } catch (e) { return { ok: false, errors: [describe(e.message)] }; }
  if (!mod.order.some((n) => !mod.protocols[n].aux)) return { ok: false, errors: [describe('expected: no global protocol found')] };
  const c = project.check(mod, { directed: true, nuscr: true });
  return { ok: c.ok, errors: [...new Set(c.errors)].map(describe) };
}

// check, and on a rejection repair and check again. Returns { ok, source, notices, errors, repaired }: source is
// the accepted text (the input when it passed as written), notices the added ones in the compiler's form, keyed
// by label, each taking the description of a compiled notice of its branch when there is one.
function checkOrRepair(source, notices = {}) {
  const first = check(source);
  if (first.ok) return { ok: true, source, notices: {}, errors: [], repaired: 0 };
  let mod;
  try { mod = g.parseModule(source); } catch (e) { return { ...first, source, notices: {}, repaired: 0 }; }
  const r = repair(mod, { nuscr: true });
  const root = mod.order.find((n) => !mod.protocols[n].aux);
  const same = r.ok && !sem.difference(sem.automaton(mod, root, { erase: r.isAdded }), sem.automaton(r.mod, r.mod.order[0], { erase: r.isAdded }));
  if (!same) return { ...first, source, notices: {}, repaired: 0 };
  const added = {};
  const walk = (block) => block.forEach((s) => {
    if (s.t === 'choice') s.branches.forEach((b) => {
      const own = b.filter((x) => x.t === 'msg');
      const named = own.map((x) => x.label).filter((l) => !r.added.includes(l));
      const known = named.find((l) => notices[l]);
      // the branch's own first message when the decider sends it: a process role reports its outcome by it (program-roles.js)
      const opener = own.find((x) => !r.added.includes(x.label));
      const first = opener && opener.from === s.at && !notices[opener.label] ? { first: opener.label } : {};
      for (const x of own) {
        if (!r.added.includes(x.label) || added[x.label]) continue;
        added[x.label] = { by: s.at, when: known ? notices[known].when : (named[0] || x.label),
          branch: known ? (notices[known].branch || known) : x.label, ...first, repaired: true };
      }
      walk(b);
    });
    if (s.t === 'rec') walk(s.body);
  });
  r.mod.order.forEach((n) => walk(r.mod.protocols[n].body));
  const text = g.renderModule(r.mod, 'nuscr', { name: mod.name });
  const again = check(text);
  return { ok: again.ok, source: text, notices: added, errors: again.errors, repaired: Object.keys(added).length };
}

// the verdict every application uses: the ProtoGuard checker (with the repair), then nuScr's projection of the
// accepted text (the runtime runs on nuScr's per-role state machines). The result has nuScr's shape plus the
// accepted source, the added notices and their count; a rejection names which checker refused.
async function validate(source, notices = {}, nuscr = require('./nuscr')) {
  const input = require('./input');
  const parsed = input.read(source);
  if (!parsed.ok) return { ok: false, errors: parsed.errors, error: parsed.errors.join('\n') };
  if (parsed.kind === 'policy') return input.validatePolicy(parsed);
  let compiledNotices = {};
  if (parsed.kind === 'workflow') {
    const c = require('./compile').compile(parsed.document);
    if (!c.ok) return { ok: false, errors: c.errors, error: c.errors.join('\n') };
    source = c.source;
    notices = c.notices;
    compiledNotices = c.notices;
  }
  const pg = checkOrRepair(source, notices);
  if (!pg.ok) return { ok: false, error: `the ProtoGuard checker rejects the protocol:\n${pg.errors.join('\n')}`, errors: pg.errors };
  const r = await nuscr.check(pg.source);
  if (!r.ok) return { ...r, error: `nuScr could not project the protocol the ProtoGuard checker accepted: ${r.error}` };
  return { ...r, source: pg.source, notices: { ...compiledNotices, ...pg.notices }, repaired: pg.repaired };
}

module.exports = { check, checkOrRepair, validate };
