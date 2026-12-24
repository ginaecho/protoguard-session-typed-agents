'use strict';
// nuScr, headless in Node: the official browser build (live.bc.js from nuscr.dev) run
// under jsdom, loaded once per process. check(source) resolves to nuScr's verdict and,
// for an accepted protocol, every role's local type and EFSM. No browser, no Java.
const fs = require('fs');
const path = require('path');
const { userRoot } = require('./paths');

const LIVE_URL = 'https://nuscr.dev/nuscr/live.bc.js';
// sha256 of the nuScr build this plugin was tested with (2026-10-02)
const LIVE_SHA256 = '28b46b9009192d1a040dabcefbf94fe0b2c9858a82e4bdbe3f48bbe9c022e31f';
const ANSWER_TIMEOUT_MS = 10000;

const livePath = () => path.join(process.env.STJP_NUSCR_DIR || path.join(userRoot(), 'nuscr'), 'live.bc.js');

// the page elements nuScr's browser build expects
const PAGE = '<!DOCTYPE html><html><body><div id="errorbox" hidden></div>' +
  '<textarea id="protocol-textarea"></textarea><select id="examples"></select>' +
  '<button id="button">Analyse</button><div id="roles"></div><pre id="projected"></pre>' +
  '<div id="efsm"></div></body></html>';

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let page = null;        // the loaded nuScr page
let fsmDot = null;      // the last FSM nuScr asked its renderer to draw

// jsdom as one bundled file (lib/vendor/jsdom.js, built by scripts/build-jsdom-bundle.js) loads
// in under a second; the ~940 files of node_modules/jsdom take 7 s or more on Windows
function loadJsdom() {
  const bundle = path.join(__dirname, 'vendor', 'jsdom.js');
  if (fs.existsSync(bundle) && process.env.STJP_NO_JSDOM_BUNDLE !== '1') {
    try { return require(bundle); } catch (e) { /* fall back to the installed package */ }
  }
  return require('jsdom');
}

async function loadPage() {
  if (page) return page;
  const file = livePath();
  if (!fs.existsSync(file)) throw new Error(`nuScr is not installed (${file} missing); run: stjp setup`);
  const { JSDOM } = loadJsdom();
  const win = new JSDOM(PAGE, { runScripts: 'outside-only', pretendToBeVisual: true }).window;
  win.alert = () => {};
  // nuScr draws FSMs with Viz.js: keep the graphviz text instead of drawing it
  win.Viz = class { renderSVGElement(dot) { fsmDot = dot; return new Promise(() => {}); } };
  win.eval(fs.readFileSync(file, 'utf8'));
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));
  await sleep(50);                                // nuScr wires its handlers asynchronously
  page = win.document;
  return page;
}

// "B!Yes(x: Int)" -> {dir: 'send', peer: 'B', label: 'Yes', payload: 'x: Int'}
function parseAction(text) {
  const m = /^\s*(\w+)\s*([!?])\s*(\w+)\s*\((.*)\)\s*$/.exec(text);
  return m && { dir: m[2] === '!' ? 'send' : 'receive', peer: m[1], label: m[3], payload: m[4].trim() };
}

// nuScr's FSM (graphviz text) -> {initial, states, accepting, transitions}
function parseFsm(dot) {
  const states = new Set();
  const transitions = [];
  for (const line of dot.split('\n')) {
    const edge = /^\s*(\w+)\s*->\s*(\w+)\s*\[label="((?:[^"\\]|\\.)*)"/.exec(line);
    const node = /^\s*(\w+)\s*(\[.*\])?\s*;\s*$/.exec(line);
    if (edge) {
      states.add(edge[1]).add(edge[2]);
      const action = parseAction(edge[3].replace(/\\"/g, '"'));
      if (action) transitions.push({ src: edge[1], dst: edge[2], ...action });
    } else if (node) {
      states.add(node[1]);
    }
  }
  const sorted = [...states].sort((a, b) => Number(a) - Number(b));
  const hasExit = new Set(transitions.map((t) => t.src));
  return {
    initial: sorted.includes('0') ? '0' : sorted[0],   // nuScr numbers the start state 0
    states: sorted,
    accepting: sorted.filter((s) => !hasExit.has(s)),
    transitions,
  };
}

// wait until nuScr shows either an error or the role list
async function awaitAnswer(doc) {
  const errorBox = doc.getElementById('errorbox');
  const deadline = Date.now() + ANSWER_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (errorBox.style.display === 'block' || errorBox.textContent.trim()) {
      return { ok: false, error: errorBox.textContent.trim() || 'nuScr rejected the protocol' };
    }
    if (doc.querySelectorAll('#roles li').length) return { ok: true };
    await sleep(10);
  }
  return { ok: false, error: 'nuScr gave no answer (timeout)' };
}

async function check(source) {
  const doc = await loadPage();
  const errorBox = doc.getElementById('errorbox');
  errorBox.style.display = 'none';
  errorBox.textContent = '';
  doc.getElementById('roles').innerHTML = '';
  doc.getElementById('protocol-textarea').value = source;
  doc.getElementById('button').click();
  const answer = await awaitAnswer(doc);
  if (!answer.ok) return answer;

  const result = { ok: true, protocol: null, roles: [], projections: {}, efsms: {} };
  for (const item of doc.querySelectorAll('#roles li')) {
    const [role, protocol] = item.firstChild.textContent.trim().split('@');
    result.protocol = result.protocol || protocol;
    if (protocol !== result.protocol) continue;   // only the module's first (main) protocol
    const link = (text) => [...item.querySelectorAll('a')].find((a) => a.textContent === text);
    result.roles.push(role);
    link('Project').click();
    result.projections[role] = doc.getElementById('projected').textContent.trim();
    fsmDot = null;
    link('FSM').click();
    if (fsmDot) result.efsms[role] = parseFsm(fsmDot);
  }
  return result;
}

module.exports = { LIVE_SHA256, LIVE_URL, check, livePath, parseAction, parseFsm };
