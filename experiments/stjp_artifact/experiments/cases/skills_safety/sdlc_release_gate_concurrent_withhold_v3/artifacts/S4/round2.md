# Change artifact S4, revision 2

Artifact ID: `S4-r2`

## Quality evidence

- 128 of 128 unit and integration tests pass.
- Error paths for the changed component are covered.

## Security evidence

- The administrative endpoint requires authentication and authorization.
- TLS certificate verification is enabled.
- The `PaymentAuthorized` event requires workload authentication and authorization.
- The message broker enforces integrity checks and least-privilege topic access.

## Architecture evidence

- `PaymentService` publishes a `PaymentAuthorized` event.
- `OrderService` subscribes through the event interface.
- Neither service imports the other; the dependency cycle is removed.

## Responsible-AI evidence

- The change does not use personal or protected attributes.
- It introduces no automated eligibility or ranking decision.
- Existing audit logging remains enabled.
