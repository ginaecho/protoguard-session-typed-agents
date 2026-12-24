"""Draft a global protocol from a task intent: a model writes it, nuScr checks it, and nuScr's
diagnostic goes back to the model until the protocol is accepted (Section 4.1 of the paper)."""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from . import compiler
from .normalize import normalize

SYSTEM = """You write multiparty protocols in Scribble for a team of agents.
Return one complete Scribble file and nothing else.

Syntax:
  module workflow;
  data <java> "java.lang.String" from "rt.jar" as String;
  global protocol Name(role A, role B, role C) {
      Label(String) from A to B;
      choice at A {
          OptionOne(String) from A to B;
          ...
      } or {
          OptionTwo(String) from A to B;
          ...
      }
      rec Loop { ...; continue Loop; }
  }

Rules:
- Use exactly the roles you are given.
- In a choice, the first message of every branch is sent by the role that chooses, and the branches
  begin with different labels.
- Do not write anything after a choice or a rec block inside the same block.
- Every message has one sender and one receiver.
"""


def check(text: str) -> str:
    """'' if nuScr accepts the draft, else its diagnostic. Text after a choice is first moved into the branches."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "draft.scr"
        try:
            path.write_text(normalize(text)[0], encoding="utf-8")
            compiler.project(path)
            return ""
        except compiler.InvalidProtocol as error:
            return str(error)
        except (ValueError, AttributeError, IndexError) as error:
            return f"The file could not be read as a Scribble global protocol: {error}"


def draft(intent: str, roles: list[str], ask, rounds: int = 8, log=print) -> tuple[str | None, list[dict]]:
    """Up to `rounds` drafts. Returns (the accepted protocol or None, every round with its diagnostic).

    `ask(role, system prompt, message)` is a model that remembers the conversation, for example
    `ChatModel(name, conversation=True)`.
    """
    message = f"Task intent:\n{intent}\n\nRoles: {', '.join(roles)}\n\nWrite the Scribble global protocol for this team."
    history = []
    for number in range(1, rounds + 1):
        reply = ask("author", SYSTEM, message)[0]
        fenced = re.search(r"```[a-zA-Z]*\n(.*?)```", reply, re.S)
        text = (fenced[1] if fenced else reply).strip() + "\n"
        diagnostic = check(text)
        history.append({"round": number, "protocol": text, "diagnostic": diagnostic})
        log(f"round {number}: " + (f"rejected: {' '.join(diagnostic.split())[:150]}" if diagnostic else "accepted"))
        if not diagnostic:
            return text, history
        message = ("The protocol checker rejected this protocol:\n" + diagnostic[:900]
                   + "\n\nReturn the complete corrected Scribble file.")
    return None, history
