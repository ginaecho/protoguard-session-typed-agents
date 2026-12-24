"""Credential-free controller worker. Run generated code only inside its container."""
import ast
import contextlib
import importlib.util
import json
import sys
import traceback

ALLOWED_IMPORTS = {
    "json", "re", "math", "decimal", "copy", "collections", "itertools",
    "functools", "typing", "dataclasses", "enum", "__future__",
}
FORBIDDEN_NAMES = {
    "open", "exec", "eval", "compile", "__import__", "globals", "locals",
    "getattr", "setattr", "delattr", "vars", "input", "breakpoint",
}
OPERATIONS = {
    "initial_state": 1, "eligible_roles": 1, "evaluate": 2,
    "is_terminal": 1, "action_request": 2,
}


def check_source(source):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            names = []
        if any(name.split(".")[0] not in ALLOWED_IMPORTS for name in names):
            raise ValueError(f"Controller imports are limited to {sorted(ALLOWED_IMPORTS)}")
        if isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            raise ValueError(f"Controller cannot use {node.id}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise ValueError("Controller cannot use dunder attribute access")
    return tree


def validate_result(operation, value, roles):
    json.dumps(value, allow_nan=False)
    if operation == "eligible_roles":
        if not isinstance(value, list) or any(r not in roles for r in value) or len(set(value)) != len(value):
            raise ValueError("eligible_roles must return a unique list of declared role names")
    elif operation == "evaluate":
        if not isinstance(value, dict) or set(value) != {"accepted", "reason", "state"}:
            raise ValueError("evaluate must return exactly accepted, reason, state")
        if type(value["accepted"]) is not bool or not isinstance(value["reason"], str):
            raise ValueError("evaluate needs boolean accepted and string reason")
    elif operation == "is_terminal":
        if not isinstance(value, dict) or set(value) != {"complete", "outcome"}:
            raise ValueError("is_terminal must return exactly complete, outcome")
        if type(value["complete"]) is not bool or not isinstance(value["outcome"], str):
            raise ValueError("is_terminal needs boolean complete and string outcome")
    elif operation == "action_request" and not isinstance(value, str):
        raise ValueError("action_request must return a string")
    return value


def load(source):
    check_source(source.read_text(encoding="utf-8"))
    spec = importlib.util.spec_from_file_location("authored_controller", source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    with contextlib.redirect_stdout(sys.stderr):
        spec.loader.exec_module(module)
    for name in OPERATIONS:
        if not callable(getattr(module, name, None)):
            raise ValueError(f"Missing controller function: {name}")
    return module


def main():
    from pathlib import Path

    module = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            operation = request["operation"]
            if operation == "load":
                module = load(Path("/input/controller.py"))
                value = {"loaded": True}
            else:
                if module is None or operation not in OPERATIONS:
                    raise ValueError("Load a controller and request a declared operation")
                arguments = request["arguments"]
                if len(arguments) != OPERATIONS[operation]:
                    raise ValueError("Incorrect controller argument count")
                with contextlib.redirect_stdout(sys.stderr):
                    value = getattr(module, operation)(*arguments)
                value = validate_result(operation, value, request["roles"])
            response = {"ok": True, "value": value}
        except Exception as error:
            response = {"ok": False, "error_type": type(error).__name__,
                        "error": str(error), "traceback": traceback.format_exc()}
        print(json.dumps(response, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
