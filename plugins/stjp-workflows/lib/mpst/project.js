'use strict';
// Projection of a tail-form global type onto one role, with full merge (as nuScr does), and the
// checks a light module needs on top of Scribble:
//   - every session projects onto every role that takes part in it (Scribble checks this too);
//   - the role that opens a called session knows it is on that path: its own projection must
//     tell the call apart from the other branches (a call projects to `call P` for that role and
//     to the end of the session for everyone else);
//   - a call is the last statement of its block and no session calls itself, directly or not.
const { toTail, rolesIn, stmts } = require('./gtype');

class ProjectionError extends Error {}

// replace each `do P(args)` by P's body with the roles renamed (Scribble's own reading of `do`)
function inlineDo(mod, block, subst = {}, stack = []) {
  const S = (r) => subst[r] || r;
  const out = [];
  for (const s of block) {
    if (s.t === 'do') {
      const P = mod.protocols[s.proto];
      if (!P) throw new ProjectionError(`unknown protocol ${s.proto}`);
      if (stack.includes(s.proto)) throw new ProjectionError(`recursive do ${s.proto} is not supported`);
      const sub = {}; P.roles.forEach((r, k) => { sub[r] = S(s.args[k] || r); });
      out.push(...inlineDo(mod, P.body, sub, [...stack, s.proto]));
    } else if (s.t === 'msg') out.push({ ...s, from: S(s.from), to: S(s.to) });
    else if (s.t === 'choice') out.push({ ...s, at: S(s.at), branches: s.branches.map((b) => inlineDo(mod, b, subst, stack)) });
    else if (s.t === 'rec') out.push({ ...s, body: inlineDo(mod, s.body, subst, stack) });
    else if (s.t === 'call') out.push({ ...s, at: S(s.at), args: s.args.map(S) });
    else out.push(s);
  }
  return out;
}

const involved = (block, Q) => [...stmts(block)].some((s) => (s.t === 'msg' && (s.from === Q || s.to === Q)) ||
  (s.t === 'choice' && s.at === Q) || (s.t === 'call' && s.at === Q));

// structural identity of local types by interning: each node gets an integer id built from its
// children's ids, once (cached per object), so two local types are compared in constant time. (The
// sorted-JSON comparison it replaces was recomputed at every level and made projection quadratic.)
const ID = Symbol('canonId'); const table = new Map();   // the id sits on the node (a WeakMap set was the hot spot)
function canonId(t) {
  if (!t || typeof t !== 'object') return String(t);
  let v = t[ID]; if (v !== undefined) return v;
  let key;
  if (t.k === 'sel' || t.k === 'bra') key = `${t.k}|${t.from || ''}|${Object.keys(t.br).sort().map((l) => `${l}=${canonId(t.br[l])}`).join(',')}`;
  else if (t.k === 'rec') key = `rec|${t.name}|${canonId(t.body)}`;
  else key = `${t.k}|${t.name || ''}|${t.proto || ''}`;
  v = table.get(key); if (v === undefined) { v = table.size; table.set(key, v); }
  t[ID] = v; return v;
}
// full merge of all branches at once: equal ones collapse; receives from one sender merge label by
// label (merging two at a time re-fingerprinted every intermediate result: quadratic in the branches)
function mergeAll(ps, Q) {
  const distinct = [...new Map(ps.map((p) => [canonId(p), p])).values()];
  if (distinct.length === 1) return distinct[0];
  if (distinct.every((p) => p.k === 'bra' && p.from === distinct[0].from)) {
    const groups = new Map();
    for (const p of distinct) for (const [l, t] of Object.entries(p.br)) { if (!groups.has(l)) groups.set(l, []); groups.get(l).push(t); }
    return { k: 'bra', from: distinct[0].from, br: Object.fromEntries([...groups].map(([l, ts]) => [l, mergeAll(ts, Q)])) };
  }
  const [a, b] = distinct;
  throw new ProjectionError(`${Q} cannot tell the branches apart: ${show(a)} vs ${show(b)}`);
}
const merge = (a, b, Q) => mergeAll([a, b], Q);

