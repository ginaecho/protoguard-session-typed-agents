#!/usr/bin/env node
'use strict';
// Builds lib/vendor/jsdom.js: jsdom and its dependencies in one file.
// Why: `require('jsdom')` opens about 940 module files. On Windows with antivirus scanning
// that takes 7 s warm and up to a minute cold, and every `stjp plan` or `stjp check` pays it,
// because each command is a new process. One file loads in well under a second.
//   npm install --no-save esbuild && node scripts/build-jsdom-bundle.js
const fs = require('fs');
const path = require('path');

// jsdom reads one data file relative to its own folder; inline it
const inlineStylesheet = {
  name: 'inline-default-stylesheet',
  setup(build) {
    // css-tree loads JSON through createRequire(import.meta.url); make it a plain require so the
    // JSON is bundled too
    build.onLoad({ filter: /css-tree[\\/]lib[\\/](data-patch|data|version)\.js$/ }, (args) => {
      const src = fs.readFileSync(args.path, 'utf8');
      const replaced = src.replace(/import \{ createRequire \} from 'module';\s*/, '')
        .replace(/const require = createRequire\(import\.meta\.url\);\s*/, '');
      if (replaced === src) throw new Error(`could not rewrite ${args.path}; css-tree changed`);
      return { contents: replaced, loader: 'js', resolveDir: path.dirname(args.path) };
    });
    // synchronous XMLHttpRequest needs a worker file next to jsdom; nuScr never uses it
    build.onLoad({ filter: /XMLHttpRequest-impl\.js$/ }, (args) => {
      const src = fs.readFileSync(args.path, 'utf8');
      const replaced = src.replace('require.resolve("./xhr-sync-worker.js")', 'null');
      if (replaced === src) throw new Error('could not stub xhr-sync-worker.js; jsdom changed');
      return { contents: replaced, loader: 'js', resolveDir: path.dirname(args.path) };
    });
    build.onLoad({ filter: /computed-style\.js$/ }, (args) => {
      const src = fs.readFileSync(args.path, 'utf8');
      const css = fs.readFileSync(path.resolve(path.dirname(args.path), '../../../browser/default-stylesheet.css'), 'utf8');
      const replaced = src.replace(/fs\.readFileSync\(\s*path\.resolve\(__dirname,\s*"\.\.\/\.\.\/\.\.\/browser\/default-stylesheet\.css"\),?\s*\{?\s*encoding:\s*"utf-8"\s*\}?\s*\)/,
        JSON.stringify(css));
      if (replaced === src) throw new Error('could not inline default-stylesheet.css; jsdom changed');
      return { contents: replaced, loader: 'js' };
    });
  },
};

async function buildBundle(root = path.dirname(__dirname),
  out = path.join(root, 'lib', 'vendor', 'jsdom.js'), esbuild = require('esbuild')) {
  const jsdomPkg = require(path.join(root, 'node_modules', 'jsdom', 'package.json'));
  const result = await esbuild.build({
    absWorkingDir: root, metafile: true,
    stdin: { contents: "module.exports = require('jsdom');", resolveDir: root, loader: 'js' },
    bundle: true, platform: 'node', target: 'node18', format: 'cjs', minify: true, legalComments: 'eof',
    external: ['canvas', 'bufferutil', 'utf-8-validate', './xhr-sync-worker.js'],
    // some dependencies are ES modules that call createRequire(import.meta.url)
    define: { 'import.meta.url': '__stjpImportMetaUrl' },
    banner: { js: "var __stjpImportMetaUrl = require('url').pathToFileURL(__filename).href;" },
    plugins: [inlineStylesheet], outfile: out, logLevel: 'error',
  });
  const body = fs.readFileSync(out, 'utf8');
  fs.writeFileSync(out, `// jsdom ${jsdomPkg.version} and its dependencies, bundled by scripts/build-jsdom-bundle.js.\n` +
    '// jsdom: MIT license, https://github.com/jsdom/jsdom. Each dependency keeps its own license.\n' + body);
  console.log(`wrote ${path.relative(root, out)} (${(fs.statSync(out).size / 1e6).toFixed(1)} MB)`);
  return result.metafile;
}

module.exports = { buildBundle };
if (require.main === module) buildBundle().catch((error) => { console.error(error); process.exitCode = 1; });
