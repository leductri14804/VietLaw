# Harness

The rules the model works under: how to use sources, how to build an answer, and when to refuse.

## Structure

| Path | Purpose |
|---|---|
| `contract/` | Core law assistant contract injected into the latest user turn. |
| `skills/` | Router-selected harness skills. At most two are injected by default. |
| `config/` | Deterministic guardrail configuration and assembly notes. |

## Runtime Connection

The app loads the repository-root `harness/` directory through
`harness_bridge.py`. The bridge reads `contract/system_prompt_core.md`, selects
skills using lightweight query/chunk triggers, and injects the assembled harness
into the latest user message.

When app behavior overlaps with old hardcoded prompts, these harness files are the
source of truth.
