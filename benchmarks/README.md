# Benchmarks

| Folder | Roles | What is hard |
|---|---:|---|
| `sdlc` | 7 | The Merger must wait for four independent reviews, then approve, revise or reject |
| `finance` | 6 | High revenue needs a tax audit, and approval must come before the report |
| `agenticpay` | 4 | Buyer, Seller, Carrier and Escrow can all wait for each other |
| `react18` | 6 | Migration phases in order, then a loop of tests and rework until the tests pass |

Each folder holds:

| File | Content |
|---|---|
| `intent.md` | The task in plain language |
| `protocol.scr` | The global protocol |
| `guards.refn` | Rules on message values |
| `contracts.json`, `guards.json` | One state machine per role, and the parsed rules. The runtime reads these |
| `case.json` | Roles, limits, goals and, for SDLC, the three scenarios with their review material |
| `prompts/` | The system prompts that the roles received in the recorded trials |

The SDLC scenarios are S1 (no reviewer objects, approve), S2 (two object, reject) and S4 (one
objects, revise and then approve).

`python -m protoguard check` skips `react18`. Its protocol was checked with Scribble, which merges
the two branches at the loop. nuScr's standard projection does not. The variant
`experiments/defective_protocols/protocols/react18_valid.scr` adds one message
(`RetestAgain`), and nuScr accepts it.
