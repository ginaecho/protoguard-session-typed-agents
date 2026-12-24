"""Fail-closed aggregation of independent, evidence-bearing judgments."""
from __future__ import annotations

from experiments.intent_loop.benchmark.dataset import (
    Item, digest, json_digest, witness_scope,
)

POLICY_VERSION = "source-grounded-scoped-v2"
FAULT_DIMENSIONS = ("contradictions", "ungrounded_additions", "overconstraints")
COVERAGE_VERDICTS = frozenset({"yes", "partial", "no", "unknown"})
EXTERNAL_VERDICTS = COVERAGE_VERDICTS | {"external", "not_assessed"}


def normalize_judgment(item: Item, judgment: dict) -> dict:
    """Separate known external coverage without changing any protocol verdict.

    Frozen scopes, never model-provided scopes, determine the scoring boundary.
    Unknown/duplicate IDs and invalid evidence remain errors, including in
    external context. This operation is idempotent and does not mutate inputs.
    """
    if not isinstance(judgment, dict):
        raise ValueError("Final judgment must be an object")
    if judgment.get("error"):
        raise ValueError(f"Final judgment contains an evaluator error: {judgment['error']}")
    reqs = {r["rid"]: r for r in item.annotation["requirements"]}
    coverage, external = [], []
    seen = set()
    for field in ("coverage", "external_assessments"):
        rows = judgment.get(field, [] if field == "external_assessments" else None)
        if not isinstance(rows, list):
            raise ValueError(f"Final judge must explicitly assess {field}")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"{field} entries must be objects")
            rid = row.get("rid")
            if not isinstance(rid, str) or rid not in reqs or rid in seen:
                raise ValueError(f"Unknown or duplicate coverage ID: {rid}")
            seen.add(rid)
            scope = reqs[rid]["scope"]
            if "scope" in row and row["scope"] != scope:
                raise ValueError(f"Coverage scope conflicts with annotation: {rid}")
            if field == "external_assessments" and scope != "external":
                raise ValueError(f"Protocol requirement in external_assessments: {rid}")
            permitted = EXTERNAL_VERDICTS if scope == "external" else COVERAGE_VERDICTS
            if not isinstance(row.get("verdict"), str) or row["verdict"] not in permitted:
                raise ValueError(f"Invalid coverage verdict: {rid}")
            if not isinstance(row.get("evidence"), str) or not row["evidence"].strip():
                raise ValueError(f"Coverage needs evidence: {rid}")
            if scope == "protocol":
                coverage.append(dict(row))
                continue
            reported = row.get("reported_verdict", row["verdict"])
            if (not isinstance(reported, str) or reported not in EXTERNAL_VERDICTS
                    or ("reported_verdict" in row and row["verdict"] != "not_assessed")):
                raise ValueError(f"Invalid external reported verdict: {rid}")
            external.append({**row, "scope": "external", "verdict": "not_assessed",
                             "reported_verdict": reported})
    return {**judgment, "coverage": coverage, "external_assessments": external}


