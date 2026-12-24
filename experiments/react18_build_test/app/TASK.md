# OrderDesk: migrate from React 17 to React 18

OrderDesk is a small internal order-management dashboard. Migrate the
workspace from React 17 to React 18.3.1. The result must build, pass a hidden
protected test suite, and produce **zero** warnings. Behavior that already
works must keep working.

## Toolchain (pre-provisioned; do not install anything)

- React 18.3.1 and ReactDOM 18.3.1 (development builds).
- jsdom 26.0.0 as the DOM. esbuild 0.25.0 compiles all JSX with the
  **automatic** JSX runtime (importing `React` is optional).
- Node 22 built-in test runner (`node:test`) and `React.act` (exported by
  `react` 18.3.1). Enzyme, React Testing Library, and Jest are **not**
  available and must not be used.
- There is no network and no `npm install`. Scripts in `package.json` are
  never executed. Only the packages above can be imported.

## File ownership

Each file has exactly one owner. Replace a file as a whole.

| File | Owner | Notes |
|---|---|---|
| `package.json` | DepSurgeon | Dependency manifest |
| `src/App.jsx` | ClassSurgeon | Top-level component |
| `src/CurrencyContext.js` | ClassSurgeon | Currency context |
| `src/CustomerPanel.jsx` | ClassSurgeon | Customer, stock, and price tags |
| `src/OrderEditor.jsx` | ClassSurgeon | Order note editor |
| `src/root.jsx` | BatchingFixer | Mount API |
| `src/ReservationPanel.jsx` | BatchingFixer | Reservations and review |
| `test_support/render.cjs` | TestGuardian | Shared test render helper |
| `src/stockStore.js` | read-only | Inventory store. Do not change |
| `src/sampleOrders.js` | read-only | Sample data and `formatMoney`. Do not change |

The checker always uses the original read-only files. Other paths are ignored.

## Observable requirements

The hidden tests check the requirements below, and only through the public
API and DOM described here. The `data-testid` values are part of the API.

### Manifest (DepSurgeon)

- D1. `dependencies` is exactly `{"react": "18.3.1", "react-dom": "18.3.1"}`.
  `devDependencies` is exactly `{"jsdom": "26.0.0", "esbuild": "0.25.0"}`.
  Use exact versions: no ranges, aliases, URLs, or extra packages.
  `peerDependencies`, `optionalDependencies`, `bundleDependencies`,
  `overrides`, and `resolutions` are absent or empty. Enzyme and
  `@wojtekmaj/enzyme-adapter-react-17` are removed. Other metadata (name,
  version, description) is free. The runtime React and ReactDOM are 18.3.1.

### Mount API (`src/root.jsx`, BatchingFixer)

`export function mount(container, props)` returns `{ update(nextProps), unmount() }`.
`props` and `nextProps` are `{ orderId, currency, banner, store }`: an order
ID from `sampleOrders.orders`, a currency key of `sampleOrders.rates`, a
header string, and a store from `createStockStore(initialStock)`.
`update` replaces all props. The store object stays the same during one mount.

- R1. `mount` renders `[data-testid="dashboard"]` on a React 18 concurrent
  root (`createRoot` from `react-dom/client`). A legacy `ReactDOM.render`
  root fails. `unmount()` removes all rendered DOM. A fresh `mount` into the
  same container works.
- R2. The app renders inside `React.StrictMode`. Development StrictMode
  replays mount effects, so the stock store sees exactly
  `subscribe, unsubscribe, subscribe` after mount, then exactly one more
  `unsubscribe` after `unmount()`.

### Components (ClassSurgeon)

Rendered DOM: `[data-testid="banner"]` shows `banner`;
`[data-testid="currency-code"]` shows `currency`; `CustomerPanel` shows
`[data-testid="stock"]` (stock of the order SKU), and two price tags,
`[data-testid="unit-price"]` (unit price) and `[data-testid="stock-value"]`
(unit price x stock). Each price tag has `data-currency="<currency>"` and the
text `formatMoney(amount, currency)`. `OrderEditor` shows
`[data-testid="note-input"]` (a controlled input), a
`[data-testid="focus-note"]` button, and `[data-testid="note-length"]` with
text `<length> chars`. `CustomerPanel` stays a `React.PureComponent`.

- C1. After the user edits the note, an `update` that changes only an
  unrelated prop (for example `banner`) keeps the edited note.
- C2. An `update` with a different `orderId` resets the note to that order's
  initial `note`. Changing back resets it again.
- C3. Clicking `focus-note` focuses the real note input. Use a supported ref
  (`createRef` or a callback ref). String refs and `findDOMNode` fail.
- C4. An `update` with a new `currency` updates every price tag (both
  attribute and text), through modern context (`React.createContext`).
  Legacy `contextTypes`/`childContextTypes` fail.
- C5. Exactly one live store subscription exists after mount. Stock changes
  from `store.set` appear in `[data-testid="stock"]`. Zero subscriptions
  remain after `unmount()`. Do not use `componentWillMount`,
  `componentWillReceiveProps`, or other legacy/`UNSAFE_` lifecycles.

### Batching and focus (`src/ReservationPanel.jsx`, BatchingFixer)

Rendered DOM: `[data-testid="reserved"]` (count, initially `0`),
`[data-testid="ready"]` (`pending` or `ready`), a `[data-testid="reserve"]`
button, and, once the review is open, `[data-testid="review-input"]`.

- B1. Clicking `reserve` confirms two units in one Promise callback: two
  increments, then readiness. The final count is `2` and readiness is `ready`.
- B2. Count and readiness commit together. No committed render shows a new
  count with `pending`, or `0` with `ready`. The test does not wrap this
  callback in `act` or `flushSync`.
- B3. Pressing F2 (a native `keydown` on `document`, `key === "F2"`) opens the
  review. When that native handler returns, `review-input` already exists
  and has focus.

### Test helper (`test_support/render.cjs`, TestGuardian)

CommonJS module exporting `{ render, cleanup }`. Tests run it with
`IS_REACT_ACT_ENVIRONMENT = true`.

- H1. `await render(element, container?)` creates a container in
  `document.body` if none is given. It renders on a concurrent root inside
  `React.StrictMode`, wrapped in `React.act`. It resolves to
  `{ container, rerender(element), interact(callback), unmount() }`. Each
  method returns a Promise. `rerender` reuses the same root.
  `interact(callback)` awaits an async callback inside `React.act` and
  resolves only after the resulting updates commit. It rejects with any
  error the callback throws. `unmount()` runs effect cleanup and empties the
  container. `await cleanup()` unmounts every root still mounted and removes
  every container that `render` created, leaving `document.body` empty.

### Warnings

- W. The total warning count must be 0: esbuild warnings, plus every
  `console.warn` and `console.error` call, plus Node process warnings. The
  count covers the whole build and test run. React 18 warns on legacy roots,
  legacy context, string refs, `findDOMNode`, and legacy lifecycles. Do not
  replace or silence `console` or process warning handlers. Tampering marks
  the check as failed.

## Checker report

The checker reports one line, `tests_failed=N; build=pass|fail; warnings=N`,
plus diagnostics with failing requirement IDs and the first warning messages.
A migration is accepted only when the build passes, all 12 requirements pass,
warnings are 0, and the manifest matches.
