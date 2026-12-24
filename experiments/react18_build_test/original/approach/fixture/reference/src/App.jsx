import React from 'react';
import { CurrencyContext } from './CurrencyContext';
import { customers, findOrder } from './sampleOrders';
import CustomerPanel from './CustomerPanel';
import OrderEditor from './OrderEditor';
import ReservationPanel from './ReservationPanel';

export default class App extends React.Component {
  render() {
    const { orderId, banner, currency, store } = this.props;
    const order = findOrder(orderId);
    return (
      <CurrencyContext.Provider value={currency}>
        <main data-testid="dashboard">
          <header>
            <h1 data-testid="banner">{banner}</h1>
            <span data-testid="currency-code">{currency}</span>
          </header>
          <CustomerPanel
            customer={customers[order.customerId]}
            sku={order.sku}
            unitPrice={order.unitPrice}
            store={store}
          />
          <OrderEditor orderId={order.id} initialNote={order.note} />
          <ReservationPanel sku={order.sku} />
        </main>
      </CurrencyContext.Provider>
    );
  }
}

App.defaultProps = { banner: 'OrderDesk', currency: 'USD' };
