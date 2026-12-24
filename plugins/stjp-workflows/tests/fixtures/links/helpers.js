'use strict';
// An existing project file for the link tests: an exported function.
module.exports = { total: (items) => ({ total: items.reduce((sum, x) => sum + x, 0) }) };
