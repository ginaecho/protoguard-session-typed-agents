'use strict';
// Repair by informing: a draft that does not project because some role cannot tell the branches
// of a choice apart gets branch notices, exactly as the ProtoGuard compiler adds them to a
// workflow (step 4 of lib/compile.js in protoguard-core): at a choice decided by R, every role Q
// whose part differs between branches and does not merge gets a notice from R first in each
// branch, with a label that names the branch. A branch in which R does not send first also gets
// a notice from R, to the role that acts first there. Choices are fixed innermost first.
// The repaired protocol has the draft's runs plus the notices (checked: erasing the notices
// gives back exactly the draft's runs). Lightening (lib/lighten.js) then removes every notice it
// can by cutting the protocol into sessions.
const { toTail, rolesIn, clone, stmts, msgs } = require('./gtype');
const project = require('./project');
const sem = require('./semantics');

// nuscr: decide as the ProtoGuard checker does (project.check's nuscr mode): a session it accepts gets no notice, and
// a choice gets one only where nuScr's projection (an unguarded `continue` is end) cannot merge the branches
function repair(modIn, { maxRounds = 50, directed = true, disjoint = false, nuscr = false } = {}) {
  const mod = clone(modIn);
  const added = new Set(); const usedLabels = new Set();
  // every choice gets an id before the tail form copies it: the copies of one choice share their
  // notice labels (as the ProtoGuard compiler's copies of one decision do), so they still merge
  let cid = 0;
  const mark = (block) => block.forEach((s) => { if (s.t === 'choice') { s.cid = s.cid || `c${++cid}`; s.branches.forEach(mark); } if (s.t === 'rec') mark(s.body); });
  for (const n of mod.order) mark(mod.protocols[n].body);
  for (const n of mod.order) mod.protocols[n].body = toTail(project.inlineDo(mod, mod.protocols[n].body));
  for (const n of [...mod.order]) if (mod.protocols[n].aux) { delete mod.protocols[n]; mod.order = mod.order.filter((x) => x !== n); }
  for (const n of mod.order) for (const m of msgs(mod.protocols[n].body)) usedLabels.add(m.label);
  const tagsById = new Map();
  const tagFor = (id, base) => {
    if (!tagsById.has(id)) { let s = base; let k = 2; while (usedLabels.has(s)) s = `${base}${k++}`; usedLabels.add(s); tagsById.set(id, s); }
    return tagsById.get(id);
  };
  const notice = (from, to, label) => ({ t: 'msg', label, payload: '', from, to, notice: true });
  for (const name of mod.order) {
    const roles = rolesIn(mod.protocols[name].body);
    // ung (nuscr): per role, the loops entered since its last message (their `continue` is end for it)
    const fix = (block, recs = {}, ung = {}) => {
      for (const s of block) {
        if (nuscr && s.t === 'msg') ung = { ...ung, [s.from]: new Set(), [s.to]: new Set() };
        if (s.t === 'rec') fix(s.body, { ...recs, [s.name]: s.body }, nuscr ? Object.fromEntries(roles.map((Q) => [Q, new Set([...(ung[Q] || []), s.name])])) : ung);
        if (s.t !== 'choice') continue;
        s.branches.forEach((b) => fix(b, recs, ung));
        const R = s.at;
        const tags = s.branches.map((b, k) => tagFor(`${s.cid}|${k}`, `${R}Chose${(b.find((x) => x.t === 'msg') || {}).label || `Branch${k + 1}`}`));
        let tagsUsed = false;
        // the chooser sends first in every branch
        s.branches.forEach((b, k) => {
          const p = safeProj(b, R);
          if (!p || p.k !== 'sel') {
            const to = firstOther(b, R) || roles.find((Q) => Q !== R && project.involved(s.branches.flat(), Q)) || roles.find((Q) => Q !== R);
            if (to) { b.unshift(notice(R, to, tags[k])); tagsUsed = true; }
          }
        });
        // every other role can tell the branches apart (or does the same in all of them)
        for (const Q of roles) {
          if (Q === R) continue;
          let ok = true;
          try {
            const ps = s.branches.map((b) => project.proj(b, Q, new Set(), 0, { enabling: false, recs, ...(nuscr ? { unguarded: ung[Q] || new Set() } : {}) }));
            if (ps.some((p) => project.sendsFirst(p, Q, recs, new Set()))) ok = false;   // role enabling (Scribble), loops unfolded
            else {
              if (disjoint && project.overlap(ps, Q, recs, new Set())) ok = false;   // disjoint first labels (Scribble -oldwf), loops unfolded
              if (ok) ps.reduce((a, b) => project_merge(a, b, Q));
            }
          } catch (e) { ok = false; }
          if (ok) continue;
          s.branches.forEach((b, k) => {
            if (b[0] && b[0].t === 'msg' && b[0].from === R && b[0].to === Q && b[0].notice) return;
            b.unshift(notice(R, Q, tags[k]));
          });
          tagsUsed = true;
        }
        // the chooser's first sends must differ between branches
        const keys = s.branches.map((b) => { const p = safeProj(b, R); return p && p.k === 'sel' ? Object.keys(p.br) : []; });
        const seen = new Set(); let clash = false;
        for (const ks of keys) for (const k of ks) { if (seen.has(k)) clash = true; seen.add(k); }
        if (clash) {
          const to = s.branches.map((b) => firstOther(b, R)).find(Boolean) || roles.find((Q) => Q !== R);
          s.branches.forEach((b, k) => b.unshift(notice(R, to, tags[k])));
          tagsUsed = true;
        }
        // nuScr's directed choice: the chooser's first messages all go to one role, with different labels
        if (directed) {
          const firsts = s.branches.map((b) => b.find((x) => x.t !== 'note'));
          if (firsts.every((f) => f && f.t === 'msg' && f.from === R)) {
            const tos = firsts.map((f) => f.to);
            const labelsDiffer = new Set(firsts.map((f) => f.label)).size === firsts.length;
            if (new Set(tos).size > 1 || !labelsDiffer) {
              const count = (x) => tos.filter((y) => y === x).length;
              const target = [...new Set(tos)].sort((a, b) => count(b) - count(a))[0];
              s.branches.forEach((b, k) => {
                const f = b.find((x) => x.t !== 'note');
                if (f.to === target && labelsDiffer && f.notice) return;
                if (f.to === target && labelsDiffer) return;
                b.unshift(notice(R, target, tags[k]));
              });
              tagsUsed = true;
            }
          }
        }
        if (tagsUsed) for (const t of tags) added.add(t);
      }
    };
    for (let r = 0; r < maxRounds; r++) {
      if (project.check(mod, { directed, disjoint, nuscr, only: [name] }).ok) break;   // checked first: an accepted session is left as it is
      const before = JSON.stringify(mod.protocols[name].body);
      fix(mod.protocols[name].body);
      if (JSON.stringify(mod.protocols[name].body) === before) break;
    }
  }
  const check = project.check(mod, { directed, disjoint, nuscr });
  const isAdded = (m) => added.has(m.label) && m.notice;
  const d = sem.difference(sem.automaton(modIn, modIn.order.find((n) => !modIn.protocols[n].aux)), sem.automaton(mod, mod.order[0], { erase: isAdded }));
  if (d) throw new Error(`repair changed the runs: ${d.trace.join(' ')}`);
  return { mod, ok: check.ok, errors: check.errors, added: [...added], isAdded };
}
const safeProj = (b, Q) => { try { return project.proj(b, Q); } catch (e) { return null; } };
// the merge project.js uses at a choice (structural identity by interned ids)
const project_merge = (a, b, Q) => project.merge(a, b, Q);
function firstOther(block, R) {
  for (const s of block) {
    if (s.t === 'msg') return s.from !== R ? s.from : s.to;
    if (s.t === 'choice') return s.at !== R ? s.at : null;
    if (s.t === 'rec') return firstOther(s.body, R);
  }
  return null;
}
module.exports = { repair };
void stmts;
