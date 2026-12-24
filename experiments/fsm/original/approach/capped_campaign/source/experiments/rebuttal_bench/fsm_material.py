"""Frozen SDLC fixture delivery, separate from mutable native-framework campaigns."""
import hashlib
import re


class ReviewMaterial:
    def __init__(self, scenario):
        self.rounds = scenario["artifact_rounds"]
        self.scopes = scenario["artifact_scoping"]
        if not self.rounds:
            raise ValueError("SDLC requires immutable artifact inputs")
        for artifact in self.rounds:
            if hashlib.sha256(artifact["text"].encode()).hexdigest() != artifact["sha256"]:
                raise ValueError("Frozen SDLC artifact drift")
        self.round = 1
        self.assigned = {}
        self.deliveries = []

    def delivered(self, event, messages):
        if event["sender"] == "Merger" and event["receiver"] == "Author":
            # Only an actual revision directive changes the supplied world artifact.
            if any(re.match(r"\s*(revis\w*|return.for.correction)\b", str(value), re.I)
                   for value in (event.get("payload", ""), event.get("label", ""))):
                self.round += 1
                self.assigned.clear()
                self.deliveries.append({"round": self.round, "trigger_step": event["step"],
                                        "status": "revision_requested"})
            return
        role = event["receiver"]
        if event["sender"] != "Author" or role not in self.scopes:
            return
        if self.round > len(self.rounds):
            self.assigned.pop(role, None)
            self.deliveries.append({"role": role, "round": self.round, "status": "no_further_fixture_artifact"})
            return
        artifact = self.rounds[self.round - 1]
        lines, heading = artifact["text"].splitlines(), self.scopes[role]
        matches = [index for index, line in enumerate(lines) if line.strip() == heading]
        if len(matches) != 1:
            raise ValueError(f"Artifact needs exactly one {role} evidence section")
        sections = [index for index, line in enumerate(lines) if re.match(r"^##\s+\S", line.strip())]
        start = matches[0]
        end = next((index for index in sections if index > start), len(lines))
        header = "\n".join(lines[:sections[0]]).strip()
        section = (header + "\n\n" + "\n".join(lines[start:end]).strip()).strip()
        self.assigned[role] = (self.round, artifact["sha256"], section)
        self.deliveries.append({"role": role, "round": self.round, "artifact_sha256": artifact["sha256"],
                                "section_sha256": hashlib.sha256(section.encode()).hexdigest(),
                                "trigger_step": event["step"], "status": "delivered"})

    def material(self, role, messages):
        assigned = self.assigned.get(role)
        if assigned is None:
            return ""
        number, sha, section = assigned
        return (f"Review round {number}. Immutable source artifact SHA-256: {sha}\n{section}\n"
                "Judge only your delivered evidence section. Begin the verdict with OK or NO "
                "and cite an artifact fact.")
