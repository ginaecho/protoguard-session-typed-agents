'use strict';
// Paths and JSON files. Project data lives in <project>/.stjp, user data in ~/.stjp.
const fs = require('fs');
const os = require('os');
const path = require('path');

const projectRoot = () => path.join(process.env.STJP_PROJECT_DIR || process.cwd(), '.stjp');
const userRoot = () => process.env.STJP_USER_DIR || path.join(os.homedir(), '.stjp');
const pluginRoot = () => path.dirname(__dirname);

function readJson(file, fallback) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (e) {
    return fallback;
  }
}

// atomic write: a crash never leaves a half-written file
function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(value, null, 2));
  fs.renameSync(tmp, file);
}

module.exports = { pluginRoot, projectRoot, readJson, userRoot, writeJson };
