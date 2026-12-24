import React from 'react';

export default class OrderEditor extends React.Component {
  constructor(props) {
    super(props);
    this.state = { orderId: props.orderId, draft: props.initialNote };
    this.inputRef = React.createRef();
    this.change = this.change.bind(this);
    this.focus = this.focus.bind(this);
  }

  // Reset the draft only when a different order is selected.
  static getDerivedStateFromProps(props, state) {
    if (props.orderId === state.orderId) return null;
    return { orderId: props.orderId, draft: props.initialNote };
  }

  change(event) {
    this.setState({ draft: event.target.value });
  }

  focus() {
    this.inputRef.current.focus();
  }

  render() {
    const { draft } = this.state;
    return (
      <section data-testid="order-editor">
        <label>
          Note for {this.props.orderId}
          <input data-testid="note-input" ref={this.inputRef} value={draft} onChange={this.change} />
        </label>
        <button type="button" data-testid="focus-note" onClick={this.focus}>
          Edit note
        </button>
        <span data-testid="note-length">{draft.length} chars</span>
      </section>
    );
  }
}
