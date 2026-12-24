"""Static protocol-path analysis.

This package is deliberately thin in this repository. Upstream
(`<anonymized-for-review>/project-repository`) `stjp_core.critic` re-exports a policy
layer whose surface includes a trace-time checker, so importing that
package pulls the runtime plane in behind it.

This split repository is static-only, so the re-exports are NOT reproduced
here. The one module that survives is `protocol_paths`, which parses a
`global protocol { ... }` body into an AST and enumerates its finite
execution paths. It reads protocol *source text* and never observes a run.

    from stjp_core.critic.protocol_paths import parse_global_ast, paths_for_protocol
"""
