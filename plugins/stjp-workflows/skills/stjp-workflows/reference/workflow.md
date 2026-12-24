# Writing the team workflow

Part of the ProtoGuard skill (`../SKILL.md`): read it when `stjp run` says CACHE MISS or that a stored
workflow is not used. `stjp` means `node <plugin-root>/bin/stjp.js`.

## 1. The workflow JSON

**One draft, then patches.** Write the whole design in the first `workflow.json`: every role of
`--roles` takes part, and every interaction the intent describes is a step, in the order the work
happens. The compiler makes the protocol valid by itself (branch notices, honest branches, loop
bounds); what it sends back are only points of meaning (a rule a path breaks, an intent sentence not
accounted for, a number the intent does not give). Each comes back as a list: patch those points
and nothing else.


    {"workflow_name": "...", "steps": [STEP, ...],
     "outcomes": ["Label", ...],                     (the results the process may produce, see below)
     "rules":  [{"rule": "text of a must in the intent", "enforced_by": ["Label"], "after": "Label", "before": "Label", "ends": true}],
     "not_rules": [{"text": "a must of the intent", "reason": "why it is not about messages"}],   (optional)
     "not_outcomes": [{"label": "Label", "reason": "why it is not a result"}],                   (optional)
     "assumptions": ["how you read a point the intent leaves open", ...],   (see below)
     "redo": 2,                                      (optional: rounds a role may ask again before it stops)
     "honest_moves": "all",                          (optional: every message a role sends after receiving something
                                                      gets its "not yet", so a role can always say it has no evidence)
     "lazy_notices": true,                           (optional: a role hears which branch was taken only just before
                                                      its own first part in it, see below)
     "result": {"from": "A", "to": "B"}}             (result: optional; who delivers the outcome to whom)

    STEP is one of:
      {"message":  {"from": "A", "to": "B", "label": "ShortName", "content": "what the message carries",
                    "fields": {"name": FIELD, ...}, "checks": ["expression", ...],   (optional, see 1b)
                    "can_fail": true,                        (can_fail: optional, see below)
                    "carries": ["Label", ...]}}               (carries: optional, see "Every role holds")
      {"decision": {"by": "A", "branches": [{"when": "condition", "if": "expression", "steps": [STEP, ...]}, ...],
                    "not_decided": [STEP, ...]}}             (if: on every branch or on none, see 1a)
      {"loop":     {"name": "LOOP", "max": 2, "exhausted": [STEP, ...], "steps": [STEP, ...]}}
      {"repeat":   "LOOP"}
      {"work":     {"by": "A", "what": "work done without messaging anyone"}}
      {"end": true}                                          (only as the last step of a branch or of "exhausted")

