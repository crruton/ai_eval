# AI Eval — graph-based RAG testing

[Русский](README.md) · **English**

A public service: connect **your own RAG**, pick a domain and get a report showing which kinds
of reasoning it gets wrong — chains, hierarchies, negation, aggregation, versions over time —
and what to do about it.

Questions and gold answers are not written by hand: they are **generated from the knowledge
graph** of a domain pack. The correct answer is the result of a graph operation (path
traversal, neighbour intersection, set difference, aggregation with entity normalisation,
latest version, betweenness centrality).

The requirements, user journeys, UI requirements and backlog live in [docs/](docs/) (in Russian).
The user guide is built into the app at `/help` in both languages
([English source](web/static/help/guide.en.md)); see also the [changelog](CHANGELOG.md) and the
[architecture decision records](docs/adr/README.md) (in Russian).

## Run it

**Executable (Windows, Linux, macOS).** Download `aieval.exe` from the
[GitHub Actions builds](../../actions/workflows/build-app.yml) (artifact `aieval-windows`, kept for 7 days) or
from a release and start it. It runs the server on this computer, picks a free port and opens
the browser. No Python needed. Options: `--port`, `--data-dir`, `--no-browser`. On Windows there is
also an installer, `aieval-setup.exe` (no admin rights, Start menu shortcut, uninstaller); release
checksums are in `SHA256SUMS`. The files are not code-signed yet, so SmartScreen warns on first run.

**Docker Compose.**

```bash
cp deploy/.env.example deploy/.env      # set SECRET_KEY
docker compose -f deploy/docker-compose.yml up -d --build
```

**From source.**

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8080        # or: python -m app
```

Open <http://localhost:8080> and click “Try without signing up”.

## Connect your RAG

1. Create a project and choose a domain pack.
2. Download the pack corpus (JSONL: `id`, `text`) and index it in your RAG.
3. Add a connection. The service sends a question and reads the answer from JSON:
   simple `{"question": …}` → `answer` / `contexts`, an OpenAI-compatible chat endpoint, or
   your own body template and field paths.
4. Test the connection, then start a run.

Not reachable from the internet? Download the questions, run them on your side and upload the
answers as a file, or use the executable / a self-hosted install.

## The report

| Metric | Meaning |
|---|---|
| **Graph score** | Mean Pass Rate across categories, weighted by domain settings, 0–100 |
| **Pass Rate** | Share of cases with all required facts and no forbidden ones, with a 95% Wilson interval |
| **Fact Recall** | Share of required facts found in the answer |
| **Context Recall** | Share of the needed documents among the contexts your RAG returned |
| **Path Coverage** | Share of gold graph-path nodes visible in the answer or contexts |

Plus breakdowns by 16 capabilities and by reasoning depth, a failure profile with
recommendations, a per-case view with the reasoning subgraph, run comparison, export
(JSON / CSV / Markdown) and a public link. The main score is deterministic. Each question can be
asked up to five times to measure **stability**, and an optional **LLM judge** re-checks failed
answers for paraphrases without changing the strict score.

## Domain packs and languages

Every built-in pack exists in English and in Russian: `core_en`, `industrial_en`, `legal_en`,
`healthcare_en`, `finance_en` mirror `core`, `industrial`, `legal`, `healthcare`, `finance` case for case. A pack is a single
YAML file — see [packs/template.yaml](packs/template.yaml) — and can be uploaded through the UI.

The interface is available in Russian and English (RU / EN switcher in the header). The REST API
answers in English when the request carries `Accept-Language: en` (error messages and the Markdown
export); without the header it answers in Russian.

Projects can be shared with a **team**: admins manage membership, editors start runs and change
settings, viewers only read reports.

## A pack from your own documents

“Domain packs” → “Build a pack from your own documents”. Upload PDF, DOCX or text: the service
splits it into passages, extracts entities and relations, builds the graph and writes the case
generators itself — 12 of the 16 categories, from chains and hierarchies to false links, centrality,
abstention and injection). You can review and edit the pack before saving. Gold answers are still computed from the
graph. Extraction runs with Claude (the service's `ANTHROPIC_API_KEY` or the user's own key),
with OpenAI via the Responses API, with a local OpenAI-compatible model (Ollama, vLLM), or with a no-model rule baseline.

## Production

`deploy/docker-compose.prod.yml` runs the service behind Caddy with automatic HTTPS and strict
start-up checks. The runbook — backups, upgrades, metrics, admin commands, abuse controls — is in
[docs/05-production.md](docs/05-production.md) (in Russian).

## Embedding and CI

```html
<script src="https://HOST/embed.js" data-widget="report" data-token="SHARE_TOKEN" data-lang="en"></script>
<script src="https://HOST/embed.js" data-widget="check" data-pack="core_en" data-lang="en"></script>
```

```bash
AIEVAL_KEY=ak_... python tools/aieval_ci.py --url $HOST --project $PROJECT --target $TARGET --min-score 70
```

A ready-made GitHub Action is included: `uses: crruton/ai_eval@main` with `url`, `api-key`,
`project`, `target`, `min-score`, `repeats`.

API reference: `/v1/docs`. Tests: `pip install -r requirements-dev.txt && pytest`.