// the labels that first reach Q in a local type; a `continue` is unfolded through the loop it goes
// back to (Scribble's syntactic check unfolds it too); recs: loop name -> the loop's global body
function firstLabels(p, Q, recs, dead, seen = new Set()) {
  if (!p) return [];
  if (p.k === 'bra') return Object.keys(p.br);
  if (p.k === 'rec') return firstLabels(p.body, Q, recs, dead, seen);
  if (p.k === 'var') {
    if (seen.has(p.name) || !recs || !recs[p.name]) return [];
    seen.add(p.name);
    let body; try { body = proj(recs[p.name], Q, dead, 0, { enabling: false, recs }); } catch (e) { return []; }
    return firstLabels(body, Q, recs, dead, seen);
  }
  return [];
}
// does Q send before it receives? a `continue` is unfolded (Scribble: the next round's chooser must
// have been told the branch it comes back from)
function sendsFirst(p, Q, recs, dead, seen = new Set()) {
  if (!p) return false;
  if (p.k === 'sel') return true;
  if (p.k === 'rec') return sendsFirst(p.body, Q, recs, dead, seen);
  if (p.k === 'var' && recs && recs[p.name] && !seen.has(p.name)) {
    seen.add(p.name);
    let body; try { body = proj(recs[p.name], Q, dead, 0, { enabling: false, recs }); } catch (e) { return false; }
    return sendsFirst(body, Q, recs, dead, seen);
  }
  return false;
}
// do two branches of a choice reach Q first with the same label? (Scribble -oldwf: non-disjoint enabling)
function overlap(ps, Q, recs, dead) {
  const seen = new Map();
  for (let k = 0; k < ps.length; k++) for (const l of firstLabels(ps[k], Q, recs, dead)) { if (seen.has(l) && seen.get(l) !== k) return l; seen.set(l, k); }
  return null;
}

function needsNormalising(block) {
  for (let i = 0; i < block.length; i++) {
    const s = block[i];
    if (s.t === 'do') return true;
    if ((s.t === 'choice' || s.t === 'rec' || s.t === 'continue' || s.t === 'stop' || s.t === 'call') && block.slice(i + 1).some((x) => x.t !== 'note')) return true;
    if (s.t === 'choice' && s.branches.some(needsNormalising)) return true;
    if (s.t === 'rec' && needsNormalising(s.body)) return true;
  }
  return false;
}
// does a local type contain an action (a send, a receive, a call)?
function acts(t) {
  if (!t) return false;
  if (t.k === 'sel' || t.k === 'bra' || t.k === 'call') return true;
  if (t.k === 'rec') return acts(t.body);
  return false;
}
// opts.memo (a WeakMap): cache projections per block; only for callers that never change a block in
// place (lightening's fast mode shares unchanged blocks between candidates, so most lookups hit)
function proj(block, Q, dead = new Set(), i = 0, opts = { enabling: true }) {
  if (!opts.memo) return proj0(block, Q, dead, i, opts);
  let m = opts.memo.get(block); if (!m) { m = new Map(); opts.memo.set(block, m); }
  const key = `${i}|${Q}|${[...dead].sort().join(',')}|${opts.enabling ? 1 : 0}${opts.disjoint ? 1 : 0}|${opts.unguarded ? [...opts.unguarded].sort().join(',') : '-'}|${opts.recs ? Object.keys(opts.recs).sort().join(',') : ''}`;
  if (m.has(key)) return m.get(key);
  const r = proj0(block, Q, dead, i, opts); m.set(key, r); return r;
}
function proj0(block, Q, dead = new Set(), i = 0, opts = { enabling: true }) {
  if (i >= block.length) return { k: 'end' };
  const s = block[i];
  const rest = () => proj(block, Q, dead, i + 1, opts);
  switch (s.t) {
    case 'note': return rest();
    case 'stop': return { k: 'end' };
    case 'msg': {
      // nuScr: an action of Q guards every loop entered so far (opts.unguarded is only kept in the checker's mode)
      const acted = () => (opts.unguarded ? proj(block, Q, dead, i + 1, { ...opts, unguarded: new Set() }) : rest());
      if (s.from === Q) return { k: 'sel', br: { [`${s.to}!${s.label}`]: acted() } };
      if (s.to === Q) return { k: 'bra', from: s.from, br: { [s.label]: acted() } };
      return rest();
    }
    // nuScr: a `continue` reached before Q acted in its loop (an unguarded variable) projects to end for Q
    case 'continue': return dead.has(s.name) || (opts.unguarded && opts.unguarded.has(s.name)) ? { k: 'end' } : { k: 'var', name: s.name };
    case 'call':
      if (i !== block.length - 1) throw new ProjectionError(`call ${s.proto} is not the last statement of its block`);
      return s.at === Q ? { k: 'call', proto: s.proto } : { k: 'end' };
    case 'rec': {
      if (i !== block.length - 1) throw new ProjectionError('a loop must be in tail position (use toTail)');
      // is Q in the loop? project the body and look for an action of Q (walking the global body for
      // every role at every loop was quadratic)
      const inner = { ...opts, recs: { ...(opts.recs || {}), [s.name]: s.body }, ...(opts.unguarded ? { unguarded: new Set([...opts.unguarded, s.name]) } : {}) };
      const body = proj(s.body, Q, dead, 0, inner);
      if (!acts(body)) return proj(s.body, Q, new Set([...dead, s.name]), 0, opts);
      if (opts.unguarded && body.k === 'var') return { k: 'end' };   // nuScr: a loop that is only its variable is end
      return { k: 'rec', name: s.name, body };
    }
    case 'choice': {
      if (i !== block.length - 1) throw new ProjectionError('a choice must be in tail position (use toTail)');
      const ps = s.branches.map((b) => proj(b, Q, dead, 0, opts));
      if (s.at === Q) {
        const br = {};
        for (const p of ps) {
          if (p.k !== 'sel') throw new ProjectionError(`the chooser ${Q} does not send first in every branch`);
          for (const [key, t] of Object.entries(p.br)) {
            if (key in br) throw new ProjectionError(`the chooser ${Q} sends ${key} first in two branches`);
            br[key] = t;
          }
        }
        return { k: 'sel', br };
      }
      // Scribble's role enabling: inside a choice, a role other than the chooser first receives
      // before it sends (otherwise it would act without knowing that the choice was made)
      if (opts.enabling && ps.some((p) => sendsFirst(p, Q, opts.recs, dead))) throw new ProjectionError(`${Q} sends inside the choice of ${s.at} before it is told the branch (role not enabled)`);
      // Scribble's syntactic rule (-oldwf): the labels that first reach a role in different branches
      // are disjoint (nuScr's merge allows a shared label when what follows merges)
      if (opts.disjoint) {
        const l = overlap(ps, Q, opts.recs, dead);
        if (l) throw new ProjectionError(`${Q} is first reached by ${l} in two branches of the choice of ${s.at} (non-disjoint enabling labels)`);
      }
      return mergeAll(ps, Q);
    }
    default: throw new ProjectionError(`cannot project ${s.t}`);
  }
}

