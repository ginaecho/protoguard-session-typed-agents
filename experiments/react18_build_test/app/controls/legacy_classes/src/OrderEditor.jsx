import React from 'react';
import ReactDOM from 'react-dom';

export default class OrderEditor extends React.Component {
  constructor(props) {
    super(props);
    this.state = { orderId: props.orderId, draft: props.initialNote };
    this.change = this.change.bind(this);
    this.focus = this.focus.bind(this);
  }

  UNSAFE_componentWillReceiveProps(nextProps) {
    this.setState({ orderId: nextProps.orderId, draft: nextProps.initialNote });
  }

  change(event) {
    this.setState({ draft: event.target.value });
  }

  focus() {
    ReactDOM.findDOMNode(this.refs.noteInput).focus();
  }

  render() {
    const { draft } = this.state;
    return (
      <section data-testid="order-editor">
        <label>
          Note for {this.props.orderId}
          <input data-testid="note-input" ref="noteInput" value={draft} onChange={this.change} />
        </label>
        <button type="button" data-testid="focus-note" onClick={this.focus}>
          Edit note
        </button>
        <span data-testid="note-length">{draft.length} chars</span>
      </section>
    );
  }
}
