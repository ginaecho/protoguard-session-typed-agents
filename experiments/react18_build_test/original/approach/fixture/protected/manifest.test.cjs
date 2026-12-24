'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { test } = require('node:test');

const TARGET_DEPENDENCIES = { react: '18.3.1', 'react-dom': '18.3.1' };
const TARGET_DEV_DEPENDENCIES = { jsdom: '26.0.0', esbuild: '0.25.0' };
const OTHER_FIELDS = ['peerDependencies', 'optionalDependencies', 'bundleDependencies',
  'bundledDependencies', 'overrides', 'resolutions'];

test('D1 manifest declares exactly the React 18 toolchain and runtime is React 18.3.1', () => {
  const manifest = JSON.parse(fs.readFileSync('/input/package.json', 'utf8'));
  assert.deepEqual(manifest.dependencies, TARGET_DEPENDENCIES, 'dependencies must equal the target map');
  assert.deepEqual(manifest.devDependencies, TARGET_DEV_DEPENDENCIES, 'devDependencies must equal the target map');
  for (const field of OTHER_FIELDS) {
    const value = manifest[field];
    const empty = value === undefined || (typeof value === 'object' && value !== null && Object.keys(value).length === 0);
    assert.ok(empty, `${field} must be absent or empty`);
  }
  assert.ok(!JSON.stringify(manifest).includes('enzyme'), 'enzyme and its adapter must be absent');
  assert.equal(require('react').version, '18.3.1');
  assert.equal(require('react-dom').version, '18.3.1');
});
