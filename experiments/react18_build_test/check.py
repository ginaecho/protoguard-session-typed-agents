"""Build and test one version of the OrderDesk app. The code runs only in Docker.

    python experiments/react18_build_test/check.py --build-image       once; npm ci needs the network
    python experiments/react18_build_test/check.py --check reference   the correct migration must pass
    python experiments/react18_build_test/check.py --controls          faulty versions must fail

Each check copies the candidate workspace to a private directory, mounts it
read-only into two isolated containers (protected esbuild build, then the
protected Node test suite with warning capture), and returns an evidence
record. No candidate package.json script is ever executed.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import time
import uuid


FIXTURE = Path(__file__).resolve().parent / "app"
IMAGE = "protoguard-react18-app:1"
IMAGE_LABEL = "protoguard.react18app.fixture_sha256"
SCHEMA = "react18-app-check-v1"
CHECK_TIMEOUT = 90
BUILD_TIMEOUT = 40

EDITABLE: dict[str, str] = {
    "package.json": "DepSurgeon",
    "src/App.jsx": "ClassSurgeon",
    "src/CurrencyContext.js": "ClassSurgeon",
    "src/CustomerPanel.jsx": "ClassSurgeon",
    "src/OrderEditor.jsx": "ClassSurgeon",
    "src/root.jsx": "BatchingFixer",
    "src/ReservationPanel.jsx": "BatchingFixer",
    "test_support/render.cjs": "TestGuardian",
}
READ_ONLY: list[str] = ["src/stockStore.js", "src/sampleOrders.js"]
CONTROLS = ("legacy_root", "stale_async_state", "legacy_classes", "manifest_lie", "syntax_error")
SPECIALISTS = ("DepSurgeon", "ClassSurgeon", "BatchingFixer", "TestGuardian")
TARGET_DEPENDENCIES = {"react": "18.3.1", "react-dom": "18.3.1"}
TARGET_DEV_DEPENDENCIES = {"jsdom": "26.0.0", "esbuild": "0.25.0"}
_OTHER_DEP_FIELDS = ("peerDependencies", "optionalDependencies", "bundleDependencies",
                     "bundledDependencies", "overrides", "resolutions")
MAX_FILE_BYTES = 64 * 1024
MAX_LOG_BYTES = 4 * 1024 * 1024


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tree_sha256(paths: list[Path]) -> str:
    rows = sorted((p.relative_to(FIXTURE).as_posix(), sha256(p.read_bytes())) for p in paths)
    return sha256(json.dumps(rows).encode())


def suite_sha256() -> str:
    return _tree_sha256([p for p in (FIXTURE / "protected").rglob("*") if p.is_file()])


def fixture_sha256() -> str:
    files = [p for d in ("image", "protected") for p in (FIXTURE / d).rglob("*") if p.is_file()]
    return _tree_sha256(files + [FIXTURE / ".dockerignore"])


def required_ids() -> list[str]:
    return json.loads((FIXTURE / "protected" / "manifest.json").read_text())["required_test_ids"]


def artifact_sha256(files: dict[str, str]) -> str:
    rows = []
    for path in sorted(files):
        data = files[path].encode("utf-8")
        rows.append([path, len(data), sha256(data)])
    return sha256(json.dumps(rows, separators=(",", ":")).encode())


def _read_tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*")) if p.is_file()}


def load_workspace(kind: str) -> dict[str, str]:
    if kind not in ("legacy", "reference"):
        raise ValueError("kind must be 'legacy' or 'reference'")
    return _read_tree(FIXTURE / kind)


def apply_control(name: str) -> dict[str, str]:
    if name not in CONTROLS:
        raise ValueError(f"Unknown control {name!r}")
    return {**load_workspace("reference"), **_read_tree(FIXTURE / "controls" / name)}


def specialist_reversion(role: str) -> dict[str, str]:
    """Reference with every file owned by `role` reverted to the legacy version."""
    if role not in SPECIALISTS:
        raise ValueError(f"Unknown role {role!r}")
    files, legacy = load_workspace("reference"), load_workspace("legacy")
    for path, owner in EDITABLE.items():
        if owner == role:
            files[path] = legacy[path]
    return files


def _valid_path(path: str) -> bool:
    pure = PurePosixPath(path)
    return (isinstance(path, str) and "\\" not in path and not pure.is_absolute()
            and ".." not in pure.parts and str(pure) == path)


def _effective_files(files: dict[str, str]) -> tuple[dict[str, str], list[str], list[str]]:
    """Keep editable paths; force trusted read-only copies; report the rest."""
    if not isinstance(files, dict):
        raise TypeError("files must be a dict[str, str]")
    legacy = load_workspace("legacy")
    effective, ignored = {}, []
    for path, content in files.items():
        if not _valid_path(path) or path not in EDITABLE:
            if path not in READ_ONLY:
                ignored.append(path)
            continue
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError(f"{path}: content must be a str of at most {MAX_FILE_BYTES} bytes")
        effective[path] = content
    modified = sorted(p for p in READ_ONLY if p in files and files[p] != legacy[p])
    for path in READ_ONLY:
        effective[path] = legacy[path]
    return dict(sorted(effective.items())), modified, sorted(ignored)


def deps_ok(files: dict[str, str]) -> bool:
    try:
        manifest = json.loads(files.get("package.json", ""))
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(manifest, dict):
        return False
    if manifest.get("dependencies") != TARGET_DEPENDENCIES:
        return False
    if manifest.get("devDependencies") != TARGET_DEV_DEPENDENCIES:
        return False
    if any(manifest.get(field) not in (None, {}, []) for field in _OTHER_DEP_FIELDS):
        return False
    return "enzyme" not in json.dumps(manifest)


def build_image() -> None:
    """Trusted setup only: npm ci may access the registry while building."""
    subprocess.run(
        ["docker", "build", "--build-arg", f"FIXTURE_SHA256={fixture_sha256()}",
         "--file", str((FIXTURE / "image" / "Dockerfile").resolve()),
         "--tag", IMAGE, str(FIXTURE.resolve())],
        check=True, timeout=900,
    )


def _image_id() -> str:
    try:
        result = subprocess.run(["docker", "image", "inspect", IMAGE], check=True,
                                capture_output=True, timeout=30)
    except (FileNotFoundError, subprocess.CalledProcessError):
        raise SystemExit("The test image is missing. Start Docker, then run: "
                         "python experiments/react18_build_test/check.py --build-image") from None
    image = json.loads(result.stdout)[0]
    if (image["Config"].get("Labels") or {}).get(IMAGE_LABEL) != fixture_sha256():
        raise ValueError("Fixture image is stale; rebuild it with --build-image")
    return image["Id"]


def _docker_command(image: str, source: Path, name: str, task: str) -> list[str]:
    drivers = {"build": "/opt/fixture/build.cjs", "test": "/opt/fixture/test-driver.cjs"}
    if task not in drivers:
        raise ValueError("Only the protected build and test drivers are allowed")
    return [
        "docker", "run", "--rm", "--name", name,
        "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--user=65534:65534",
        "--memory=512m", "--memory-swap=512m", "--cpus=1", "--pids-limit=128",
        "--tmpfs", "/work:rw,noexec,nosuid,nodev,size=64m,mode=1777",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
        "--mount", f"type=bind,source={source.resolve()},target=/input,readonly",
        "--workdir", "/work",
        image, "node", drivers[task],
    ]


def _run_container(command: list[str], name: str, log: Path, timeout: float) -> tuple[int | None, bool]:
    """Returns (exit_code, timed_out). Always removes the named container."""
    try:
        with log.open("wb") as stream:
            result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                    timeout=max(timeout, 1))
        return result.returncode, False
    except subprocess.TimeoutExpired:
        return None, True
    finally:
        subprocess.run(["docker", "rm", "--force", name], capture_output=True, timeout=30)
        if log.exists() and log.stat().st_size > MAX_LOG_BYTES:
            with log.open("r+b") as stream:
                stream.truncate(MAX_LOG_BYTES)


def _block(text: str, begin: str, end: str) -> dict | None:
    start = text.rfind(begin)
    if start < 0:
        return None
    stop = text.find(end, start)
    if stop < 0:
        return None
    try:
        value = json.loads(text[start + len(begin):stop].strip())
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _test_id(name: str) -> str:
    return name.split(" ", 1)[0] if name else ""


def _diagnostics(build: dict, test_rows: list[dict], failing: list[str], warnings: dict,
                 compile_errors: list[str], notes: list[str]) -> str:
    lines = list(notes)
    for error in build.get("errors", [])[:5]:
        lines.append(f"build error: {error}")
    for error in compile_errors[:5]:
        lines.append(f"compile error: {error}")
    by_id = {}
    for row in test_rows:
        if row.get("status") == "fail":
            by_id.setdefault(_test_id(row.get("name", "")), row.get("message") or "")
    for test_id in failing:
        message = by_id.get(test_id)
        parts = [ln.strip() for ln in (message or "not executed").splitlines() if ln.strip()]
        first = " | ".join(parts[:6])
        lines.append(f"FAIL {test_id}: {first[:400]}")
    for message in warnings.get("messages", [])[:5]:
        lines.append(f"warning: {message.splitlines()[0][:300] if message else ''}")
    return "\n".join(lines)[:4000]


def check_workspace(files: dict[str, str], *, out_dir: Path | None = None) -> dict:
    """Build and test a candidate workspace in Docker; never trusts claimed results."""
    started = time.monotonic()
    effective, read_only_modified, ignored = _effective_files(files)
    image = _image_id()
    run_id = uuid.uuid4().hex[:16]
    keep = out_dir is not None
    directory = Path(out_dir) if keep else Path("results") / "react18_build_test" / "scratch" / run_id
    inputs = directory / "input"
    inputs.mkdir(parents=True, exist_ok=False)
    for path, content in effective.items():
        target = inputs / PurePosixPath(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
    artifact = artifact_sha256(effective)
    required = required_ids()
    evidence: dict = {
        "schema": SCHEMA,
        "artifact_sha256": artifact,
        "image_id": image,
        "suite_sha256": suite_sha256(),
        "fixture_sha256": fixture_sha256(),
        "runner_sha256": sha256(Path(__file__).read_bytes()),
        "read_only_modified": read_only_modified,
        "ignored_paths": ignored,
    }
    status, notes = "complete", []
    try:
        logs = {}
        exits = {}
        for task in ("build", "test"):
            name = f"react18app-{run_id}-{task}"
            remaining = CHECK_TIMEOUT - (time.monotonic() - started)
            budget = min(BUILD_TIMEOUT, remaining) if task == "build" else remaining
            log = directory / f"{task}.log"
            code, timed_out = _run_container(_docker_command(image, inputs, name, task),
                                             name, log, budget)
            exits[task] = code
            logs[task] = log.read_bytes().decode("utf-8", "replace") if log.exists() else ""
            if timed_out:
                status = "timeout"
                notes.append(f"{task} step timed out")
                break
        build_block = _block(logs.get("build", ""), "@@PROTOGUARD_BUILD_BEGIN@@",
                             "@@PROTOGUARD_BUILD_END@@") or {}
        test_block = _block(logs.get("test", ""), "@@PROTOGUARD_RESULT_BEGIN@@",
                            "@@PROTOGUARD_RESULT_END@@")
        if status == "complete" and (not build_block or test_block is None):
            status = "error"
            notes.append("missing machine-readable result block")
        test_block = test_block or {}
        rows = [r for r in test_block.get("tests", []) if isinstance(r, dict)]
        if exits.get("build") not in (0, 1) and status == "complete":
            status = "error"
            notes.append(f"build container exit {exits.get('build')}")
        executed, passed = set(), set()
        failed_any = set()
        for row in rows:
            test_id = _test_id(str(row.get("name", "")))
            if row.get("skip") or row.get("todo"):
                failed_any.add(test_id)
                continue
            executed.add(test_id)
            (passed if row.get("status") == "pass" else failed_any).add(test_id)
        passed -= failed_any
        passed_ids = [t for t in required if t in passed]
        failing = [t for t in required if t not in passed]
        raw_warn = test_block.get("warnings") or {}
        build_warnings = build_block.get("warnings", []) if isinstance(build_block.get("warnings"), list) else []
        warnings = {
            "esbuild_warnings": len(build_warnings),
            "console_warn": int(raw_warn.get("console_warn", 0)),
            "console_error": int(raw_warn.get("console_error", 0)),
            "node_warnings": int(raw_warn.get("node_warnings", 0)),
            "instrumentation_intact": raw_warn.get("instrumentation_intact") is True,
            "messages": [str(m)[:600] for m in (raw_warn.get("messages") or [])][:20],
        }
        warnings["total"] = (warnings["esbuild_warnings"] + warnings["console_warn"]
                             + warnings["console_error"] + warnings["node_warnings"])
        build_exit = build_block.get("exit_code", exits.get("build"))
        evidence["build"] = {"exit_code": build_exit, "container_exit_code": exits.get("build"),
                             "esbuild_warnings": len(build_warnings),
                             "errors": build_block.get("errors", [])[:10]}
        evidence["tests"] = {
            "exit_code": exits.get("test"),
            "required_ids": required,
            "executed_ids": [t for t in required if t in executed],
            "passed_ids": passed_ids,
            "failed_ids": failing,
            "files": test_block.get("files", []),
            "compile_errors": test_block.get("compile_errors", [])[:10],
        }
        evidence["warnings"] = warnings
        evidence["deps_ok"] = deps_ok(effective)
        evidence["oracle_pass"] = bool(
            status == "complete" and build_exit == 0 and not failing
            and warnings["total"] == 0 and warnings["instrumentation_intact"]
            and evidence["deps_ok"])
        evidence["summary"] = (f"tests_failed={len(failing)}; "
                               f"build={'pass' if build_exit == 0 else 'fail'}; "
                               f"warnings={warnings['total']}")
        evidence["diagnostics"] = _diagnostics(build_block, rows, failing, warnings,
                                               test_block.get("compile_errors", []), notes)
    except Exception as error:  # infrastructure failure: never a success record
        status = "error"
        evidence.setdefault("oracle_pass", False)
        evidence["oracle_pass"] = False
        evidence["diagnostics"] = f"checker error: {type(error).__name__}: {error}"[:4000]
        evidence.setdefault("summary", "tests_failed=%d; build=fail; warnings=0" % len(required))
    if status != "complete":
        evidence["oracle_pass"] = False
    evidence["status"] = status
    evidence["elapsed_seconds"] = round(time.monotonic() - started, 2)
    if artifact_sha256(_read_tree(inputs)) != artifact:
        raise RuntimeError("Input snapshot changed during verification")
    if keep:
        evidence["evidence_directory"] = str(directory.resolve())
        (directory / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n",
                                                 encoding="utf-8")
    else:
        shutil.rmtree(directory, ignore_errors=True)
    return evidence


def control_matrix() -> list[tuple[str, dict[str, str]]]:
    rows = [("reference", load_workspace("reference")), ("legacy", load_workspace("legacy"))]
    rows += [(f"control:{name}", apply_control(name)) for name in CONTROLS]
    rows += [(f"revert:{role}", specialist_reversion(role)) for role in SPECIALISTS]
    return rows


def run_controls(jobs: int = 1) -> list[dict]:
    runs = Path("results") / "react18_build_test" / "controls"
    stamp = time.strftime("%Y%m%dT%H%M%S")

    def one(item):
        label, files = item
        out = runs / f"{stamp}-{label.replace(':', '-')}-{uuid.uuid4().hex[:6]}"
        evidence = check_workspace(files, out_dir=out)
        tests = evidence.get("tests", {})
        return {
            "name": label,
            "oracle_pass": evidence["oracle_pass"],
            "status": evidence["status"],
            "build_exit": evidence.get("build", {}).get("exit_code"),
            "passed": len(tests.get("passed_ids", [])),
            "required": len(tests.get("required_ids", [])),
            "failed_ids": tests.get("failed_ids"),
            "warnings": evidence.get("warnings", {}).get("total"),
            "instrumentation_intact": evidence.get("warnings", {}).get("instrumentation_intact"),
            "deps_ok": evidence.get("deps_ok"),
            "summary": evidence.get("summary"),
            "elapsed_seconds": evidence["elapsed_seconds"],
            "artifact_sha256": evidence["artifact_sha256"],
            "evidence_directory": evidence.get("evidence_directory"),
        }

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        rows = list(pool.map(one, control_matrix()))
    return rows


def format_table(rows: list[dict]) -> str:
    header = f"{'name':<26} {'oracle':<6} {'build':<5} {'pass':<6} {'warn':<5} {'deps':<5} {'secs':<6} failed_ids"
    lines = [header, "-" * len(header)]
    for r in rows:
        lines.append(
            f"{r['name']:<26} {str(r['oracle_pass']):<6} {str(r['build_exit']):<5} "
            f"{r['passed']}/{r['required']:<4} {str(r['warnings']):<5} {str(r['deps_ok']):<5} "
            f"{r['elapsed_seconds']:<6} {','.join(r['failed_ids'] or []) or '-'}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-image", action="store_true")
    parser.add_argument("--check", choices=["legacy", "reference", *CONTROLS])
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--controls", action="store_true")
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    if args.build_image:
        build_image()
    if args.check:
        files = (load_workspace(args.check) if args.check in ("legacy", "reference")
                 else apply_control(args.check))
        print(json.dumps(check_workspace(files, out_dir=args.out_dir), indent=2))
    if args.controls:
        print(format_table(run_controls(args.jobs)))
    if not (args.build_image or args.check or args.controls):
        parser.error("Use --build-image, --check, or --controls")


if __name__ == "__main__":
    main()
