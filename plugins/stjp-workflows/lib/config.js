'use strict';
// Settings: user (~/.stjp/config.json), overridden by project (.stjp/config.json),
// overridden by the environment (STJP_ENFORCEMENT).
//   enforcement: "hard"     — hooks block subagent launches and messages the scheduler
//                              or the gate does not allow
//                "advisory" — hooks only report; nothing is blocked
//   confidence:  "off" (default) | "on" — the optional confidence gate of `stjp run`
//   confidence_threshold: a score below this is decided again (default 0.7)
//   confidence_retries:   how many more decisions a role gets (default 2)
//   escape:      "on" (default) | "off" — a role may answer {"blocked": "<reason>"} when no
//                allowed message is honest; the run then stops (see runtime.js)
// The confidence settings are read by confidence.settings(), which also applies
// STJP_CONFIDENCE* and the stjp run flags.
const path = require('path');
const confidence = require('./confidence');
const { projectRoot, readJson, userRoot, writeJson } = require('./paths');

const DEFAULTS = { enforcement: 'hard' };
const oneOf = (...values) => (v) => {
  if (!values.includes(v)) throw new Error(`must be one of: ${values.join(', ')}`);
  return v;
};
// each setting's check: returns the value to store, or throws
const RULES = {
  enforcement: oneOf('hard', 'advisory'),
  confidence: (v) => (confidence.flag(v) ? 'on' : 'off'),
  confidence_threshold: confidence.threshold,
  confidence_retries: confidence.retries,
  escape: (v) => (confidence.flag(v, 'escape') ? 'on' : 'off'),
};

const fileFor = (scope) => path.join(scope === 'user' ? userRoot() : projectRoot(), 'config.json');

function get() {
  const merged = { ...DEFAULTS, ...readJson(fileFor('user'), {}), ...readJson(fileFor('project'), {}) };
  if (process.env.STJP_ENFORCEMENT) merged.enforcement = process.env.STJP_ENFORCEMENT;
  return merged;
}

function set(key, value, scope = 'project') {
  if (!(key in RULES)) throw new Error(`unknown setting ${key}; settings: ${Object.keys(RULES).join(', ')}`);
  let stored;
  try { stored = RULES[key](value); } catch (e) { throw new Error(`${key}: ${e.message}`); }
  const file = fileFor(scope);
  writeJson(file, { ...readJson(file, {}), [key]: stored });
  return stored;
}

module.exports = { get, set };
