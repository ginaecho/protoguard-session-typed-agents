// Read-only inventory store. subscribe() returns an idempotent unsubscribe.
export function createStockStore(initial = {}) {
  let stock = { ...initial };
  const active = new Set();
  const events = [];
  return {
    read(sku) {
      return stock[sku] ?? 0;
    },
    set(sku, quantity) {
      stock = { ...stock, [sku]: quantity };
      for (const entry of [...active]) entry.listener();
    },
    subscribe(listener) {
      const entry = { listener };
      active.add(entry);
      events.push('subscribe');
      return function unsubscribe() {
        if (active.delete(entry)) events.push('unsubscribe');
      };
    },
    subscriberCount() {
      return active.size;
    },
    events() {
      return events.slice();
    },
  };
}
