# intent_loop — interrogation, faithful drafting, and prompt-level training

The seam (paper §"contribution 5"): translating a natural-language intent
into a formal Scribble protocol passes through an LLM, so a protocol can be
perfectly **valid** yet not what the user **meant**. This app closes the
loop around that seam:

```
intent document ──> INTERROGATE ──> distilled requirements (typed, atomic)
      (stakeholder answers /            │
       explicit assumptions)            v
                                     DRAFT ──> real Scribble validate
                                        ^          │ counterexample
                                        └── REPAIR ┘   (≤ 3 rounds, t0 loop)
                                               │ valid protocol
                                               v
                                     FAITHFULNESS SUITE
                                     (coverage / back-translation / E5)
                                               │
                                               v
                                     CORPUS (every episode, failures too)
                                               │
                                               v
                                     PROMPT PACK (few-shot + rulebook)
                                     — fed back into DRAFT, no weights touched
```

## Independent offline benchmark

The [source-grounded benchmark](benchmark/README.md) compares one-shot,
compiler-only repair, requirement-guided repair and generic revision against
frozen source annotations. It separates final grading from repair feedback,
retains failed attempts in denominators, and requires annotation approval before
non-fixture replay. Four existing case families are draft calibration data.
No paid-model campaign or empirical improvement is claimed by its smoke test.

## Why interrogation instead of one-shot distillation

`BENCHMARK_PLAN_V3` §10.3 models an "interrogation step" but implements a
single-pass distillation. This app is the real multi-turn loop, and its
value is measurable, not cosmetic:

1. **Facts outside the document.** `StakeholderSim` takes `hidden_notes` —
   requirements the stakeholder knows but the document omits. Only asking
   surfaces them; a one-shot distiller cannot. Training episodes plant
   hidden notes and check whether the distilled requirements recovered
   them.
2. **Ambiguity becomes explicit.** With `improvise=False` (default) the
   stakeholder answers `NOT SPECIFIED.` for anything uncovered; the
   interrogator must then log an `open_question` or a requirement with
   `source: assumption` — never a silently invented fact.
3. **Requirements are atomic and typed** (`ordering` / `authorization` /
   `value` / `branch` / `termination` / `role`), because the faithfulness
   suite checks them one by one against the drafted protocol. A prose blob
   can't be checked item-wise; a checklist can.

## The faithfulness metric (what "reflects the user intent" means here)

Three instruments, cheapest first; no single LLM opinion is ever the whole
verdict:

| # | Instrument | Mechanism | Catches |
|---|---|---|---|
| 1 | **Requirement coverage** (primary) | checker LLM must find each requirement in the protocol and cite evidence; must also list `ungrounded` interactions | omissions (per item), hallucinated structure |
| 2 | **Back-translation** (the round-trip idea) | one call sees ONLY the protocol and reconstructs the intent (`back_translate()` has no intent parameter — that signature is the isolation mechanism); a separate comparator scores the reconstruction 0–100 with missing/added lists | global drift, mis-emphasis |
| 3 | **Gold E5 equivalence** (optional diagnostic) | `eval/validity.bisim_equivalent` against a reference | Structural differences under the equivalence check; not refinement equivalence or intent truth |

The evaluator records its policy and threshold in each new report.
Protocol-expressible MUST requirements must all be covered `yes`; a high
average cannot hide a critical omission. Without MUST priorities, all
protocol requirements are required. Ungrounded additions and a back-translation
score below the threshold also block acceptance. Exact role/topology matching
remains the default constraint; diagnostic topology is an explicit alternative
for independently grounded evaluations that allow different implementations.
Historical reports without a policy version are not silently reclassified.

### Policy requirements are reported, never scored

Some real requirements **cannot be expressed as a session type at all**: a
protocol constrains *roles* and the messages between them, but says nothing
about which *principal* inhabits a role. The first live episode produced the
canonical example — "the FinanceApprover and the PaymentProcessor must be
distinct people." Grading a protocol on that is a category error, and left
uncorrected it makes `faithful=True` unreachable for any realistic intent
and teaches the drafter to fake compliance.

So the interrogator tags these `kind: policy` **at distill time, before any
protocol exists** (it therefore cannot be used afterwards to excuse a weak
draft). They are excluded from the coverage checker's input, from recall,
and from the back-translation reference, and are reported separately as
obligations handed to the deployment/identity layer.

An external similarity scorer (e.g. `azure-ai-evaluation`'s
`SimilarityEvaluator`) can replace the comparator seat via the `compare_fn`
parameter without touching anything else. For **calibrated headline
numbers**, use the seam_bench judge panel (J-fwd / J-back / J-probe with
human-audit calibration) — `faithfulness.run_seam_panel` is the bridge;
this in-loop suite is the fast per-episode training signal.

