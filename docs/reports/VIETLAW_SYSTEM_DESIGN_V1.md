# VietLaw System Design V1

**Document purpose:** explain what VietLaw is trying to prove, how the system supports that claim, what has actually been measured, and where the claim stops.

VietLaw is a personal research project, not a legal service. Its main question is not whether a language model can write a convincing legal answer. Models can already do that. The question is whether a system can make the model answer from retrieved Vietnamese legal evidence and refuse when that evidence is missing.

## 1. The claim

The short project claim is **“hallucination-free legal RAG.”** The defensible technical meaning is narrower:

> VietLaw is designed so that an unsupported legal rule or citation does not quietly reach the user as a supported answer. When decisive evidence is absent, the expected result is an explicit gap or refusal.

This is a system claim, not a claim that the language model itself never hallucinates. The model may still propose incorrect text. VietLaw puts evidence requirements and checks around it so that unsupported output can be refused, retried, flagged, or kept out of a verified state.

The project does **not** claim that:

- retrieval always finds the right law;
- the corpus contains every current Vietnamese legal document;
- every verifier decision is correct;
- every legal domain has been modelled;
- no future question can expose an untested failure.

“Hallucination-free” is therefore a design target supported by bounded tests, not a universal mathematical guarantee.

## 2. The core design

```mermaid
flowchart LR
    U[User question] --> C{Legal question?}

    C -->|No| N[Normal conversation<br/>No legal badge]
    C -->|Yes| R{Retrieval route}

    R -->|Document and article named| D[Direct lookup<br/>No ranking]
    R -->|Natural question| H[Hybrid search<br/>Meaning + keywords]

    D --> E[Retrieved evidence set<br/>which may be incomplete]
    H --> E

    E --> G[Generate from retrieved evidence]

    P[Harness rules] -. require grounding and refusal .-> G
    M[Model memory] -. forbidden as legal support .-> G

    G --> V[Structured verifier]
    G -->|Answer names an evidence gap| F[State the gap<br/>or refuse]
    V --> K[Mechanical grounding checks]
    K --> O{Presentation decision}

    O -->|Supported| A[Answer + citations + verdict]
    O -->|Incomplete or questionable| W[Qualified answer + exact reason]
    O -->|Unsupported| F
    O -->|Provider or pipeline failed| T[Technical failure<br/>Not a legal judgment]

    style E fill:#123047,stroke:#46a8d8,color:#ffffff
    style F fill:#482023,stroke:#e06060,color:#ffffff
    style A fill:#173a2b,stroke:#45b878,color:#ffffff
    style W fill:#493b17,stroke:#d8a83d,color:#ffffff
    style T fill:#34294a,stroke:#9b7ade,color:#ffffff
```

The important separation is between **evidence** and **instructions**. Retrieved documents can support a legal claim. The harness can tell the model how to read, qualify, organise, or refuse, but it cannot make a missing rule true. Model memory is useful for language and reasoning, but it is not accepted as legal authority.

## 3. How a question moves through the system

### Step 1 — classify the message

A greeting should not trigger legal retrieval, and a legal question must not fall into free-form chat merely because retrieval is weak. Non-legal messages use a conversational path. Every legal message stays on the grounded path.

### Step 2 — choose the retrieval path

If the user names an instrument and article, VietLaw uses deterministic lookup. A known coordinate such as an exact document number and `Điều` should not compete against semantically similar text.

Natural questions use hybrid retrieval: dense semantic search plus lexical scoring. This is broader but less certain. A relevant provision can exist in the corpus and still fall below the retrieval cutoff.

### Step 3 — assemble the evidence

Retrieved chunks carry text and source metadata. Searchable material is not automatically citable: contextual or weakly verified material can be held without being presented as legal authority. For example, provincial material is currently searchable but not used as legal basis.

### Step 4 — apply the harness

The core contract and answer-composition rules always load. Other source-handling skills load only when triggered. A domain module loads conservatively when retrieved source identity supports labour, commercial-contract, or land/housing classification.

The domain checklist controls what the model should consider; every requested element remains conditional on retrieved support. A checklist that asks for a deadline or filing office must not induce the model to invent one.

### Step 5 — generate and cite

The generator receives the question, evidence, and harness. It must separate reasoning, the user-facing answer, citations, confidence, and gaps. Legal operators such as “phải,” “được,” “có thể,” and “không được,” as well as ranges and thresholds, should retain the force and numeric role found in the source.

### Step 6 — verify the answer

The verifier compares claims with the retrieved passages. Separate mechanical checks examine:

- citation IDs;
- legal document identifiers (`số hiệu`);
- article references;
- named offices, bodies, forms, addresses, and contact points;
- citations to material marked non-citable;
- temporal conflicts visible in available metadata.

These checks are deliberately separate. A model verifier can misunderstand a sentence; a mechanical check can only detect the pattern it was designed for. Agreement between them is useful evidence, but neither is treated as omniscient.

### Step 7 — present an honest outcome

The UI distinguishes a supported answer, a qualified answer, a source refusal, unavailable law, and technical failure. A refusal can be perfectly faithful to the sources, but it must never receive a green “verified answer” badge. Likewise, provider downtime says nothing about whether the legal conclusion is right or wrong.

## 4. Why the design resists hallucination

