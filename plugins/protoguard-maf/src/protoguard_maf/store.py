"""Loading a stored workflow. The ProtoGuard plugin (`stjp plan` / `stjp run`) compiles a workflow,
validates it with nuScr and stores it; this package only reads what the plugin stored, so the
plugin stays the one place where workflows are designed and checked."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .engine import validate_supported_analysis


@dataclass
class StoredWorkflow:
    id: str
    task: str
    roles: list[str]
    analysis: dict           # protocol, roles, projections, efsms, bounds, notices, ... (analysis.json)
    path: Path

    @property
    def role_kinds(self) -> dict:
        """The roles the plugin's compiler recorded as tools or processes (v0.2): {role: spec dict}."""
        return dict(self.analysis.get('roleKinds') or {})


def store_dirs(project: str | os.PathLike | None = None) -> list[Path]:
    """Where the plugin keeps workflows (its lib/paths.js): <project>/.stjp/workflows, then the
    user's ~/.stjp/workflows; STJP_PROJECT_DIR and STJP_USER_DIR override them as in the plugin."""
    project = project if project is not None else os.environ.get('STJP_PROJECT_DIR') or os.getcwd()
    user = os.environ.get('STJP_USER_DIR') or Path.home() / '.stjp'
    return [Path(project) / '.stjp' / 'workflows', Path(user) / 'workflows']


def load_workflow(ref: str | os.PathLike, *, project: str | os.PathLike | None = None) -> StoredWorkflow:
    """A stored workflow by its folder, or by its id in the project's or the user's store."""
    path = Path(ref)
    if not (path / 'analysis.json').is_file():
        found = [d / str(ref) for d in store_dirs(project) if (d / str(ref) / 'analysis.json').is_file()]
        if not found:
            raise FileNotFoundError(f'no stored workflow {ref} (looked in {", ".join(map(str, store_dirs(project)))}); '
                                    'compile and store it with the ProtoGuard plugin: stjp plan --workflow workflow.json')
        path = found[0]
    analysis = json.loads((path / 'analysis.json').read_text(encoding='utf-8-sig'))
    validate_supported_analysis(analysis)
    meta_file = path / 'meta.json'
    meta = json.loads(meta_file.read_text(encoding='utf-8-sig')) if meta_file.is_file() else {}
    return StoredWorkflow(id=meta.get('id') or path.name, task=meta.get('task') or path.name,
                          roles=list(meta.get('roles') or analysis['roles']), analysis=analysis, path=path)
