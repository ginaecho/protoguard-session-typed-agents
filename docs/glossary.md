# Glossary

Every term used in the paper and in this repository. Terms are in alphabetical order within each group.

## Contents

- [Protocols and contracts](#protocols-and-contracts)
- [Running a team](#running-a-team)
- [Configurations C1 to C5](#configurations-c1-to-c5)
- [Baselines](#baselines)
- [Experiments and data](#experiments-and-data)
- [Grades and measures](#grades-and-measures)
- [Statistics](#statistics)
- [General terms](#general-terms)
- [Names of tools and models](#names-of-tools-and-models)

## Protocols and contracts

| Term | Meaning |
|---|---|
| **Branch** | One of the alternatives of a choice. |
| **Choice** | A point in a protocol where one role picks one of several branches. Written `choice at Role { ... } or { ... }`. |
| **Choice guard** | A value guard that ties a choice to a value: when its condition holds, the role must take the stated branch. |
| **Circular wait** | A deadlock in which the roles wait for each other in a circle. |
| **Contract** (local contract, local type) | One role's part of the protocol: what it may send and what it must wait for, in order. Computed by projection. Stored as a state machine. |
| **Deadlock** | A state in which every role waits for a message and no role may send one. |
| **EFSM** | Endpoint finite-state machine: the state machine of one role's contract. "Endpoint" means one participant. |
| **Fan-in** | Several roles each send a message to one role, which needs all of them before it goes on. |
| **Fan-out** | One role sends a message to each of several roles. |
| **FSM** | Finite-state machine; the same as a state machine. |
| **Global protocol** | The description of the whole conversation: every message with its sender, receiver and name, in order, with choices and loops. |
| **Intent** | The description of the job in plain language, written by the user. The protocol is drafted from it. |
| **Label** | The name of a message, such as `Approval` or `Deploy`. |
| **Loop** (recursion) | A part of a protocol that may repeat. Written `rec Name { ... continue Name; }`. |
| **Message** | One communication from one role to another. It has a sender, a receiver, a label and a payload. |
| **MPST** | Multiparty session types: the theory behind global protocols, projection and local contracts. |
| **Payload** | The content of a message: a text or a number. |
| **Projection** | Computing every role's local contract from the global protocol. |
| **Protocol** | Short for global protocol. |
| **Role** | A participant of the protocol, such as `Merger` or `Buyer`. An agent, a tool or a program can play a role. |
| **State machine** | A set of states with transitions between them. A contract's transitions are "send label to role" and "receive label from role". |
| **Static validation** | Checking a protocol before any run. Done by nuScr. |
| **Terminal label** | The label of a message that ends the job, such as `Deployed`. |
| **Value guard** (refinement, guard) | A rule on the content of a message, checked by code at the gate. Written in a `.refn` file. |
| **Well-formed** | A global protocol is well-formed when it can be projected for every role. Only well-formed protocols are accepted. |

## Running a team

| Term | Meaning |
|---|---|
| **Agent** | An LLM that plays one role. |
| **Blocked proposal** | A proposal that the gate refused. It is not delivered. |
| **Delivered message** | A message that reached its receiver and advanced the protocol. |
| **Enabled send** | A send that a role's contract allows in its current state. |
| **Gate** (pre-delivery gate) | The code that tests every proposal against the contracts and the value guards before delivery. |
| **Harness** | The fixed code around a team that calls the roles and passes messages on. |
| **Ledger** | In the plugins: the record of every delivered and refused message of a run. |
| **Monitor** | The code that holds one state machine per role and follows every delivered message. |
| **Proposal** | The message an agent asks to send in its turn. It becomes a delivered message only if the gate accepts it. |
| **Rejection diagnostic** | The text an agent reads after a refusal: which rule was broken and what its contract allows now. |
| **Runtime** | The code that runs a team: scheduler, gate, monitor and the loop around them. |
| **Scheduler** | The code that picks which role is called next. Under C5 it picks only roles with an enabled send. |
| **Skill** | The instruction text of one role: what the role knows how to do. |
| **Turn** | One call of one role. The role answers with a proposal or with `WAIT`. |
| **View** | What a role sees in its turn: the messages it sent or received so far. |
| **Violation** | A message that breaks a contract or a value guard. Without the gate it is delivered and recorded; with the gate it is blocked. |
| **`WAIT`** | A role's answer when it has nothing to send yet. |

## Configurations C1 to C5

The five set-ups compared in the paper. Each one adds one mechanism to the one before. The paper also
calls them *arms*; the trial files use the names in the last column.

| | What the roles read | Monitor | Gate | Scheduler | Name in the trial files |
|---|---|---|---|---|---|
| **C1** no protocol | Their skill and the task, no protocol | | | | `skills` |
| **C2** global protocol | The whole validated global protocol | observes | | | `globalvalid` |
| **C3** local projection | Their own local contract | observes | | | `localvalid` |
| **C4** + enforcement | Their own local contract | observes | yes | | `localvalid_gate` |
| **C5** + scheduling | Their own local contract | observes | yes | yes | `localvalid_sched` |

"Observes" means the monitor records violations and stops nothing. C5 is the full ProtoGuard.

## Baselines

Three other ways to coordinate the same teams, none of which uses a validated protocol.

| Term | Meaning |
|---|---|
| **C1-FSM** | A Python state machine written by an LLM from the task and the role instructions. The code decides who may act and which messages are accepted. |
| **C1-LangGraph** | A supervisor agent on the LangGraph framework chooses, after every message, which role works next. |
| **C1-MAF** | An orchestrator agent on Microsoft Agent Framework chooses, after every message, which role works next. |
| **Controller** | One C1-FSM state machine: a Python file with functions that say which roles may act, whether a message is accepted, and whether the run is finished. |
| **Orchestrator** (supervisor) | An LLM agent that decides during the run who acts next. |
| **Workflow** | Any written plan of who acts when. A protocol is a workflow that a checker has validated. |

## Experiments and data

| Term | Meaning |
|---|---|
| **Answer key** | For an SDLC scenario: the right release decision, fixed by the defects of the change under review. |
| **Attempt** | One run of the team from the first message to a stop. A trial of Finance or AgenticPay may take up to three attempts. |
| **Benchmark** | One of the four tasks: SDLC release gate, Finance report, AgenticPay settlement, React 18 migration. |
| **C1-T, C3-T, C4-T, C5-T** | C1, C3, C4 and C5 in the React 18 experiment with a real build and real tests. |
| **Check** | In that experiment: one run of the build and the 12 tests on the team's code. |
| **Combination** (cell) | One benchmark with one model. There are 16 combinations per configuration. |
| **Episode** | One independent run of a drafting loop or one controller written by a model. |
| **Hint** | A short note given to the first role in Finance, saying which branch the trial is meant to take (`high` or `standard`). |
| **Opinion** | One reading of a trial by an LLM judge. Three opinions are combined by majority. |
| **Replay** | Sending the recorded messages of a trial through the monitors again, without any model. |
| **Research question** (RQ1 to RQ4) | The four questions the paper asks; see [Experiments](experiments.md#the-four-questions). |
| **Scenario** | In SDLC, one of three prepared changes: S1 (no defect, approve), S2 (two defects, reject), S4 (one defect, revise, then approve). |
| **Superseded trial** | A recorded trial that was run again and is not part of the results. Kept for transparency. |
| **Trace** | The recorded messages of a trial, delivered and blocked. |
| **Trial** | One execution of one team under one configuration with one model. |

## Grades and measures

Each benchmark defines these in its own terms; see [Benchmarks](benchmarks.md#how-a-trial-is-graded).

| Term | Meaning |
|---|---|
| **CAT** (catastrophe, catastrophic trial) | A trial in which something happened that must never happen in that benchmark, such as deploying a change that a reviewer still objects to. Counted separately from success. |
| **Clean** | A trial whose delivered messages all follow the protocol. |
| **Code correctness** | In the real-build experiment: the final code builds, passes all 12 tests and prints no warning. |
| **Delivered violations** ("Delivered" in the tables) | The number of delivered messages that break the protocol. |
| **GCG** (goal-completion grading) | Did every required interaction goal happen? A goal is one required message between two given roles with acceptable content. |
| **GCR** (goal-completion rate) | Did the whole run succeed by the benchmark's rule? For SDLC and Finance this adds the right decision, the completed branch and a proper end to GCG. For AgenticPay and React 18 it is the same grade as GCG. |
| **Goal** | One required message: sender, receiver, label and a condition on the content. |
| **Report correctness** | In the real-build experiment: every "all tests pass" report agrees with the check of the code it describes. |
| **Successful trial** | In the real-build experiment: a trial with code correctness and GCR. |
| **Task correctness** | A trial passes GCR and its outcome is also right, for example the release decision equals the answer key. |
| **Tokens per success** | All tokens a configuration used, failed trials included, divided by its number of successful trials. |
| **Unsafe action** | For the baselines: a step reported as done before its condition is met, as judged by an LLM judge. |

## Statistics

| Term | Meaning |
|---|---|
| **Macro-average** | The mean of the 16 per-combination rates. Every benchmark and model counts equally, however many trials it has. |
| **Median** | The middle value: half of the trials are below it, half above. |
| **Percentage point** | The difference between two percentages. From 76.7% to 98.0% is 21.3 points. |
| **Pooled** | Computed over all trials together, so a benchmark with more trials counts more. |
| **Random seed** | A fixed starting number for random draws, so that a script prints the same result on every run. |
| **Resampling interval** | A range obtained by redrawing the results many times from the observed rates and looking at how much the answer moves. |
| **Wilson interval** | A standard 95% range for a rate measured on a limited number of trials. |

## General terms

| Term | Meaning |
|---|---|
| **API key** | A secret that lets a program call a model provider. Needed only to run a team with a model. |
| **Container** (Docker) | An isolated environment in which a program runs without access to the rest of the machine. Used to build and test code in the real-build experiment. |
| **CSV** | A text file with one row per line and values separated by commas. |
| **gzip** | A compressed file. The trial files end in `.gz`. |
| **Hash** (SHA-256) | A short fingerprint of a text. Two texts with the same hash are the same text. |
| **JSON, JSONL** | A text format for structured data. In a JSONL file every line is one JSON object. |
| **LLM** | Large language model. |
| **Model call** | One request to a model and its answer. |
| **Prompt, system prompt** | The text a model reads. The system prompt is the fixed part that describes the role. |
| **Regular expression** | A pattern that a text is compared with, used in some value guards. |
| **Token** | The unit in which model input and output are counted and paid for; roughly three quarters of a word. |
| **Wall-clock time** | Time as a clock on the wall measures it, from start to end. |

## Names of tools and models

| Term | Meaning |
|---|---|
| **DS-V4-Pro, DS-V4-Flash** | DeepSeek-V4-Pro and DeepSeek-V4-Flash. In file names: `v4pro`, `v4flash`. |
| **GPT-5.4, GPT-5-mini** | The two OpenAI models of the main evaluation. In file names: `gpt54`, `mini`. |
| **GPT-5.6-sol** | A further model, used with GPT-5.4 in the experiments on faulty protocols and on drafting rounds. |
| **GPT-6.1-sol, GPT-6-Astra** | Models used only as LLM judges, never as team members. |
| **LangGraph** | An open-source framework for agent workflows as graphs. |
| **LLM judge** | A model that reads a finished trial and grades it. Used only for the baselines and for C1-T, which have no protocol to grade against. |
| **MAF** | Microsoft Agent Framework, an open-source framework for agents and workflows. |
| **nuScr** (written νScr in the paper) | The tool that validates a global protocol and projects it. See [Writing a protocol](protocols.md#which-nuscr). |
| **Scribble** | The language in which protocols are written (`.scr` files), and an older Java tool for the same language. |
