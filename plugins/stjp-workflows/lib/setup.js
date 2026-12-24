'use strict';
// One-time setup: the Node dependency (jsdom) and nuScr's browser build, downloaded from
// nuscr.dev (or copied from --from) and checked against the tested build's sha256.
const childProcess = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const nuscr = require('./nuscr');
const { pluginRoot } = require('./paths');

function installDependencies(log) {
  if (fs.existsSync(path.join(pluginRoot(), 'node_modules', 'jsdom'))) return;
  log('installing Node dependencies (jsdom)…');
  const r = childProcess.spawnSync('npm', ['install', '--omit=dev', '--no-audit', '--no-fund'],
    { cwd: pluginRoot(), stdio: 'inherit', shell: process.platform === 'win32' });
  if (r.status !== 0) throw new Error('npm install failed');
}

async function fetchBuild({ from, force }, log) {
  const target = nuscr.livePath();
  if (from) return fs.readFileSync(from);
  if (fs.existsSync(target) && !force) return fs.readFileSync(target);
  log(`downloading nuScr from ${nuscr.LIVE_URL} …`);
  // no network, a proxy or a firewall: say how to set up from a copy downloaded by other means
  const offline = (why) => new Error(`could not download nuScr (${why}). Download ${nuscr.LIVE_URL} with a browser ` +
    'or curl, then run: stjp setup --from <path to the downloaded live.bc.js> (its sha256 is still checked)');
  let res;
  try {
    res = await fetch(nuscr.LIVE_URL);
  } catch (e) {
    throw offline((e.cause && (e.cause.code || e.cause.message)) || e.message);
  }
  if (!res.ok) throw offline(`HTTP ${res.status}`);
  return Buffer.from(await res.arrayBuffer());
}

// already set up: the tested nuScr build is in place and jsdom can load (bundled or installed).
// Then setup returns at once, without loading nuScr for a self-test.
function ready() {
  const target = nuscr.livePath();
  if (!fs.existsSync(target)) return null;
  const jsdom = fs.existsSync(path.join(__dirname, 'vendor', 'jsdom.js')) ||
    fs.existsSync(path.join(pluginRoot(), 'node_modules', 'jsdom'));
  if (!jsdom) return null;
  const sha = crypto.createHash('sha256').update(fs.readFileSync(target)).digest('hex');
  return sha === nuscr.LIVE_SHA256 ? { target, sha, already: true } : null;
}

async function setup(options, log) {
  if (!options.force && !options.from) {
    const done = ready();
    if (done) return done;
  }
  if (!fs.existsSync(path.join(__dirname, 'vendor', 'jsdom.js'))) installDependencies(log);
  const build = await fetchBuild(options, log);
  const sha = crypto.createHash('sha256').update(build).digest('hex');
  if (sha !== nuscr.LIVE_SHA256 && !options.allowOtherBuild) {
    throw new Error(`nuScr build sha256 ${sha} differs from the tested build ${nuscr.LIVE_SHA256} ` +
      '(pass --allow-other-build to accept it)');
  }
  const target = nuscr.livePath();
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, build);
  const probe = await nuscr.check('global protocol P(role A, role B) { Ping(Int) from A to B; }');
  if (!probe.ok || !probe.efsms.A) throw new Error(`nuScr self-test failed: ${probe.error || 'no EFSM'}`);
  return { target, sha };
}

module.exports = { ready, setup };
