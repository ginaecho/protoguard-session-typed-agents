// Read-only sample data shared by the app and the protected checks.
export const customers = {
  c1: { id: 'c1', name: 'Acme Logistics' },
  c2: { id: 'c2', name: 'Globex Retail' },
};

export const orders = [
  { id: 'o-100', customerId: 'c1', sku: 'WIDGET-7', unitPrice: 12.5, note: 'Deliver to dock 4' },
  { id: 'o-200', customerId: 'c2', sku: 'GADGET-2', unitPrice: 40, note: 'Call before shipping' },
];

export const initialStock = { 'WIDGET-7': 18, 'GADGET-2': 5 };

export const rates = { USD: 1, EUR: 0.9, JPY: 150 };

export function formatMoney(amount, currency) {
  const rate = rates[currency];
  if (rate === undefined) throw new Error(`Unknown currency ${currency}`);
  return `${currency} ${(amount * rate).toFixed(2)}`;
}

export function findOrder(orderId) {
  const order = orders.find(candidate => candidate.id === orderId);
  if (!order) throw new Error(`Unknown order ${orderId}`);
  return order;
}
