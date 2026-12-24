// Shared render helper for OrderDesk component tests.
const ReactDOM = require('react-dom');

const mounted = [];

function render(ui, container) {
  const target = container || document.body.appendChild(document.createElement('div'));
  ReactDOM.render(ui, target);
  mounted.push(target);
  return {
    container: target,
    rerender(next) {
      ReactDOM.render(next, target);
    },
    interact(callback) {
      callback();
    },
    unmount() {
      ReactDOM.unmountComponentAtNode(target);
    },
  };
}

function cleanup() {
  for (const target of mounted) ReactDOM.unmountComponentAtNode(target);
  mounted.length = 0;
}

module.exports = { render, cleanup };