function show(t) {
  if (!t) return '?';
  if (t.k === 'end') return 'end';
  if (t.k === 'var') return t.name;
  if (t.k === 'call') return `call ${t.proto}`;
  if (t.k === 'rec') return `rec ${t.name} {${show(t.body)}}`;
  if (t.k === 'sel') return Object.entries(t.br).map(([k, v]) => `${k}.${show(v)}`).join(' + ');
  if (t.k === 'bra') return `${t.from}?{${Object.entries(t.br).map(([k, v]) => `${k}.${show(v)}`).join(', ')}}`;
  return '?';
}
// a local type as text (what a per-role contract would carry)
function localText(t, Q, ind = 0) {
  const pad = '  '.repeat(ind);
  if (t.k === 'end') return [];
  if (t.k === 'var') return [`${pad}continue ${t.name};`];
  if (t.k === 'call') return [`${pad}open session ${t.proto};`];
  if (t.k === 'rec') return [`${pad}rec ${t.name} {`, ...localText(t.body, Q, ind + 1), `${pad}}`];
  const entries = Object.entries(t.br);
  const line = (k) => (t.k === 'sel' ? `${k.split('!')[1]} to ${k.split('!')[0]};` : `${k} from ${t.from};`);
  if (entries.length === 1) return [`${pad}${line(entries[0][0])}`, ...localText(entries[0][1], Q, ind)];
  const out = [`${pad}choice at ${t.k === 'sel' ? Q : t.from} {`];
  entries.forEach(([k, v], i) => { if (i) out.push(`${pad}} or {`); out.push(`${pad}  ${line(k)}`, ...localText(v, Q, ind + 1)); });
  out.push(`${pad}}`);
  return out;
}

// sessions of a module: the protocols that are not `aux` (an aux protocol is only run by `do`)
// nuScr's directed choice: the chooser's first messages in all branches go to one receiver, with
// different labels (upstream nuScr rejects "first_receiver_differs"; Scribble 0.4 does not ask it)
function directedErrors(body, where) {
  const errs = [];
  for (const s of stmts(body)) {
    if (s.t !== 'choice') continue;
    const firsts = s.branches.map((b) => b.find((x) => x.t !== 'note'));
    if (firsts.some((f) => !f || f.t !== 'msg' || f.from !== s.at)) continue;   // proj() reports these
    const to = new Set(firsts.map((f) => f.to)); const labels = new Set(firsts.map((f) => f.label));
    if (to.size > 1) errs.push(`${where}: choice at ${s.at}: first messages go to different roles (${[...to].join(', ')})`);
    else if (labels.size < firsts.length) errs.push(`${where}: choice at ${s.at}: two branches start with the same label`);
  }
  return errs;
}

