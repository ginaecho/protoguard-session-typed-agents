import React from 'react';

// Modern context: consumers update even below PureComponent boundaries.
export const CurrencyContext = React.createContext('USD');
