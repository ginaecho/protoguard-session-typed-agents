# AgenticPay settlement intent

An AgenticPay Buyer and Seller already agreed on price, quantity, and terms.
They now need to exchange money and goods without trusting an unsupported
promise from the other party.

Buyer must not release payment to Seller before receiving the goods. Seller
must not surrender the goods without reliable evidence that payment is
secured. Escrow is available as a trusted holder. Carrier is available to
transport the goods.

The workflow must complete both delivery and payment. Seller must confirm
receipt of the released payment to Escrow. Escrow must then issue an explicit
completion notice to Buyer. The workflow must not leave money or goods
unresolved. Its coordination design must avoid circular waiting.

This intent states business constraints. It does not prescribe the message
order. Protocol authoring must find an order that satisfies all constraints.
