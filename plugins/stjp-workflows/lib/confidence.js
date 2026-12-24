'use strict';
// The optional confidence gate (off by default). When it is on:
//   - a role at a decision (two or more message labels it may send now) adds a confidence
//     score from 0 to 1 to its answer
//   - a score below the threshold is not delivered; the role decides again, up to `retries`
//     more times
//   - when the score stays low, the code ends the session: it plays the Undecided branch that
//     undecided.js added to the protocol, so every role in the choice learns of the stop
// Only the score comes from the LLM; every check and the stop are code.
const bounds = require('./bounds');
const checker = require('./checker');
const undecided = require('./undecided');

const DEFAULTS = { threshold: 0.7, retries: 2 };

const ON = ['on', 'true', '1', 'yes'];
const OFF = ['off', 'false', '0', 'no'];

function flag(value, name = 'confidence') {
  if (value === true || value === false) return value;
  const v = String(value).trim().toLowerCase();
  if (ON.includes(v)) return true;
  if (OFF.includes(v)) return false;
  throw new Error(`${name} must be on or off, not ${value}`);
}

function threshold(value) {
  const n = Number(value);
  if (!(n > 0 && n <= 1)) throw new Error(`confidence threshold must be a number above 0 and at most 1, not ${value}`);
  return n;
}

function retries(value) {
  const n = Number(value);
  if (!(Number.isInteger(n) && n >= 0 && n <= 10)) throw new Error(`confidence retries must be a whole number from 0 to 10, not ${value}`);
  return n;
}

// { threshold, retries } when the gate is on, else null. Later sources override earlier ones:
// settings (config.json), then the environment, then the stjp run flags.
function settings(cfg = {}, env = process.env, args = {}) {
  const pick = (key, envKey, argKey) => (args[argKey] !== undefined ? args[argKey]
    : env[envKey] !== undefined && env[envKey] !== '' ? env[envKey] : cfg[key]);
  const enabled = pick('confidence', 'STJP_CONFIDENCE', 'confidence');
  if (enabled === undefined || !flag(enabled)) return null;
  const t = pick('confidence_threshold', 'STJP_CONFIDENCE_THRESHOLD', 'confidence-threshold');
  const r = pick('confidence_retries', 'STJP_CONFIDENCE_RETRIES', 'confidence-retries');
  return { threshold: t === undefined ? DEFAULTS.threshold : threshold(t),
    retries: r === undefined ? DEFAULTS.retries : retries(r) };
}

// the sends a role may choose from; the added Undecided labels are for the code only
const choosable = (allowed, labels = []) => allowed.filter((a) => !labels.includes(a.label));

const isDecision = (allowed, labels = []) => new Set(choosable(allowed, labels).map((a) => a.label)).size >= 2;

// the score in the role's answer: a number from 0 to 1, else null
function scoreOf(actions) {
  for (const a of actions) {
    if (a.confidence === undefined || a.confidence === null || a.confidence === '') continue;
    const n = Number(a.confidence);
    return Number.isFinite(n) && n >= 0 && n <= 1 ? n : null;
  }
  return null;
}

// The analysis to run with: the workflow plus an Undecided branch on each choice, validated by
// nuScr again. The cached workflow is not changed. When nuScr rejects the result, the run
// keeps the original protocol and the code ends an undecided session without a message.
async function prepare(wf) {
  let added;
  try {
    added = undecided.addBranches(wf.source);
  } catch (e) {
    return { analysis: wf.analysis, labels: [], fallback: `the protocol could not be read (${e.message})` };
  }
  if (!added.added) return { analysis: wf.analysis, labels: [], fallback: 'the protocol has no choice' };
  const r = await checker.validate(added.source, (wf.analysis || {}).notices || {});
  if (!r.ok) return { analysis: wf.analysis, labels: [], fallback: `the Undecided branches were rejected: ${r.error}` };
  added.source = r.source;
  // keep what the compiler stored (branch notices, descriptions, role views); replace the protocol parts
  return { analysis: { ...(wf.analysis || {}), notices: { ...((wf.analysis || {}).notices || {}), ...r.notices }, protocol: r.protocol, roles: r.roles, projections: r.projections,
    efsms: r.efsms, bounds: bounds.parseBounds(added.source), boundGroups: bounds.parseBoundGroups(added.source) },
    // a notice the checker's repair put in front of an Undecided branch opens that branch: it is a stop label too
    labels: [...added.labels, ...Object.keys(r.notices || {}).filter((l) => added.labels.includes(r.notices[l].first))],
    source: added.source, fallback: null };
}

const describe = (u) => `cannot decide at ${u.role}: ${u.options.join(' | ')}; confidence ` +
  `${u.scores.map((s) => (s === null ? 'none' : s)).join(', ')} after ${u.scores.length} tries (threshold ${u.threshold})`;

// the escape is on unless a flag, the environment or a setting turns it off
function escapeOn(cfg = {}, env = process.env, args = {}) {
  const v = args.escape !== undefined ? args.escape
    : env.STJP_ESCAPE !== undefined && env.STJP_ESCAPE !== '' ? env.STJP_ESCAPE : cfg.escape;
  return v === undefined ? true : flag(v, 'escape');
}

module.exports = { DEFAULTS, choosable, describe, escapeOn, flag, isDecision, prepare, retries, scoreOf, settings, threshold };
