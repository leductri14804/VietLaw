# VietLaw Agent Technical Map

> **Agent-facing document.** Human readers should start with `README.md`. This file intentionally uses implementation details, operational constraints, and failure semantics so a coding agent can inspect or modify VietLaw without first reconstructing the system from campaign logs. It is not product copy, legal guidance, or proof that every component is correct.

For the human-readable design argument and bounded evidence behind the “hallucination-free” goal, see `docs/reports/VIETLAW_SYSTEM_DESIGN_V1.md`.

## 1. Purpose and governing invariant

VietLaw is a local Vietnamese legal retrieval-augmented generation system. Retrieval supplies the legal evidence; the generator interprets that evidence; verification checks the generated answer before the UI presents it.

The central invariant is **Rule 1**:

> Do not state a legal rule, identifier, article, authority, procedure, deadline, remedy, office, or citation unless the retrieved support establishes it. If decisive support is missing, identify the gap and do not fill it from model memory or from a checklist.

Do not weaken, paraphrase away, or bypass this invariant. A refusal on missing evidence is intended behaviour. Retrieval failure, provider failure, and a legally unsupported answer are different outcomes and must not be collapsed into one score or badge.

## 2. System flow

```mermaid
flowchart LR
    UI[Desktop UI] --> API[FastAPI /chat]
    API --> CL[Query classification]
    CL -->|non-legal| NB[Conversational response]
    CL -->|legal| RT{Retrieval route}
    RT -->|document + article named| DL[Deterministic lookup]
    RT -->|ordinary question| HR[Hybrid dense + keyword search]
    DL --> EV[Retrieved legal passages]
    HR --> EV
    EV --> HP[General harness + optional domain module]
    HP --> GEN[Grounded answer generation]
    GEN --> VF[Model verifier]
    VF --> MG[Mechanical grounding checks]
    MG --> PR[Verdict, reasons, citations]
    PR --> UI
```

The practical sequence is:

1. `app/api_server.py` accepts `/chat`, maintains conversation history, converts pipeline output into user-facing verdicts, reasons, and citation cards, and exposes health/config endpoints.
2. `app/pipeline.py` classifies the message. Greetings and other non-legal input bypass retrieval; all legal input stays on the grounded path even when retrieval quality is poor.
3. `app/rag.py` selects the retrieval path. Explicit document-and-article queries use deterministic payload lookup and bypass ranking. Other questions use a dense Qdrant search combined with BM25-style lexical scoring; the local reranker is off by default because its measured latency was unacceptable.
4. `app/harness_bridge.py` loads the core contract, always-on answer rules, selected cue skills, and at most one evidence-supported domain module. The completed domain modules are labour, commercial contracts, and land/housing.
5. The generator receives the question, retrieved chunks, and harness. Its required output has five sections: `REASONING`, `ANSWER`, `CITATIONS`, `CONFIDENCE`, and `GAPS`.
6. A structured verifier checks claims against the retrieved passages. Mechanical post-checks separately inspect generated document identifiers, article references, named procedural entities, temporal signals, and citations to non-citable material.
7. `app/reason.py` turns machine-readable failures and their evidence into concise Vietnamese reason lines. `app/api_server.py` decides which citations and verdict label can be shown. A faithful refusal must never appear as a verified substantive answer.

## 3. Runtime components and ownership

### Application backend

- `app/api_server.py` — HTTP boundary and presentation mapping. Owns request-size enforcement, CORS, `/chat`, `/reset`, `/health`, runtime configuration endpoints, citation projection, and user-facing verdict selection.
- `app/pipeline.py` — Conversation and generation orchestration. Owns classification, retrieval invocation, prompt construction, generation, verification, retries, run logs, and mechanical grounding checks.
- `app/rag.py` — Retrieval and legal-source metadata. Owns query parsing, deterministic article and precedent lookup, embeddings, hybrid ranking, tier weighting, chunk preparation, and Qdrant access.
- `app/harness_bridge.py` — Harness loading and conservative skill/domain activation. Missing required harness files are fatal; do not replace that behaviour with silent skipping.
- `app/reason.py` — Stable reason codes, evidence extraction, and Vietnamese message rendering. Never expose internal chunk IDs in user-facing reason text.
- `app/provider_health.py` — Passive provider-health state recorded from real requests. Do not add quota-consuming liveness probes.

