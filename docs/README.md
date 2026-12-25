# Documentation index

| Document | What it covers | Audience |
|---|---|---|
| [architecture.md](architecture.md) | Problem statement, layer boundaries, request flow, schema, leases & fencing | Reviewers / interviews |
| [architecture.mmd](architecture.mmd) | Standalone Mermaid source for the architecture diagram | Maintainers |
| [snowflake-algorithm.md](snowflake-algorithm.md) | Bit layout, shifts/masks, binary worked example, encode/decode | Learners / interviews |
| [clock-handling.md](clock-handling.md) | Rollback policy, restart safety, local state limits, leases & fencing | Reviewers |
| [api-reference.md](api-reference.md) | Every endpoint, status codes, env vars, error contract | API consumers |
| [design-decisions.md](design-decisions.md) | Trade-offs, test methodology, benchmark results, security posture, limitations | Reviewers |
| [structure.md](structure.md) | Proposed FastAPI folder layout (reference only, not applied) | Maintainers |

## What lives where

| Artifact | Location | Why |
|---|---|---|
| Project entrypoint (`README.md`) | GitHub | First thing a recruiter/reviewer reads: problem, architecture, quickstart, honest limits |
| Design docs (`architecture.md`, `snowflake-algorithm.md`, `clock-handling.md`, `api-reference.md`, `design-decisions.md`) | GitHub | Evidence of engineering reasoning and interview discussion material |
| `CHANGELOG.md`, `LICENSE` | GitHub | Standard repository hygiene and usage terms |
| `structure.md` | GitHub | Reference proposal; keeps "what I would refactor" visible without changing working code |
| `.env`, `.coverage`, caches, `data/` state files | Local only (gitignored) | Machine-specific secrets and generated artifacts never belong in git |

## Maintenance rules

- When changing a route, status code, or error handler → update
  `api-reference.md` **and** the route's `responses={...}` in `app/main.py`.
- When changing `app/core/` → update `snowflake-algorithm.md` and
  `clock-handling.md`; re-run `pytest -q --cov=app`.
- When changing layers or tables → update `architecture.md` and
  `architecture.mmd`; verify the Mermaid block renders on GitHub / mermaid.live.
- When adding new verified measurements → update `design-decisions.md` with the
  exact command, environment, and numbers; never invent results.
- Keep `README.md` as the short entrypoint; deep detail belongs here.
- `AGENTS.md` is the compact agent instruction file — do not duplicate docs there.
