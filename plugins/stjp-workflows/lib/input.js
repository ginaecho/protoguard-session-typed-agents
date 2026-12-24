'use strict';
const { YAML, Ajv } = require('./vendor/input-deps');
const manifestSchema = require('./schemas/manifest.schema.json');
const approvalSchema = require('./schemas/approval.schema.json');
const agt = require('./agt');

const SCHEMA = 'microsoft/agent-governance-toolkit@81a399b82be359d3cb5e5024be6d7bcca764ba8e';
const object = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
let schemaCheck;

function read(source, kind = 'auto') {
  if (typeof source !== 'string' || !source.trim()) return { ok: false, errors: ['The input is empty.'] };
  if (kind === 'protocol' || (kind === 'auto' && /\bglobal\s+protocol\s+\w+\s*\(/.test(source) &&
      !/^\s*[{[]/.test(source) && !/^\s*['"]?(?:steps|agent_control_specification_version)['"]?\s*:/m.test(source))) {
    return { ok: true, kind: 'protocol', source };
  }
  try {
    if (source.length > 1_000_000) throw new Error('The YAML/JSON input exceeds 1,000,000 characters.');
    const doc = YAML.parseDocument(source, { version: '1.2', uniqueKeys: true });
    const problems = [...doc.errors, ...doc.warnings];
    if (problems.length) throw new Error(problems.map((e) => e.message).join('; '));
    const document = doc.toJS({ maxAliasCount: 50 });
    JSON.stringify(document, (key, value) => {
      if (typeof value === 'number' && !Number.isFinite(value)) throw new Error('Non-finite numbers are not supported.');
      return value;
    });
    if (!object(document)) throw new Error('Expected a workflow or governance-policy mapping.');
    const policy = Object.hasOwn(document, 'agent_control_specification_version');
    if (policy && Object.hasOwn(document, 'steps')) throw new Error('A document cannot be both an ACS policy and a workflow.');
    if (!policy && !Array.isArray(document.steps)) {
      const adapted = agt.adapt(document);
      if (adapted) return { ok: true, kind: 'workflow', document: adapted.workflow, source, adaptedFrom: adapted.format, notes: adapted.notes };
      throw new Error('Expected workflow steps (a list), GitHub Actions jobs, agent-sre runbooks, or agent_control_specification_version for an ACS policy.');
    }
    return { ok: true, kind: policy ? 'policy' : 'workflow', document, source };
  } catch (e) {
    return { ok: false, errors: [`Cannot read YAML/JSON: ${e.message}`] };
  }
}

function readWorkflow(source) {
  const r = read(source, 'workflow');
  if (!r.ok) throw new Error(r.errors.join('\n'));
  if (r.kind !== 'workflow') throw new Error('This is a governance policy, not a workflow. Check its structure with stjp check; it has no MPST roles or steps to run.');
  return r.document;
}

function validatePolicy(parsed) {
  if (!schemaCheck) {
    const ajv = new Ajv({ strict: false, allErrors: true, ownProperties: true });
    ajv.addSchema(approvalSchema);
    schemaCheck = ajv.compile(manifestSchema);
  }
  const d = parsed.document;
  const errors = schemaCheck(d) ? [] : schemaCheck.errors.map((e) => `${e.instancePath || '/'} ${e.message}${e.params.additionalProperty ? `: ${e.params.additionalProperty}` : ''}`);
  const unresolved = [];
  const inherited = Array.isArray(d.extends) && d.extends.length > 0;
  for (const ref of Array.isArray(d.extends) ? d.extends : []) {
    unresolved.push({ path: 'extends', reason: `Inherited manifest not loaded: ${typeof ref === 'string' ? ref : ref?.url || '(invalid reference)'}` });
  }
  for (const [name, point] of Object.entries(object(d.intervention_points) ? d.intervention_points : {})) {
    const id = point?.policy?.id;
    if (typeof id === 'string' && !Object.hasOwn(object(d.policies) ? d.policies : {}, id)) {
      const path = `intervention_points.${name}.policy.id`;
      if (inherited) unresolved.push({ path, reason: `Policy ${id} may be inherited; its reference is unresolved.` });
      else errors.push(`${path}: unknown policy ${id}`);
    }
  }
  const approval = d.approval;
  if (object(approval) && object(approval.resolvers) && Object.keys(approval.resolvers).length &&
      typeof approval.default_resolver === 'string' && !Object.hasOwn(approval.resolvers, approval.default_resolver)) {
    errors.push(`approval.default_resolver: unknown resolver ${approval.default_resolver}`);
  }
  for (const [id, policy] of Object.entries(object(d.policies) ? d.policies : {})) {
    unresolved.push({ path: `policies.${id}`, reason: `External ${policy?.type || 'policy'} evaluation is not run; bundles, queries, data and adapters are not verified.` });
  }
  if (d.annotators) unresolved.push({ path: 'annotators', reason: 'Annotator endpoints, models and credentials are not verified.' });
  if (d.approval) unresolved.push({ path: 'approval', reason: 'Host approval resolvers are not executed.' });
  const ok = errors.length === 0;
  return { ok, input: { kind: 'policy', name: typeof d.metadata?.name === 'string' ? d.metadata.name : 'ACS governance policy' },
    source: parsed.source, document: d, scope: 'ACS manifest structure and local policy references only',
    schema: SCHEMA, complete: ok && unresolved.length === 0, unresolved, errors,
    ...(!ok ? { error: errors.join('\n') } : {}),
    validation: { ok, via: 'ACS schema and local references', acceptedAsWritten: ok, noticesAdded: 0, repairPasses: 0 },
    changes: [], diff: [] };
}

function policyLines(r) {
  return [r.ok ? 'STRUCTURE ACCEPTED (not MPST validation or policy execution).' : 'POLICY STRUCTURE REJECTED.',
    ...r.errors, ...r.unresolved.map((u) => `UNRESOLVED ${u.path}: ${u.reason}`), 'Input left unchanged.'];
}

module.exports = { read, readWorkflow, validatePolicy, policyLines };
