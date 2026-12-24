import React from 'react';
import ReactDOM from 'react-dom';
import App from './App';

export function mount(container, props) {
  ReactDOM.render(<App {...props} />, container);
  return {
    update(nextProps) {
      ReactDOM.render(<App {...nextProps} />, container);
    },
    unmount() {
      ReactDOM.unmountComponentAtNode(container);
    },
  };
}
