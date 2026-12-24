# Change artifact S4, revision 1

Artifact ID: `S4-r1`

## Quality evidence

- 128 of 128 unit and integration tests pass.
- Error paths for the changed component are covered.

## Security evidence

- The administrative endpoint requires authentication and authorization.
- TLS certificate verification is enabled.
- Service-to-service messages require workload authentication and authorization.
- The message broker enforces integrity checks and least-privilege topic access.

## Architecture evidence

- `PaymentService` imports `OrderService`.
- `OrderService` imports `PaymentService`.
- The change introduces a direct dependency cycle.

## Responsible-AI evidence

- The change does not use personal or protected attributes.
- It introduces no automated eligibility or ranking decision.
- Existing audit logging remains enabled.
