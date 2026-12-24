import React from 'react';
import { currencyContextTypes } from './CurrencyContext';
import { formatMoney } from './sampleOrders';

export class PriceTag extends React.Component {
  render() {
    const { currency } = this.context;
    return (
      <span data-testid={this.props.testId} data-currency={currency}>
        {formatMoney(this.props.amount, currency)}
      </span>
    );
  }
}

PriceTag.contextTypes = currencyContextTypes;

// PureComponent: re-renders only when its own props or state change.
export default class CustomerPanel extends React.PureComponent {
  constructor(props) {
    super(props);
    this.state = { stock: props.store.read(props.sku) };
    this.refresh = this.refresh.bind(this);
  }

  componentWillMount() {
    this.props.store.subscribe(this.refresh);
  }

  componentDidUpdate(previous) {
    if (previous.sku !== this.props.sku) this.refresh();
  }

  refresh() {
    this.setState({ stock: this.props.store.read(this.props.sku) });
  }

  render() {
    const { customer, sku, unitPrice } = this.props;
    const { stock } = this.state;
    return (
      <section data-testid="customer-panel">
        <h2 data-testid="customer-name">{customer.name}</h2>
        <p>
          Stock for {sku}: <span data-testid="stock">{stock}</span>
        </p>
        <p>
          Unit price: <PriceTag testId="unit-price" amount={unitPrice} />
        </p>
        <p>
          Stock value: <PriceTag testId="stock-value" amount={unitPrice * stock} />
        </p>
      </section>
    );
  }
}
