# MPST as Static-Time Validator for Agent Interaction Efficiency

How multiparty session types prove agent-system interactions are efficient and cost-saving *before* anything runs, and how monitors derived from local projection enforce that property at runtime — decentralised, no central observer.

This is the technical heart of `AI_verf` (the project's internal codename; the public name is **STJP**, the Session-Typed Judge Panel — see the [README](README.md)). Drafted 2026-05-02. Companions: [`ROADMAP.md`](https://github.com/<anonymized-for-review>/project-repository/blob/main/ROADMAP.md) (architecture and phases; it superseded the earlier `PROPOSAL.md`), [`RESEARCH.md`](https://github.com/<anonymized-for-review>/project-repository/blob/main/RESEARCH.md) (bibliography).

---

<!-- MENU:START (auto-generated — edit headings, then regenerate) -->
## Menu

- [1. The MPST loop in agent terms](#1-the-mpst-loop-in-agent-terms)
- [2. Eight static-time guarantees → cost / efficiency translation](#2-eight-static-time-guarantees--cost--efficiency-translation)
  - [2.1 Bounded message count](#21-bounded-message-count)
  - [2.2 Deadlock-freedom — no token-burning stuck states](#22-deadlock-freedom--no-token-burning-stuck-states)
  - [2.3 No off-protocol detours](#23-no-off-protocol-detours)
  - [2.4 Maximal parallelism by construction](#24-maximal-parallelism-by-construction)
  - [2.5 Tight capability projection — minimum permissions per role](#25-tight-capability-projection--minimum-permissions-per-role)
  - [2.6 Bounded recursion — no infinite-loop billing surprises](#26-bounded-recursion--no-infinite-loop-billing-surprises)
  - [2.7 Refinement contracts cut bad inputs early](#27-refinement-contracts-cut-bad-inputs-early)
  - [2.8 Static composition — sessions you can plug together](#28-static-composition--sessions-you-can-plug-together)
- [3. (removed in this repository)](#3-removed-in-this-repository)
- [4. (removed in this repository)](#4-removed-in-this-repository)
- [5. (removed in this repository)](#5-removed-in-this-repository)
- [6. Honest boundaries](#6-honest-boundaries)
- [7. Pointer to implementation](#7-pointer-to-implementation)
- [8. References (load-bearing for this document)](#8-references-load-bearing-for-this-document)
<!-- MENU:END -->

## 1. The MPST loop in agent terms

In MPST, you write a **global type** `G` describing the protocol of a multi-party interaction (e.g., a router agent, a tool-using executor, a verifier sub-agent, plus their tools and the orchestrator):

```
G  ::=  p → q : { ℓᵢ(τᵢ) . Gᵢ }ᵢ            choice/branching
     |  μX. G                                 recursion
     |  X                                     recursion variable
     |  end                                   termination
```

`p → q : ℓ(τ)` reads "participant `p` sends label `ℓ` carrying payload of type `τ` to participant `q`." Refinement-MPST extends `τ` with logical predicates (e.g., `{x: Int | x > 0}`).

You then **project** `G` onto each role `p`, producing a local type `L_p` — a finite-state automaton describing exactly what messages `p` may send and receive at each protocol point. The metatheoretic guarantees come from three properties of well-formed global types:

- **Communication safety**: every send has a matched receive of compatible type.
- **Session fidelity**: the execution trace refines `G`.
- **Progress / deadlock-freedom**: a well-typed configuration never gets stuck in a single session.

For agents, the participants are: the orchestrator, each named sub-agent / skill, each tool (MCP server endpoint), and the LLM endpoint itself (treated as a `dyn` gradual participant — see Igarashi et al. ICFP'17).

---

## 2. Eight static-time guarantees → cost / efficiency translation

Each item below is a property MPST establishes before runtime, with its translation to dollars, tokens, or wall-clock latency.

### 2.1 Bounded message count
A well-formed `G` has finite or bounded-recursive message exchanges. Projection lets you compute, for each role, a worst-case message count `N_p` per session.

**Cost claim.** Every well-typed run uses at most `N_p` LLM/tool invocations at role `p`. Token cost is bounded by ` ∑_p N_p × max_payload_size_p` × per-token rate. This becomes a contractual SLA, not a hope.

### 2.2 Deadlock-freedom — no token-burning stuck states
The dominant failure mode of multi-agent systems is silent stalls: agent A waits for B's response that never comes (different assumptions, different schemas, or a missing handoff). The system keeps emitting reasoning tokens, retry tokens, "let me think" tokens — until a timeout or a billing alert.

**Cost claim.** Honda/Yoshida 2008 (and Scalas/Yoshida 2019 for the modern formulation) prove a well-typed configuration never deadlocks within a single session. Cuts the dominant cost-runaway pathology.

### 2.3 No off-protocol detours
Communication safety means every message label/payload `p` emits is one the protocol permits at that point. In agent terms: if `L_planner` says "next, emit `tool_call(search, q: NonEmptyString)`," then alternatives like "let me reconsider" or "let me ask the user first" are statically rejected.

**Cost claim.** Eliminates the meandering-agent failure mode where reasoning loops produce tokens without protocol progress. Compare to AgentSpec (ICSE'26): they catch >90% of unsafe executions with rules; MPST catches *all* off-protocol detours by construction, plus gives the structural guarantees AgentSpec lacks.

### 2.4 Maximal parallelism by construction
In MPST, message exchanges not constrained by causality are syntactically independent. Parameterised MPST (Yoshida et al. 2010) extends this to fan-out across `n` workers. The projection engine identifies, for each protocol prefix, the set of message exchanges with no causal dependency — which can be issued concurrently.

**Cost claim.** Minimum wall-clock latency. If your protocol is "summariser fans out to `k` reviewers in parallel, then aggregates," the projection proves the `k` calls can run concurrently and the aggregation must wait. No emergent serialisation; no missed parallelism.

### 2.5 Tight capability projection — minimum permissions per role
Each role's local type uses only the message labels it sends/receives. The set of *outgoing* labels is the role's *minimum required capability set*. Static check: declared capability surface (Claude Code `allowed-tools`, MCP server allowlist, OpenAI Agents SDK `tools=`) ⊇ projected required capabilities.

**Cost claim.** Two effects. (i) Security: agents cannot invoke tools they don't need. (ii) Cost: over-provisioned `allowed-tools` lists tend to be invoked speculatively ("let me also check the database") — projection rejects that as off-protocol. Empirically, capability-tightening is one of the highest-ROI cost interventions in production agent systems.

### 2.6 Bounded recursion — no infinite-loop billing surprises
Recursive types `μX. G` need a termination guarantee. *Less is More* MPST has decidable termination for projections under standard restrictions (no unguarded recursion, no infinite branching). For agent loops (reflection, retry, deliberation), this means the loop must have a bounded depth or a guarded termination condition — statically checked.

**Cost claim.** No "agent kept asking itself questions until the rate limit kicked in" stories. The bound `k` on iterations is a number you can audit before deploy.

### 2.7 Refinement contracts cut bad inputs early
Bocchi et al. ECOOP'24 attach SMT-discharged predicates to message payloads. For agents: tool-call arguments carry refinements (`{path: String | path matches ^/safe/.+$}`, `{n: Int | 1 ≤ n ≤ 100}`). Where the predicate's free variables are statically known, Z3 discharges them at type-check time. Where they depend on LLM output, the predicate cannot be discharged statically and is left undischarged here.

**Cost claim.** A malformed tool argument that would have wasted an LLM call (and possibly an entire downstream session) is rejected before the call ever happens. Refinement-cuts before LLM calls is one of the cheapest correctness gates available.

### 2.8 Static composition — sessions you can plug together
Hybrid MPST (PACMPL'23) gives compositional guarantees for systems with multiple concurrent sessions. For agents: independently-verified skills can be composed without re-verification, as long as their session interfaces are compatible.

**Cost claim.** Verification is pay-once-per-skill, not pay-per-deployment. The compositional reasoning collapses what would be quadratic recheck cost into linear.

---

## 3. (removed in this repository)

Upstream this section derives a per-role runtime monitor from the projected local
type. This repository is static-only, so the section is not reproduced. See
[`<anonymized-for-review>/project-repository`](https://github.com/<anonymized-for-review>/project-repository)
for it.

---

## 4. (removed in this repository)

Upstream this section states the decentralised-monitoring theorem — local monitors
imply global compliance. It is a runtime-enforcement result, so it is not reproduced
here.

---

## 5. (removed in this repository)

Upstream this section's worked example ends by deploying a per-role monitor at run
time, so it is not reproduced here.

---

## 6. Honest boundaries

What MPST static-time validation **cannot** do:

- Cannot verify the *content* of an LLM's reasoning matches its action (that is HyperLTL territory, k-safety; phase 5 of the project plan).
- Cannot verify intent or alignment (calibrated LLM-as-judge, not a typing system).
- Cannot prove the answer to an open-ended question is correct (no oracle).
- Cannot statically discharge refinements that depend on LLM-generated values — those become runtime checks.
- Recursion bounds and projection are conservative — some legitimate agent behaviours will be rejected (false positives). The escape hatch (`@unsafe` annotation) preserves capability and refinement checks while disabling structural ones for marked regions.

The product surface must distinguish "MPST-proved efficiency property" from "calibrated content-quality estimate." The first is hard guarantee; the second is bounded-confidence. That distinction is the differentiator vs. every existing eval framework.

---

## 7. Pointer to implementation

- Reuse `mpstk` (Scala, Scalas) or `nuScr` (OCaml, MRG) for the projection engine — do not reimplement.
- Use Z3 (or cvc5) for SMT-discharged refinements.
- Use the OpenTelemetry GenAI semantic conventions as the canonical event schema; framework-specific adapters convert to it.

---

## 8. References (load-bearing for this document)

- Honda, Yoshida, Carbone. *Multiparty Asynchronous Session Types*. POPL'08; JACM'16.
- Scalas, Yoshida. *Less is More: Multiparty Session Types Revisited*. POPL'19.
- Igarashi, Thiemann, Tsuda, Vasconcelos, Wadler. *Gradual Session Types*. ICFP'17 / JFP'19.
- Bocchi, Chen, Demangeon, Honda, Yoshida. *Monitoring Networks through Multiparty Session Types*. FORTE'13; TCS'17.
- Bocchi et al. *Refinements for Multiparty Message-Passing Protocols*. ECOOP'24.
- Yoshida, Deniélou, Bejleri, Hu. *Parameterised Multiparty Session Types*. 2010.
- *Hybrid Multiparty Session Types*. PACMPL'23.
- Wang, Poskitt, Sun. *AgentSpec: Customizable Runtime Enforcement for Safe and Reliable LLM Agents*. ICSE'26.

Full bibliography in `RESEARCH.md`.
