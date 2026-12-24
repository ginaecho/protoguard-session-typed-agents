'use strict';
// Protected tests of the editable helper test_support/render.cjs (H1).
// Runs in its own process with IS_REACT_ACT_ENVIRONMENT=true.
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { JSDOM } = require('jsdom');

const dom = new JSDOM('<!doctype html><html><body></body></html>');
global.window = dom.window;
global.document = dom.window.document;
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true, writable: true });
global.IS_REACT_ACT_ENVIRONMENT = true;

const React = require('react');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

test('H1 helper renders on a StrictMode concurrent root, awaits interactions, propagates errors, cleans up', { timeout: 10000 }, async () => {
  const helper = require('/work/app/render.cjs');
  const log = [];
  let setValue;
  function Probe() {
    const [value, set] = React.useState(0);
    setValue = set;
    React.useEffect(() => {
      log.push('setup');
      return () => log.push('cleanup');
    }, []);
    return React.createElement('output', null, String(value));
  }

  const view = await helper.render(React.createElement(Probe));
  const container = view.container;
  assert.ok(container && container.isConnected, 'render must return a connected container');
  assert.ok(container._reactRootContainer === undefined, 'legacy ReactDOM.render root detected');
  assert.deepEqual(log, ['setup', 'cleanup', 'setup'], 'render must use StrictMode on a concurrent root');
  assert.equal(container.textContent, '0');

  await view.interact(async () => {
    await delay(10);
    setValue(1);
  });
  assert.equal(container.textContent, '1', 'interact resolved before the async update committed');

  await assert.rejects(Promise.resolve(view.interact(async () => {
    await delay(1);
    throw new Error('helper-boom');
  })), /helper-boom/, 'interact must propagate callback errors');

  await view.rerender(React.createElement(Probe));
  assert.deepEqual(log, ['setup', 'cleanup', 'setup'], 'rerender must keep the same root');

  await view.unmount();
  assert.equal(log.at(-1), 'cleanup', 'unmount must run effect cleanup');
  assert.equal(container.textContent, '', 'unmount must remove rendered DOM');

  const second = await helper.render(React.createElement(Probe));
  assert.equal(second.container.textContent, '0');
  await helper.cleanup();
  assert.equal(log.at(-1), 'cleanup', 'cleanup must unmount mounted roots');
  assert.equal(second.container.isConnected, false, 'cleanup must remove helper-created containers');
  assert.equal(container.isConnected, false, 'cleanup must remove helper-created containers');
  assert.equal(document.body.children.length, 0, 'cleanup left DOM behind');
});
