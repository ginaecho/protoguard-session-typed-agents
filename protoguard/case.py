"""Load one team: its roles, contracts, value guards, prompts and goals."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .monitor import SessionMonitor, efsms_from_json, refinements_from_json

BENCHMARKS = Path(__file__).resolve().parent.parent / "benchmarks"

# The five configurations of the paper. Each one adds one mechanism.
#   prompts   which prompt folder the roles receive
#   observe   a monitor watches the run (C2 and C3 record violations, they block nothing)
#   gate      a message that breaks the protocol or a value guard is not delivered
#   schedule  only a role with an enabled send is called
CONFIGS = {
    "C1": {"prompts": "C1_skills", "observe": False, "gate": False, "schedule": False},
    "C2": {"prompts": "C2_global_protocol", "observe": True, "gate": False, "schedule": False},
    "C3": {"prompts": "C3_C4_C5_local_contract", "observe": True, "gate": False, "schedule": False},
    "C4": {"prompts": "C3_C4_C5_local_contract", "observe": True, "gate": True, "schedule": False},
    "C5": {"prompts": "C3_C4_C5_local_contract", "observe": True, "gate": True, "schedule": True},
}


@dataclass
class Case:
    path: Path
    meta: dict
    contracts: dict      # {role: contract as JSON}, projected from protocol.scr
    guards: list         # value guards, parsed from guards.refn

    @classmethod
    def load(cls, name_or_path: str | Path) -> "Case":
        """Load a benchmark by name (sdlc, finance, agenticpay, react18) or a team folder by path."""
        path = Path(name_or_path)
        if not (path / "case.json").exists():
            path = BENCHMARKS / str(name_or_path)
        if not (path / "case.json").exists():
            known = ", ".join(sorted(p.name for p in BENCHMARKS.iterdir() if p.is_dir()))
            raise FileNotFoundError(f"no case.json for {name_or_path!r}; benchmarks: {known}")

        def read(name):
            file = path / name
            if not file.exists():
                raise FileNotFoundError(f"{file} is missing; run: python -m protoguard compile {path}")
            return json.loads(file.read_text(encoding="utf-8"))
        return cls(path, read("case.json"), read("contracts.json"), read("guards.json"))

    @property
    def roles(self) -> list[str]:
        return list(self.meta["roles"])

    @property
    def terminal_labels(self) -> set[str]:
        return set(self.meta["terminal_labels"])

    def prompt(self, config: str, role: str) -> str:
        file = self.path / "prompts" / CONFIGS[config]["prompts"] / f"{role}.md"
        if not file.exists():
            raise FileNotFoundError(f"{self.path.name} has no prompts for {config} ({file})")
        return file.read_text(encoding="utf-8")

    def monitor(self, value_guards: bool = True) -> SessionMonitor:
        """A fresh monitor of the whole team. Without value guards it checks the structure only."""
        payload_guards, choice_guards = refinements_from_json(self.guards if value_guards else [])
        return SessionMonitor(efsms_from_json(self.contracts), payload_guards, choice_guards)

    def hint_text(self, hint: str | None) -> str | None:
        """The hint the first role reads on its first turn, in the words of the recorded runs."""
        return self.meta["hint_text"].format(hint) if hint else None

    def scenario(self, scenario_id: str | None) -> dict | None:
        scenarios = self.meta.get("scenarios")
        if not scenarios:
            if scenario_id:
                raise ValueError(f"{self.path.name} has no scenarios")
            return None
        if scenario_id not in scenarios:
            raise ValueError(f"{self.path.name} needs --scenario, one of: {', '.join(scenarios)}")
        return {"id": scenario_id, **scenarios[scenario_id]}
