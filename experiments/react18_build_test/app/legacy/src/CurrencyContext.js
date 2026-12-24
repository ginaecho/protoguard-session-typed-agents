// Legacy context contract shared by App (provider) and PriceTag (consumer).
export const currencyContextTypes = {
  currency(props, propName) {
    return typeof props[propName] === 'string' ? null : new Error('currency must be a string');
  },
};
