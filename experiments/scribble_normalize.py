"""Rewrite a Scribble global protocol so nothing follows a choice or a loop.

nuScr does not read messages written after a `choice` or `rec` block. Copying those messages to the
end of every branch (every path that does not end in `continue`) keeps the meaning and gives nuScr a
form it reads. Only the body is rewritten; the header lines are kept.
"""
import re


def _strip_comments(text):
    return re.sub(r"//[^\n]*", "", text)


def _parse_block(src, i):
    """Parse statements from src[i:] up to the matching '}' (or end). Returns (statements, next index)."""
    out = []
    while i < len(src):
        m = re.compile(r"\s*").match(src, i)
        i = m.end()
        if i >= len(src) or src[i] == "}":
            return out, i
        if src.startswith("choice", i):
            head = re.compile(r"choice\s+at\s+(\w+)\s*\{").match(src, i)
            role, i = head.group(1), head.end()
            branches = []
            while True:
                branch, i = _parse_block(src, i)
                i += 1  # '}'
                branches.append(branch)
                more = re.compile(r"\s*or\s*\{").match(src, i)
                if not more:
                    break
                i = more.end()
            out.append(("choice", role, branches))
        elif src.startswith("rec", i) and re.compile(r"rec\s+\w+\s*\{").match(src, i):
            head = re.compile(r"rec\s+(\w+)\s*\{").match(src, i)
            body, i = _parse_block(src, head.end())
            i += 1
            out.append(("rec", head.group(1), body))
        else:
            end = src.index(";", i)
            statement = " ".join(src[i:end].split())
            out.append(("continue", statement.split()[1]) if statement.startswith("continue") else ("msg", statement))
            i = end + 1
    return out, i


def _attach(block, tail):
    """Append `tail` at the end of every path of `block` that does not end in `continue`."""
    if not tail:
        return block
    if not block:
        return list(tail)
    last = block[-1]
    if last[0] == "choice":
        return block[:-1] + [("choice", last[1], [_attach(b, tail) for b in last[2]])]
    if last[0] == "rec":
        return block[:-1] + [("rec", last[1], _attach(last[2], tail))]
    if last[0] == "continue":
        return block
    return block + list(tail)


def _normalize(block):
    result = []
    for statement in reversed(block):
        if statement[0] == "choice":
            branches = [_normalize(b) for b in statement[2]]
            result = [("choice", statement[1], [_attach(b, result) for b in branches])]
        elif statement[0] == "rec":
            result = [("rec", statement[1], _attach(_normalize(statement[2]), result))]
        else:
            result = [statement] + result
    return result


def _render(block, indent):
    lines = []
    for statement in block:
        if statement[0] == "msg":
            lines.append(f"{indent}{statement[1]};")
        elif statement[0] == "continue":
            lines.append(f"{indent}continue {statement[1]};")
        elif statement[0] == "rec":
            lines += [f"{indent}rec {statement[1]} {{"] + _render(statement[2], indent + "    ") + [f"{indent}}}"]
        else:
            for n, branch in enumerate(statement[2]):
                lines.append(f"{indent}choice at {statement[1]} {{" if n == 0 else f"{indent}}} or {{")
                lines += _render(branch, indent + "    ")
            lines.append(f"{indent}}}")
    return lines


def normalize(text):
    """Return (rewritten text, True if anything was moved)."""
    clean = _strip_comments(text)
    start = clean.index("{", clean.index("global protocol"))
    block, end = _parse_block(clean, start + 1)
    rewritten = _normalize(block)
    body = "\n".join(_render(rewritten, "    "))
    return clean[:start + 1] + "\n" + body + "\n}\n", rewritten != block