// nuScr's reading of a protocol (lib/mpst/gtype.ml, of_protocol, nuscr/nuscr 213d50d): a choice, a loop or a
// `continue` is the last statement of its block ("Non tail-recursive protocol"), a `continue` comes after at least
// one message of its loop ("unguarded type variable"), and no role sends to itself
function nuscrErrors(block, where, unguarded = new Set()) {
  const errs = [];
  block.forEach((s, i) => {
    const last = !block.slice(i + 1).some((x) => x.t !== 'note');
    if (['choice', 'rec', 'continue'].includes(s.t) && !last) errs.push(`${where}: a ${s.t === 'rec' ? 'loop' : s.t} is not the last statement of its block (nuScr: non tail-recursive protocol)`);
    if (s.t === 'msg') { if (s.from === s.to) errs.push(`${where}: ${s.from} sends ${s.label} to itself`); unguarded = new Set(); }
    if (s.t === 'continue' && unguarded.has(s.name)) errs.push(`${where}: continue ${s.name} comes before any message of its loop (nuScr: unguarded type variable)`);
    if (s.t === 'choice') s.branches.forEach((b) => errs.push(...nuscrErrors(b, where, unguarded)));
    if (s.t === 'rec') errs.push(...nuscrErrors(s.body, where, new Set([...unguarded, s.name])));
  });
  return errs;
}

// roles: project only these roles (a rewrite that touches a few roles is checked on those; the
// sessions it creates are checked in full by naming them in `only` with no role list of their own)
// nuscr: read the protocol as the pinned nuScr build does (nuscrErrors, and an unguarded `continue` projects to end);
// the ProtoGuard checker's mode, which then decides as nuScr and Scribble Java together
function check(mod, { directed = false, only = null, disjoint = false, roles: onlyRoles = null, fullSessions = [], memo = null, nuscr = false } = {}) {
  const errors = []; const projections = {};
  const sessions = mod.order.filter((n) => !mod.protocols[n].aux && (!only || only.includes(n)));
  const calls = {};
  for (const n of sessions) {
    let body;
    // a session with no `do` and already in tail form is used as it is (no copy: keeps the cache valid)
    // the checker's mode reads the protocol as nuScr does: no rewriting into tail form, its errors reported instead
    if (nuscr) {
      try { body = inlineDo(mod, mod.protocols[n].body); } catch (e) { errors.push(`${n}: ${e.message}`); continue; }
      const nu = nuscrErrors(body, n);
      if (nu.length) { errors.push(...nu); continue; }
    } else try { body = needsNormalising(mod.protocols[n].body) ? toTail(inlineDo(mod, mod.protocols[n].body)) : mod.protocols[n].body; } catch (e) { errors.push(`${n}: ${e.message}`); continue; }
    calls[n] = [...stmts(body)].filter((s) => s.t === 'call');
    if (directed) errors.push(...directedErrors(body, n));
    const roles = rolesIn(body);
    // a role that acts in a session must be one of its roles: a call invites exactly those (Scribble and nuScr
    // check each session alone, with the roles its body names, so only this check sees a role never invited)
    const undeclared = roles.filter((r) => !mod.protocols[n].roles.includes(r));
    if (undeclared.length) errors.push(`${n}: ${undeclared.join(', ')} take${undeclared.length > 1 ? '' : 's'} part but ${undeclared.length > 1 ? 'are' : 'is'} not a role of ${n} (never invited)`);
    projections[n] = {};
    for (const Q of roles) {
      if (onlyRoles && !fullSessions.includes(n) && !onlyRoles.includes(Q)) continue;
      try {
        projections[n][Q] = proj(body, Q, new Set(), 0, { enabling: true, disjoint, ...(nuscr ? { unguarded: new Set() } : {}), ...(memo ? { memo } : {}) });
      } catch (e) { if (e instanceof ProjectionError) errors.push(`${n}: ${e.message}`); else throw e; }
    }
    for (const c of calls[n]) {
      const callee = mod.protocols[c.proto];
      if (!callee) { errors.push(`${n}: calls unknown ${c.proto}`); continue; }
      if (callee.aux) errors.push(`${n}: calls ${c.proto}, which is aux (use do)`);
      if (!roles.includes(c.at)) errors.push(`${n}: the caller ${c.at} of ${c.proto} takes no part in ${n}`);
      // the caller opens the session; it need not take part in it (it must only know it is on this
      // path, which its projection checks: a call is visible to the caller and to no one else)
    }
  }
  // no session calls itself, directly or through others
  const visiting = new Set(); const done = new Set();
  const dfs = (n) => {
    if (done.has(n)) return; if (visiting.has(n)) { errors.push(`session ${n} calls itself`); return; }
    visiting.add(n); for (const c of calls[n] || []) dfs(c.proto); visiting.delete(n); done.add(n);
  };
  if (!only) sessions.forEach(dfs);
  return { ok: errors.length === 0, errors, projections };
}

module.exports = { proj, check, merge, canonId, directedErrors, overlap, firstLabels, sendsFirst, inlineDo, involved, show, localText, ProjectionError };
