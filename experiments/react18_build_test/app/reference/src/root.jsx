import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';

export function mount(container, props) {
  const root = createRoot(container);
  const draw = nextProps => {
    root.render(
      <React.StrictMode>
        <App {...nextProps} />
      </React.StrictMode>,
    );
  };
  draw(props);
  return {
    update(nextProps) {
      draw(nextProps);
    },
    unmount() {
      root.unmount();
    },
  };
}
