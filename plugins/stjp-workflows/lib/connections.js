'use strict';
const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');
const { projectRoot } = require('./paths');

function redact(value) {
  return String(value).replace(/Bearer\s+\S+/gi, 'Bearer <REDACTED>')
    .replace(/\bdapi[a-z0-9]{10,}/gi, '<REDACTED>')
    .replace(/((?:access_token|refresh_token|password|secret|api_key)["']?\s*[:=]\s*["']?)[^\s"',;}]+/gi, '$1<REDACTED>')
    .slice(0, 1200);
}

class ConnectionError extends Error {
  constructor(code, role, resource, reason, remediation) {
    super(`[${code}] ${role} (${resource}): ${redact(reason)} Next: ${redact(remediation)}`);
    this.name = 'ConnectionError';
    this.code = code;
    this.connectionFailure = true;
    this.diagnostic = { code, role, resource, reason: redact(reason), remediation: redact(remediation) };
  }
}

function failure(spec, error) {
  if (error.connectionFailure) return error;
  return new ConnectionError(error.code === 'ACCESS_DENIED' ? error.code : 'CONNECTION_FAILED',
    spec.name, spec.via, error.message, 'Check this connection with its operator. No simulated result was substituted.');
}

function providerError(spec, resource, message) {
  let code = 'CONNECTION_FAILED';
  let remedy = 'Check the resource, network route, and connector configuration with its operator.';
  if (/401|UNAUTHENTICATED|invalid.token|expired|refresh.token|authentication|login|credentials/i.test(message)) {
    code = 'AUTHENTICATION_REQUIRED';
    remedy = 'Authenticate the configured runtime identity again. For Databricks, run databricks auth login --host <workspace-url> --profile <configured-profile>.';
  } else if (/403|PERMISSION_DENIED|INSUFFICIENT_PERMISSIONS|INSUFFICIENT_PRIVILEGES|access.denied|not.authorized/i.test(message)) {
    code = 'ACCESS_DENIED';
    remedy = 'Ask the resource owner to grant the configured runtime identity the required access. For Databricks SQL, check warehouse CAN USE and table SELECT access. For hive_metastore, ask its administrator which legacy access-control mode applies; do not assume Unity Catalog grants.';
  } else if (/404|TABLE_OR_VIEW_NOT_FOUND|RESOURCE_DOES_NOT_EXIST|NOT_FOUND/i.test(message)) {
    code = 'RESOURCE_NOT_VISIBLE';
    remedy = 'Confirm the resource name and visibility with its owner. A hidden resource is not proof that it does not exist.';
  }
  return new ConnectionError(code, spec.name, resource, message, remedy);
}

function runJson(argv, context, { input, env, timeout = 60000 } = {}) {
  return new Promise((resolve, reject) => {
    execFile(argv[0], argv.slice(1), { input, env, timeout, encoding: 'utf8', windowsHide: true,
      maxBuffer: 8 * 1024 * 1024 }, (error, stdout, stderr) => {
      if (error) {
        if (error.code === 'ENOENT') return reject(new ConnectionError('CONNECTOR_NOT_INSTALLED',
          context.name, context.via, 'The configured executable was not found.',
          'Install the connector executable or correct its operator-configured path.'));
        if (error.killed) return reject(new ConnectionError('CONNECTION_TIMEOUT', context.name, context.via,
          'The connector command exceeded its time limit.', 'Check connectivity and authentication, then retry the preflight.'));
        return reject(providerError(context, context.via, stderr || 'The connector command failed.'));
      }
      try { resolve(JSON.parse(stdout)); } catch (e) {
        reject(new ConnectionError('INVALID_CONNECTOR_RESPONSE', context.name, context.via,
          'The connector did not return JSON.', 'Make the connector return its documented JSON response. Do not return credentials.'));
      }
    }).stdin?.end(input);
  });
}

const TYPES = ['mcp', 'script', 'function', 'databricks', 'command'];
const JOB_TYPES = ['mcp', 'script', 'function'];
const connectionsFile = () => process.env.STJP_CONNECTIONS_FILE || path.join(projectRoot(), 'connections.json');

function readBindings() {
  const file = connectionsFile();
  if (!fs.existsSync(file)) return {};
  let bindings;
  try { bindings = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')); } catch (e) {
    throw new ConnectionError('INVALID_CONNECTION_CONFIGURATION', 'Connections', file,
      'The operator connection file is not valid JSON.', 'Correct connections.json. Never put credentials in this file.');
  }
  if (!bindings || typeof bindings !== 'object' || Array.isArray(bindings)) {
    throw new ConnectionError('INVALID_CONNECTION_CONFIGURATION', 'Connections', file,
      'The connection file must map runtime names to connection settings.', 'Use an object such as {"search":{"type":"command",...}}.');
  }
  return bindings;
}

function checkedCommand(argv, spec) {
  if (!Array.isArray(argv) || !argv.length || !argv.every((v) => typeof v === 'string' && v.length)) {
    throw new ConnectionError('INVALID_CONNECTION_CONFIGURATION', spec.name, spec.via,
      'A command must be a nonempty array of executable and arguments.',
      'Configure command and preflight arrays in the operator connection file. Shell commands are not accepted.');
  }
  return argv;
}

