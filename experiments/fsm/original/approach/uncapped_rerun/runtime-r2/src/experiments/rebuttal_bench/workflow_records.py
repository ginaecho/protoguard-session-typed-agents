"""Persist native workflows and bind VM runs to their exact source and C1 inputs."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)


def copy_artifacts(folder: Path, files: dict[str, Path]) -> dict:
    bindings = {}
    for alias, source in files.items():
        relative = PurePosixPath(alias.replace("\\", "/"))
        if relative.is_absolute() or ".." in relative.parts or ":" in alias or str(relative) == ".":
            raise ValueError(f"Invalid artifact name: {alias}")
        data = source.read_bytes()
        target = folder.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
        bindings[relative.as_posix()] = {"sha256": digest(data), "bytes": len(data)}
    return bindings


def record_workflow(folder: Path, *, framework: str, package_version: str,
                    native_graph: dict | None, sources: dict[str, Path],
                    inputs: dict[str, Path], authoring: dict, native_validation: dict) -> dict:
    if framework not in ("maf", "langgraph") or not sources or not inputs:
        raise ValueError("A native workflow needs its framework, source, and input artifacts")
    if type(native_validation.get("accepted")) is not bool:
        raise ValueError("Record the actual native build/compile outcome")
    if native_validation["accepted"] and native_graph is None:
        raise ValueError("An accepted native workflow needs its topology export")
    folder.mkdir(parents=True, exist_ok=False)
    source_bindings = copy_artifacts(folder / "source", sources)
    input_bindings = copy_artifacts(folder / "inputs", inputs)
    graph_data = json.dumps(native_graph, sort_keys=True, allow_nan=False).encode("utf-8")
    with (folder / "native-graph.json").open("xb") as stream:
        stream.write(graph_data)
    identity = {
        "framework": framework, "package_version": package_version,
        "sources": source_bindings, "inputs": input_bindings,
        "graph_sha256": digest(graph_data), "native_validation": native_validation,
    }
    record = {
        **identity,
        "workflow_id": digest(json.dumps(identity, sort_keys=True, allow_nan=False).encode("utf-8")),
        "authoring": authoring,
        "formal_validation": "none_for_native_baseline",
        "topology_requires_recorded_executable_source": True,
    }
    write_json(folder / "workflow-record.json", record)
    return record


def bind_run(run_folder: Path, workflow_folder: Path) -> dict:
    record = json.loads((workflow_folder / "workflow-record.json").read_text(encoding="utf-8"))
    if not record["native_validation"]["accepted"]:
        raise ValueError("Cannot execute a workflow rejected by its native builder")
    for group in ("sources", "inputs"):
        directory = "source" if group == "sources" else "inputs"
        for alias, binding in record[group].items():
            path = workflow_folder / directory / alias
            if not path.resolve().is_relative_to((workflow_folder / directory).resolve()):
                raise ValueError("Workflow artifact escapes its recorded directory")
            if digest(path.read_bytes()) != binding["sha256"]:
                raise ValueError(f"Recorded workflow/input drift: {group}/{alias}")
    if digest((workflow_folder / "native-graph.json").read_bytes()) != record["graph_sha256"]:
        raise ValueError("Native topology export changed after recording")
    identity = {key: record[key] for key in
                ("framework", "package_version", "sources", "inputs", "graph_sha256", "native_validation")}
    if digest(json.dumps(identity, sort_keys=True, allow_nan=False).encode("utf-8")) != record["workflow_id"]:
        raise ValueError("Workflow identity does not match its recorded definition")
    run_folder.mkdir(parents=True, exist_ok=True)
    binding = {"workflow_id": record["workflow_id"], "framework": record["framework"],
               "workflow_record": str(workflow_folder / "workflow-record.json"),
               "inputs": record["inputs"], "sources": record["sources"]}
    write_json(run_folder / "workflow-binding.json", binding)
    return binding
