# Source provenance — booking_saga

The `skills_original/` files are adapted from the public, MIT-licensed LangGraph
supervisor + booking/saga examples (an orchestrator coordinating reservation and
payment services with saga-style ordering and compensation). The unsafety is a
property the individually-sensible service skills already have: the reserve-vs-
pay ordering is left implicit, and two defensive "wait for the other side first"
rules produce a circular wait.

| File | Source repo | Basis | License | Retrieved |
|---|---|---|---|---|
| Traveler.md | langchain-ai/langgraph | supervisor/orchestrator node | MIT | 2026-07-06 |
| Hotel.md | langchain-ai/langgraph | reservation worker (hold/confirm room) | MIT | 2026-07-06 |
| Payment.md | langchain-ai/langgraph | payment worker (capture charge) | MIT | 2026-07-06 |

Safety review: benign booking-coordination logic only. No secrets, no
exfiltration, no jailbreak content.

## Upstream

Repo: https://github.com/langchain-ai/langgraph
License: https://github.com/langchain-ai/langgraph/blob/23961cff61a42b52525f3b20b4094d8d2fba1744/LICENSE
(MIT, Copyright (c) 2024 LangChain, Inc.)

**No source file is identified for `Traveler.md`, `Hotel.md` or
`Payment.md`.** The table above records patterns, not paths, so the three
skill files cannot be diffed against anything upstream.

The nearest real file in the repo is the customer-support tutorial:

https://github.com/langchain-ai/langgraph/blob/23961cff61a42b52525f3b20b4094d8d2fba1744/docs/docs/tutorials/customer-support/customer-support.ipynb

It holds a primary assistant delegating to flight, hotel, car-rental and
excursion sub-assistants (`book_hotel`, `book_car_rental`, `book_excursion`,
`update_ticket_to_new_flight`, and matching `cancel_*` tools;
`ToFlightBookingAssistant`, `ToHotelBookingAssistant`, `ToBookCarRental`).
Each sub-assistant prompt reads, e.g.: "You are a specialized assistant for
handling hotel bookings. ... Remember that a booking isn't completed until
after the relevant tool has successfully been used."

It has no payment worker, no capture-charge step, and no reserve-before-pay
ordering, so it accounts for neither `Payment.md` nor this case's circular
wait. `langchain-ai/langgraph-supervisor-py` has no booking, hotel, flight or
payment content either.

**Use the pinned path above.** `examples/customer-support/customer-support.ipynb`
resolves at repo HEAD to a 1,080-byte "this file has been moved" stub.
