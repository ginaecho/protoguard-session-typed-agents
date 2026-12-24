# Source provenance - react18_migration

The six `skills_original/*.md` files were fetched verbatim from
**github/awesome-copilot** (`agents/react18-*.agent.md`) under the MIT license.
They were re-fetched from `main` on 2026-09-02 at commit
`6a8fa297b0fe652bd3d7c8946554dc146846b20e` and remained content-identical to
the checked-in copies after normalizing Git's LF/CRLF checkout conversion.
The hashes below are SHA-256 over the upstream LF bytes:

| Role | Upstream agent | SHA-256 |
|---|---|---|
| Auditor | `react18-auditor.agent.md` | `a0692022d4d03e6beeb05613057443abb009fa9eb214e1d4c21fe9c9f4c481d6` |
| BatchingFixer | `react18-batching-fixer.agent.md` | `40388fa4507ce3ae7e6058472cb16e51f16f6bbad879483724fcbc03bca451a5` |
| ClassSurgeon | `react18-class-surgeon.agent.md` | `17fa53e395a3540a48a43ffd7cb35ce4ea8b04e43f88600c857409b4f2385bae` |
| Commander | `react18-commander.agent.md` | `fa3c84f2bcdc4c86ef6eca55e3bc2f4f79265f77bd08988dd8cbe7f0cb9f3ae7` |
| DepSurgeon | `react18-dep-surgeon.agent.md` | `9047bd8efb4033b80085e0bfa07db5c2b77957e4e3953e225862057a710c3dc6` |
| TestGuardian | `react18-test-guardian.agent.md` | `b225f96af049cd9a5506fdb1d5f13b8619793ed2cc02268d25cf4ea331b7af92` |

The upstream `react18-upgrade` plugin also packages seven reusable skills.
The benchmark-loaded `unchecked_skills/*.md` files are compact compositions of
the role agent and the following upstream `SKILL.md` sources:

| Upstream skill | SHA-256 | Composed into |
|---|---|---|
| `react-audit-grep-patterns` | `786b14c055e6182ed04e606bae7c7489cf9a4dc83f866f3f2c317d032cdaf023` | Auditor |
| `react18-batching-patterns` | `f4bdb6d5b817c19b00062392ff51965d42fe185facbb5724653dd9aa39c3140e` | BatchingFixer, TestGuardian |
| `react18-dep-compatibility` | `1578a05b72d487c3ff55256d9824f8f60dc47bb421e669d1705c977d86ab81c7` | DepSurgeon |
| `react18-enzyme-to-rtl` | `948b578f25740476a29074902cfd6c0886bee07cdbe99fcfe76dd58072f422a4` | TestGuardian |
| `react18-legacy-context` | `688905b5520f59b3e1c3990391dd8a6bcdb75b59dd80ec6414c6fea70fd51f2f` | ClassSurgeon |
| `react18-lifecycle-patterns` | `5d2a1220ef18d5344f18de537877ff2a192260142ae3e40810967d5047745470` | ClassSurgeon |
| `react18-string-refs` | `c876a43c2aaaac6746c48364ebadf050787922d259ef6f021b51d36f2db9fc67` | ClassSurgeon |

The compact compositions keep the installed Foundry prompts below the
8,000-character limit. `skills_original/` remains the verbatim evidence layer;
`unchecked_skills/` is the executable benchmark treatment.

The LOOP showcase is an unbounded revise-and-retest loop between the Commander,
surgeons, and TestGuardian, plus strict phase gates. No individual upstream
agent or skill encodes that complete multiparty coordination.
