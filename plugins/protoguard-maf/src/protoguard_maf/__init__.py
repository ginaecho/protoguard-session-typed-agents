"""ProtoGuard for Microsoft Agent Framework: run a team of MAF agents under a nuScr-validated
workflow stored by the ProtoGuard plugin (scheduler, gate and ledger in code)."""
from .engine import Session, new_session
from .program_roles import ProcessRole, ToolRole
from .runtime import Reply, run
from .store import StoredWorkflow, load_workflow

__all__ = ['ProtoGuardBuilder', 'ProtoGuardExecutor', 'MafRoles', 'ProcessRole', 'Reply', 'Session', 'StoredWorkflow',
           'ToolRole', 'load_workflow', 'new_session', 'run']


def __getattr__(name: str):
    # the MAF classes load agent_framework only when they are used
    if name in ('ProtoGuardBuilder', 'ProtoGuardExecutor', 'MafRoles'):
        from . import maf
        return getattr(maf, name)
    raise AttributeError(name)
