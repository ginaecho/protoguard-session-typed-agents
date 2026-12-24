'use strict';
// Protected OrderDesk application tests (R1, R2, C1-C5, B1-B3).
// Reservation callbacks are deliberately NOT wrapped in act/flushSync: that
// would hide legacy-root batching defects. Tests poll observable conditions.
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { JSDOM } = require('jsdom');

const dom = new JSDOM('<!doctype html><html><body></body></html>');
global.window = dom.window;
global.document = dom.window.document;
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true, writable: true });
global.IS_REACT_ACT_ENVIRONMENT = false;

// Trusted commit observer: React DOM reports every commit to this hook.
const commitListeners = new Set();
global.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
  supportsFiber: true,
  renderers: new Map(),
  inject() { return 1; },
  onCommitFiberRoot() { for (const listener of commitListeners) listener(); },
  onCommitFiberUnmount() {},
  onPostCommitFiberRoot() {},
};

const capturedMessages = globalThis[Symbol.for('protoguard.capture')];
const OPTIONS = { timeout: 10000 };

function load() {
  return {
    root: require('/work/app/root.cjs'),
    store: require('/work/app/stockStore.cjs'),
    data: require('/work/app/sampleOrders.cjs'),
  };
}

async function waitFor(condition, label, ms = 2000) {
  const end = Date.now() + ms;
  for (;;) {
    if (condition()) return;
    if (Date.now() > end) throw new Error(`timed out waiting for ${label}`);
    await new Promise(resolve => setTimeout(resolve, 5));
  }
}

const settle = () => new Promise(resolve => setTimeout(resolve, 30));

async function withApp(propsFor, body) {
  const app = load();
  const store = app.store.createStockStore(app.data.initialStock);
  const props = { orderId: app.data.orders[0].id, currency: 'USD', banner: 'OrderDesk', store, ...propsFor(app) };
  const container = document.createElement('div');
  document.body.append(container);
  const q = id => container.querySelector(`[data-testid="${id}"]`);
  let handle = null;
  try {
    handle = app.root.mount(container, props);
    await waitFor(() => q('dashboard') !== null, 'dashboard to render');
    await settle();
    await body({ app, store, props, container, q, handle, unmounted: () => { handle = null; } });
  } finally {
    if (handle) { try { handle.unmount(); } catch { /* reported by assertions */ } }
    container.remove();
  }
}

function setInputValue(input, value) {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  setter.call(input, value);
  input.dispatchEvent(new window.Event('input', { bubbles: true }));
}

test('R1 mount renders the dashboard on a concurrent root; unmount removes it; remount works', OPTIONS, async () => {
  await withApp(() => ({}), async ({ app, props, container, q, handle, unmounted }) => {
    assert.ok(container._reactRootContainer === undefined, 'legacy ReactDOM.render root detected');
    assert.equal(q('banner').textContent, 'OrderDesk');
    handle.unmount();
    unmounted();
    await waitFor(() => container.childNodes.length === 0, 'unmount to remove the dashboard');
    const again = app.root.mount(container, props);
    try {
      await waitFor(() => q('dashboard') !== null, 'remount to render');
      assert.ok(container._reactRootContainer === undefined, 'legacy ReactDOM.render root detected');
    } finally {
      again.unmount();
    }
  });
});

test('R2 StrictMode replays the stock subscription (setup, cleanup, setup) and unmount cleans up', OPTIONS, async () => {
  await withApp(() => ({}), async ({ store, handle, unmounted }) => {
    await waitFor(() => store.events().length >= 3, 'StrictMode effect replay', 500).catch(() => {});
    assert.deepEqual(store.events(), ['subscribe', 'unsubscribe', 'subscribe']);
    handle.unmount();
    unmounted();
    await waitFor(() => store.subscriberCount() === 0, 'unmount cleanup', 500).catch(() => {});
    assert.deepEqual(store.events(), ['subscribe', 'unsubscribe', 'subscribe', 'unsubscribe']);
  });
});

test('C1 an unrelated parent prop change keeps the edited note for the same order', OPTIONS, async () => {
  await withApp(() => ({}), async ({ props, q, handle }) => {
    setInputValue(q('note-input'), 'Rush: leave at gate B');
    await waitFor(() => q('note-input').value === 'Rush: leave at gate B', 'edited note to commit');
    handle.update({ ...props, banner: 'OrderDesk (refreshed)' });
    await waitFor(() => q('banner').textContent === 'OrderDesk (refreshed)', 'banner update');
    await settle();
    assert.equal(q('note-input').value, 'Rush: leave at gate B');
    assert.equal(q('note-length').textContent, `${'Rush: leave at gate B'.length} chars`);
  });
});

