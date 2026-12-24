'use strict';
// The workflow cache. A validated workflow is stored per project (.stjp/workflows) and per
// user (~/.stjp/workflows); lookups try the project first. Each entry keeps the protocol
// and nuScr's analysis (roles, projections, EFSMs), so reusing it needs no drafting and no
// nuScr run. The key is the kind of subtask plus its exact role set (plus a hash of the intent
// when one made for another intent already holds the key).
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { projectRoot, readJson, userRoot, writeJson } = require('./paths');

const slug = (text) =>
  String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 48) || 'workflow';

const sha256 = (text) => crypto.createHash('sha256').update(text).digest('hex');

function workflowId(task, roles) {
  const roleKey = [...roles].map(String).sort().join(',');
  return `${slug(task)}--${sha256(`${slug(task)}|${roleKey}`).slice(0, 8)}`;
}

function cacheRoots(scope = 'both') {
  if (scope === 'project') return [projectRoot()];
  if (scope === 'user') return [userRoot()];
  return [projectRoot(), userRoot()];
}

const cacheName = (root) => (root === projectRoot() ? 'project' : 'user');

// the stored copies of a workflow: project cache first, then user cache
function findAll(id) {
  const found = [];
  for (const root of cacheRoots()) {
    const dir = path.join(root, 'workflows', id);
    const meta = readJson(path.join(dir, 'meta.json'), null);
    if (!meta) continue;
    found.push({
      ...meta, dir, cache: cacheName(root),
      source: fs.readFileSync(path.join(dir, 'protocol.nuscr'), 'utf8'),
      analysis: readJson(path.join(dir, 'analysis.json'), null),
    });
  }
  return found;
}

const find = (id) => findAll(id)[0] || null;

// the workflow JSON a stored workflow was compiled from (null: none, or unreadable)
function workflowJson(workflow) {
  return readJson(path.join(workflow.dir, 'workflow.json'), null);
}

function list() {
  const found = new Map();
  for (const root of cacheRoots()) {
    const base = path.join(root, 'workflows');
    if (!fs.existsSync(base)) continue;
    for (const id of fs.readdirSync(base)) {
      const meta = readJson(path.join(base, id, 'meta.json'), null);
      if (meta && !found.has(id)) found.set(id, { ...meta, cache: cacheName(root) });
    }
  }
  return [...found.values()].sort((a, b) => (b.last_used || '').localeCompare(a.last_used || ''));
}

// cached workflows with the same role set, or whose task shares a word with this one
function similar(task, roles) {
  const roleKey = [...roles].sort().join();
  const words = new Set(slug(task).split('-').filter((w) => w.length > 3));
  return list().filter((w) => [...w.roles].sort().join() === roleKey ||
    slug(w.task).split('-').some((word) => words.has(word)));
}

// intent: the intent the workflow was made for ({ values, rules }, see intent.madeFor), or none.
// A workflow made for another intent does not replace the one stored under the key: it is
// stored beside it, under the key plus a short hash of its intent. Nor does another design for the same intent (one made
// on another case, that reads the intent another way: each item, or a total): it is stored beside it under a short hash
// of its protocol, so whoever finds them for a new case chooses the one that fits (stjp run --use).
function save({ task, roles, source, analysis, scope, workflowJson, intent, replaceReason }) {
  const base = workflowId(task, roles);
  const tag = intent ? sha256(JSON.stringify({ values: intent.values, rules: intent.rules.map((r) => r.text) })).slice(0, 6) : null;
  const held = tag ? find(base) : null;
  const forIntent = held && !(held.intent && held.intent_tag === tag) ? `${base}-${tag}` : base;
  const there = find(forIntent);
  const id = there && there.sha256 !== sha256(source) ? `${forIntent}-${sha256(source).slice(0, 6)}` : forIntent;
  const now = new Date().toISOString();
  const meta = { id, task, roles: [...roles], protocol: analysis.protocol, sha256: sha256(source),
    validated_by: 'nuScr', origin: analysis.origin || 'nuscr', created: now, last_used: now, uses: 0,
    ...(intent ? { intent, intent_tag: tag } : {}), ...(replaceReason ? { replace_reason: replaceReason } : {}) };
  for (const root of cacheRoots(scope)) {
    const dir = path.join(root, 'workflows', id);
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(dir, 'protocol.nuscr'), source);
    writeJson(path.join(dir, 'analysis.json'), analysis);
    writeJson(path.join(dir, 'meta.json'), meta);
    if (workflowJson) writeJson(path.join(dir, 'workflow.json'), workflowJson);   // the source the protocol was compiled from
  }
  return meta;
}

function markUsed(workflow) {
  const file = path.join(workflow.dir, 'meta.json');
  const meta = readJson(file, null);
  if (meta) writeJson(file, { ...meta, uses: (meta.uses || 0) + 1, last_used: new Date().toISOString() });
}

// a stored workflow a run showed unfit (it decided a rule for each item on a sum): it is withdrawn, never a hit again;
// a workflow stored again under the key replaces the meta
function markUnfit(workflow, reason) {
  for (const w of findAll(workflow.id)) {
    const file = path.join(w.dir, 'meta.json');
    const meta = readJson(file, null);
    if (meta) writeJson(file, { ...meta, unfit: String(reason) });
  }
}

module.exports = { markUnfit, find, findAll, list, markUsed, save, similar, slug, workflowId, workflowJson };
