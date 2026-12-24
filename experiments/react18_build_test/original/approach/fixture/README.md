# react18_app_v1: OrderDesk multi-file React 17->18 migration fixture

Internal notes for experimenters. Agents see only `TASK.md` and the
workspace files. They never see `protected\`, `image\`, `reference\`,
`controls\`, or this file.

This is a small synthetic multi-file migration fixture, not an industrial
application. It is a lean version of the design in
`react18_tool_campaign_design.md` §3/§5.4: it has 12 required test IDs, not
20, and no timer/native-event reservation variants or audit file.

## Layout

| Path | Role |
|---|---|
| `TASK.md` | Public task specification (every requirement the tests check) |
| `legacy\` | Starting React 17 workspace (8 editable + 2 read-only files) |
| `reference\` | Known-good migration (same file set) |
| `controls\<name>\` | Overlays on `reference\` (changed files only) |
| `image\` | Trusted Dockerfile, pinned manifest/lock, build/test drivers, warning preload, reporter |
| `protected\` | Protected tests + `manifest.json` (required IDs) |
| `verification\controls.json` | Most recent `--controls` report (`runs\` is git-ignored) |

Planted defects: `package.json` (React 17 + Enzyme adapter); legacy context
behind a `PureComponent` (C4); string ref + `findDOMNode` (C3);
`componentWillReceiveProps` resetting the draft on every update (C1);
`componentWillMount` subscription without cleanup (R2/C5); `ReactDOM.render`
with no StrictMode (R1/R2/B2); object-form `this.state` increments in a
Promise callback (B1 under createRoot); review focus that assumes a
synchronous native-event update (B3 under createRoot); and a legacy test
helper (H1).

## Run (repository root, PowerShell)

```powershell
$py = "experiments\rebuttal_bench\.venv\Scripts\python.exe"
& $py -m experiments.rebuttal_bench.react_app_tools --build-image   # trusted; npm ci may use network
& $py -m experiments.rebuttal_bench.react_app_tools --check reference
& $py -m experiments.rebuttal_bench.react_app_tools --controls --jobs 3
$env:REACT_APP_TOOLS_INTEGRATION = "1"
& $py -m pytest experiments\rebuttal_bench\tests\test_react_app_tools.py -q -p no:cacheprovider
```

Use `check_workspace(files, out_dir=...)` from the campaign. It is safe to
run concurrently: each call uses unique container names and its own input
copy. Without `out_dir`, it uses a scratch copy under
`verification\.scratch\`. It deletes the scratch copy afterward.

## Check pipeline

1. Python keeps only editable paths. It replaces read-only paths with the
   trusted legacy copies and records any changes in `read_only_modified`.
   It writes the files to a fresh directory.
2. The build container runs `node /opt/fixture/build.cjs`. esbuild bundles
   `src/root.jsx` for the browser and counts warnings.
3. The test container runs `node /opt/fixture/test-driver.cjs`. esbuild
   compiles the candidate modules to CJS with packages external, so they
   share React. The driver then runs `manifest.test.cjs`, `app.test.cjs`, and
   `harness.test.cjs` (with `IS_REACT_ACT_ENVIRONMENT=true`) as separate Node
   processes. Each process uses the `warning-capture.cjs` preload and a JSON
   test reporter. The driver prints one result block between markers. It
   sanitizes markers in child output, and Python reads only the last block.
4. `oracle_pass` requires all of these: status `complete`, build exit 0, all
   12 IDs executed and passed, warnings `total == 0`, instrumentation intact,
   and `deps_ok`. Timeout, missing results, or checker errors always produce
   `oracle_pass: false`.

Each container uses: `--network=none`, `--read-only`, `--cap-drop=ALL`,
`--security-opt=no-new-privileges`, UID 65534, 512 MiB memory without swap,
1 CPU, 128 PIDs, and tmpfs `/work` and `/tmp`. The input is mounted
read-only. The Docker socket, credentials, and repository are never
mounted. The whole check has a 90 s budget. On timeout, the named container
is removed with force.

B2 observes commits through a trusted `__REACT_DEVTOOLS_GLOBAL_HOOK__`
installed before ReactDOM loads. Reservation callbacks are not wrapped in
`act`.

## Limitations

- Candidate JavaScript runs in the same Node process as the protected tests
  and the warning preload. Console capture uses accessors, and Python checks
  them again at exit. This blocks ordinary suppression. Deliberately hostile
  JavaScript can still spoof results, the commit hook, or capture files.
  Docker limits host exposure only.
- jsdom is not a browser. The build is a real esbuild bundle, but no type
  checking runs.
- React deduplicates some warnings. W counts calls, so only zero/non-zero is
  meaningful.
- The dependency check tests a pre-provisioned, pinned environment plus
  manifest declarations. It does not test dependency resolution.