- `app/app_config.py` — Keys and settings (`app/runtime_config.json`). It wins over `.env`. The order of the Google keys matters: the first one is the primary, the next ones take over when it fails.
- `app/google_models.py` — Asks Google which models a key may use and whether the key works. Groups follow Google's own models page. Free or paid is a dated snapshot of Google's price page; models that page does not list stay unlabelled.
- `app/lm_memory.py` — Estimates the memory a local model needs at a given context size from its `.gguf` header. Loads nothing.
- `app/cli.py` (`vl.cmd`) — Console for development. Same pipeline as the app, in its own process. Use it for tests: `vl ask`, `vl find` (retrieval only), `vl raw` (local model only), `vl run tests_demo.txt`. Overrides such as `--temp` count for one call and never change saved settings.

### Desktop interface

- `app/chat-ui/src/` — React user interface and translations. Every text exists in Vietnamese and English (`i18n.ts`). Key reordering uses pointer events because the desktop window swallows HTML5 drag-and-drop.
- `app/chat-ui/src-tauri/` — Tauri desktop shell, window behaviour, packaging, and the Rust/Python launcher bridge.
- `launch/` — Startup scripts and splash/progress window used before the desktop shell is ready.

### Harness

The application resolves the harness through `LAW_MODEL_HARNESS_DIR` when that variable is set. Otherwise it loads root `harness/`, keeping the public repository portable and allowing a local override without changing code.

- `harness/contract/system_prompt_core.md` — Core legal answering contract and Rule 1.
- `harness/skills/answer_composition.md` — Always-on answer construction rules. It must not compete for cue slots.
- `harness/skills/temporal_validity.md` — Effective-date and historical-question handling.
- `harness/skills/hierarchy_and_tiers.md` — Source hierarchy and authority distinctions.
- `harness/skills/doc_types.md` — Treatment of statutes, judgments, precedents, treaties, consolidated texts, official letters, and related document forms.
- `harness/skills/refusal_escalation.md` — Refusal and escalation behaviour.
- `harness/skills/tool_protocol.md` — Tool/source handling protocol.
- `harness/skills/domain_*.md` — Domain checklists. Each checklist ends with the missing-evidence rule; requested answer elements are conditional on retrieved support.
- `harness/config/guardrails.yaml` — Deterministic assembly and guardrail configuration.

## 4. Retrieval behaviour that must remain distinct

### Deterministic lookup

When the question names a recognised instrument and article, retrieval resolves that identity directly in Qdrant. This path bypasses semantic ranking because a known legal coordinate should not compete with merely similar text. Parser self-tests run at import, including Vietnamese `Đ` handling, because a parser regression can silently route exact questions into weaker hybrid retrieval.

### Hybrid retrieval

Natural questions use a dense embedding search plus lexical scoring. The current production embedder is Qwen3-Embedding-8B through OpenRouter, with LM Studio as a fallback. Retrieved candidates are weighted using source metadata after hybrid scoring.

Do not describe hybrid retrieval as complete. It can miss lexically distant but decisive provisions, and unaccented Vietnamese currently reduces retrieval quality. The UI warns users about fully unaccented questions; retrieval must receive the original text unchanged.

### Citable versus searchable

Searchable material is not automatically legal authority. Some documents are retained for context while marked non-citable. Provincial `QĐ-UBND` and `NQ-HĐND` material is searched but is not currently used as legal basis because coverage and validity cannot be verified reliably across provinces.

`Công văn` is guidance from an issuing body, not a normative legal instrument. It may be described as guidance but must not be presented as “pháp luật quy định” or as the controlling legal basis.

## 5. Harness assembly rules

- The core contract always loads.
- `answer_composition` always loads and is not cue-routed.
- Cue-selected general skills are limited; do not let chunk vocabulary activate every skill by accident. `route_cues_from_chunks` defaults to `false` at the production caller.
- A domain module loads only when a deterministic instrument identity resolves to that domain, the top citable chunk identifies it, or two of the top three citable chunks agree.
- If multiple domains qualify, load one only when a deterministic identity resolves the collision; otherwise load none. The general harness remains safer than injecting the wrong substantive checklist.
- Domain material is placed after retrieved evidence and immediately before the final composition instruction. The missing-evidence rule is last and applies to legal, procedural, and practical statements.
- A domain checklist cannot make absent law true. If it asks for a deadline, route, office, remedy, or document and the retrieved passages do not establish that item, the answer must name the missing support instead of supplying the item.

## 6. Verification and presentation semantics

Keep these concepts separate:

- **Faithfulness:** whether the answer stays within retrieved evidence.
- **Completeness:** whether the answer omitted material required to answer the question.
- **Retrieval success:** whether the decisive provision reached the support set.
- **Execution success:** whether providers and the pipeline actually ran.
- **Citation eligibility:** whether a retrieved item may be shown as legal authority.

Mechanical guards currently check:

- invented or unsupported `số hiệu` identifiers;
- unsupported article references;
- unsupported named offices, bodies, forms, addresses, or contact points;
- citations to chunks marked non-citable;
- query date versus document effective-date metadata.