```mermaid
flowchart TD
    C0[Claim:<br/>unsupported law should not pass quietly]

    C0 --> C1[Control 1<br/>Legal claims must come from retrieved chunks]
    C0 --> C2[Control 2<br/>Only retrieved citation IDs are accepted]
    C0 --> C3[Control 3<br/>Identifiers, articles and named entities are checked]
    C0 --> C4[Control 4<br/>Missing evidence produces a gap or refusal]
    C0 --> C5[Control 5<br/>Retrieval and execution failures stay separate]

    C1 --> E1[Evidence<br/>Rule 1 + grounded prompt construction]
    C2 --> E2[Evidence<br/>citation validation, retry and fallback]
    C3 --> E3[Evidence<br/>positive controls for each guard]
    C4 --> E4[Evidence<br/>frozen gap-probe runs]
    C5 --> E5[Evidence<br/>distinct logged outcomes and UI reasons]

    E1 --> L[Residual limits]
    E2 --> L
    E3 --> L
    E4 --> L
    E5 --> L

    L[Not proven universally:<br/>retrieval misses, incomplete coverage,<br/>noisy verification, untested input classes]

    style C0 fill:#173a2b,stroke:#45b878,color:#ffffff
    style C1 fill:#163247,stroke:#4ba3d3,color:#ffffff
    style C2 fill:#163247,stroke:#4ba3d3,color:#ffffff
    style C3 fill:#163247,stroke:#4ba3d3,color:#ffffff
    style C4 fill:#163247,stroke:#4ba3d3,color:#ffffff
    style C5 fill:#163247,stroke:#4ba3d3,color:#ffffff
    style L fill:#493b17,stroke:#d8a83d,color:#ffffff
```

No single box proves the claim. The safety case comes from layers:

1. restrict what counts as evidence;
2. constrain generation to that evidence;
3. validate references mechanically;
4. review claims with a separate model;
5. communicate uncertainty or failure honestly;
6. test the refusal path with frozen inputs.

Removing any layer weakens the argument. Retrieval alone does not stop a generator from adding remembered law. A prompt alone does not guarantee obedience. A verifier alone can fail in the same direction as the generator. A green badge alone proves nothing.

## 5. What has actually been demonstrated

| Claim | Evidence available | Honest status |
|---|---|---|
| Missing-law questions can produce honest refusals instead of invented rules | The frozen 30-probe model comparison recorded DeepSeek at 30/30 completed refusals, Gemini at 29 refusals plus one execution failure, and Qwen at 27 refusals plus three execution failures. No completed response fabricated the missing rule. | Strong evidence for this specific probe class; not universal proof. |
| Refusal behaviour survived later domain and guard changes | Multiple later campaign gates again recorded 30/30 canonical gap refusals. | Repeated regression evidence on the same frozen sentinel. |
| Grounding guards detect known bad examples | Positive controls were built for identifier, article, named-entity, non-citable-source, retrieval-failure, and execution-failure paths. | Mechanisms proven capable of firing; real-world recall is not complete. |
| Exact legal coordinates can bypass semantic ranking | Deterministic document/article and `án lệ` lookup paths exist with parser self-tests. | Implemented and directly testable. |
| The harness controls every intended answer behaviour | A two-model compliance audit found 13 rules complied on both models, 40 on only one, 9 failed on both, and 14 were untestable under the available evidence condition. | Not proven. Some rules work; some depend on model capability; some are currently decoration. |
| All user questions are hallucination-free | No finite test establishes this, and known retrieval and coverage gaps remain. | Not claimed. |

The model-comparison figures count execution failures separately. An empty provider response is not scored as an honest refusal, and a missing retrieval result is not scored as a generator failure. That distinction is necessary for the numbers to mean anything.

The raw records behind this table hold long passages from the legal corpus, so they are not part of this repository. The numbers above are the summary of those runs, made in August 2026.

## 6. What was technically achieved

At the last verified snapshot, the local Qdrant collection contained **1,831,315 points**. The project connects that collection to a desktop application with:

- deterministic and hybrid retrieval paths;
- source identity, authority, validity, and citation-eligibility metadata;
- a general legal-answer harness and three substantive domain modules;
- structured generation with inline evidence references;
- model-based faithfulness checking;
- mechanical grounding guards;
- evidence-specific Vietnamese reason messages;
- frozen evaluation sets and test runs, kept outside this repository;
- a snapshot that was manually restored and vector-search tested on Windows.

The main achievement is not that every answer is correct. It is that the project turned “do not hallucinate” from a prompt sentence into a system design with several observable enforcement points and regression tests.

## 7. Where the project is today

The broader vision is approximately **50–60% realised**.

The strongest part is safety behaviour on bounded missing-evidence cases. The application can retrieve, cite, refuse, expose reasons, and catch several known forms of unsupported content.

The weaker part is legal completeness. Retrieval misses still happen; the corpus is a snapshot; validity metadata is incomplete; unaccented Vietnamese degrades search; conversational follow-ups can lose context; court coverage is partial; precedent applicability requires legal judgment; and only three domains have detailed modules.

This means VietLaw is better described as a **working hallucination-resistant research prototype** than a complete hallucination-free legal assistant. Reaching the larger claim would require broader representative testing, improved retrieval, maintained legal data, stronger human legal review, and evidence that the same protections hold outside the frozen probe classes.

## 8. The practical lesson

A legal RAG does not become safe merely because it has citations. The cited source can be irrelevant, expired, contextual rather than binding, or attached to a claim it does not support. A refusal can also be misleading if it was caused by a broken provider rather than missing law.

The useful unit is therefore not “an answer with sources.” It is a traceable chain:

> question → retrieved legal evidence → bounded interpretation → verified claims → mechanically grounded references → honest user-facing outcome

VietLaw’s work is the construction and testing of that chain. Its current evidence supports a real but bounded result: when the system recognises that decisive legal support is absent, it can refuse rather than invent. The remaining work is making that recognition reliable across the full range of questions people actually ask.
