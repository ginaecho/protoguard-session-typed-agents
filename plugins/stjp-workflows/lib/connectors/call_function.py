"""Calls one function of a Python file for a linked tool or process role (connectors/local.js).

    python call_function.py check <file.py> <function>    the file defines the function (read, not run)
    python call_function.py call  <file.py> <function>    stdin: {"role", "label", "payload"}

The request payload is the argument: a JSON object whose keys fit the function's parameters is
passed as keyword arguments, anything else as one argument. The last line of stdout is the reply,
{"ok": true, "result": ...} or {"ok": false, "error": ...}; what the function prints goes to stderr.
"""
import ast
import asyncio
import importlib.util
import inspect
import json
import os
import sys


def main():
    mode, file, name = sys.argv[1:4]
    out = sys.stdout
    sys.stdout = sys.stderr

    def reply(value):
        out.write("\n" + json.dumps(value, default=str) + "\n")

    if mode == "check":
        with open(file, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        names = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names.update((a.asname or a.name).split(".")[0] for a in node.names)
            elif isinstance(node, ast.Assign):
                names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        return reply({"ok": True} if name in names else {"ok": False, "error": "defined at the top level: " + ", ".join(sorted(names))})

    request = json.loads(sys.stdin.read())
    sys.path.insert(0, os.path.dirname(os.path.abspath(file)))
    spec = importlib.util.spec_from_file_location("protoguard_linked", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    function = getattr(module, name)
    try:
        argument = json.loads(request["payload"])
    except ValueError:
        argument = request["payload"]
    keywords = False
    if isinstance(argument, dict):
        try:
            inspect.signature(function).bind(**argument)
            keywords = True
        except (TypeError, ValueError):
            pass
    result = function(**argument) if keywords else function(argument)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    reply({"ok": True, "result": result})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # the reply carries the failure; the caller decides what it means
        sys.__stdout__.write("\n" + json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}) + "\n")
