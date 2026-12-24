'use strict';
// Agent Service conversations are retained for portal audit. Project APIs use the ai.azure.com token audience.
const childProcess = require('child_process');
const crypto = require('crypto');

const tokens = new Map();
const agents = new Map();
const VERSION = 'v1';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function azureToken(env = process.env, resource = 'https://cognitiveservices.azure.com') {
  const key = `${resource}:${env.STJP_AZURE_CONFIG_DIR || env.AZURE_CONFIG_DIR || ''}`;
  const cached = tokens.get(key);
  if (cached && Date.now() - cached.at < 20 * 60 * 1000) return cached.value;
  const r = childProcess.spawnSync(`az account get-access-token --resource ${resource} --query accessToken -o tsv`,
    { encoding: 'utf8', shell: true, timeout: 60000,
      env: { ...env, ...(env.STJP_AZURE_CONFIG_DIR ? { AZURE_CONFIG_DIR: env.STJP_AZURE_CONFIG_DIR } : {}) } });
  if (r.status !== 0 || !(r.stdout || '').trim()) throw new Error('Azure CLI token acquisition failed; check az login');
  const value = r.stdout.trim();
  tokens.set(key, { value, at: Date.now() });
  return value;
}

function settings(env = process.env) {
  const endpoint = String(env.AZURE_AI_PROJECT_ENDPOINT || '').replace(/\/+$/, '');
  if (!/^https:\/\/[^/]+\/api\/projects\/[^/?#]+$/.test(endpoint)) {
    throw new Error('Foundry needs AZURE_AI_PROJECT_ENDPOINT=https://<resource>.services.ai.azure.com/api/projects/<project>');
  }
  const model = env.STJP_REFEREE_MODEL || env.AZURE_OPENAI_DEPLOYMENT;
  if (!model) throw new Error('Foundry needs STJP_REFEREE_MODEL or AZURE_OPENAI_DEPLOYMENT');
  return { endpoint, model };
}

async function request(cfg, route, method, body, env, allowExisting = false) {
  for (let attempt = 0; attempt < 3; attempt++) {
    const auth = azureToken(env, 'https://ai.azure.com');
    const res = await fetch(`${cfg.endpoint}${route}${route.includes('?') ? '&' : '?'}api-version=${VERSION}`, {
      method, signal: AbortSignal.timeout(180000),
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth}` },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    if (res.ok) return res.json();
    if (res.status === 409 && allowExisting) return null;
    if (res.status === 401) tokens.clear();
    if (![401, 429, 500, 502, 503, 504].includes(res.status) || attempt === 2) {
      throw new Error(`Foundry Agent Service HTTP ${res.status}`);
    }
    await sleep(500 * 2 ** attempt);
  }
}

async function generate(system, prompt, env = process.env) {
  const cfg = settings(env);
  const digest = crypto.createHash('sha256').update(system).digest('hex').slice(0, 12);
  const key = `${cfg.endpoint}:${cfg.model}:${digest}:${env.STJP_AZURE_CONFIG_DIR || env.AZURE_CONFIG_DIR || ''}`;
  if (!agents.has(key)) {
    const name = `stjp-conflict-${cfg.model}-${digest}`.replace(/[^a-zA-Z0-9-]/g, '-');
    const created = (async () => {
      const agent = await request(cfg, '/agents', 'POST', {
        name, definition: { kind: 'prompt', model: cfg.model, instructions: system, tools: [] },
      }, env, true);
      if (agent) return agent.name;
      const existing = await request(cfg, `/agents/${encodeURIComponent(name)}`, 'GET', undefined, env);
      const definition = existing.versions && existing.versions.latest && existing.versions.latest.definition;
      if (!definition || definition.kind !== 'prompt' || definition.model !== cfg.model ||
          definition.instructions !== system || !Array.isArray(definition.tools) || definition.tools.length) {
        throw new Error(`Foundry agent ${name} already exists with a different definition`);
      }
      return existing.name;
    })();
    agents.set(key, created);
    created.catch(() => agents.delete(key));
  }
  const agent = await agents.get(key);
  const base = `/agents/${encodeURIComponent(agent)}/endpoint/protocols/openai`;
  const conversation = await request(cfg, `${base}/conversations`, 'POST', {}, env);
  const response = await request(cfg, `${base}/responses`, 'POST', {
    conversation: conversation.id, input: [{ role: 'user', content: prompt }],
  }, env);
  if (response.status !== 'completed') throw new Error(`Foundry response ${response.status}; conversation=${conversation.id}, response=${response.id}`);
  const text = (response.output || []).filter((m) => m.type === 'message')
    .flatMap((m) => m.content || []).filter((c) => c.type === 'output_text').map((c) => c.text).join('\n');
  if (!text) throw new Error(`Foundry completed without text; conversation=${conversation.id}, response=${response.id}`);
  return { text, usage: response.usage || {}, conversation_id: conversation.id, response_id: response.id, model: cfg.model };
}

module.exports = { azureToken, generate, settings };