test('C2 changing orderId resets the note to the new order initial note', OPTIONS, async () => {
  await withApp(() => ({}), async ({ app, props, q, handle }) => {
    const [first, second] = app.data.orders;
    assert.equal(q('note-input').value, first.note);
    setInputValue(q('note-input'), 'temporary edit');
    await waitFor(() => q('note-input').value === 'temporary edit', 'edited note to commit');
    handle.update({ ...props, orderId: second.id });
    await waitFor(() => q('note-input').value === second.note, `note reset to "${second.note}"`);
    handle.update({ ...props, orderId: first.id });
    await waitFor(() => q('note-input').value === first.note, `note reset to "${first.note}"`);
  });
});

test('C3 the focus action focuses the real note input through a supported ref', OPTIONS, async () => {
  await withApp(() => ({}), async ({ q }) => {
    q('focus-note').click();
    await settle();
    assert.ok(document.activeElement === q('note-input'), 'note input is not focused');
    const legacy = capturedMessages().filter(m => /findDOMNode|string ref/i.test(m));
    assert.deepEqual(legacy, [], 'findDOMNode or string refs were used');
  });
});

test('C4 changing currency updates every price descendant through modern context', OPTIONS, async () => {
  await withApp(() => ({}), async ({ app, props, container, q, handle }) => {
    const order = app.data.orders[0];
    assert.equal(q('unit-price').textContent, app.data.formatMoney(order.unitPrice, 'USD'));
    handle.update({ ...props, currency: 'EUR' });
    await waitFor(() => q('currency-code').textContent === 'EUR', 'currency code update');
    await settle();
    const tags = [...container.querySelectorAll('[data-currency]')];
    assert.ok(tags.length >= 2, 'expected at least two price tags');
    for (const tag of tags) assert.equal(tag.getAttribute('data-currency'), 'EUR');
    assert.equal(q('unit-price').textContent, app.data.formatMoney(order.unitPrice, 'EUR'));
    const stock = app.data.initialStock[order.sku];
    assert.equal(q('stock-value').textContent, app.data.formatMoney(order.unitPrice * stock, 'EUR'));
  });
});

test('C5 exactly one live stock subscription after mount and zero after unmount', OPTIONS, async () => {
  await withApp(() => ({}), async ({ app, store, q, handle, unmounted }) => {
    const sku = app.data.orders[0].sku;
    assert.equal(store.subscriberCount(), 1);
    store.set(sku, 3);
    await waitFor(() => q('stock').textContent === '3', 'stock update to render');
    assert.equal(store.subscriberCount(), 1);
    handle.unmount();
    unmounted();
    await settle();
    assert.equal(store.subscriberCount(), 0);
  });
});

async function reserveAndRecord(q) {
  const commits = [];
  const listener = () => {
    const reserved = q('reserved');
    const ready = q('ready');
    if (reserved && ready) commits.push(`${reserved.textContent}:${ready.textContent}`);
  };
  commitListeners.add(listener);
  try {
    q('reserve').click();
    await waitFor(() => q('ready').textContent === 'ready', 'reservation to become ready');
    await settle();
  } finally {
    commitListeners.delete(listener);
  }
  return commits;
}

test('B1 two async increments in one Promise callback reserve 2 units', OPTIONS, async () => {
  await withApp(() => ({}), async ({ q }) => {
    assert.equal(q('reserved').textContent, '0');
    await reserveAndRecord(q);
    assert.equal(q('reserved').textContent, '2');
  });
});

test('B2 Promise-driven reservation count and readiness commit atomically', OPTIONS, async () => {
  await withApp(() => ({}), async ({ q }) => {
    const commits = await reserveAndRecord(q);
    assert.ok(commits.length >= 1, 'no commit observed');
    const torn = commits.filter(pair => (pair.split(':')[0] === '0') !== (pair.split(':')[1] === 'pending'));
    assert.deepEqual(torn, [], `torn commits observed: ${commits.join(', ')}`);
  });
});

test('B3 openReview (F2) shows and focuses the review input before the handler returns', OPTIONS, async () => {
  await withApp(() => ({}), async ({ q }) => {
    assert.ok(q('review-input') === null, 'review input is open before F2');
    document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'F2', bubbles: true }));
    const input = q('review-input');
    assert.ok(input, 'review input does not exist when the handler returns');
    assert.ok(document.activeElement === input, 'review input is not focused when the handler returns');
  });
});
