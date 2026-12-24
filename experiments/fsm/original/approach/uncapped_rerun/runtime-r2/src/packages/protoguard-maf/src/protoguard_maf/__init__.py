"""ProtoGuard for Microsoft Agent Framework: run a team of MAF agents under a nuScr-validated
workflow stored by the ProtoGuard plugin (scheduler, gate and ledger in code)."""
from importlib import import_module

__all__ = ['ProtoGuardBuilder', 'ProtoGuardExecutor', 'MafRoles', 'ProcessRole', 'Reply', 'Session', 'StoredWorkflow',
           'ToolRole', 'load_workflow', 'new_session', 'run']


def __getattr__(name: str):
    modules = {
        'Session': 'engine', 'new_session': 'engine',
        'ProcessRole': 'program_roles', 'ToolRole': 'program_roles',
        'Reply': 'runtime', 'run': 'runtime',
        'StoredWorkflow': 'store', 'load_workflow': 'store',
        'ProtoGuardBuilder': 'maf', 'ProtoGuardExecutor': 'maf', 'MafRoles': 'maf',
    }
    if name in modules:
        value = getattr(import_module(f'.{modules[name]}', __name__), name)
        globals()[name] = value
        return value
    raise AttributeError(name)
