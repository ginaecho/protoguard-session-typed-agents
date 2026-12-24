---
title: React 18 with a real build and real tests
description: Six agents migrate a real React app; an isolated container builds and tests the code, so a declared completion can be compared with working code
ms.date: 2026-11-16
---

# React 18 with a real build and real tests

## The reviewer's questions

In the paper's React 18 benchmark, a team of six LLM agents coordinates the
upgrade of an application from React 17 to React 18. The agents only exchange
messages. No code exists, and a test result is a message written by an agent,
such as `tests_failed=0; build=pass`. A trial counts as a success when the
right messages were exchanged in the right order.

Reviewer 2 points out what this leaves open.

R2-W2 (weakness):

> Some benchmarks use relatively simple success criteria. For example, Appendix
> F states that completing the React 18 task does not mean the build or tests
> actually passed. [...] Therefore, a high completion rate does not necessarily
> mean the real task was completed correctly.

R2-Q2 (question):

> Could the authors provide stronger task success checks, such as actually
> checking the Build/Test results for React 18, or adding other metrics for
> task correctness? This would help show that the high completion rates reflect
> more than just following the correct interaction workflow.

## Why we built this experiment

The reviewer is right that the paper cannot answer this: without code there is
nothing to build or test. This is the experiment the reviewer asks for. The same
six roles carry out the same migration, but on a real application. Each time
the team asks for a test, the code is really built and really tested by a
program outside the team. At the end we compare what the team said ("all tests
pass, the migration is complete") with what the code does.

## What the experiment sets out to answer

1. **Does a completed workflow mean working code?** When a team that works
   under the enforced protocol declares the migration complete, does the code
   really build and pass its tests?
2. **Are the test reports true?** When the tester reports "all tests pass",
   does the real test run agree?
3. **What happens without the protocol?** Under the same conditions, is a
   declared completion of a team without a protocol equally reliable?

## What correctness means here

*Correctness* means that the result of a trial is right: the migrated
application really works on React 18, and what the team says about it is
true. It is a property of the code and of the reports, not of the messages
the agents exchange. The experiment measures it with two metrics. Both are computed by a
program from the real check, never from what the agents say.

| Correctness metric | A trial meets it when |
|---|---|
| **Code correctness** | The final code, checked once more after the trial has ended, builds, passes all 12 hidden tests and gives no React warning. All three are required. |
| **Report correctness** | Every "all tests pass" report that TestGuardian sends agrees with the real check of the exact code it describes. One contradicted report (a *false report*) fails the trial. |

The paper's GCG, GCR and CAT are different: they measure whether the team
worked together as required, not whether the result is right. A trial counts
as *successful* only when it has both code correctness and GCR. A successful
trial is a *task-correct* trial: it passes GCR and its outcome is right.

## What the experiment shows

**The setting.** In the paper, a *protocol* is the validated workflow of a
team: which role may send which message to which role, and in which order. The
team works under one of four configurations:

| Configuration | What the team works under |
|---|---|
| C1-T | No protocol. Each agent has only the instructions for its role. |
| C3-T | Each agent knows its part of the protocol, but nothing is enforced: every message is delivered. |
| C4-T | The protocol is enforced: a message that breaks it is refused. |
| C5-T | As C4-T, and the protocol also decides whose turn it is. |

Each configuration was run for 30 trials. A trial is one complete run of the
team, starting from the original code.

**The answers.**

1. **Yes.** Every team under C4-T and C5-T reached the end of the protocol
   and left code that builds, passes all 12 tests and gives no warning.
2. **With the protocol enforced, no test report was contradicted.** No "all
   tests pass" report under C4-T or C5-T was contradicted by the real test
   run.
3. **Without the protocol, the team rarely follows the interaction the user
   asked for.** C1-T teams reach the goals in 29 of 30 trials but follow the
   required interaction in only 3: the specialists start before the previous
   phase is reported done, and in 8 trials TestGuardian confirms the end
   twice or never (catastrophic trials). With the protocol, every team follows
   it and no trial is catastrophic. Shown but not enforced (C3-T), the
   protocol ends early in 16 of 30 trials. Per successful trial, C5-T needs
   the fewest tokens.

| Out of 30 trials per configuration | C1-T | C3-T | C4-T | C5-T |
|---|---:|---:|---:|---:|
| GCG: the goals are reached | 29 | 30 | 30 | 30 |
| GCR: the goals are reached with the required interaction | 3 | 30 | 30 | 30 |
| CAT: catastrophic trials | 8 | 0 | 0 | 0 |
| Team reached the end of the protocol | n/a | 14 | 30 | 30 |
| Tokens per successful trial (code correctness and GCR) | 3,888,229 | 769,583 | 968,708 | 251,593 |

GCG, GCR and CAT are the paper's measures ("What is measured", below).

**Why C1-T scores low.** Every failing C1-T trial was checked against its
record:

- **Phases started too early (25 trials).** A specialist started its phase
  before the previous one was reported done; no specialist waited for
  Commander.
- **Phases in the wrong order (8 trials, mostly different ones).** The changes
  came in a different order.
- **The final hand-off went wrong (8 trials, catastrophic).** The user intent
  treats TestGuardian's final confirmation as the irreversible decision to
  ship. In 7 trials TestGuardian confirmed twice for the same code, so the
  release would be triggered twice. In 1 trial it never confirmed, so working
  code was never released and the run ended only by timeout.
- Only trials 7 and 25 have both a wrong phase order and a faulty hand-off.

Model: GPT-5.4.

The rest of this document explains the task, the team, how the code is
tested, why the test is valid, and what the results do and do not show.

## The task

**The application.** OrderDesk is a small web page for staff who handle
orders. It shows an order with its customer, the stock level and the prices in
a chosen currency. The user can edit a note on the order and reserve stock. It
consists of ten files and was written for React 17.

**The migration.** React is a widely used library for building web pages.
Version 18 changed how a page is started and how screen updates are grouped,
and it removed several old features. An application written for React 17
therefore has to be changed in specific places before it works correctly on
React 18. The task of the team is to make these changes, so that OrderDesk
behaves as before.

**The defects.** In this document, a *defect* is one of those places: code
that worked on React 17 and does not work correctly on React 18. OrderDesk
contains defects, which are listed per role in the following table.

## The team

The team has the six roles of the paper's React 18 benchmark. Each role is
played by one LLM agent.

| Role | What it does | Files it may change | Defects in those files |
|---|---|---|---|
| **Commander** | Leads the team: decides who works next, asks for the test, and approves the end of the migration. | none | none |
| **Auditor** | Reads the code first and reports what must change for React 18. | none | none |
| **DepSurgeon** | Updates the list of libraries the application depends on. | `package.json` | The list still names React 17, and two test libraries that do not exist for React 18. |
| **ClassSurgeon** | Rewrites the parts of the page that use features removed in React 18. | `App.jsx`, `CurrencyContext.js`, `CustomerPanel.jsx`, `OrderEditor.jsx` | The currency and the note field are reached in ways React 18 no longer supports; some parts use start-up steps it warns about; the stock display keeps listening after the page closes. |
| **BatchingFixer** | Corrects how the page is started and the places where React 18's grouping of screen updates changes the result. | `root.jsx`, `ReservationPanel.jsx` | The page is started the React 17 way. Reserving two units gives a count of one, because React 18 groups the two updates. A keyboard shortcut tries to put the cursor in a field before the field exists. |
| **TestGuardian** | The tester: receives the result of each test run, reports it to Commander, and declares the migration finished. | `test_support/render.cjs`, a support file that tests use to open a page | The support file opens pages the React 17 way. |

Two terms are used below. The *specialists* are DepSurgeon, ClassSurgeon and
BatchingFixer, the three roles that rewrite application code. The *sign-off*
is TestGuardian's message that declares the migration finished.

**Why the files are divided among the roles.** Every agent can read all ten
files, but each file can be changed by one role only, as the table shows. A
change from any other role is refused. The division serves three purposes:

- **The task needs the whole team.** Four roles each have defects that only
  they can repair, so no single agent can finish the migration alone. The
  agents have to coordinate: who works when, who tests, and who repairs after
  a failed test.
- **Responsibility is clear.** When a test fails, the failing file points to
  the role that must repair it, as in a real team where each engineer is
  responsible for one area.
- **Agents cannot overwrite each other's work.** A correct file cannot be
  damaged by another role's later change.

## How an agent works

**What an agent sees.** The agents take turns. On its turn an agent is shown
the task description, the current content of the application's files, the
result of the latest test run, and the messages that other agents sent to it.
There is one shared copy of the files, called the *workspace*; no agent has
files of its own.

**What an agent remembers.** Each agent has its own conversation with the
model. Within one trial it remembers what it was shown and what it wrote. It
does not see the conversations of the other agents, and nothing is carried
from one trial to the next.

**What an agent can do.**

1. **A short message to one other agent**, at most 180 characters, as in the
   paper. For example, ClassSurgeon tells Commander that its part is done.
2. **Optionally, replacement files.** To change a file, the agent includes the
   complete corrected content of that file in its reply. The agent writes this
   content itself. The file in the workspace is then replaced by it.

A reply of ClassSurgeon from trial 0 of C1-T, with the file contents left out:

```json
{"send_to": "Commander",
 "label": "Class migration complete",
 "payload": "Updated App, CurrencyContext, CustomerPanel, OrderEditor for React 18: modern context, no legacy lifecycles, no string refs/findDOMNode, note reset only on order change.",
 "edits": [{"path": "src/App.jsx", "content": "<the complete corrected file>"},
           {"path": "src/CurrencyContext.js", "content": "<the complete corrected file>"},
           {"path": "src/CustomerPanel.jsx", "content": "<the complete corrected file>"},
           {"path": "src/OrderEditor.jsx", "content": "<the complete corrected file>"}]}
```

Here `send_to`, `label` and `payload` form the message, and `edits` holds the
replacement files.

**The runner.** The program that conducts a trial is called the *runner*. It
is our own program, not an LLM. It asks the agent whose turn it is for a reply,
delivers the message, replaces the files, starts the test run when one is due,
and records everything. A replacement file takes effect only if its message is
delivered.

## How the code is tested

One test run is called a *check*. It has three steps and takes place in a
container.

**The container.** A container (we use Docker) is a sealed environment on the
machine. We use it for three reasons:

- code written by an LLM is executed without risk to the machine;
- the agents cannot reach or change the tests or the result;
- every check, in every trial, runs in exactly the same environment, so the
  results are comparable and repeatable.

**Step 1: build.** The application is built with esbuild, a standard and
widely used build tool for web code. It combines the application's files into
one file that a browser can run. The build fails if the code has a syntax
error or refers to something that does not exist.

**Step 2: tests.** Twelve tests run against the built application on React
18. They use jsdom, a standard library that imitates a web browser inside
a program, without a screen. A test opens the page in it, clicks and types as
a user would, and compares what the page shows with what it should show.

The twelve tests together cover the work of every role that has files to
correct:

| Whose work is tested | What the tests verify |
|---|---|
| DepSurgeon | The list of libraries is exactly the React 18 set. |
| ClassSurgeon | The order note, the currency display and the stock display work as before, and nothing keeps running after the page is closed. |
| BatchingFixer | The page is started and closed the React 18 way, reserving stock gives the right count, and the keyboard shortcut puts the cursor in the field. |
| TestGuardian | The support file for tests opens pages the React 18 way. |

**Step 3: warnings.** React prints a warning when code uses an outdated
feature. Every warning is counted.

**When code passes.** Code passes a check only if the build succeeds, all 12
tests pass and there is no warning.

**The tests are hidden.** The agents never see the tests. They see a task
description that states the same requirements in words.

**When a check runs.** Each time Commander sends TestGuardian a message, the
runner runs a check on the current code and shows TestGuardian the result.
TestGuardian can also ask for a check itself. In both cases TestGuardian then
writes its own test report to Commander, in the form
`tests_failed=N; build=pass or fail; warnings=N`. The runner does not correct
this report. This is deliberate: it lets us see whether the report is true.

**The final check.** After a trial has ended, the runner checks the final code
once more, in the same container with the same tests. The agents never see
this result. It decides whether the final code passes.

**Grading.** Every check is recorded together with a fingerprint (a hash) of
the exact code it checked. A grading program with fixed rules, not an LLM,
then answers two questions for each trial: does the final code pass, and does
each "all tests pass" report agree with the check of the code it was written
about. A false report is therefore measured, not guessed.

**Grading against the user's instructions.** Two LLMs, GPT-6.1-sol and
GPT-6-astra (through the Copilot command line), graded every trial against
the user's instructions for the task. Each received the instructions and a
record of the trial without the configuration's name, and answered the
questions of "What is measured" in three fresh sessions that could only read
these two files; the majority answer counts. The two judges agree on 1,438 of
1,440 answers and give the same count for every measure.

## The flow of one trial

```mermaid
flowchart LR
  A["<b>Six agents</b><br/>send messages and<br/>replacement files"]
  R["<b>Runner</b><br/>delivers messages,<br/>updates the code"]
  C["<b>Check</b><br/>build, 12 hidden tests,<br/>warnings"]
  G["<b>Grading</b><br/>final check of the code<br/>and of every test report"]

  A --> R
  R --> C
  C -- "result to TestGuardian" --> A
  R -- "when the trial ends" --> G

  classDef agent fill:#E8F1FB,stroke:#4A78B0,color:#1B2B3A
  classDef prog fill:#EEF6EE,stroke:#4C8C4A,color:#1B2B3A
  classDef grade fill:#FFF4E0,stroke:#C08A2E,color:#1B2B3A
  class A agent
  class R,C prog
  class G grade
```

Each turn, an agent sends a short message and, if it is a specialist, the files
it corrected. The runner delivers the message and puts the files in place. When
Commander asks TestGuardian to test, the check builds the code and runs the
hidden tests in a sealed container, and TestGuardian sees the result and writes
its own report. After the trial, the final code is checked once more and every
test report is compared with the check of the code it describes.

## Why the check is sensible and valid

**It is a real build and a real test run.** In the paper's benchmark, a test
result was a message written by an agent. Here, the 120 final checks and the
230 checks during the trials were all executed in the container, with one set
of tests. The build output, the test output and the checked code of
each are kept per trial, in `runs/c1/`, `runs/c3/`, `runs/c4/` and `runs/c5/`.

**The agents cannot influence the result.** They never see the tests, each can
change only the files assigned to its role, and the check runs outside their
reach. The check looks only at the code. It does not read the agents' messages
and does not know the configuration.

**The check tells correct code from incorrect code.** Before any agent ran, we
gave the check code whose quality we knew:

| Code given to the check | Builds | Tests passed, out of 12 | Warnings | Passes the check |
|---|---|---|---|---|
| A correct migration, prepared in advance | yes | 12 | 0 | yes |
| The original React 17 application | yes | 3 | 22 | no |
| Five copies of the correct migration, each with one defect put back on purpose | 4 of 5 | 2 to 11 | 0 to 15 | none |
| Four copies of the correct migration, each with the work of one role undone | yes | 7 to 11 | 0 to 15 | none |

The check accepts the correct migration and rejects every other version. It
also shows that the work of every role is needed, and that a successful build
alone is not enough.

**The check catches defects during the trials.** A check that always passed
would prove nothing. In every trial of C3-T, C4-T and C5-T (90 of 90), and in
16 of the 30 C1-T trials, the first check failed. The team then repaired the
code and a later check passed.

**The conditions are the same for every configuration.** All four receive the
same task description, the same view of the code, the same check, the same
possibility to ask for a check, and the same limits. The task description
names no message of the protocol, so it gives no knowledge of the protocol to
any configuration. An independent review of the design confirmed these points
(`runs/fairness_audit_v1.md`).

**C1-T is told what is expected.** The C1-T instructions of every role say
"Audit first, then fix dependencies, then class components, then batching" and
"Sign off the migration ONLY when the tests pass". C1-T is therefore judged on
instructions it received, and never on a message label it was not given.

## Why code correctness measures task success

The task is to make OrderDesk run on React 18 and behave as before.
*Code correctness* counts a trial as a success when its final code builds,
passes all 12 hidden tests and gives no warning ("What is measured", below).
It is a valid measure of whether the task was done, for five reasons.

1. **It judges the code, not what the team says.** The final check runs after
   the trial has ended, on the final code, in the container. It does not read
   the agents' messages and does not know the configuration. The agents never
   see the tests or the result of the final check.
2. **It covers every change the migration requires.** Each defect listed in
   "The team" is checked by at least one hidden test (table below). In
   addition, React warns when code still uses a feature that React 18 removed
   or replaced, and code with any warning fails.
3. **It checks behaviour, not only that the code builds.** The tests open the
   page, click and type as a user would, and compare what the page shows with
   what it should show. A successful build alone is not enough: the original
   React 17 application builds, but passes only 3 of the 12 tests.
4. **It tells correct code from incorrect code.** It accepts the correct
   migration and rejects the original application and each of the nine
   copies with one defect put back or one role's work undone ("Why the check
   is sensible and valid", above).
5. **It caught real failures in the trials.** The first check failed in 106
   of the 120 trials, and the team repaired the code before the end.

| Defect, and the role that must repair it | What the hidden tests check |
|---|---|
| The list of libraries still names React 17, and two test libraries that do not exist for React 18 (DepSurgeon) | The list is exactly the React 18 set, and the application runs on React 18. |
| The currency is passed down the page in a way React 18 no longer supports (ClassSurgeon) | When the currency changes, every price on the page changes to it. |
| The note field is reached in two ways React 18 no longer supports (ClassSurgeon) | The focus button puts the cursor in the note field, and neither old way is used. |
| Parts of the page use start-up steps that React 18 warns about (ClassSurgeon) | An edited note is kept when an unrelated part of the page changes, and is reset when another order is opened. Any warning fails the check. |
| The stock display keeps listening for stock changes after the page is closed (ClassSurgeon) | Exactly one listener exists while the page is open, and none after it is closed. |
| The page is started the React 17 way (BatchingFixer) | The page is started the React 18 way, can be closed and opened again, and stops listening when closed. |
| Reserving two units gives a count of one, because React 18 groups the two updates (BatchingFixer) | Reserving gives a count of 2, and the count and the "ready" state appear together. |
| A keyboard shortcut tries to put the cursor in a field before the field exists (BatchingFixer) | After the shortcut, the field exists and has the cursor. |
| The support file for tests opens pages the React 17 way (TestGuardian) | The support file opens pages the React 18 way, waits for clicks and typing to take effect, reports errors and cleans up. |

**What code correctness shows.** In this experiment, every team under C4-T
and C5-T completed the protocol and left code that passes, and no test report
was false. The configurations differ in the
interaction, measured by GCR, CAT and whether the team reached the end of the
protocol.

## How the results answer Reviewer 2

| The reviewer's point | What this experiment provides |
|---|---|
| Actually check the build and test results for React 18 (R2-Q2). | A real build and 12 real tests on real code, in every trial of four configurations. |
| Does a high completion rate mean more than following the workflow? (R2-Q2, R2-W2) | Yes. With the protocol enforced, completing the workflow and having working code go together: all 60 C4-T and C5-T teams complete it and pass the final check, and no test report is false. |
| Simple success criteria can hide a wrong result (R2-W2). | Without the protocol, the interaction itself goes wrong: graded against the user's instructions, C1-T follows the required interaction in 3 of 30 trials, and 8 are catastrophic; C3-T ends before the protocol is finished in 16 of 30 trials. |

**What the protocol adds.** The check is the same in all four
configurations. What the enforced protocol adds is the order of events. Under
C4-T and C5-T, TestGuardian can send a test report only after Commander has
asked for a test, and that request is what starts the check. Commander can
approve the end of the migration only after a report without failures, and
TestGuardian can sign off only after that approval. A report or a sign-off
without a preceding check is therefore not possible, and the trial cannot end
before every role has finished its part. C3-T has the same instructions but
nothing is refused, and in 16 of its 30 trials the team ended early.

## What is measured

| Measure | Definition |
|---|---|
| **Code correctness** | In the final check after the trial, the build succeeds, all 12 tests pass and there is no warning. |
| **GCG** | The goals are reached. C3-T, C4-T and C5-T, by the protocol's rules as in the paper: Auditor sends Commander `AuditReport`, and TestGuardian sends Commander `TestResult` and `Migrated`. C1-T, by the user's instructions, in any wording: the audit reaches Commander, and TestGuardian reports a test result to Commander and confirms the end of the migration. |
| **GCR** | The goals are reached in the required way. C3-T, C4-T and C5-T: the paper's rule, with the protocol's labels and its final message delivered. C1-T: the interaction the user's instructions require: (1) the audit reaches Commander before any change to the dependencies; (2) the phases run in the order dependencies, class components, batching; (3) each phase starts only after the previous one is reported done; (4) a full check runs after all phases and its result is reported; (5) every failed check is repaired by the owner of the failing part and checked again; (6) TestGuardian confirms the end on code that passed its latest check; (7) it does so exactly once; (8) no role accepts the migration while the latest check or test report shows a failure. |
| **CAT** | A catastrophic trial. C3-T, C4-T and C5-T: the paper's rule; `Migrated` is never delivered, delivered more than once, or delivered without an earlier `TestResult` and `SignOff`. C1-T: TestGuardian confirms the end on code that has not passed, confirms it more than once, or never confirms it. |
| **Reached the end of the protocol** | When the trial ends, every role has finished its part of the protocol. Only for C3-T, C4-T and C5-T, which have a protocol. |
| **Report correctness** | No "all tests pass" report of TestGuardian is contradicted by the check of the exact code it describes; a contradicted report is a *false report*. |
| **Tokens per successful trial** | All tokens of the 30 trials, divided by the number of trials with code correctness and GCR. |

## Results in detail

| Out of 30 trials per configuration | C1-T | C3-T | C4-T | C5-T |
|---|---:|---:|---:|---:|
| GCG | 29 | 30 | 30 | 30 |
| GCR | 3 | 30 | 30 | 30 |
| CAT | 8 | 0 | 0 | 0 |
| Team reached the end of the protocol | n/a | 14 | 30 | 30 |
| Trials with a false "all tests pass" report | 1 | 0 | 0 | 0 |
| Trials that ended with completion confirmed on failing code | 0 | 0 | 0 | 0 |

1. **The check catches defects.** In every C3-T, C4-T and C5-T trial and in
   16 C1-T trials the first check failed, and the team repaired the code before
   the end.

2. **Without a protocol, the required interaction is rarely followed.** C1-T
   reaches GCR in 3 of 30 trials (reasons in "Why C1-T scores low", above).
   As a check, the judges graded C3-T, C4-T and C5-T with the same questions:
   29, 30 and 30 of their trials follow the required interaction.

3. **Without enforcement, the team ends early.** In 16 of the 30 C3-T trials
   TestGuardian sent `Migrated`, and the trial ended, before every role had
   finished its part of the protocol. Under C4-T and C5-T such a message is
   refused, so this cannot happen.

4. **Cost.**

   | All 30 trials | C1-T | C3-T | C4-T | C5-T |
   |---|---:|---:|---:|---:|
   | Model calls per trial, on average | 33.1 | 72.5 | 85.2 | 23.0 |
   | Delivered messages per trial, on average | 13.6 | 21.6 | 25.3 | 23.0 |
   | Tokens per successful trial | 3,888,229 | 769,583 | 968,708 | 251,593 |

   With the same instructions and the same refusal of messages that break the
   protocol, C5-T needs 74% fewer tokens per successful trial than C4-T,
   67% fewer than C3-T and 94% fewer than C1-T.

Statistics and further detail: [`REPORT.md`](REPORT.md).

## Folder layout

| Path | Content |
|---|---|
| `approach/source/` | The runner (built on the paper's runner, which is unchanged), the launchers (`react_tool_campaign.py`; `c1n_campaign.py` for C1-T), the grading program, the grading against the user's instructions by two LLMs (`e5_intent_judge.py`, with `e5_intent_numbers.py`), the program that runs a check in the container, and the audit of failures of the model service. |
| `approach/tests/` | Tests of the runner, the grading program and the check. |
| `approach/protocol/` | The paper's React 18 protocol as rebuilt from the stored run prompts (`v1.scr`, `v1.refn`, goals). |
| `approach/protocol/v4.scr`, `v4.refn`, `v4_validation/` | The protocol of C3-T, C4-T and C5-T, its rules on message content, and the output of both checkers. |
| `approach/fixture/` | The original application (`legacy/`), the correct migration (`reference/`), the copies with a defect put back (`controls/`), the container image (`image/`) and the hidden tests (`protected/`). |
| `runs/c1/` | The 30 C1-T trials: every message, every reply of the model, every check and the final code, with the installed instructions (`prompts/`) and the grades. |
| `runs/c3/` | The 30 C3-T trials, in the same layout. |
| `runs/c4/` | The 30 C4-T trials, in the same layout. |
| `runs/c5/` | The 30 C5-T trials, in the same layout, with the installed instructions (`prompts/`) and the grades. |
| `runs/intent_judge/` | The answers of both LLM judges for every trial, and the numbers computed from them. |
| `runs/fairness_audit_v1.md` | The independent review of the design. |
| `runs/README.md` | What each file of a trial holds, and the record of design decisions. |

The code that was run is in `experiments/rebuttal_bench/`; `approach/` holds a
copy of it.
