# VietLaw

A desktop app that answers questions about Vietnamese law from the legal texts it finds, and says so when it finds nothing to stand on.

This is a side project. The question behind it: can a legal assistant answer from evidence instead of from what a language model happens to remember?

![An answer with its sources](docs/images/answer.png)

## The one rule

**If the retrieved texts do not support an answer, the app says so. It does not invent a law, an article or a citation.**

A prompt alone does not guarantee that, so the rule is enforced in several places:

1. A question that names a law and an article is looked up directly. Other questions go through a search by meaning, re-scored by keywords.
2. The model gets only the passages that were found, and has to cite them.
3. A second model compares the answer with those passages.
4. Plain code, without a model, checks law numbers, article numbers, names of authorities and citations.
5. The result is an answer with sources, a limited answer, or a refusal. A broken service is shown as a technical error, never as a legal verdict.

The longer version, with what was measured and where the claim stops, is in [VietLaw System Design](docs/reports/VIETLAW_SYSTEM_DESIGN_V1.md).

## The app

| | |
|---|---|
| ![Start page](docs/images/start.png) | ![Google keys](docs/images/settings-keys.png) |
| Ask, or start from an example. The interface is in Vietnamese and English. | Up to four Google keys. Drag to choose the primary one; the others take over when it fails. |
| ![Choosing a Google model](docs/images/settings-models.png) | ![Settings for a local model](docs/images/settings-local.png) |
| Models come from Google's own list, sorted by what they are for. No code names to type. | A local model from LM Studio can answer too. The app estimates the memory it needs, read from the model file. |

## What is in this repository

- `app/`: Python backend (FastAPI), the search and answer pipeline, a console for testing, and the desktop interface (React and Tauri)
- `harness/`: the rules the model works under, with extra guidance for labour, contracts, and land and housing
- `launch/`: the Windows launcher
- `docs/`: the design document
- `AGENTS.md`: a technical map for coding agents

## What is not

**The legal texts.** The app searches a large collection of passages from public Vietnamese sources. Collecting and cleaning them took most of the time spent on this project, far more than the app. They are not included: the collection is large, it is a snapshot that ages, and it is not mine to redistribute.

So the app starts without them, but it cannot answer legal questions until you connect a Qdrant collection named `vn_law` of your own (4,096 numbers per passage, embedded with Qwen3-Embedding-8B).

## Running it (Windows)

You need Python, Node.js, Rust, [Qdrant](https://qdrant.tech/) and your own keys for Google AI Studio, Groq and OpenRouter.

```powershell
python -m venv venv
venv\Scripts\pip install -r requirements.txt
copy .env.example .env            # add your keys
cd app\chat-ui
npm install
npx tauri build --no-bundle
cd ..\..
launch\LawChat.vbs
```

Set `VIETLAW_QDRANT_DIR` to the folder of your Qdrant program. For testing without the window:

```powershell
.\vl status
.\vl ask "Điều 35 Bộ luật Lao động 45/2019/QH14 quy định gì?" --trace
```

## Known limits

- The search can miss the right law. Questions typed without Vietnamese accents make that worse.
- The texts are a snapshot, and not every source says reliably whether a law is still in force.
- One passage can hold several articles, so small models sometimes name the wrong one, and the check does not always notice.
- Only three areas of law have their own guidance.

This is a research project, not legal advice.

## License

[MIT](LICENSE)