## Prompt-level training (no weight updates)

`optimize.build_prompt_pack` mines the corpus into a versioned
`PromptPack`:

- **Few-shot exemplars** — (intent, protocol) pairs from episodes that were
  both valid **and** faithful, retrieved per-intent by BM25
  (`t0/exemplars.ExemplarIndex`). Valid-but-unfaithful episodes are
  excluded by default: they would teach exactly the failure mode this app
  exists to prevent.
- **Rulebook** — validator counterexamples grouped into error families;
  recurring families become standing lesson lines in the drafter's system
  prompt. A failure the validator caught twice should not need catching a
  third time.

Compare packs by re-running the same eval set and diffing
validity-first-try rate, mean repair rounds, and faithfulness rate — the
corpus records all three. When prompt-level gains plateau, the same corpus
is the SFT dataset; weight tuning (SEAM_TRAINING_EXECUTION_PLAN.md) is the
escalation path, not the starting point.

## Starting the app

### One-time setup

**1. Python environment** (Python 3.13, from the repo root):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-lock.txt
```

Use `pip`, not `uv`. Behind a corporate network pip reads the approved
mirror from `C:\ProgramData\pip\pip.ini` automatically; uv does not, and
its installs fail with `Failed to fetch`.

**2. Java 17+** — the Scribble validator is a Java toolchain. Check with
`java -version`. Without it the app still starts, but only mock runs work.

**3. An LLM.** Two options:

- *Azure with your own login (no key stored anywhere):* `az login`, then
  set `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_DEPLOYMENT` — or fill them
  into the app's **Settings — your LLM** panel.
- *Anything else* (openai.com, vLLM, LiteLLM, Ollama, a gateway): open the
  app, use the **Settings** panel, choose provider `openai`, paste the base
  URL, model name and key. Press **Test** before running anything. The key
  is saved to `experiments/intent_loop/.settings.json` (gitignored) and is
  never returned by the API — see `settings.py` for the secret-handling
  rules.

### Start it

```powershell
# from the repo root
python -m experiments.intent_loop web
```

Then open **http://127.0.0.1:8765**. In VS Code: `Ctrl+Shift+P` →
**Simple Browser: Show** → paste the URL. Stop it with `Ctrl+C`.

### Check it is actually ready

```powershell
curl http://127.0.0.1:8765/api/health
```

A healthy response says `"llm": {"configured": true, …}` (a model is
reachable) and `"validator": {"available": true, "detail": "scribble-java
jars present"}` (real Scribble is wired in). If `configured` is false, fix
it in the Settings panel. If `validator.available` is false, install Java —
or run with the mock validator, but every artifact from a mock run is
stamped `validator: mock` and is never evidence.

### First run — free, offline, no LLM calls

Tick **mock** in the UI, or `python -m experiments.intent_loop run --mock`.
It walks the whole loop in a second and costs nothing; use it to confirm
the install before spending budget.

### A real run

```powershell
python -m experiments.intent_loop run --intent-file path\to\your-intent.md `
    --out experiments\intent_loop\sessions\my_run_01
```

A live episode is 8–15 LLM calls and takes minutes. In the UI runs are
asynchronous — the page polls; do not hold the browser waiting. More flags
(`--pack`, `--gold`, `--hidden-notes`) are under [Usage](#usage).

**The run pauses part-way, on purpose.** It stops after interrogating and
distilling, at the stage `understood`: *"waiting for you to confirm this is
what you meant — no protocol has been written and Scribble has not run."*
That pause is the point of the app. Read the requirement checklist, correct
it, then let it draft.

### Common problems

| Symptom | Cause and fix |
|---|---|
| `Address already in use` on 8765 | Something else holds the port. Start with `--port 8766`. |
| `real validator unavailable` (HTTP 409) | Java missing, or the Scribble jars are not in the checkout. Install Java 17+, or pass `--validator mock` for development only. |
| `configured: false` in health | No endpoint/model set. Use the Settings panel, press Test. |
| Page loads but runs do nothing | Read the terminal you started it from — errors print there, not in the browser. |

### Do not expose it

The server binds to `127.0.0.1`, has no authentication, and can spend LLM
budget: anyone who can reach it can spend your key. `--host` exists for
devcontainers only; put an authenticating proxy in front if you must.

## The app (humans + agents, one API)

The browser UI is a thin client over exactly the endpoints an agent calls —
there are no private routes, so anything a person can do here an agent can
do headlessly. Agents discover the surface with `GET /api/manifest`.

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | readiness: is an LLM configured, is the real Scribble toolchain wired |
| `GET /api/manifest` | self-describing endpoint catalog (agent entry point) |
| `GET /api/episodes` · `/api/episodes/<session>` | episode summaries · one episode in full |
| `POST /api/runs` → `{job_id}` | start an episode (async — a live one is 8–15 LLM calls) |
| `GET /api/runs/<job_id>` | job state + stage events: `start → interrogated → drafted → evaluated → done` |
| `GET /api/corpus` | corpus statistics |
| `POST /api/packs` | mine a prompt pack — **prompt-level training** |
| `GET /api/training/stats` | how many fine-tuning examples exist, and what was dropped |
| `POST /api/training/export` | write train/validation JSONL — **weight-level training** |

Runs are asynchronous because a live episode takes minutes; poll the job
rather than holding a request open. On the security of this surface, see
[Do not expose it](#do-not-expose-it) above.

## Fine-tuning the target model

Two levels, same corpus, in the order you should try them:

1. **Prompt level** (`POST /api/packs`, or `optimize`) — few-shot exemplars
   + validator-error rulebook. Zero GPU cost, auditable, transferable
   across models. Start here.
2. **Weight level** (`POST /api/training/export`, or `export-sft`) — emits
   chat-format JSONL that Azure OpenAI / OpenAI fine-tuning accepts as-is:
   - *drafting* examples: distilled spec → a protocol that was **both
     valid and faithful** (a valid-but-unfaithful protocol is exactly the
     failure this project exists to prevent — training on it teaches the
     model to produce more);
   - *repair* examples: (spec, broken draft, the validator's verbatim
     error) → the draft that validated next, mined from consecutive real
     attempts rather than synthetic corruption.

   Splitting is **by intent hash, never by row**, so two episodes on the
   same document cannot straddle train/validation — the leak that makes a
   fine-tune look better than it is. The training prompts are the
   *zero-shot* forms: a fine-tune should internalize what the prompt pack
   carries, so the served model needs a shorter prompt than the baseline.

Measure a pack or a checkpoint the same way: re-run the same intents and
diff validity-first-try, mean repair rounds, and faithfulness rate — the
corpus records all three.

## Usage

```bash
# offline demo/smoke — zero network, zero cost, scripted end to end
python -m experiments.intent_loop run --mock

# real episode (Foundry-first LLM calls, real Scribble validator; az login first)
python -m experiments.intent_loop run --intent-file docs/handbook_markdown.md \
    --out experiments/intent_loop/sessions/handbook_01

# live LLM on a machine without the Scribble toolchain (development only —
# every artifact is stamped `validator: mock` and is never evidence)
python -m experiments.intent_loop run --intent-file intent.md --validator mock

# with a known-correct reference protocol (adds the E5 check)
python -m experiments.intent_loop run --intent-file intent.md \
    --gold experiments/cases/finance/protocols/v1.scr

# mine the corpus into a prompt pack, then draft with it
python -m experiments.intent_loop optimize --version v2
python -m experiments.intent_loop run --intent-file intent.md \
    --pack experiments/intent_loop/packs/pack_v2.json

python -m experiments.intent_loop show-corpus
```

Every episode persists a full audit trail under `sessions/<ts>/`:
`document.md`, `transcript.json`, `intent_distilled.md`, `drafts/attempt_*`
with per-attempt validator verdicts, `protocol.scr`, `faithfulness.json`,
`record.json`. Mock runs are labeled `validator: mock` in every artifact
and are never evidence.

## What is reused, not rebuilt

| piece | reused from |
|---|---|
| Drafter interface + validate/repair production loop | `seam_bench/t0/drafter.py`, `t0/repair_loop.py` |
| Real Scribble validation + E5 equivalence | `seam_bench/eval/validity.py` |
| BM25 few-shot retrieval | `seam_bench/t0/exemplars.py` |
| Calibrated faithfulness panel (optional bridge) | `seam_bench/judge/` |
| Foundry-first LLM transport | `stjp_core/foundry/llm_client.py` |

Relationship to `experiments/scripts/intent_pipeline.py`: that script
produces the *benchmark* intent artifacts (one-shot distillation, label-leak
guard, human `approve` gate) and stays the source of truth for benchmark
runs. This app is the *research loop* on the interrogation/drafting seam;
if its distilled artifacts are ever fed into benchmark arms, they must
first pass `intent_pipeline.py check` (label-leak + goal-coverage).
