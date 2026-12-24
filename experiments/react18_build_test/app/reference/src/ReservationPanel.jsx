import React from 'react';
import { flushSync } from 'react-dom';

export default class ReservationPanel extends React.Component {
  constructor(props) {
    super(props);
    this.state = { reserved: 0, ready: false, reviewOpen: false };
    this.reviewRef = React.createRef();
    this.reserve = this.reserve.bind(this);
    this.onKeyDown = this.onKeyDown.bind(this);
    this.openReview = this.openReview.bind(this);
  }

  componentDidMount() {
    document.addEventListener('keydown', this.onKeyDown);
  }

  componentWillUnmount() {
    document.removeEventListener('keydown', this.onKeyDown);
  }

  // The warehouse API confirms two units in one response. Functional updates
  // plus React 18 automatic batching publish count and readiness together.
  reserve() {
    return Promise.resolve().then(() => {
      this.setState(previous => ({ reserved: previous.reserved + 1 }));
      this.setState(previous => ({ reserved: previous.reserved + 1 }));
      this.setState({ ready: true });
    });
  }

  onKeyDown(event) {
    if (event.key === 'F2') this.openReview();
  }

  // The review input must exist and be focused before this handler returns.
  openReview() {
    flushSync(() => this.setState({ reviewOpen: true }));
    this.reviewRef.current.focus();
  }

  render() {
    const { reserved, ready, reviewOpen } = this.state;
    return (
      <section data-testid="reservation">
        <p>
          Reserved <span data-testid="reserved">{reserved}</span> x {this.props.sku}{' '}
          <span data-testid="ready">{ready ? 'ready' : 'pending'}</span>
        </p>
        <button type="button" data-testid="reserve" onClick={this.reserve}>
          Reserve 2
        </button>
        <button type="button" data-testid="open-review" onClick={this.openReview}>
          Review (F2)
        </button>
        {reviewOpen && (
          <input data-testid="review-input" ref={this.reviewRef} placeholder="Reviewer comment" />
        )}
      </section>
    );
  }
}