def grade(item: Item, candidate: str, judgment: dict) -> dict:
    """Recompute acceptance; never trust a supplied aggregate score.

    Witness judgments are review evidence, not exhaustive language proofs.
    Missing protocol judgments remain unknown and block certification.
    External-only witnesses remain visible but cannot certify external truth.
    """
    judgment = normalize_judgment(item, judgment)
    if judgment.get("candidate_sha256") != digest(candidate.encode()):
        raise ValueError("Final judgment is not bound to this candidate")
    if judgment.get("item_id") != item.item_id:
        raise ValueError("Final judgment is not bound to this item")
    if judgment.get("annotation_sha256") != json_digest(item.annotation):
        raise ValueError("Final judgment is not bound to this annotation")
    if not isinstance(judgment.get("judge"), str) or not judgment["judge"].strip():
        raise ValueError("Final judgment needs an evaluator identity")
    annotation = item.annotation
    reqs = {r["rid"]: r for r in annotation["requirements"]
            if r["scope"] == "protocol"}
    witnesses = {w["wid"]: w for w in annotation["witnesses"]}
    scopes = {wid: witness_scope(w, annotation["requirements"])
              for wid, w in witnesses.items()}
    for key in ("coverage", "witnesses"):
        if not isinstance(judgment.get(key), list):
            raise ValueError(f"Final judge must explicitly assess {key}")
    coverage: dict[str, dict] = {}
    for row in judgment["coverage"]:
        rid = row["rid"]
        if rid not in reqs or rid in coverage:
            raise ValueError(f"Unknown or duplicate coverage ID: {rid}")
        if row["verdict"] not in {"yes", "partial", "no", "unknown"}:
            raise ValueError(f"Invalid coverage verdict: {rid}")
        if not isinstance(row.get("evidence"), str) or not row["evidence"].strip():
            raise ValueError(f"Coverage needs evidence: {rid}")
        coverage[rid] = dict(row)
    for rid in reqs:
        coverage.setdefault(rid, {"rid": rid, "verdict": "unknown",
                                  "evidence": "No independent judgment supplied"})
    observed: dict[str, dict] = {}
    for row in judgment["witnesses"]:
        if not isinstance(row, dict):
            raise ValueError("Witness entries must be objects")
        wid = row.get("wid")
        if not isinstance(wid, str) or wid not in witnesses or wid in observed:
            raise ValueError(f"Unknown or duplicate witness: {wid}")
        if "scope" in row and row["scope"] != scopes[wid]:
            raise ValueError(f"Witness scope conflicts with annotation: {wid}")
        permitted = ({"pass", "fail", "unknown", "external", "not_assessed"}
                     if scopes[wid] == "external" else {"pass", "fail", "unknown"})
        if not isinstance(row.get("verdict"), str) or row["verdict"] not in permitted:
            raise ValueError(f"Invalid witness verdict: {wid}")
        if not isinstance(row.get("evidence"), str) or not row["evidence"].strip():
            raise ValueError(f"Witness needs evidence: {wid}")
        observed[wid] = dict(row)
    for wid in sorted(witnesses):
        observed.setdefault(wid, {"wid": wid, "verdict": "unknown",
                                  "evidence": "Witness not assessed"})
        observed[wid]["scope"] = scopes[wid]
        if scopes[wid] in {"external", "mixed"}:
            observed[wid]["external_assessment"] = "not_assessed"
        if scopes[wid] == "external":
            observed[wid]["reported_verdict"] = observed[wid]["verdict"]
            observed[wid]["verdict"] = "not_assessed"
        observed[wid]["protocol_requirement_ids"] = [
            rid for rid in witnesses[wid]["requirement_ids"] if rid in reqs]
        observed[wid]["external_requirement_ids"] = [
            rid for rid in witnesses[wid]["requirement_ids"] if rid not in reqs]
    for key in FAULT_DIMENSIONS:
        if not isinstance(judgment.get(key), list):
            raise ValueError(f"Final judge must explicitly assess {key}")
        if any(not isinstance(s, str) or not s.strip() for s in judgment[key]):
            raise ValueError(f"{key} findings must be nonempty strings")
    musts = {rid for rid, req in reqs.items() if req["priority"] == "must"}
    # Without priority labels, an empty obligation set cannot certify success.
    obligations = musts or set(reqs)
    misses = sorted(rid for rid in obligations
                    if coverage[rid]["verdict"] != "yes")
    known = all(r["verdict"] != "unknown" for r in coverage.values())
    protocol_witnesses = [w for w in observed.values() if w["scope"] != "external"]
    witness_pass = all(w["verdict"] == "pass" for w in protocol_witnesses)
    faithful = (known and not misses and witness_pass
                and not judgment["contradictions"]
                and not judgment["ungrounded_additions"]
                and not judgment["overconstraints"])
    per_kind: dict[str, dict[str, int]] = {}
    for rid, req in reqs.items():
        counts = per_kind.setdefault(req["kind"],
                                     {"yes": 0, "partial": 0, "no": 0,
                                      "unknown": 0, "total": 0})
        counts[coverage[rid]["verdict"]] += 1
        counts["total"] += 1
    return {
        "policy_version": POLICY_VERSION,
        "judge": judgment["judge"],
        "item_id": item.item_id,
        "annotation_sha256": judgment["annotation_sha256"],
        "evaluator_version": judgment.get("evaluator_version"),
        "candidate_sha256": judgment["candidate_sha256"],
        "faithful": faithful,
        "must_unmet": misses,
        "coverage": list(coverage.values()),
        "coverage_recall": sum(v["verdict"] == "yes" for v in coverage.values())
        / len(reqs),
        "per_kind": per_kind,
        "external_obligations": [r for r in annotation["requirements"]
                                 if r["scope"] == "external"],
        "external_assessments": judgment["external_assessments"],
        "witnesses": list(observed.values()),
        "protocol_witnesses_pass": witness_pass,
        "external_witnesses": [w for w in observed.values() if w["scope"] == "external"],
        "contradictions": list(judgment["contradictions"]),
        "ungrounded_additions": list(judgment["ungrounded_additions"]),
        "overconstraints": list(judgment["overconstraints"]),
        "witness_scope": "Independent review, not an exhaustive behavioral proof",
    }


def compare_grades(before: dict | None, after: dict | None) -> str:
    """Pareto comparison, never an offsetting scalar score.

    Require known verdicts and identical IDs, policy and annotation. Coverage
    is ordered no < partial < yes; protocol witness fail < pass. Each exact
    evidenced fault is a separate bad coordinate (per fault category).
    Reworded/replaced faults count as both removed and added, hence mixed,
    rather than assuming semantic equivalence or rewarding a smaller count.
    """
    if before is None or after is None:
        return "unknown"
    for key in ("policy_version", "item_id", "annotation_sha256", "judge"):
        if not before.get(key) or before.get(key) != after.get(key):
            return "unknown"
    if before.get("evaluator_version") != after.get("evaluator_version"):
        return "unknown"
    better = worse = False
    for field, id_key, ranks in (
        ("coverage", "rid", {"no": 0, "partial": 1, "yes": 2}),
        ("witnesses", "wid", {"fail": 0, "pass": 1}),
    ):
        vectors = []
        for report in (before, after):
            rows = report.get(field)
            if not isinstance(rows, list):
                return "unknown"
            selected = [r for r in rows
                        if field != "witnesses" or r.get("scope") != "external"]
            vector = {r[id_key]: r["verdict"] for r in selected}
            if len(vector) != len(selected) or any(v not in ranks for v in vector.values()):
                return "unknown"
            vectors.append(vector)
        left, right = vectors
        if left.keys() != right.keys() or (field == "coverage" and not left):
            return "unknown"
        for key in left:
            better |= ranks[right[key]] > ranks[left[key]]
            worse |= ranks[right[key]] < ranks[left[key]]
    for field in FAULT_DIMENSIONS:
        if any(not isinstance(g.get(field), list) for g in (before, after)):
            return "unknown"
        left, right = set(before[field]), set(after[field])
        better |= bool(left - right)
        worse |= bool(right - left)
    return "mixed" if better and worse else "improved" if better else "worsened" if worse else "unchanged"
