"""Fail before native inference if a formal checker or PG coordination module is loaded."""
import sys

FORBIDDEN = (
    "stjp_core.compiler", "stjp_core.monitor",
    "protoguard_maf.engine", "protoguard_maf.runtime", "protoguard_maf.maf",
    "protoguard_maf.store", "protoguard_maf.prompts", "protoguard_maf.taskmode",
    "protoguard_maf.schemamode",
)


def assert_independent_native_process(modules=None):
    names = sys.modules if modules is None else modules
    loaded = sorted(name for name in names
                    if any(name == prefix or name.startswith(prefix + ".") for prefix in FORBIDDEN))
    if loaded:
        raise RuntimeError("Independent native baseline loaded forbidden coordination modules: " + ", ".join(loaded))
    return {"coordination": "native_framework_only", "nuScr": False,
            "projection": False, "PG_gate": False, "PG_scheduler": False,
            "shared_model_transport_only": "Azure_Foundry"}
