import React from 'react';
import ReactDOM from 'react-dom';
import App from './App';

// Control: StrictMode kept, but still a legacy ReactDOM.render root.
export function mount(container, props) {
  const draw = nextProps => {
    ReactDOM.render(
      <React.StrictMode>
        <App {...nextProps} />
      </React.StrictMode>,
      container,
    );
  };
  draw(props);
  return {
    update(nextProps) {
      draw(nextProps);
    },
    unmount() {
      ReactDOM.unmountComponentAtNode(container);
    },
  };
}
