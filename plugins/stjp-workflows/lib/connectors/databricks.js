'use strict';
const { ConnectionError, providerError, runJson } = require('../connections');
const TABLE = /^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$/;
const quote = (name) => '`' + name.replace(/`/g, '``') + '`';
const tableSql = (name) => name.split('.').map(quote).join('.');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function create(spec, binding, request = runJson) {
  const bad = (reason) => new ConnectionError('INVALID_CONNECTION_CONFIGURATION', spec.name, spec.via,
    reason, 'Set host, profile, warehouse_id and an explicit tables allow-list in the operator connection file. Store no tokens there.');
  if (typeof binding.host !== 'string' ||
      !/^https:\/\/[a-z0-9.-]+\.(?:azuredatabricks\.net|cloud\.databricks\.com|gcp\.databricks\.com)\/?$/.test(binding.host)) {
    throw bad('host must be an HTTPS Databricks workspace URL.');
  }
  if (typeof binding.profile !== 'string' || !binding.profile.trim()) throw bad('A named Databricks CLI profile is required.');
  if (binding.auth_type !== undefined &&
      (typeof binding.auth_type !== 'string' || !/^[a-z][a-z0-9-]*$/.test(binding.auth_type))) {
    throw bad('auth_type must name a Databricks authentication method, such as azure-cli or databricks-cli.');
  }
  if (typeof binding.warehouse_id !== 'string' || !/^[a-f0-9]+$/i.test(binding.warehouse_id)) throw bad('A SQL warehouse id is required.');
  if (!Array.isArray(binding.tables) || !binding.tables.length ||
      !binding.tables.every((t) => typeof t === 'string' && TABLE.test(t))) throw bad('tables must list catalog.schema.table names.');
  const allowedColumns = binding.profile_columns === undefined ? {} : binding.profile_columns;
  if (!allowedColumns || typeof allowedColumns !== 'object' || Array.isArray(allowedColumns) ||
      !Object.entries(allowedColumns).every(([table, columns]) => binding.tables.includes(table) &&
        Array.isArray(columns) && columns.length <= 16 && columns.every((c) => typeof c === 'string' && c.length))) {
    throw bad('profile_columns must map approved tables to at most 16 approved numeric/date column names.');
  }
  const host = binding.host.replace(/\/$/, '');
  const env = { ...process.env, DATABRICKS_HOST: host,
    ...(binding.auth_type ? { DATABRICKS_AUTH_TYPE: binding.auth_type } : {}) };
  const cli = (args, resource = spec.via) => request(['databricks', ...args, '--profile', binding.profile, '--output', 'json'],
    { ...spec, via: resource }, { env });
  const api = (verb, route, body, resource) => cli(['api', verb, route, ...(body ? ['--json', JSON.stringify(body)] : [])], resource);
  const schemas = new Map();
  const fail = (resource, reason) => providerError(spec, resource, reason);

  async function statement(sql, resource) {
    let answer = await api('post', '/api/2.0/sql/statements', {
      warehouse_id: binding.warehouse_id, statement: sql, wait_timeout: '10s',
      on_wait_timeout: 'CONTINUE', disposition: 'INLINE', format: 'JSON_ARRAY',
      row_limit: 1000, byte_limit: 1000000,
    }, resource);
    const deadline = Date.now() + 120000;
    while (answer.status && ['PENDING', 'RUNNING'].includes(answer.status.state)) {
      if (Date.now() >= deadline) {
        try { await api('post', `/api/2.0/sql/statements/${answer.statement_id}/cancel`, undefined, resource); } catch (e) {
          throw new ConnectionError('CANCELLATION_FAILED', spec.name, resource,
            `Statement ${answer.statement_id} exceeded its time limit and cancellation failed.`,
            'Check this statement in Databricks query history and cancel it. Do not blindly resubmit.');
        }
        throw new ConnectionError('CONNECTION_TIMEOUT', spec.name, resource,
          'The read-only statement exceeded 120 seconds and was cancelled.',
          'Check warehouse availability, network connectivity and query history before retrying.');
      }
      await sleep(500);
      answer = await api('get', `/api/2.0/sql/statements/${answer.statement_id}`, undefined, resource);
    }
    if (answer.status?.state !== 'SUCCEEDED') {
      const error = answer.status?.error || {};
      throw fail(resource, `${error.error_code || answer.status?.state || 'INVALID_RESPONSE'}: ${error.message || 'SQL did not succeed.'}`);
    }
    if (answer.manifest?.truncated || answer.result?.next_chunk_internal_link || answer.result?.next_chunk_index != null) {
      throw new ConnectionError('RESULT_LIMIT_EXCEEDED', spec.name, resource,
        'The SQL result exceeded the connector response limit.',
        'Reduce the requested result. Truncated output is not a complete table summary.');
    }
    return answer;
  }

  async function describe(table) {
    if (!schemas.has(table)) {
      const result = await statement(`SELECT * FROM ${tableSql(table)} LIMIT 0`, table);
      const columns = result.manifest?.schema?.columns;
      if (!Array.isArray(columns) || !columns.every((c) => typeof c.name === 'string' &&
          typeof (c.type_text || c.type_name) === 'string')) throw fail(table, 'INVALID_RESPONSE: SQL returned no valid schema.');
      schemas.set(table, columns.map((c) => ({ name: c.name, type: c.type_text || c.type_name })));
    }
    const columns = schemas.get(table);
    return { table, column_count: columns.length, columns };
  }

  async function profile(table) {
    const schema = await describe(table);
    const count = await statement(`SELECT COUNT(*) AS row_count FROM ${tableSql(table)}`, table);
    const rowCount = count.result?.data_array?.[0]?.[0];
    if (rowCount === undefined || rowCount === null || !/^\d+$/.test(String(rowCount))) {
      throw fail(table, 'INVALID_RESPONSE: SQL returned no valid row count.');
    }
    const approved = schema.columns.filter((c) => (allowedColumns[table] || []).includes(c.name));
    const numeric = approved.filter((c) => /^(?:DECIMAL|NUMERIC|BIGINT|INT|INTEGER|SMALLINT|TINYINT|FLOAT|DOUBLE|REAL)\b/i.test(c.type));
    const dates = approved.filter((c) => /^(DATE|TIMESTAMP(?:_NTZ)?)\b/i.test(c.type));
    const selected = [...numeric, ...dates];
    const terms = ['COUNT(*) AS sampled_rows'];
    selected.forEach((column, i) => {
      const col = quote(column.name);
      terms.push(`COUNT(${col}) AS n${i}_present`, `MIN(${col}) AS n${i}_min`, `MAX(${col}) AS n${i}_max`);
      if (i < numeric.length) terms.push(`AVG(CAST(${col} AS DOUBLE)) AS n${i}_mean`);
    });
    const sample = await statement(`WITH sampled AS (SELECT * FROM ${tableSql(table)} LIMIT 1000) SELECT ${terms.join(', ')} FROM sampled`, table);
    const names = sample.manifest?.schema?.columns;
    const values = sample.result?.data_array?.[0];
    if (!Array.isArray(names) || !Array.isArray(values) || names.length !== values.length) {
      throw fail(table, 'INVALID_RESPONSE: SQL returned no valid aggregate profile.');
    }
    const record = Object.fromEntries(names.map((c, i) => [c.name, values[i]]));
    const sampledRows = Number(record.sampled_rows);
    if (!/^\d+$/.test(String(record.sampled_rows)) || sampledRows > 1000 ||
        selected.some((c, i) => !/^\d+$/.test(String(record[`n${i}_present`])) ||
          Number(record[`n${i}_present`]) > sampledRows || !Object.hasOwn(record, `n${i}_min`) ||
          !Object.hasOwn(record, `n${i}_max`) || (i < numeric.length && !Object.hasOwn(record, `n${i}_mean`)))) {
      throw fail(table, 'INVALID_RESPONSE: SQL returned incomplete or invalid sample metrics.');
    }
    return { table, row_count: String(rowCount), column_count: schema.column_count,
      sample_limit: 1000, sampled_rows: sampledRows, sample_is_random: false,
      metrics: selected.map((c, i) => ({ column: c.name, type: c.type,
        non_null_count: Number(record[`n${i}_present`]), null_count: sampledRows - Number(record[`n${i}_present`]),
        min: record[`n${i}_min`], max: record[`n${i}_max`],
        ...(i < numeric.length ? { mean: record[`n${i}_mean`] } : {}) })),
      scope: 'Row count is exact at its query time. All other metrics describe an unordered sample of at most 1000 rows, not the full table. Tables and queries are not one atomic snapshot.' };
  }

  return {
    async preflight() {
      const data = await cli(['auth', 'profiles']);
      const profiles = Array.isArray(data) ? data : data.profiles;
      const configured = profiles?.find((p) => p.name === binding.profile);
      if (!configured || configured.host?.replace(/\/$/, '') !== host) throw bad('The configured profile does not belong to the configured workspace.');
      const auth = await cli(['auth', 'describe']);
      const method = auth.details?.auth_type;
      if (typeof method !== 'string' || !method ||
          auth.details?.host?.replace(/\/$/, '') !== host) {
        throw bad('The CLI did not confirm the authentication method and workspace. Update Databricks CLI and check the selected profile.');
      }
      if (binding.auth_type && method !== binding.auth_type) {
        throw new ConnectionError('AUTHENTICATION_METHOD_MISMATCH', spec.name, host,
          `The CLI selected ${method}, but the connection requires ${binding.auth_type}.`,
          'Correct the selected profile or authentication environment. Do not substitute another login.');
      }
      await cli(['current-user', 'me']);
      for (const table of binding.tables) {
        const schema = await describe(table);
        await statement(`SELECT 1 AS readable FROM ${tableSql(table)} LIMIT 1`, table);
        for (const column of allowedColumns[table] || []) {
          if (!schema.columns.some((c) => c.name === column &&
              /^(?:DECIMAL|NUMERIC|BIGINT|INT|INTEGER|SMALLINT|TINYINT|FLOAT|DOUBLE|REAL|DATE|TIMESTAMP(?:_NTZ)?)\b/i.test(c.type))) {
            throw bad(`Approved profile column ${column} in ${table} is missing or is not numeric/date data.`);
          }
        }
      }
      return { ok: true, capabilities: ['network', 'account', 'read'], resources: [...binding.tables],
        authentication: { method, profile: binding.profile } };
    },
    async execute(label, payload) {
      let body;
      try { body = JSON.parse(payload); } catch (e) {
        throw new ConnectionError('INVALID_TOOL_REQUEST', spec.name, spec.via,
          'The request must be JSON with operation and table.', 'Use {"operation":"describe"|"profile","table":"catalog.schema.table"}. No raw SQL is accepted.');
      }
      if (!body || !['describe', 'profile'].includes(body.operation) || !binding.tables.includes(body.table) ||
          Object.keys(body).some((k) => !['operation', 'table'].includes(k))) {
        throw new ConnectionError('TOOL_REQUEST_NOT_ALLOWED', spec.name, spec.via,
          'The operation or table is outside the read-only connection contract.',
          'Use describe or profile on an operator-approved table. Ask the operator to approve any additional resource.');
      }
      return body.operation === 'describe' ? describe(body.table) : profile(body.table);
    },
  };
}

module.exports = { create };
