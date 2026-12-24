'use strict';
// Trusted build driver: bundle the candidate browser entry point with esbuild.
// Candidate package.json scripts are never executed.
const esbuild = require('esbuild');

const BEGIN = '@@PROTOGUARD_BUILD_BEGIN@@';
const END = '@@PROTOGUARD_BUILD_END@@';

function text(message) {
  const loc = message.location;
  const where = loc ? `${loc.file}:${loc.line}:${loc.column}: ` : '';
  return `${where}${message.text}`.slice(0, 500);
}

async function main() {
  const result = { exit_code: 1, warnings: [], errors: [] };
  try {
    const out = await esbuild.build({
      entryPoints: ['/input/src/root.jsx'],
      bundle: true,
      platform: 'browser',
      format: 'esm',
      jsx: 'automatic',
      loader: { '.js': 'jsx' },
      nodePaths: ['/opt/fixture/node_modules'],
      outfile: '/work/build/app.js',
      logLevel: 'silent',
      write: true,
    });
    result.warnings = out.warnings.map(text);
    result.errors = out.errors.map(text);
    result.exit_code = out.errors.length === 0 ? 0 : 1;
  } catch (error) {
    result.warnings = (error.warnings || []).map(text);
    result.errors = (error.errors || [{ text: String(error && error.message) }]).map(text);
  }
  for (const line of result.errors) console.log(`build error: ${line}`);
  for (const line of result.warnings) console.log(`build warning: ${line}`);
  console.log(BEGIN);
  console.log(JSON.stringify(result));
  console.log(END);
  process.exitCode = result.exit_code;
}

main();