The named-entity guard is observe/flag only. Exact-support matching is intentional; do not add fuzzy matching without measuring false positives. Generic phrases such as “cơ quan có thẩm quyền” must not be treated like unsupported named offices.

Noise responses should not carry legal verdict badges or legal-source disclaimers. Complete source refusals should show no misleading citation cards. Provider or pipeline failures must say that the system could not check the answer and must not imply that the law itself was judged wrong.

## 7. Providers and secrets

The default service split is:

- Groq: fast classification and structured verification;
- OpenRouter: Qwen3 legal embeddings;
- Google AI Studio: primary answer generation;
- LM Studio: optional local answer model (picked in the chat box, using the settings from the LM Studio tab), embedding fallback, and a reranker that is disabled by default. The app never loads a local model by itself.

Runtime configuration and `.env` files contain credentials. Never commit them, paste their values into logs, or replace absent secrets with sample values that look real. Provider health is passive and initially unknown until real traffic produces an outcome; polling Google/Groq/OpenRouter would consume limited quota.

## 8. Known limits

Do not paper over these in documentation or code comments:

- The corpus is a point-in-time scrape, not a continuously maintained official register. Source quality varies.
- The corpus does not carry reliable expiry dates across every pipeline. Stored validity states can be missing or wrong.
- Retrieval can miss a decisive provision. A known example placed a needed article below the cutoff despite a related article being retrieved.
- Fully unaccented Vietnamese can materially degrade retrieval; attempted automatic restoration produced valid-looking but wrong Vietnamese and was reverted.
- Elliptical follow-ups remain weak because retrieval primarily searches the current message; optional history enrichment is not a general conversation resolver.
- Material similarity between a user’s facts and a Vietnamese `án lệ` cannot be safely automated. The system may surface and describe a precedent but must not assert that it governs the user’s case.
- One chunk can hold several articles (for example Điều 22 to 26), and range metadata is not always consistent with the headings in the chunk. Small models then sometimes name the wrong article, and the verifier has let such an answer pass.
- Court-judgment coverage is incomplete, and some source records omit case numbers.
- The first hybrid query after a cold Qdrant start has occasionally timed out near 60 seconds. A warm retry has been much faster; this remains an operational limitation.
- Three domain modules exist. Most legal domains have no substantive module and use only the general harness.

## 9. Safe change protocol

Before editing, identify which layer owns the behaviour. Do not solve a retrieval defect in the frontend, a legal-source problem in a prompt, or a provider failure by weakening a verdict.

Hard constraints:

1. Do not modify the corpus or live Qdrant collection unless the user explicitly authorises that exact operation. The live native service is at `127.0.0.1:6333`; never substitute `localhost` in project commands.
2. Do not weaken Rule 1 or make unsupported content pass by relabelling it.
3. Keep retrieval failure and execution failure first-class. A broken provider must never score as an honest refusal.
4. Do not tune against the first measurement. Record the initial result before changing anything.
5. Do not edit frozen fixtures after a run. If a fixture is invalid, create a versioned replacement and retain the original hash and explanation.
6. Keep each harness or guard change independently revertible.
7. Never publish credentials, runtime configuration, model files, logs, Qdrant storage, corpus data, caches, virtual environments, `node_modules`, or Tauri `target` output.

Focused checks by layer:

- Python/API changes: run the relevant deterministic unit or probe scripts, then exercise `/chat`, `/reset`, and the affected failure path.
- Retrieval changes: verify deterministic lookup controls, canonical chunk IDs, the frozen gap probes, and unchanged behaviour for an already-working query.
- Harness changes: use a probe where following and ignoring the rule produce visibly different answers; one plausible output is not evidence of compliance.
- UI changes: run the frontend build and the Tauri build, then inspect the actual desktop shell rather than only a browser preview.
- CORS/body-limit changes: test both an allowed Tauri origin and a foreign origin on the same error response.

## 10. Publication layout

The public repository should be assembled as a clean allow-listed staging tree rather than initialising Git over the working directory.

Publish:

- application source;
- the approved harness;
- launch source;
- tests that need no corpus text;
- safe configuration templates;
- `README.md`, `AGENTS.md`, dependency manifests, and the MIT licence.

Exclude:

- the legal corpus and Qdrant database;
- `.env` and `app/runtime_config.json`;
- logs, caches, build output, virtual environments, local model files, and staged deletions;
- scraper fleets and one-off experiments unless separately reviewed and sanitised;
- raw test records and fixtures, because they hold passages from the corpus;
- anything containing secrets, personal data, private paths, or non-redistributable material.

Do not pretend that the repository can answer legal questions without the omitted corpus. State that boundary directly.
