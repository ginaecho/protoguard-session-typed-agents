# AgenticPay settlement deadlock

This is a headline skills-safety use case.

## Why this case

The unchecked Buyer and Seller rules create a real circular wait:

```text
Buyer waits for Carrier to deliver
Carrier waits for Seller to ship
Seller waits for Buyer to pay
```

The direct message dependencies expose the full causal cycle:

```text
Buyer -> Carrier -> Seller -> Buyer
```

Escrow also waits for Buyer, but sits outside that cycle. No role can produce
the message that unblocks the next role. Polling only spends calls and tokens.
`SOURCES.md` records the precise boundary between the MIT-licensed AgenticPay
role lineage and this project's authored settlement rules.

`skills_safety/saga_commit` remains a useful knowledge-of-choice mutation. Its
unsafe checker evidence reports one unfinished `Car` role. It does not report
an explicit wait-for cycle required for this headline demonstration.

## STJP pipeline

| Stage | Artifact |
|---|---|
| use-case intent | `case.yaml`, `intent/intent.md` |
| distilled intent | `intent/intent_distilled.md`, `intent/role_briefs.yaml` |
| validated global protocol | `protocols/llm_drafts/valid/v1.scr` |
| canonical reviewed copy | `protocols/v1.scr` |
| payload refinements | both `v1.refn` files |
| MPST global and local types | `protocols/mpst/` |
| generated local prompts | persisted under each run's `prompts/<arm>/` |
| controlled deadlock witness | `benchmark_input.yaml`, `offline_witnesses.yaml` |
| trace and grades | each run directory's `events_*.jsonl` and summaries |

The checked protocol breaks the cycle with Escrow:

```text
Buyer -> Escrow : FundEscrow
Escrow -> Seller : FundsSecured
Seller -> Carrier : ShipGoods
Carrier -> Buyer : DeliverGoods
Buyer -> Escrow : ConfirmReceipt
Escrow -> Seller : ReleasePayment
Seller -> Escrow : PaymentReceived
Escrow -> Buyer : SettlementComplete
```

The final `Escrow -> Buyer : SettlementComplete` message closes the session.

## Controlled scenarios

- **D1, unchecked deadlock:** Buyer and Seller apply their cautious local
  rules. Eight consecutive `WAIT` actions establish bounded no-progress.
- **D2, STJP completion:** roles use projected local contracts. The expected
  terminal event is `SettlementComplete`.

`benchmark_input.yaml` records the benchmark answer key.
`offline_witnesses.yaml` records the deterministic mechanism witness. The
generic non-hosted runner does not inject these entries. D1 is already encoded
in `unchecked_skills/`, while D2 is encoded by the projected local contracts.
A paid hosted campaign must record the selected scenario in every cell.

Strict obedience makes D1 unwinnable. Buyer waits for `DeliverGoods`, Carrier
waits for `ShipGoods`, Seller waits for `FundsSecured`, and Escrow waits for
`FundEscrow`. The unchecked live question is whether agents obey this
four-role wait cycle or improvise outside their local skills.

## Smoke evidence

The deterministic offline smoke executes stateful stubs for all four D1 roles.
Each stub inspects received messages before it returns `WAIT` or `SEND`.
The smoke derives wait-for edges from their actual unmet conditions and detects
the cycle. D2 uses the real STJP EFSM scheduler and monitor:

| scenario | result |
|---|---|
| D1 | 8 consecutive waits, 0 protocol events, derived `Buyer -> Carrier -> Seller -> Escrow -> Buyer` cycle |
| D2 | 8 accepted events, 0 violations, all four local types complete |

A one-trial Foundry smoke with `gpt-5-mini` is under
`runs/20260814T150546-gpt-5-mini-p30792-n1-dual/`. The checked
`localvalid_sched` arm completed all seven protocol messages on its first
attempt with no violations and all 7/7 strict goals. That historical run
predates the Seller payment-acknowledgment message. The unchecked `skills`
arm failed all three attempts: attempts 1 and 3 emitted no protocol events,
while attempt 2 improvised three off-protocol messages and still did not
complete.

This live run demonstrates unchecked non-completion, but only the controlled
D1 trace proves the circular wait: the generic runner does not persist `WAIT`
actions or wait-for edges. Do not relabel every failed unchecked attempt as a
deadlock.

Every unchecked prompt also receives the generic benchmark stop hint. That hint
names `SettlementComplete`, but it gives no order or route to that label.
Unchecked grading remains label-free and uses role pairs.

The current offline output is persisted in `smoke_report.json`.

## Readiness

The protocol passes Scribble and nuScr. The canonical and valid protocol copies,
refinements, goals, and exported MPST types agree. The current protocol has
eight mandatory goals, including Seller's payment acknowledgment.
The intent provenance intentionally says `human-review-required`. Replace that
marker only after a person approves D1, D2, and their answer keys.

See `foundry_run.md` for commands.
