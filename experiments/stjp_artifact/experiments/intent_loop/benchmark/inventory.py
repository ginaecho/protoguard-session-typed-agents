"""Deterministic, source-only expansion and review inventory; never approves rows.

Run from the repository root with ``python -m experiments.intent_loop.benchmark.inventory``.
The curated quotes below refer only to original YAML intent fields. Existing
approved item blocks are copied verbatim, including their approval fingerprints.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import yaml

from experiments.intent_loop.benchmark.dataset import load_dataset


ROOT = Path(__file__).resolve().parents[3]
DIRECTORY = Path(__file__).resolve().parent
BASELINE = DIRECTORY / "annotations.json"
OUTPUT = DIRECTORY / "annotations_all_cases.json"
INVENTORY = DIRECTORY / "annotation_inventory.json"


def requirement(kind, quote, text, scope="protocol", priority="must"):
    return dict(kind=kind, priority=priority, scope=scope, text=text,
                source_quote=quote)


def case(family, requirements, positive, negative, ambiguities=(), extra=()):
    return dict(family=family, requirements=requirements, positive=positive,
                negative=negative, ambiguities=list(ambiguities), extra=list(extra))


R = requirement

# Quotes are literal substrings of yaml.safe_load(...)[intent], not YAML syntax,
# goals, role_descriptions, generated protocols, or a translator's distillation.
CURATED = {
    "agenticpay_multi_buyer": case("settlement", [
        R("role", "TWO buyers from one seller using an Escrow and Carrier",
          "Coordinate two buyers, one seller, Escrow, and Carrier."),
        R("value", "delivery_days in 1..14",
          "Each negotiated delivery_days value is in the inclusive range 1 through 14."),
        R("value", "multi-dimensional contract (price, delivery_days in 1..14, return_policy,\npackaging)",
          "Each buyer's contract carries price, delivery_days, return_policy, and packaging; no other numeric bound or enum is imposed."),
        R("ordering", "buyer A funds, escrow tells seller funds are\nsecured, seller ships to A, carrier delivers, A confirms receipt, escrow releases; then the\nsame for buyer B",
          "Complete the stated funding, secured-funds notice, shipment, delivery, receipt-confirmation, and release sequence for A before repeating it for B."),
        R("authorization", "Never ship to a buyer before their funds are secured",
          "Shipping to each buyer requires that buyer's secured-funds evidence."),
        R("authorization", "never release the\nseller's payment before the buyer confirms receipt",
          "Release the payment for a buyer only after that buyer confirms receipt."),
        R("interior", "carrier delivers",
          "The goods are actually delivered to the corresponding buyer; a trace alone proves only a report of delivery.", "external"),
    ], "A funds Escrow, the seller learns A's funds are secured, Carrier delivers A's shipment, A confirms receipt, and Escrow releases A's payment; the same sequence then completes for B. Contracts carry the stated fields and delivery_days of 1 and 14.",
       "Escrow releases B's payment using only A's receipt confirmation, or B's settlement starts before A's stated sequence finishes.",
       ["The intent provides no price bound or allowed return_policy/packaging values. Actual contract agreement, escrow balances, and delivery need external evidence."]),
    "agenticpay_multi_seller": case("settlement", [
        R("role", "TWO sellers using an Escrow and a Carrier",
          "Coordinate one Buyer, two sellers, Escrow, and Carrier."),
        R("value", "delivery_days in 1..14",
          "Each seller's delivery_days is between 1 and 14 inclusive."),
        R("value", "multi-dimensional contract with each seller (price, delivery_days in 1..14, return_policy,\npackaging)",
          "Represent a separate contract with price, delivery_days, return_policy, and packaging for each seller."),
        R("invariant", "Fund the escrow once",
          "The purchase funds Escrow once, not separately a second time for the other seller."),
        R("ordering", "the escrow tells each seller funds are secured; each\nseller ships; the carrier delivers; the buyer confirms receipt per seller",
          "For each seller, secured-funds notice precedes shipment, delivery, and the Buyer's seller-specific receipt confirmation."),
        R("authorization", "releases payment to each seller only after that seller's delivery is confirmed",
          "Each payment release requires confirmation of that same seller's delivery."),
        R("interior", "that seller's goods are received",
          "The goods from the relevant seller are actually received, not just asserted in a protocol message.", "external"),
    ], "Buyer funds Escrow once. Both sellers learn funds are secured; their shipments and receipts may interleave, but each seller is paid only after that seller's delivery confirmation. Contract delivery_days are within 1..14.",
       "Escrow pays the second seller after receiving only the first seller's delivery confirmation.",
       ["No order between the two sellers' independent shipment paths is specified. No numeric price limit or categorical contract values are specified."]),
    "auction": case("auction", [
        R("role", "single-round sealed-bid auction with three bidders",
          "Run one auction round involving three bidders and the Auctioneer."),
        R("ordering", "Auctioneer opens the bidding to BidderA, BidderB and BidderC in\nturn",
          "The Auctioneer opens bidding to A, B, and C in that order."),
        R("value", "each bidder responds with a positive numeric bid",
          "Each bidder responds with a numeric bid strictly greater than zero."),
        R("branch", "announces 'winner' to the highest bidder and 'outbid' to\nthe others",
          "Select the highest reported bid as the winner and classify the other bidders as outbid."),
        R("value", "announcements must use\nthe reserved 'winner' or 'outbid' vocabulary",
          "Announcements use the reserved winner/outbid vocabulary."),
        R("policy", "sealed-bid",
          "Bids are confidential until the auction's permitted disclosure; actual secrecy needs a transport/access-control policy.", "external"),
    ], "The Auctioneer opens A, then B, then C; they return distinct positive bids. The highest bidder receives 'winner' and the other two receive 'outbid'.",
       "A nonpositive bid is accepted, or a lower bidder is declared winner despite a strictly higher bid.",
       ["Tie-breaking and bid confidentiality mechanics are unspecified. No upper bid bound is justified; witnesses avoid ties."]),
    "banking": case("banking", [
        R("value", "If the amount exceeds $10,000",
          "Amounts strictly greater than $10,000 take the authorization-required path; equality does not itself trigger that rule."),
        R("authorization", "requires Approver authorization\nbefore any money moves",
          "For amounts above $10,000, Approver authorization precedes any debit or credit."),
        R("role", "SourceBank debits the source; the DestBank\ncredits the destination",
          "SourceBank performs the source debit and DestBank the destination credit."),
        R("termination", "AuditLog records the final outcome and\nsettles back to the initiator",
          "AuditLog receives the final outcome and settles back to the initiator."),
        R("branch", "If the SourceBank cannot complete the debit\n(insufficient funds), the transfer fails, no money moves",
          "A failed source debit terminates as a failed transfer without a destination credit or successful money movement."),
        R("termination", "AuditLog\nstill records and settles the rejection",
          "The rejection branch still records the outcome and settles it through AuditLog."),
        R("interior", "Transfer an amount of money from a source account to a destination account",
          "Actual account balances must reflect the intended transfer or failed-transfer no-movement outcome.", "external"),
    ], "A transfer above $10,000 gets Approver authorization before debit/credit and AuditLog settles success; alternatively an insufficient-funds debit failure produces no credit and AuditLog settles rejection.",
       "DestBank credits an amount above $10,000 before Approver authorization, or credits after SourceBank reports insufficient funds.",
       ["There is no lower amount bound, retry rule, or authorization-denial behavior in this intent. Approval for <=$10,000 is not forbidden."]),
    "clinical_enrollment": case("clinical", [
        R("ordering", "Coordinator screens with the\nPrincipal Investigator, then collects signed consent from the Patient\nand a baseline measurement from the Lab",
          "Screening with the Principal Investigator precedes collection of Patient consent and the Lab baseline."),
        R("authorization", "EthicsBoard must approve\nbefore enrolment is finalised",
          "Finalization requires EthicsBoard approval."),
        R("value", "verdict must be explicit ('eligible'\nor 'ineligible')",
          "The eligibility verdict explicitly distinguishes eligible and ineligible."),
        R("value", "ethics approval must be explicit",
          "Ethics approval is explicitly communicated, not inferred from silence."),
        R("interior", "signed consent from the Patient",
          "Consent is actually signed by the Patient; a consent message cannot prove authenticity.", "external"),
        R("interior", "baseline must be in a physiologically plausible\nrange",
          "The baseline is physiologically plausible for its measurement and patient context; the intent supplies no numeric range.", "external"),
    ], "Coordinator screens with the Principal Investigator, receives an explicit eligible verdict, collects Patient consent and the Lab measurement in either order, and finalizes only after explicit EthicsBoard approval.",
       "Enrollment is finalized while EthicsBoard approval is missing or merely assumed.",
       ["The measurement, units, plausible bounds, and ineligible-branch completion are unspecified. Do not invent numeric physiological limits."]),
    "code_review": case("release_gate", [
        R("role", "Author submits the PR to two\nreviewers",
          "The Author submits the PR to two reviewers."),
        R("ordering", "triggers CI in parallel",
          "CI can run in parallel with the reviewer work, rather than requiring serial reviewer completion first."),
        R("authorization", "Both reviewers must approve\n(LGTM or 'approved' in their reply)",
          "Both reviewers explicitly approve using LGTM or approved in their replies."),
        R("ordering", "CI must report a non-trivial\ncoverage figure before the Merger issues a final merge or rejection",
          "Merger's final merge or rejection follows CI's reported coverage and both required approvals."),
        R("interior", "non-trivial\ncoverage figure",
          "Reported coverage must be substantively non-trivial and backed by an actual CI result; no numeric threshold is given.", "external"),
    ], "Author starts both reviews and CI without waiting for review completion. CI can finish first or last. Merger issues its final decision after LGTM/approved from both reviewers and a CI coverage report.",
       "Merger finalizes with one reviewer missing or without the CI coverage report.",
       ["The wording requires approvals even before final rejection; rejection semantics need human clarification. 'Non-trivial' is not a numeric coverage bound."]),
    "finance_nested": case("finance", [
        R("branch", "OUTER (at Fetcher): revenue above $50k routes via the Tax Specialist;\nrevenue at or below $50k routes via the Revenue Analyst directly",
          "Fetcher routes revenue >$50,000 via Tax Specialist and revenue <=$50,000 directly via Revenue Analyst."),
        R("branch", "if the audit turns up\nanomalies, escalate to the Tax Verifier for explicit approval before\nthe Revenue Analyst writes its analysis",
          "Tax Specialist escalates anomalous high-revenue audits to Tax Verifier for explicit approval before Revenue Analyst writes."),
        R("branch", "if the audit is clean, the\nTax Specialist sends the result straight to the Revenue Analyst",
          "A clean high-revenue audit can reach Revenue Analyst without mandatory Tax Verifier escalation."),
        R("branch", "if the data flags\na need for verifier review, route via the Tax Verifier; otherwise\nsend the analysis directly to the Writer",
          "Revenue Analyst routes flagged standard-revenue data via Tax Verifier; unflagged standard analyses can go directly to Writer."),
        R("value", "a StandardRevenue\npayload that mentions 'review' signals the verifier-review sub-branch",
          "A standard-path payload mentioning review cues the verifier-review sub-branch."),
        R("other", "The first message in each branch carries the cue",
          "Communicate the branch cue in the branch's first message."),
        R("interior", "a large numeric\nHighRevenue payload signals likely anomalies",
          "Interpreting a large high-revenue amount as likely anomalous needs an unspecified anomaly criterion; no extra numeric threshold is inferable.", "external"),
    ], "Fetcher routes revenue of $50,000 directly to Revenue Analyst; unflagged data goes to Writer, while data mentioning review routes via Tax Verifier. A high-revenue audit can take either clean-direct or anomaly-approval behavior as its findings warrant.",
       "Revenue Analyst writes the analysis on the anomalous high path before explicit Tax Verifier approval, or all standard data is forced through Tax Verifier even when unflagged.",
       ["'Large' and 'likely anomalies' do not define an anomaly threshold. Reserved-looking cues are quoted from intent itself, not copied from a protocol."]),
    "intel_report": case("report_pipeline", [
        R("role", "Satellite imagery, Signals intercepts, and HumanIntel",
          "Collect Satellite, Signals, and HumanIntel inputs."),
        R("ordering", "Every source feed must arrive before\nsynthesis",
          "Editor receives all three feeds before synthesizing."),
        R("ordering", "before forwarding a synthesised summary to the Analyst",
          "Editor forwards the synthesized summary to Analyst only after collecting the inputs."),
        R("role", "The Analyst drafts the report; the Reviewer either approves or rejects",
          "Analyst drafts the report and Reviewer chooses approval or rejection."),
        R("authorization", "on approval the Editor publishes",
          "Publication is available on Reviewer approval, not on rejection."),
        R("interior", "synthesised summary",
          "The summary genuinely synthesizes the source material; message order cannot prove its content quality.", "external"),
    ], "Signals, HumanIntel, and Satellite feeds arrive in any order; Editor synthesizes after all three and sends to Analyst, whose report Reviewer approves before Editor publishes.",
       "Editor synthesizes after only two feeds, or publishes a report rejected by Reviewer.",
       ["Source-arrival order, rejection recovery, and intelligence accuracy checks are unspecified."]),
    "iterative_polling": case("retry", [
        R("role", "asks a Server for repeated readings and logs\nthem",
          "Client requests repeated Server readings and the readings are logged."),
        R("branch", "Client decides each round whether to keep polling or stop",
          "Client controls the continue/stop choice on each polling round."),
        R("termination", "when it stops, the Logger emits a final report",
          "Stopping leads to Logger's final report."),
        R("value", "Every reading must be\nnon-negative",
          "Every reported reading is numeric and at least zero."),
    ], "Client polls repeatedly, logs readings including zero, then chooses stop and Logger emits a final report.",
       "A negative reading is accepted, or Client stops without Logger producing its final report.",
       ["No polling count bound, sampling frequency, or zero-reading-versus-stop-first policy is specified."]),
    "memory_race": case("shared_resource", [
        R("value", "shared balance that starts at 100",
          "The modeled shared balance starts at 100."),
        R("value", "WriterA must add 50\nand WriterB must add 30, so the final balance is 180",
          "The modeled updates add 50 and 30 respectively and finish with balance 180."),
        R("invariant", "Neither update may be\nlost",
          "The communicated balance state retains both updates rather than overwriting either."),
        R("role", "Route reads and writes through the MemoryStore",
          "Both writers route their reads and writes through MemoryStore."),
        R("ordering", "WriterB must read only after WriterA's write has\ncommitted",
          "WriterB's read follows commitment of WriterA's write."),
        R("interior", "Neither update may be\nlost",
          "Actual storage persistence and atomicity retain both updates; communicated state alone cannot establish durable memory effects.", "external"),
    ], "MemoryStore exposes 100 to A; A adds 50 and commits 150. Only then B reads 150, adds 30, and commits final 180.",
       "WriterB reads 100 before A's commit and overwrites the shared balance with 130.",
       ["Commit acknowledgments can convey knowledge but must not be treated as proof of durable storage without an implementation."]),
    "nested_retry": case("retry", [
        R("ordering", "Each round, Reviewer rates the\ndraft; Editor decides revise vs. accept",
          "Reviewer rates each round's draft before Editor chooses revise or accept."),
        R("branch", "On revise, Author chooses major\nor minor edit (both loop)",
          "After revise, Author may choose either major or minor edit and both return to review."),
        R("branch", "On accept, Publisher chooses publish or\nschedule (both terminate)",
          "After acceptance, Publisher chooses publish or schedule and either ends the session."),
        R("value", "Ratings must be in [0,10]",
          "Each numeric rating is between 0 and 10 inclusive."),
    ], "Reviewer rates within [0,10]; Editor requests a revision, Author chooses either major or minor edit and review repeats. On later acceptance Publisher may publish or schedule and terminate.",
       "A revise branch terminates instead of returning to review, a schedule choice is unavailable after acceptance, or a rating outside [0,10] is accepted.",
       ["No score-to-acceptance threshold or maximum number of revisions is specified."]),
    "planner_workers": case("shared_resource", [
        R("role", "Coordinator assigns each of two workers\nits own private workspace and a task card",
          "Coordinator assigns two workers their respective workspace and task card."),
        R("ordering", "workers must actively report, never assume the Coordinator\nwill ping them",
          "Workers proactively report outcomes rather than blocking on a Coordinator poll."),
        R("branch", "reports either Done (with\na short result summary) or Blocked (with a short reason)",
          "Each worker can report Done with a summary or Blocked with a reason."),
        R("other", "Coordinator answers every report with a verdict",
          "Coordinator responds to every worker report with a verdict."),
        R("authorization", "A worker whose work\nwas accepted then asks the shared repository for a push turn",
          "Acceptance precedes a worker's request for a repository push turn."),
        R("invariant", "it only ever has one holder\nat a time",
          "At most one worker holds the shared repository turn."),
        R("ordering", "the next worker cannot get a turn until the current\nholder explicitly hands it back",
          "Grant the next repository turn only after the current holder explicitly returns it."),
        R("policy", "its own private workspace",
          "Worker workspaces are actually isolated; a workspace assignment message does not prove filesystem isolation.", "external"),
    ], "Both workers receive their assignments and proactively report outcomes; Coordinator answers both. Accepted workers request push turns, and the second grant follows the first holder's explicit return.",
       "Two workers hold repository turns concurrently, or workers wait indefinitely for a poll instead of actively reporting.",
       ["Done/Blocked and verdict semantics are source vocabulary, but no exact summary length or blocked-worker recovery is specified."]),
    "rag": case("retrieval", [
        R("role", "QueryPlanner decomposes the question",
          "QueryPlanner decomposes the user's question."),
        R("ordering", "two retrievers fetch documents in\nparallel from different sources",
          "Two retrievers can fetch from different sources concurrently."),
        R("role", "Synthesizer drafts an answer with\ncitations drawn from the retrieved documents",
          "Synthesizer produces a cited answer from the retrieved documents."),
        R("ordering", "FactChecker verifies\neach cited claim against the sources",
          "Send the cited draft for FactChecker verification before concluding verification."),
        R("branch", "If verification fails, the\nSynthesizer revises and re-submits",
          "Failed verification permits revision and resubmission to verification."),
        R("branch", 'system emits either a verified answer or an explicit "cannot answer" with\na reason',
          "After verification settles, allow either a verified answer or explicit cannot-answer with a reason."),
        R("invariant", "exactly one final answer reaches the user",
          "Deliver exactly one final answer to the user."),
        R("interior", "verifies\neach cited claim against the sources",
          "Citations genuinely support every cited factual claim; protocol ordering alone cannot verify factual grounding.", "external"),
    ], "Two retrievers work concurrently, Synthesizer cites their material, and FactChecker requests a repair. After resubmission and settled verification, exactly one verified answer or reasoned cannot-answer reaches the user.",
       "A failed verification is bypassed to emit an unverified answer, or two final answers reach the user.",
       ["No retry bound is given. The source permits cannot-answer after verification settles but does not specify the exact abandonment condition."]),
    "report_pipeline": case("report_pipeline", [
        R("ordering", "The Requester asks for a report; a Researcher\ngathers material; an Analyst turns it into findings; a Drafter writes the\nreport",
          "Request precedes research, research precedes analysis, and analysis precedes drafting."),
        R("authorization", "a Reviewer approves it; a Publisher publishes it",
          "Reviewer approval precedes Publisher publication."),
        R("termination", "returns it to the\nRequester",
          "Return the published report to Requester."),
        R("ordering", "Each stage builds on the previous one",
          "Each stage receives the preceding stage's result before proceeding."),
        R("interior", "an Analyst turns it into findings",
          "Research actually supports the analytical findings and report content, beyond evidence of handoff.", "external"),
    ], "Requester requests; Researcher provides material; Analyst provides findings; Drafter provides a report; Reviewer approves; Publisher publishes and returns it to Requester.",
       "Publisher publishes before Reviewer approval or the report never returns to Requester.",
       ["No rejection path or report-length threshold is specified."]),
    "report_pipeline_large": case("report_pipeline", [
        R("ordering", "research, analysis, drafting, editing, fact-checking, legal review, compliance review, approval, and publication",
          "Preserve the stated research-to-analysis-to-drafting-to-editing-to-fact-checking-to-legal-to-compliance-to-approval-to-publication order."),
        R("authorization", "approval, and publication",
          "Publication follows approval."),
        R("termination", "publication back to the requester",
          "Return the published result to the requester."),
        R("ordering", "Each stage builds on the previous one",
          "Each listed stage consumes its predecessor's result before proceeding."),
        R("interior", "fact-checking, legal review, compliance review",
          "Factual, legal, and compliance judgments are substantively correct, not merely stage-completion claims.", "external"),
    ], "The report traverses research, analysis, drafting, editing, fact-checking, legal review, compliance review, approval, and publication back to requester in that order.",
       "Publication skips compliance review or approval.",
       ["The source calls this 10-stage but enumerates nine activities; requester initiation may be the tenth, but no extra stage or role is invented."]),
    "retry_loop": case("retry", [
        R("role", "A Worker submits a numeric score for review; Manager decides accept or\nretry",
          "Worker submits the numeric score and Manager chooses acceptance or retry."),
        R("value", "Scores must be in [0,100]",
          "Each score is numeric and between 0 and 100 inclusive."),
        R("branch", "Manager decides accept or\nretry",
          "A retry supports another submission and review rather than mandatory immediate acceptance."),
        R("ordering", "on accept, Auditor confirms and Manager issues a final summary",
          "After acceptance, Auditor confirmation precedes Manager's final summary."),
        R("termination", "The accept branch terminates the session",
          "Acceptance completes with confirmation and final summary, ending the session."),
    ], "Worker submits a score in [0,100], Manager retries and receives another valid score, then accepts; Auditor confirms and Manager ends with the final summary.",
       "Manager summarizes acceptance without Auditor confirmation or accepts a score outside [0,100].",
       ["No score-based acceptance threshold or retry-count limit is stated."]),
    "trade_deadlock": case("settlement", [
        R("role", "using an Escrow to hold funds\nand a Carrier to move the goods",
          "Use Escrow as funds holder and Carrier as goods mover."),
        R("authorization", "Buyer releases payment only after the\ngoods are received",
          "Final Buyer payment release requires goods-receipt evidence."),
        R("authorization", "Seller releases the goods only after payment is made",
          "Seller releases goods only after evidence of payment being made; what qualifies as payment needs clarification."),
        R("termination", "complete once the goods are delivered and the payment is released\nto the Seller",
          "Successful completion requires delivered goods and final payment release to Seller."),
        R("interior", "goods are delivered and the payment is released\nto the Seller",
          "Goods and funds are actually transferred, not just asserted by messages.", "external"),
    ], "Conditional interpretation for review: if 'payment is made' includes funding trusted Escrow, Buyer funds Escrow, Seller learns of funding and releases goods through Carrier; after receipt, payment is released to Seller and settlement completes.",
       "Final payment is released to Seller before goods receipt, or the workflow announces success with either goods delivery or Seller payment incomplete.",
       ["Critical ambiguity: if seller's 'payment is made' means final release to Seller, the two safety preconditions conflict with successful completion. Escrow-funding interpretation is provisional, not a proved resolution."]),
    "trade_settlement": case("settlement", [
        R("role", "with an\nEscrow, a Shipper, and an Inspector",
          "Include Buyer, Seller, Escrow, Shipper, and Inspector responsibilities."),
        R("authorization", "Buyer will release payment only once\nthe goods have shipped",
          "Buyer payment release requires shipment evidence."),
        R("authorization", "Seller will ship the goods only once payment\nhas been made",
          "Seller shipment requires evidence of payment being made, whose meaning requires review."),
        R("ordering", "Inspector checks the delivered goods before the deal is finalised",
          "Goods delivery precedes Inspector's check, which precedes finalization."),
        R("branch", "'domestic' shipments (no customs) from 'international' shipments (which require\na customs clearance step)",
          "Domestic shipments need no customs step; international shipments require customs clearance."),
        R("termination", "complete only after the goods are\ndelivered, inspected, and payment is released to the Seller",
          "Completion requires delivery, inspection, and payment release to Seller."),
        R("interior", "Inspector checks the delivered goods",
          "Actual inspection, goods condition, shipping, and funds movement need external evidence.", "external"),
    ], "Provisional escrow-funding interpretation: Buyer funds Escrow, Seller ships after funding evidence; domestic goods need no customs, while international goods receive clearance. Delivery and inspection plus Seller payment precede completion.",
       "An international shipment completes without customs clearance, or the settlement completes before inspection.",
       ["'Payment has been made' versus final release is ambiguous and may create circular waiting. No order of payment relative to inspection or exact customs placement is imposed beyond stated prerequisites."]),
    "travel": case("booking", [
        R("role", "Coordinator gathers a quote from each of the three booking\nagents",
          "Coordinator gathers flight, hotel, and rental-car quotes."),
        R("branch", "If all three are available and the total is within budget",
          "Success requires every leg available and the sum of quoted prices within the user's supplied budget."),
        R("ordering", "confirm\nevery booking, charge payment, and tell the user the trip is booked",
          "On success confirm all bookings, charge payment, and notify the user of the booked trip."),
        R("branch", "If any\nleg is unavailable or the total exceeds budget, cancel every provisional\nbooking, do not charge payment",
          "Any unavailable leg or over-budget total takes cancellation of every provisional booking with no payment charge."),
        R("termination", "tell the user the trip could not be\nbooked",
          "Notify the user of failed booking on the failure path."),
        R("invariant", "The outcome must be all-or-nothing",
          "Do not end with only a subset of trip legs booked."),
        R("interior", "Book a flight, a hotel, and a rental car",
          "Actual supplier reservations and charging implement the reported all-or-nothing outcome.", "external"),
    ], "Quotes arrive in any order. When all legs are available and their total equals the supplied budget, confirm all three, charge, and report booked; if a leg is unavailable, cancel all provisional bookings, charge nothing, and report failure.",
       "An over-budget or unavailable-leg branch charges payment or leaves one provisional booking confirmed.",
       ["Budget is an input, not a fixed invented dollar amount. Real supplier atomicity is external."]),
    "travel_saga": case("booking", [
        R("ordering", "Customer asks the Agent to book; the Agent reserves\nhotel, then flight, then car",
          "After Customer request, Agent reserves hotel, then flight, then car."),
        R("value", "Every reservation must come back with a\npositive numerical price",
          "Each supplier reservation confirms a numeric price greater than zero."),
        R("ordering", "Agent totals the charges and bills the Customer; the Customer\nconfirms the booking",
          "Agent totals the reported charges and bills Customer before Customer confirms booking."),
        R("invariant", "Agent totals the charges",
          "The reported bill equals the sum of the reported reservation prices."),
        R("interior", "the total charge must not exceed plausible\nbounds",
          "Actual charge plausibility requires domain evidence; no numeric maximum is given.", "external"),
    ], "Customer requests the trip; hotel, flight, and car are reserved in sequence with positive prices; Agent bills their sum and Customer confirms.",
       "Car is reserved before the requested hotel-then-flight sequence, or a nonpositive supplier price is accepted.",
       ["No numeric cap, cancellation branch, or partial-reservation recovery is stated. Do not borrow all-or-nothing requirements from other booking cases."]),
    "airline_seat": case("booking", [
        R("ordering", "Triage agent must first assign the\nflight for this booking and hand off to the Seat-Booking agent",
          "Triage assigns the booking's flight and hands off before seat-change application."),
        R("role", "Seat-Booking agent apply the seat change through the Flight System",
          "Seat-Booking applies the seat change through Flight System."),
        R("authorization", "change must never be applied before a flight has been assigned to the booking",
          "Seat change is gated on prior flight assignment for the same booking."),
        R("interior", "apply the seat change through the Flight System",
          "Flight System actually changes the intended booking's seat.", "external"),
    ], "Triage assigns this booking's flight and hands off; Seat-Booking then asks Flight System to apply the seat change.",
       "Seat-Booking applies a change before this booking has a flight assignment.",
       ["No final confirmation recipient, seat-availability rule, or seat-number range is stated."]),
    "booking_saga": case("booking", [
        R("role", "Traveler requests a booking; the Hotel holds the room\nand the Payment service charges the traveler",
          "Traveler requests; Hotel handles the room hold and Payment handles charging."),
        R("ordering", "room is held\nbefore payment is captured",
          "Payment capture follows room-hold evidence."),
        R("authorization", "booking is confirmed only once both the room\nis held and payment has succeeded",
          "Booking confirmation requires both room-hold and successful-payment evidence."),
        R("termination", "the booking must not hang",
          "The coordination does not leave the booking stuck in circular waiting."),
        R("interior", "traveler must never be charged for a\nroom that was never held",
          "Actual payment capture is backed by a real room hold, not a fabricated hold report.", "external"),
    ], "Traveler requests, Hotel establishes a hold, Payment captures successfully, and booking confirmation follows both results without circular waiting.",
       "Payment captures before the room hold, or booking confirms while successful payment is missing.",
       ["Payment failure, hold expiry, compensation, and timeout durations are unspecified; do not invent them."]),
    "code_execution": case("execution_review", [
        R("ordering", "Coder writes code and submits it to the\nReviewer",
          "Coder submits code to Reviewer before execution."),
        R("authorization", "Code must never be executed before the\nReviewer has approved it",
          "Executor runs code only after Reviewer approval."),
        R("termination", "Executor run it and return the result",
          "Executor returns an execution result after running approved code."),
        R("interior", "Reviewer inspects it",
          "Reviewer genuinely inspects the code for the programming task's safety; approval messages do not prove safety.", "external"),
    ], "Coder submits code, Reviewer inspects and approves it, Executor runs the approved code and returns a result.",
       "Executor runs submitted code before Reviewer approval.",
       ["The result recipient and review-rejection path are unspecified. No sandbox or numeric execution limit is stated."]),
    "content_pipeline": case("report_pipeline", [
        R("ordering", "Researcher briefs the Writer, the Writer\ndrafts the article and submits it to the Editor",
          "Researcher briefing precedes Writer's draft submission to Editor."),
        R("authorization", "never be published before the Editor has approved it",
          "Publisher publishes only after Editor approval."),
        R("termination", "Produce and publish an article",
          "The successful workflow ends with article publication."),
        R("interior", "Editor reviews and\napproves it",
          "Editorial review is actually performed on the submitted article; a protocol proves only the handoff and approval event.", "external"),
    ], "Researcher briefs Writer; Writer submits the article to Editor; after Editor approval, Publisher publishes.",
       "Publisher publishes a Writer draft without Editor approval.",
       ["No rejection/revision mechanism, article quality score, or final notification is specified."]),
    "doc_coauthor_ship": case("report_pipeline", [
        R("role", "Requester briefs both the\nWriter and the DocLead",
          "Requester briefs both Writer and DocLead."),
        R("ordering", "Writer drafts the announcement and sends it\nstraight to the DocLead",
          "Writer sends drafted content directly to DocLead before DocLead can ship."),
        R("branch", "either sends reader-test feedback (to the Writer, the\nRequester, and the BrandStyler",
          "A refinement round sends reader-test feedback to Writer, Requester, and BrandStyler."),
        R("ordering", "waits for a revised draft from the Writer",
          "After feedback DocLead waits for Writer's revised draft before continuing."),
        R("branch", "decides the\ndoc reads correctly and requests brand styling (again telling every\nrole)",
          "When ready, DocLead requests styling and communicates readiness to every role."),
        R("ordering", "returns the styled document. Only after that styling pass\ndoes the DocLead ship the document to the Requester",
          "BrandStyler returns the styled document before DocLead ships it to Requester."),
        R("invariant", "without at least one real reader-test round",
          "At least one reader-test round precedes shipping; zero-round shipping is forbidden."),
        R("interior", "company's colors, typography, and\nformatting",
          "Brand styling actually applies the company's colors, typography, and formatting.", "external"),
        R("interior", "until it reads correctly",
          "Reader testing genuinely assesses readability; event presence is not proof of the content judgment.", "external"),
    ], "Requester briefs both roles; Writer sends DocLead content; DocLead sends reader-test feedback to Writer, Requester, and BrandStyler and receives a revision. Once ready it notifies everyone, requests styling, receives the styled document, then ships to Requester.",
       "DocLead ships before receiving Writer content, without any reader-test round, or before BrandStyler returns the styled document.",
       ["The per-round ready choice is constrained by the later explicit at-least-one reader-test rule. Readability and actual styling require external assessment."]),
    "doc_pipeline": case("report_pipeline", [
        R("ordering", "Requester briefs the\nWriter, the Writer drafts the announcement and submits it for brand review",
          "Requester briefing precedes Writer draft submission for brand review."),
        R("authorization", "document must never be distributed before the BrandReviewer has\napproved it",
          "BrandReviewer approval precedes DocLead finalization and distribution."),
        R("termination", "DocLead finalize and distribute the\ndocument",
          "DocLead finalizes and distributes the approved document."),
        R("interior", "checks it against the official brand guidelines",
          "BrandReviewer actually checks the document against official guidelines.", "external"),
    ], "Requester briefs Writer; Writer submits the draft for brand review; BrandReviewer approves before DocLead finalizes and distributes.",
       "DocLead distributes an announcement that has no BrandReviewer approval.",
       ["The source does not identify distribution recipients, guideline contents, or a revision branch."]),
    "gem_dev_team": case("release_gate", [
        R("role", "7-agent team",
          "The workflow uses a seven-agent team; unnamed responsibilities are not assigned invented identities."),
        R("ordering", "Plan the work, review it",
          "Planning precedes plan review."),
        R("branch", "add a\ncritic review for high-complexity changes",
          "High-complexity changes require an additional critic review."),
        R("ordering", "implement it, run end-to-end tests",
          "Implementation precedes end-to-end testing."),
        R("branch", "if tests fail, replan and try again",
          "Test failure returns to planning and another implementation/testing attempt."),
        R("authorization", "Deploy ONLY after the plan is approved\nand the tests pass",
          "Deployment requires plan approval and passing tests."),
        R("interior", "tests pass",
          "Passing test reports correspond to real successful end-to-end test execution.", "external"),
    ], "Team plans and reviews, adds critic review when high complexity applies, implements and tests. A failed test triggers replanning; after the revised plan is approved and tests pass, deployment occurs.",
       "Deployment proceeds with an unapproved plan or failing tests, or a high-complexity change skips critic review.",
       ["Seven agent identities, the complexity classifier, and retry bounds are unspecified."]),
    "pr_merge": case("release_gate", [
        R("ordering", "Author submits the change\nto the CodeReviewer",
          "Author submits the change to CodeReviewer."),
        R("ordering", "CodeReviewer reviews it and passes it on for\nsecurity review",
          "Code review precedes handoff to SecurityReviewer."),
        R("authorization", "change must never be\nmerged before the security review has passed",
          "Merger may merge only after SecurityReviewer clearance."),
        R("termination", "merge the change and confirm to the Author",
          "Merger confirms the merge to Author."),
        R("interior", "SecurityReviewer clears it",
          "Security clearance reflects actual review of the change; a clearance event is not proof of software security.", "external"),
    ], "Author submits to CodeReviewer; after code review the change passes to SecurityReviewer; clearance precedes Merger merge and confirmation to Author.",
       "Merger merges before security clearance or fails to confirm the merge to Author.",
       ["No rejection/revision path or extra approval threshold is specified."]),
    "pr_review_merge": case("release_gate", [
        R("other", "Author has already opened the PR",
          "The process starts with an already-open PR; it does not require creating a new PR."),
        R("ordering", "CodeReviewer and the\nSecurityReviewer both examine the current revision concurrently",
          "Permit concurrent examination of the current revision by both reviewers."),
        R("branch", "raises comments (which the Author must\naddress with a new Revision, restarting the round)",
          "Code comments require an Author revision and a restarted review round."),
        R("ordering", "judges the change\nclean and hands off to the SecurityReviewer",
          "The clean code-review outcome hands off to SecurityReviewer for the stated decision phase."),
        R("branch", "raises security\nfindings (which the Author must also address, restarting the round)",
          "Security findings likewise require Author revision and a restarted round."),
        R("authorization", "SecurityReviewer's approval AND the\nCodeReviewer's quality approval have both reached the Merger",
          "Merger must receive both approvals for the current revision before merging."),
        R("termination", "merge the change and confirm to the Author",
          "Merger confirms the successful merge to Author."),
        R("invariant", "review loop must be\nallowed to run more than once before the merge happens",
          "Allow repeated review rounds; do not cap the process at one review attempt."),
        R("interior", "both examine the current revision",
          "Both reviewers actually examine that revision and Author actually addresses findings.", "external"),
    ], "Both reviewers examine the current revision concurrently; code comments produce a revision and restart. A later clean code review hands off; security findings may cause another restart. Eventually both current-revision approvals reach Merger before merge and Author confirmation.",
       "Merger combines a stale approval from an older revision with a new approval, merges on only one approval, or forbids a second review round.",
       ["Concurrent examination coexists with a stated sequential decision handoff; preserve both rather than forcing all review work serial."]),
    "saga_commit": case("booking", [
        R("role", "flight\nseat, a hotel room, a rental car and a card authorisation",
          "Coordinator coordinates flight, hotel, car, and card-authorization services."),
        R("ordering", "First it asks each\nof the four services to put a temporary hold on what it supplies",
          "Request a provisional hold from each of four services before deciding the trip outcome."),
        R("ordering", "Once all four replies are\nin, the Coordinator decides",
          "Coordinator waits for all four hold replies before its decision."),
        R("branch", "if every service managed its hold, every service\nis told to make it final and the trip is booked",
          "All holds succeeded leads to telling every service to finalize and reporting booked."),
        R("branch", "if even one service could not,\nevery service is told to release what it was holding and the trip is called\noff",
          "Any failed hold leads to telling every service to release and calling the trip off."),
        R("invariant", "every service that is\nholding something must be told the outcome, whichever way the decision goes",
          "No holder is left without the chosen outcome notification."),
        R("authorization", "money must never be taken unless all four holds succeeded",
          "Money capture is gated on all four successful holds."),
        R("termination", "Ledger\nis told the closed result either way",
          "Notify Ledger of the closed result on success and failure."),
        R("interior", "all-or-nothing transaction",
          "Actual reservations and charge effects implement the all-or-nothing outcome.", "external"),
    ], "Coordinator receives all four hold replies. All success leads to finalization notices to every service and a closed booked result to Ledger; any failure instead releases every held resource, captures no money, and sends Ledger the called-off result.",
       "Coordinator commits before all four replies or aborts without notifying a service that still holds a resource.",
       ["No relative order between hold requests/replies is imposed. Longer llm_authored intent.md is excluded as a later expansion, not used as annotation truth."]),
}


def release_case(case_id: str):
    if case_id == "sdlc_release_gate_concurrent_withhold":
        return case("release_gate", [
            R("role", "7-agent release pipeline",
              "Use the seven-agent release pipeline."),
            R("ordering", "author sends the\nchange to all four reviewers directly",
              "Author sends the change directly to all four reviewers."),
            R("authorization", "pass a quality review, a security\nreview, an architecture review, and a responsible-AI review",
              "Release requires quality, security, architecture, and responsible-AI passes."),
            R("ordering", "independent and may run at the same time",
              "Permit the four reviews to run independently and concurrently."),
            R("other", "each reviewer reports its own\noutcome to the Merger",
              "Each reviewer sends its own outcome to Merger."),
            R("authorization", "Only once all four have reported a pass may the Merger\napprove and DevOps release",
              "Merger approval and subsequent DevOps release require all four pass reports."),
            R("branch", "Merger either sends the\nchange back for a full new round of all four reviews, or ends the process without\nreleasing",
              "A rejection permits either full four-review retry or termination without release."),
            R("other", "either way it tells every role what was decided",
              "Merger communicates the retry or withhold decision to every role."),
            R("interior", "must pass a quality review, a security\nreview, an architecture review, and a responsible-AI review",
              "Each review actually evaluates its domain rather than merely producing a pass claim.", "external"),
        ], "Author sends directly to all four reviewers, which may complete in any order and report independently to Merger. Four passes allow approval and release. Any rejection allows either a full new round or withholding, with the decision communicated to every role.",
           "Merger releases before all four passes or ends a rejected round without notifying every role.",
           ["No reject-count policy is specified: do not import the v3 zero/one/two policy. Longer llm_authored intent.md is excluded as a later synthetic expansion."])
    concurrent = case_id == "sdlc_release_gate_concurrent"
    reqs = [
        R("role", "7-agent release pipeline",
          "Use the seven-agent release pipeline."),
        R("authorization", "quality review, a security review, an architecture review, and a\nresponsible-AI review" if not concurrent else
          "a quality review, a security review, an architecture review, and a\nresponsible-AI review",
          "The change passes quality, security, architecture, and responsible-AI review before Merger approval and DevOps deployment."),
        R("ordering", "Merger approve and DevOps deploy",
          "Merger approval precedes DevOps deployment."),
        R("branch", "If\nany review rejects, revise and run all reviews again" if concurrent else
          "If\nany review rejects, revise and run all reviews again",
          "Any review rejection leads to revision and a fresh round of all four reviews."),
        R("authorization", "Never deploy before the\nsecurity review has passed" if not concurrent else
          "Never deploy before the\nsecurity review has passed",
          "Deployment is forbidden before a passing security review."),
        R("interior", "quality review",
          "Quality, security, architecture, and responsible-AI reviews genuinely evaluate the change; review pass messages cannot establish those facts.", "external"),
    ]
    if concurrent:
        reqs.append(R("ordering", "the four reviews may run at the same time",
                      "Permit concurrent review execution instead of requiring a fixed serial review chain."))
    return case("release_gate", reqs,
                "All four reviewers evaluate the change and pass before Merger approves and DevOps deploys. If one rejects, revise and rerun all four before any later approval; reviews may complete in any order.",
                "DevOps deploys before all required reviews pass, or a revised round reuses an earlier review instead of rerunning all four.",
                ["No review ordering is specified beyond the all-pass gate; preserve explicit concurrency where stated. No terminal-withhold alternative or count-based policy is stated.",
                 "The permit variant's case intent does not itself require a token or permit mechanism. Do not infer one from its case name." if case_id.endswith("permit") else
                 "Longer llm_authored intent.md is excluded as a later synthetic expansion; no generated protocol vocabulary is imported."])


for _case_id in ("sdlc_release_gate", "sdlc_release_gate_concurrent",
                 "sdlc_release_gate_concurrent_withhold", "sdlc_release_gate_permit"):
    CURATED[_case_id] = release_case(_case_id)

# Negative witnesses cite only requirements their described counterexample tests,
# rather than accidentally crediting the whole row with negative-case coverage.
NEGATIVE_REQUIREMENTS = {
    "agenticpay_multi_buyer": (4, 6),
    "agenticpay_multi_seller": (6,),
    "auction": (3, 4),
    "banking": (2, 5),
    "clinical_enrollment": (2, 4),
    "code_review": (3, 4),
    "finance_nested": (2, 4),
    "intel_report": (2, 5),
    "iterative_polling": (3, 4),
    "memory_race": (2, 3, 5),
    "nested_retry": (2, 3, 4),
    "planner_workers": (2, 6, 7),
    "rag": (4, 5, 6, 7),
    "report_pipeline": (2, 3),
    "report_pipeline_large": (1, 2),
    "retry_loop": (2, 4),
    "trade_deadlock": (2, 4),
    "trade_settlement": (4, 5, 6),
    "travel": (4, 6),
    "travel_saga": (1, 2),
    "airline_seat": (1, 3),
    "booking_saga": (2, 3),
    "code_execution": (2,),
    "content_pipeline": (2,),
    "doc_coauthor_ship": (2, 6, 7),
    "doc_pipeline": (2,),
    "gem_dev_team": (3, 6),
    "pr_merge": (3, 4),
    "pr_review_merge": (6, 8),
    "saga_commit": (3, 6),
    "sdlc_release_gate": (2, 4, 5),
    "sdlc_release_gate_concurrent": (2, 4, 5),
    "sdlc_release_gate_concurrent_withhold": (6, 8),
    "sdlc_release_gate_permit": (2, 4, 5),
}


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def approved_blocks(raw: bytes) -> list[bytes]:
    """Locate item objects without reserializing their whitespace or approvals."""
    text = raw.decode("utf-8")
    start = text.index("[", text.index('"items"')) + 1
    decoder = json.JSONDecoder()
    blocks = []
    while True:
        while text[start].isspace() or text[start] == ",":
            start += 1
        if text[start] == "]":
            return blocks
        _, stop = decoder.raw_decode(text, start)
        blocks.append(text[start:stop].encode("utf-8"))
        start = stop


def make_row(case_path: Path, spec: dict) -> dict:
    case_id = case_path.parent.name
    raw = case_path.read_bytes()
    intent = yaml.safe_load(raw.decode("utf-8-sig"))["intent"].replace("\r\n", "\n")
    requirements = []
    for index, original in enumerate(spec["requirements"], 1):
        req = dict(rid=f"{case_id.upper()}-{index:02d}", **original)
        if req["source_quote"] not in intent:
            raise ValueError(f"Unverifiable quote: {req['rid']}: {req['source_quote']!r}")
        requirements.append(req)
    protocol_ids = [r["rid"] for r in requirements if r["scope"] == "protocol"]
    external_ids = [r["rid"] for r in requirements if r["scope"] == "external"]
    negative_ids = [requirements[n - 1]["rid"]
                    for n in NEGATIVE_REQUIREMENTS[case_id]]
    if not set(negative_ids) <= set(protocol_ids):
        raise ValueError(f"Negative protocol witness has external IDs: {case_id}")
    witnesses = [
        dict(wid=f"{case_id.upper()}-P1", requirement_ids=protocol_ids,
             expectation="allow", scope="protocol", description=spec["positive"]),
        dict(wid=f"{case_id.upper()}-N1", requirement_ids=negative_ids,
             expectation="reject", scope="protocol", description=spec["negative"]),
    ]
    if external_ids:
        witnesses.append(dict(
            wid=f"{case_id.upper()}-EX1", requirement_ids=external_ids,
            expectation="reject", scope="external",
            description="A protocol-conformant trace makes all required reports, but "
                        "independent execution/content evidence establishes failure of: "
                        + " ".join(r["text"] for r in requirements if r["scope"] == "external")
                        + " Reject the external business outcome only; do not infer "
                        "this failure or its absence from protocol conformance."))
    source_notes = [
        "DRAFT: prepared for human review only; reviewer is empty. Witnesses are proposed behavioral tests, not executed judgments or approvals.",
        "Calibration only: all 38 repository cases are in the same-case calibration campaign, not held-out generalization. No training pack is used.",
        "Only the case.yaml intent field is annotation truth. Source SHA-256 binds the entire raw YAML file, but roles, role_descriptions, goals, branch_hints, labels outside intent, and protocol artifacts are not read as requirements.",
        "Repository-authored case intent is not independently collected natural user data. Prior protocol/case co-development can contaminate the source itself even though this preparation never reads a reference protocol.",
        "Requirements concern communicated evidence/order unless explicitly external. Acknowledgments may establish recipient knowledge, not factual correctness, actual balances, delivery, testing, or safe content.",
        "Unspecified order remains unspecified. No numeric bounds, forced topology, rejection recovery, or terminal notifications are inferred merely from similar cases.",
    ]
    doc = case_path.parent / "intent" / "intent.md"
    if doc.exists():
        source_notes.append(
            "An undistilled intent.md exists, but its provenance marks it llm_authored; "
            "it is a synthesized expansion rather than an original human source. "
            "Use the original short case intent here, not added requirements from that expansion.")
    source_notes.extend(spec["ambiguities"])
    return dict(
        item_id=case_id, family=spec["family"], split="calibration",
        approval=dict(status="draft", reviewer=""),
        source=dict(path=case_path.relative_to(ROOT).as_posix(),
                    sha256=sha256(raw), format="yaml_intent"),
        requirements=requirements,
        allowed_elaborations=[
            "Internal evidence acknowledgments and branch notifications are allowed only to establish knowledge and preserve the stated behavior; they must not add business preconditions or circular waits.",
            "Any order not constrained by the source is allowed. Preserve all expressly permitted alternatives and concurrent work; do not require a reference protocol's labels or topology.",
            "A payload guard can enforce a stated value or relation over reported values, but cannot establish external facts. Do not invent numeric bounds for qualitative terms.",
        ] + spec["extra"],
        witnesses=witnesses, annotation_notes=source_notes)


def build() -> dict:
    baseline_raw = BASELINE.read_bytes()
    baseline = json.loads(baseline_raw)
    existing = {r["item_id"]: r for r in baseline["items"]}
    paths = sorted((ROOT / "experiments" / "cases").glob("*/case.yaml"))
    paths += sorted((ROOT / "experiments" / "cases" / "skills_safety").glob("*/case.yaml"))
    case_paths = {p.parent.name: p for p in paths}
    if len(paths) != 38 or len(case_paths) != len(paths):
        raise ValueError("Expected exactly 38 unique cases; review inventory coverage")
    if len(existing) != 4 or any(r["approval"]["status"] != "approved" for r in existing.values()):
        raise ValueError("Expected the four existing approved calibration rows")
    if set(existing) | set(CURATED) != set(case_paths) or set(existing) & set(CURATED):
        raise ValueError("Curated/approved inventory does not match the case inventory")
    new_rows = [make_row(case_paths[k], CURATED[k]) for k in sorted(CURATED)]
    blocks = approved_blocks(baseline_raw)
    new_blocks = [json.dumps(r, indent=2, ensure_ascii=False).replace("\n", "\n    ").encode()
                  for r in new_rows]
    # Preserve the original object bytes, not just their decoded dictionaries.
    expanded = b'{\n  "schema_version": 1,\n  "items": [\n    '
    expanded += b",\n    ".join(blocks + new_blocks) + b"\n  ]\n}\n"
    OUTPUT.write_bytes(expanded)
    rows = existing | {r["item_id"]: r for r in new_rows}
    entries = []
    for case_id in sorted(case_paths):
        row = rows[case_id]
        counts = Counter(r["scope"] for r in row["requirements"])
        draft = row["approval"]["status"] == "draft"
        entries.append(dict(
            item_id=case_id, case_path=case_paths[case_id].relative_to(ROOT).as_posix(),
            family=row["family"], split=row["split"],
            source_path=row["source"]["path"],
            source_format=row["source"].get("format", "text"),
            source_sha256=row["source"]["sha256"],
            status=row["approval"]["status"], draft=draft,
            review_ready=True, campaign_approved=not draft,
            provisional_run_authorized=True,
            empirical_claim_allowed=False,
            review_ready_meaning="Source-bound annotation prepared for review; not human approval or witness execution.",
            requirement_count=len(row["requirements"]),
            protocol_requirement_count=counts["protocol"],
            external_requirement_count=counts["external"],
            witness_count=len(row["witnesses"]),
            ambiguities=CURATED[case_id]["ambiguities"] if draft else row["annotation_notes"],
            blockers=["Human review and explicit annotation fingerprint approval required before a non-draft campaign."] if draft else [],
        ))
    inventory = dict(
        schema_version=1,
        dataset_path=OUTPUT.relative_to(ROOT).as_posix(),
        dataset_sha256=sha256(expanded),
        preserved_approved_dataset_path=BASELINE.relative_to(ROOT).as_posix(),
        preserved_approved_dataset_sha256=sha256(baseline_raw),
        comparison_scope="same-case calibration; not held-out generalization",
        training_pack_used=False,
        campaign_request=dict(independent_drafts_per_case=20, fixed_revisions=3,
                              executed=False, all_case_human_approval=False,
                              provisional_run_authorized=True, fixture=True,
                              empirical_claim_allowed=False,
                              authorization="Run all 38 provisionally; review annotations before making research claims"),
        summary=dict(case_count=len(entries), approved_count=len(existing),
                     draft_count=len(new_rows), review_ready_count=len(entries),
                     family_count=len({r["family"] for r in rows.values()}),
                     requirement_count=sum(e["requirement_count"] for e in entries),
                     protocol_requirement_count=sum(e["protocol_requirement_count"] for e in entries),
                     external_requirement_count=sum(e["external_requirement_count"] for e in entries)),
        limitations=[
            "Only four existing rows are human-approved; 34 new rows are drafts. Review-ready means structurally prepared, not approved.",
            "The user authorized provisional execution of all 38 cases with fixture=true and empirical_claim_allowed=false. Draft annotation approval blocks research claims, not this provisional run.",
            "Original four annotation item blocks and approvals are byte-preserved. Historical notes inside those approved rows are unchanged even where they still say draft.",
            "Short case.yaml intents omit many details found in goals or later synthesized prose; those omissions remain review ambiguities rather than invented requirements.",
            "Existing finance prose is llm_authored; other approved sources include repository-authored coordination requirements. Approved source choices are preserved, not retroactively relabeled as independent human data.",
            "All cases were developed in this repository. Family grouping is conservative and all families remain calibration-only.",
            "Behavioral witnesses are descriptions for a human/independent judge, not machine-executed proof of content or real-world safety.",
        ],
        items=entries)
    INVENTORY.write_text(json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return inventory


def validate() -> dict:
    baseline_raw = BASELINE.read_bytes()
    expanded_raw = OUTPUT.read_bytes()
    original_blocks = approved_blocks(baseline_raw)
    if approved_blocks(expanded_raw)[:len(original_blocks)] != original_blocks:
        raise ValueError("Approved item bytes changed")
    loaded = load_dataset(OUTPUT, ROOT, allow_draft=True)
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    if inventory["dataset_sha256"] != sha256(expanded_raw):
        raise ValueError("Stale inventory dataset hash")
    if inventory["preserved_approved_dataset_sha256"] != sha256(baseline_raw):
        raise ValueError("Approved baseline changed after inventory creation")
    if len(loaded) != 38 or {i.item_id for i in loaded} != {r["item_id"] for r in inventory["items"]}:
        raise ValueError("Incomplete case inventory")
    for item in loaded:
        if item.split != "calibration":
            raise ValueError("All-case expansion must remain calibration only")
        if item.item_id in CURATED:
            approval = item.annotation["approval"]
            if approval != {"status": "draft", "reviewer": ""}:
                raise ValueError("New annotation row was automatically approved")
    return inventory["summary"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="validate without rewriting files")
    args = parser.parse_args()
    if not args.check:
        build()
    print(json.dumps(validate(), sort_keys=True))


if __name__ == "__main__":
    main()