Steps run in order. A loop ends when a path reaches its end without `repeat`. `max` is how many
times it may repeat after the first round: the intent's own limit ("at most three attempts in
total" is `2`), or `"unbounded"` when the intent sets none (without `max` the default is 3, a cap
the intent may not have). `"exhausted"` (optional, `max` from 1 to 5, no loop inside) is what the
last round does instead of starting another one ("after two failed retests the order is
cancelled"). `{"end": true}` ends the process there: the steps after the decision or the loop do
not run on that path. A branch that ends with a final refusal (or another negative answer) to the
party in `result`, while the steps after its decision belong to the other outcome, ends there by
itself; the compiler says so in its notes. Use PascalCase role names and labels. Write only the
real business messages: the plugin adds what nuScr needs (who tells whom which branch was taken,
loop limits, tail form) by itself. By default every role that must hear of a branch is told at its
head; with `"lazy_notices": true` (or `STJP_LAZY_NOTICES=on`) a role is told just before its own
first part in the branch, so no role learns an outcome before the messages the intent puts first.
It is off by default because a role told late may have to act before it has an honest move.

Design rules, so that every "must" holds and no role is forced to guess:
- **Read the intent into five things first** (this is the only part that needs your reading; the
  compiler does the rest by code): the roles; the conditions (every decision the values settle: a
  figure, a date, a count, a word sent earlier: routing, see 1a); the actions (every act the intent
  gives a role: a message it sends, a judgement it makes); and the outcomes: every result the
  process may produce (a payment, an approval or a decline, a delivery, the final notice); and the
  information: what each role works from (below). List
  those labels in `"outcomes"`. The compiler adds every label it can tell is one (cited by a rule,
  ending the process on a path, or named as an act on the world: pay, approve, ship, refund...),
  and declaring more than needed is safe. A label that looks like a result but is not (a request
  form named "PaymentRequest") goes in `"not_outcomes"` with the reason. A label a rule names only as its
  condition (`"after"` / `"before"`: the findings an approval follows, the quotes an award needs) is an
  outcome by default, and a role that cannot go on is then never allowed to ask for it again. Say
  which it is: in `"outcomes"` when sending it again would act twice (a payment, a goods receipt), or
  in `"not_outcomes"` with the reason when it is information that may be asked for again (findings,
  a report, a quote). The compiler asks for each one that matters.
- **Write down how you read what the intent leaves open**, one line each, in
  `"assumptions"`: what each rule applies to (each order line, or the whole order), who
  gets a copy, what a missing fact means. It is stored with the workflow and shown to whoever
  finds it for another case, who checks it against that case's material before reusing it.
- **Every role holds what it works from.** A role knows only the messages it receives. When the
  intent or a role's brief says a role checks, reviews, tests or decides against something another
  role wrote ("the Tester checks the code against the plan", "every case in the plan is handled"),
  that role must receive it before it acts; hearing of it through a message written from it is not
  enough. Give a message the role receives `"carries": ["Plan"]`: the program attaches the Plan
  that the sender holds, word for word, so no role copies it (a carried message can be carried on;
  `["Code"]` attaches the newest code, a fix included). Or send it to the role. The compiler finds
  these needs in the intent and the briefs, and refuses a workflow in which a role acts without one,
  with the path; `"not_needs": [{"role": "Reviewer", "of": "Plan", "reason": "..."}]` sets one aside.
- **List every "must" of the intent in `rules`** (an empty list if there is none), each with the
  message(s) that carry it out in `enforced_by`. The compiler checks every path of the workflow:
  without `after`/`before`, every path that completes must send it; with `"after": "X"`, it must
  follow every X that is sent, from a role that has heard of that X (a retry that sends X again needs it again); with `"before": "Y"`,
  it must come before Y, and the role that sends Y must have heard of it (received it, or a later
  message from a role that did). So a "must" is a step on every path (for example a confirmation round
  with each supplier), not a branch that a role may skip. A rule that some path can skip is
  rejected with an example path. With `"ends": true`, the process must end once one of the
  `enforced_by` messages is sent ("if the BudgetApprover rejects, the Requester must be told and the
  process ends": `"enforced_by": ["BudgetRejection"], "ends": true`; `"ends": ["Label"]` names which
  of them end it); a path that sends anything after it is rejected, so a branch cannot fall through
  into the steps of the other outcome.
- **Account for every rule-like sentence of the intent** when you pass `--intent intent.txt`
  (save in it the task's intent and business rules as given, not these instructions and not the
  case material). The plugin picks out every sentence with must, only, never, before, after,
  needs, no ... without and the like. Each must be quoted word for word in a rule's `"rule"`
  (when it says which messages happen or in what order) or in `not_rules` with its reason (for
  example a content rule a role's brief carries). Quote each sentence in its own entry, whole,
  with its "not", "never", "must", "only" as written. A sentence left out is rejected and listed;
  `stjp sentences --intent intent.txt` lists them all, numbered, before you write.
  A sentence that says the process ends, or that nothing may follow, is refused in `not_rules`:
  it is a rule with `"ends"` (see above).
  A stored workflow is reused only when it accounts for the same intent.
- **Put work that does not need a fact before the step that can stop on it.** A "not yet" or "not
  decided" ends the process, so steps written after it never run. Send what can be done in any case
  first (e.g. the expense figures before the revenue figures that may conflict).
- **Every check needs its failure path.** When a check can fail in a way the business handles,
  write that path: a quote that is unclear is sent back for clarification (a loop), an invoice
  that does not match is disputed and corrected, a figure that conflicts is re-checked.
- **Every judgement gets a "not decided" branch by itself** (a decision without `"if"`, see 1a).
  It is not giving up: by default the role first asks the role that sent it the message it decides
  on to send it again, checked once more, and is asked again; at most twice (`"redo": n` changes it,
  `0` switches it off). The compiler writes one such path for every role that can have sent that
  message, and the runtime asks the one that actually did. It never asks for an outcome again (a
  second payment is not a re-check). After the last round the process ends with the decider's
  reason, and the final producer still delivers an interim result (marked unresolved, with the
  reason) to the final recipient (`result`; by default the role that started the process,
  delivered by the sender of the workflow's last message). The compiler checks that these paths
  produce no result the intent's own steps do not. Give `"not_decided": [STEP, ...]` to do
  something else, for example ask the source to re-check and `repeat` the loop. Use
  `"not_decided": false` only for a choice that can always be made (for example "more items" /
  "done").
- **A message that records or confirms a fact** (a goods receipt, a classification, an approval,
  a delivery) gets `"can_fail": true`. Its sender may then answer "not yet" with a reason instead
  of inventing the fact. By default it then asks the role that fed it again, as a judgement does,
  and the process ends after the last round; add `"not_yet": [STEP, ...]` for what follows instead.
- **A stop is exempt from the goals, never from what must hold on every ending.** A rule whose
  words say so ("always", "in every case", "even if", "never be left", "must not leave") or that
  has `"every_ending": true` must hold on every stop too. Example: "the Courier returns the
  passport in every case". Write the step in the `not_decided` / `not_yet` list of each stop that
  needs it, for example `"not_decided": [{"message": {"from": "Courier", "to": "Applicant",
  "label": "PassportReturn", ...}}]`. A rule that only tells the final recipient something ("the
  Customer must always be told the outcome") is met by the interim result. Use
  `"every_ending": false` for a rule that does not apply to a stop.
- **A business step inside a stop must be cited by such a rule.** Examples are a refund, a
  stock release and a returned document: a compensation the intent asks for when the process
  stops. Any other business step there is refused, because a stop must not do what the intent
  does not ask for. A `not_decided` list that asks for a re-check and repeats the loop is not a
  stop and is not checked this way.

## 1a. Decisions: the program routes on values, a role judges

Every decision is one of two kinds. Decide which before you write it:

- **Routing**: values already sent settle it: a figure or a date against the intent's own limit,
  a count of rounds, a word that a role sent earlier (a verdict `"clear"` or `"suspicious"`), two
  figures that must be equal. Give **every** branch an `"if"` (1b). The program takes the branch
  whose condition holds; no role is asked to choose. The compiler checks that:
  - each condition reads only fields of messages that the deciding role (`"by"`) sent or received
    on every path to the decision (when it lacks one, add the field to a message that reaches it);
  - for any values, exactly one branch holds: no overlap, no gap ("up to 1000" is `<= 1000`, "above
    1000" is `> 1000`). Compare fields with numbers, dates, words or other fields; add, subtract, or
    multiply or divide by a number. A product such as rate times nights is a field of the message
    that states it;
  - `"when"` describes the values only: no role name, and no "approves", "rejects", "eligible".
- **Judgement**: a role decides it: it approves or declines, accepts or rejects, judges whether
  something is eligible, acceptable or needs changes, chooses a supplier. Give **no** branch an
  `"if"`. The role chooses, and it can always say it cannot decide (the "not decided" path is
  added). List every outcome the role can reach: whatever can be approved can also be declined.
  When the intent does not say what follows a decline, send the decline with its reason to the
  role that receives the result, and the process ends there.

A decision that mixes the two is rejected. Approval sentences usually mix them: "The Manager may
approve amounts up to 1000 USD; amounts above need the Director's approval" is a routing on the
amount, then the Manager's judgement in one branch and the Director's in the other. Write it in
two levels:

    {"decision": {"by": "Manager", "branches": [
      {"when": "1000 USD or less", "if": "Expense.amount <= 1000", "steps": [
        {"decision": {"by": "Manager", "branches": [
          {"when": "approves", "steps": [<ManagerApproval to Finance>, ...]},
          {"when": "declines, with the reason", "steps": [<ManagerDecline to Employee>]}]}}]},
      {"when": "above 1000 USD", "if": "Expense.amount > 1000", "steps": [
        <ApprovalRequest to Director>,
        {"decision": {"by": "Director", "branches": [<approves ...>, <declines ...>]}}]}]}}

- Read the intent's own words to tell the two apart:
  - *discretion* - "may approve", "may approve alone", "needs the Director's approval", "must be
    approved by X", "decides whether": that role judges. Whatever it may approve it may also
    decline, so the judgement has both outcomes. A limit ("may approve up to 1000") permits a
    judgement; it does not make it.
  - *the outcome stated for each case* - "approves leave outside the blackout and declines leave
    that overlaps it", "releases the invoice when the totals match and returns it when they do
    not", "approves claims up to 2000 USD; a larger claim is referred back": the values settle it,
    so route, and in each branch the role sends the act the intent states. Do not add an outcome
    the intent rules out (a decline where it says the role approves). The role can still stop
    honestly when it cannot send that message.
  - When one sentence holds both ("up to 1000 the Manager may approve; above, the Director
    decides"), route on the values and put each judgement in its branch, as above.
  - When the intent says what follows a refusal ("if the BudgetApprover rejects, the Requester
    must be told and the process ends"), the refusal is a branch of the judgement, with that
    message. When it says nothing of a refusal and makes the approval a condition of finishing
    ("the pipeline is complete only when the report is delivered"; "X must approve every finding
    before it is included"), the role's other outcome is that the process does not finish: give
    its approval message `"can_fail": true` (it approves, or says why not, and the process stops
    honestly), not a decline branch that would finish without it.
- **A judgement branch must not state a condition on values.** "Declines leave inside the blackout
  period" or "approves amounts up to 1000 USD" names a result that the values fix. When the intent
  fixes it (the outcome stated for each case, above), route on the values. When it is the role's
  choice within that condition, keep the judgement and give the branch's first message a `"checks"`
  entry that states it (`"LeaveRequest.start >= '2026-12-20' and LeaveRequest.start <= '2027-01-03'"`):
  the gate then refuses that result outside the condition, whatever the role chooses. `stjp plan`
  refuses a judgement branch with such words and no check.
- A judgement that a later step routes on is a field of the message that carries it, e.g.
  `"verdict": {"type": ["clear", "suspicious"], "source": "decided"}`, and the later decision routes
  on `FraudReport.verdict`.
- Whether two documents agree is routing when their figures are fields (`Evidence.a == Evidence.b`);
  it is a judgement when it is a reading of the documents.
- When a value a routing decision reads may be missing (`"may_be_missing"`), the program cannot route
  if it is not supplied: it then runs the decision's `"not_decided"` steps (give them when the intent
  says what happens then, e.g. Intake tells the Customer the refund remains open), and by default the
  process ends with the interim result.
- The steps after a decision follow every branch. A branch that ends the process (a decline, a
  rejection, a referral) must not be followed by steps meant for the other outcome: put those steps
  inside the branch they belong to. Give a decline or a rejection a message of its own (its reason
  goes to the role that must hear it), not the message that carries the normal result. When the
  intent says the process ends there, write that sentence as a rule with `"ends": true`: the
  compiler then refuses a path that goes on after it.
- A "must" that holds only in one branch ("if the evidence conflicts, Intake must tell the
  Customer ...") is carried by that branch: list it in `not_rules` with the reason "carried by the
  branch <when> of the decision by <role>". A `rule` is for what every completed path does, or for
  an order (`after` / `before`).
- "At most twice" is a loop `max`. A branch that depends on how many times a message was sent routes
  on `Label.times_sent` (`"RevisedDraft.times_sent >= 2"`). A role's judgement inside the loop stays
  a judgement: route on the count first, then let the role judge. When the intent gives a role
  different options in different rounds ("after two revisions the Editor can approve or kill"),
  route on the count, and in each branch the role's judgement lists only the options that round
  allows: before two revisions changes or approve, after two approve or kill.

## 1b. Typed facts: figures and dates are checked by code

Give `"fields"` to every message that carries a figure or a date that a later step uses (an amount,
a total, a price, a threshold value, a date). FIELD is `{"type": T, "source": S}`:
- T: `Money`, `Number`, `Int`, `Date` (YYYY-MM-DD), `Bool`, `Text`, or a list of words such as `["clear", "suspicious"]`.
- S: `"material"` - the value must be in the sender's own material (as the user gave it);
  `"received"` - it must come from messages the sender received (sums and products allowed), e.g. an
  invoice total that must follow the purchase order; `"decided"` - the sender's own decision or verdict.
- **Match sourced fields to the evidence's representation before running.** For text, booleans
  and word lists, source checks require a literal value, not a paraphrase. If the record says
  "repair is safe", use `"safety": {"type": ["safe", "unsafe"], "source": "material"}` and
  `"Diagnosis.safety == 'safe'"`, not a sourced boolean `true`. A sourced Bool needs literal
  `true` or `false` in its evidence. Sourced Text must quote the evidence; explanations belong
  in the free-text `note`. Keep the supplied material unchanged and keep its source binding.
- **A value the material may lack** (the task says an amount may be "not supplied", a document may
  be absent) gets `"may_be_missing": true`. Its sender then writes `"not supplied"` for that one field
  and the message still goes; the receiver decides what the gap means (an incomplete total, a request
  for the document). A condition that reads the field stays open. Use the message's "not yet" option
  only when the whole message cannot be sent honestly.
- When a role's material holds dates or money amounts, some message it sends must carry a field of
  that type from its material with `"conflict_check"`; `stjp run` refuses the workflow otherwise.
  This holds even when no rule names the value: a role that judges decides on every fact it gets.
- Every fact a decision rests on (a date that decides cover, a revenue total that decides a class, an
  amount that decides who approves) is a field of the message where it first enters the process, with
  `"conflict_check": "<the fact in words>"`, e.g. in the claim
  `"loss_date": {"type": "Date", "source": "material", "conflict_check": "the date on which the loss happened"}`.
  Name the field and its check by the fact, not the document that states it. Keep conflicting
  statements of one fact in one field: stopping on them is correct, not a reason to redesign
  or use `--replace`. Static validation rejects English source qualifiers such as "stated on",
  "recorded in", "according to" and "per the", and identical same-type fact descriptions in one
  message. It does not identify arbitrary paraphrases or semantic aliases; the optional runtime
  conflict classifier checks the fact across names and documents.
  Before that message is sent, a classifier checks whether the sender's facts give two different values
  for it; if so, only "not yet" stays open, so no one decides on a fact that is in conflict.
- A routing branch (1a) gets `"if"`: an expression over fields, e.g.
  `"Requisition.total > 10000"`, `"Invoice.total == PurchaseOrderCopy.total"`. Write every condition
  in full (e.g. the cheapest quote that also meets the delivery date). A number in a condition must be
  the intent's own number (its limit or threshold; a count the intent writes in words, "twice", is
  its number too). The program takes the branch whose condition holds. Operators: `> >= < <= == != + - * / and or not`; a date is written in quotes, `'2026-12-20'`, and dates compare as YYYY-MM-DD.
- `"checks"` on a message: expressions that must hold when it is sent, e.g.
  `"GoodsReceipt.received_date >= Delivery.delivery_date"`.
- A rule the intent states for each item (each entry, claim, line item: "revenue above $50,000 must be audited") is
  decided per item, never on a sum of items: put the message and its decision in a loop, one round per item, with the
  item's own amount as the field; set the loop's `max` to at least the number of items. A workflow that decides once
  on a sum of such items is refused when it runs and is not reused.
A message whose fields come from material gets a "not yet" option by itself (`"can_fail": false` to
leave it out). Role answers carry such payloads as JSON objects; the program checks each value.

## 1c. Write it faithful, in one pass

Faithful means: everything the intent requires holds on every path; where the intent is silent, you
fill the gap the plain way that serves its purpose; and you add nothing that changes the intent (no
approval, cap, restriction, permission, outcome or step it does not have). Write the workflow so that
the first `stjp plan` accepts it and it is faithful:

1. **List the rule sentences first**: `stjp sentences --intent intent.txt`. Each one listed goes,
   word for word, into a rule's `"rule"` or into `not_rules` with its reason.
2. **Think the whole process through before writing JSON**, at the highest reasoning effort you have:
   every path, every outcome the intent names, every limit and what happens after it. One careful
   pass is cheaper than repairs.
3. **Then check these, the faults that most often make a first workflow unfaithful:**
   - *Loop limits come only from the intent* (see `max` in section 1); count them right.
   - *Say what happens after the last allowed round* with `"exhausted"`, not in every round's choice
     and not in an honest stop.
   - *Bind each branch to what decides it*: the role that holds the fact chooses; each `when` is a
     complete positive condition, the conditions exclusive and covering every case; a figure decides
     with `"if"` (section 1a), not a free choice.
   - *A negative result is a branch, not "not yet"*: a check, approval or verification that can come
     out negative gets a branch that sends the affected party a reasoned refusal and ends (or loops
     back when the intent allows rework). `can_fail` is for a reply that may not arrive or a fact
     that may be missing.
   - *Keep honest stops free of business outcomes*: no cancel, refund, release or verdict in
     `not_decided` or `not_yet`.
   - *One final answer to the party the process serves*, on every path that ends (refusals and
     exhausted limits too), as the last message, from the role that owns the relationship.
   - *Make enabling events messages*: "after approval", "once confirmed" is a named message to the
     role that acts next, and a rule with `"after"` / `"before"` says so.
   - *"May" is a choice*: the role that may act gets a branch that acts and one that does not.
   - *Steps after a decision run on every branch that does not end*: put an outcome's steps inside
     its branch, and end a branch that stops the process with `{"end": true}`.
   - *Parallel work stays parallel*: send every request first, then collect every reply, then the
     step that needs them all; never nest one reviewer inside another's approval.
   - *Add nothing the intent does not need*: no extra approvals, receipts, acknowledgements or
     notices; the plugin already tells every role which branch was taken.
   - *Fill gaps the plain way*: a failure the intent leaves open ends with a reasoned refusal to the
     affected party; who tells whom is the role that owns the relationship.
   - *A conditional "must" is a conditional rule*: `{"rule": "...", "enforced_by": ["CaseClosed"],
     "after": "NoCaseFinding"}`; a rule without `"after"` / `"before"` must hold on every path that completes.
   - *Time and content rules you cannot express* (deadlines, waits, content limits) go into the
     content of the messages they concern and into `not_rules` with the reason; a response window
     whose lapse the intent settles gets a "lets it lapse" branch, decided by the role that waits.
   - *Compiler limits*: a role never sends to itself (its own work is a `work` step); `"exhausted"`
     only on a loop with no loop inside; `checks` refer to fields as `Label.field`.