function commandConnection(spec, binding) {
  const command = checkedCommand(binding.command, spec);
  const preflight = checkedCommand(binding.preflight, spec);
  const resultOf = (response) => {
    if (!response || response.ok !== true) {
      throw new ConnectionError(response?.code || 'CONNECTION_FAILED', spec.name, spec.via,
        response?.reason || 'The connector did not explicitly confirm success.',
        response?.remediation || 'Ask the connector operator to correct access or configuration.');
    }
    return response;
  };
  return {
    async preflight() { return resultOf(await runJson(preflight, spec)); },
    async execute(label, payload) {
      const response = resultOf(await runJson(command, spec, { input: JSON.stringify({ role: spec.name, label, payload }) }));
      if (!Object.hasOwn(response, 'result')) throw new ConnectionError('INVALID_CONNECTOR_RESPONSE', spec.name, spec.via,
        'The successful connector response has no result.', 'Return {"ok":true,"result":...} from the execution command.');
      return response.result;
    },
  };
}

// projectDir: the folder that relative paths and declared MCP servers are read from (default: the project folder)
function connect(spec, bindings = readBindings(), { projectDir } = {}) {
  const binding = bindings[spec.via];
  if (!binding || typeof binding !== 'object' || Array.isArray(binding)) {
    throw new ConnectionError('CONNECTION_NOT_CONFIGURED', spec.name, spec.via,
      'No real connection is configured for this runtime tool.',
      `Link it with: stjp link ${spec.via} --mcp <server> --tool <tool> | --script <file> | --function <file>:<name>, or configure "${spec.via}" in .stjp/connections.json (or STJP_CONNECTIONS_FILE). Explicit mock executors are for simulation only.`);
  }
  // a process role is a job: a link that reports whether the call failed can choose its outcome;
  // a command connector can serve one only as a plain request and reply (mode "request_reply")
  const requestReply = binding.type === 'command' && binding.mode === 'request_reply';
  if (spec.kind === 'process' && !JOB_TYPES.includes(binding.type) && !requestReply) {
    throw new ConnectionError('UNSUPPORTED_PROCESS_CONNECTION', spec.name, spec.via,
      'This link type cannot run a process.',
      `Link the process to one of: ${JOB_TYPES.join(', ')} (stjp link), use local_process, or explicitly select mode "request_reply" for a synchronous command connector. Do not substitute a mock.`);
  }
  let adapter;
  if (binding.type === 'command') adapter = commandConnection(spec, binding);
  else if (binding.type === 'databricks') adapter = require('./connectors/databricks').create(spec, binding);
  else if (binding.type === 'mcp') adapter = require('./connectors/mcp').create(spec, binding, projectDir);
  else if (binding.type === 'script' || binding.type === 'function') adapter = require('./connectors/local')[binding.type](spec, binding, projectDir);
  else throw new ConnectionError('UNSUPPORTED_CONNECTOR', spec.name, spec.via,
    'The configured connector type is not supported.', `Use one of: ${TYPES.join(', ')}.`);
  let ready = false;
  return {
    async preflight() {
      if (ready) return;
      const report = await adapter.preflight();
      if (!Array.isArray(report.capabilities)) throw new ConnectionError('INVALID_CONNECTOR_RESPONSE', spec.name, spec.via,
        'The preflight did not return a capabilities array.', 'Return {"ok":true,"capabilities":[...]} with the capabilities actually checked.');
      const missing = (spec.needs || []).filter((n) => !(report.capabilities || []).includes(n));
      if (missing.length) throw new ConnectionError('CAPABILITY_UNAVAILABLE', spec.name, spec.via,
        `The preflight did not confirm: ${missing.join(', ')}.`, 'Grant the required capability or correct the connection. Do not remove a real requirement to bypass this check.');
      ready = true;
      return report;
    },
    // one call: { failed, result }. A failed call is still data for the role that asked (a tool
    // error, a script's nonzero exit); a lost connection or a denied access throws instead.
    async run(label, payload, signal) {
      if (!ready) throw new ConnectionError('PREFLIGHT_REQUIRED', spec.name, spec.via,
        'This connection has not passed preflight.', 'Run the connection preflight before starting any role.');
      if (adapter.run) return adapter.run(label, payload, signal);
      return { failed: false, result: await adapter.execute(label, payload) };
    },
    async execute(label, payload) { return (await this.run(label, payload)).result; },
    close() { if (adapter.close) adapter.close(); },
    requestReply,
  };
}

// writes one link in the operator's connection file (stjp link)
function saveBinding(name, binding) {
  const bindings = readBindings();
  bindings[name] = binding;
  require('./paths').writeJson(connectionsFile(), bindings);
  return connectionsFile();
}

module.exports = { ConnectionError, JOB_TYPES, TYPES, connect, connectionsFile, failure, providerError, readBindings, redact, runJson, saveBinding };
