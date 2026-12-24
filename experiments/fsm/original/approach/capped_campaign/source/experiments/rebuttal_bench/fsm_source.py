"""Extract one Python controller, preserving the optional submission comment."""
import ast


def python_source(text):
    source = text.strip()
    submitted = False
    lines = source.splitlines()
    if lines and lines[0].strip() == "# SUBMIT" and len(lines) > 1:
        rest = "\n".join(lines[1:]).strip()
        if rest.startswith("```"):
            submitted, source = True, rest
    if source.startswith("```"):
        lines = source.splitlines()
        if lines[0].strip().lower() not in ("```", "```python") or lines[-1].strip() != "```":
            raise ValueError("Return one complete Python file or one Python code fence")
        source = "\n".join(lines[1:-1])
    if submitted:
        source = "# SUBMIT\n" + source
    ast.parse(source)
    return source + "\n"


def join_continuation(partial, continuation):
    """Append a continued reply, dropping a code fence the model reopened."""
    lines = continuation.lstrip("\n").splitlines(keepends=True)
    if partial.lstrip().startswith(("```", "# SUBMIT")) and lines and lines[0].strip().lower() in ("```", "```python"):
        lines = lines[1:]
    return partial + "".join(lines)
