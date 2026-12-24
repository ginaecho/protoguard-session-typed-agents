// Shared render helper for OrderDesk component tests (React 18).
const React = require('react');
const { createRoot } = require('react-dom/client');

const mounted = new Set();

function strict(ui) {
  return React.createElement(React.StrictMode, null, ui);
}

async function render(ui, container) {
  const ownsContainer = !container;
  const target = container || document.body.appendChild(document.createElement('div'));
  const root = createRoot(target);
  const entry = { root, target, ownsContainer, active: true };
  mounted.add(entry);
  const unmount = async () => {
    if (!entry.active) return;
    entry.active = false;
    await React.act(async () => {
      root.unmount();
    });
  };
  await React.act(async () => {
    root.render(strict(ui));
  });
  return {
    container: target,
    async rerender(next) {
      await React.act(async () => {
        root.render(strict(next));
      });
    },
    async interact(callback) {
      await React.act(async () => {
        await callback();
      });
    },
    unmount,
  };
}

async function cleanup() {
  for (const entry of [...mounted]) {
    if (entry.active) {
      entry.active = false;
      await React.act(async () => {
        entry.root.unmount();
      });
    }
    if (entry.ownsContainer) entry.target.remove();
    mounted.delete(entry);
  }
}

module.exports = { render, cleanup };
