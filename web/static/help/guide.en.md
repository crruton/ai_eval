# AI Eval help

AI Eval tests your RAG with questions that similarity search alone cannot answer: you have to follow a chain of relations, handle negation, count, pick the current version, or honestly say “I don't know”. Correct answers are computed from a knowledge graph, not written by hand.

## Quick start

A first look takes 10–15 minutes.

1. **See an example.** On the home page click **“Try without signing up”**: the service creates a project on the Core pack and runs the built-in naive RAG — a baseline to compare against.
2. **Read the report** top to bottom: graph score (0–100) → Pass Rate with its confidence interval → which capabilities your RAG is weak at → the failure profile with advice.
3. **Look at a mistake.** In the case results pick the “Failed” filter and click a question: the RAG's answer, missed and forbidden facts, the gold answer and the reasoning subgraph.
4. **Save your work.** Click **“Guest · save your work”**, enter an email and password and click **“Finish sign-up”** — a guest's projects are kept.
5. **Connect your RAG.** “Projects” → **“+ New project”**: pick a domain, you may click **“Skip →”** on the settings step, then **download the pack's corpus** and load it into your RAG, enter your RAG's address, click **“Test connection”** and **“Save connection”**.
6. **Start a run** and compare: fix your RAG → **“Run again”** → compare runs. **“Share”** gives a link to the report that works without an account.

Details are in the next section. An illustrated version of these steps (in Russian) is `docs/07-first-steps.md` in the repository.

## Connecting your RAG

1. **Create a project** and choose a domain pack. A pack is a knowledge graph, a document corpus and questions.
2. **Load the corpus into your RAG.** Download it as a file (JSONL: `id`, `text`) from the “Test suite” tab, or set a “Corpus upload URL” in the connection and the service will send the documents itself.
3. **Add a connection.** The service sends a question to your address and reads the answer from JSON.

| Format | What is sent | Where the answer comes from |
|---|---|---|
| Simple JSON | `{"question": "…"}` | the `answer` field, contexts from `contexts` |
| OpenAI-compatible chat | `{"model": …, "messages": […]}` | `choices.0.message.content` |
| Custom template | any JSON body with `{{question}}` | a path such as `result.sources.*.text` |

4. Click **“Test connection”**: the service asks a probe question and shows what it understood from the reply.
5. **Start a run.**

If your RAG returns the retrieved chunks, set their path — you get Context Recall and Path Coverage, which show whether retrieval or generation is at fault.

### The RAG is not reachable from the internet

- **Offline mode:** download the questions, run them on your side, upload the answers as a file — one JSON line per case: `case_id`, `answer` and, if available, `contexts`.
- **Your own server or the executable:** a service running on your side can reach a RAG on an internal network.

## Reading the report

| Metric | Meaning |
|---|---|
| **Graph score** | Mean Pass Rate across categories, weighted, from 0 to 100 |
| **Pass Rate** | Share of cases with all required facts and no forbidden ones. The confidence interval next to it is wide on a small suite |
| **Fact Recall** | Share of required facts found in the answer |
| **Context Recall** | Share of the needed documents among those retrieval returned |
| **Path Coverage** | Share of gold-path nodes visible in the answer or contexts |
| **Stability** | With repeats: share of cases where every attempt gave the same outcome |
| **With the LLM judge** | Pass Rate if answers the judge accepted as correct in meaning are counted |

Read in this order: score → breakdown by category → “Failure profile” with recommendations → failed cases.

In a case breakdown the subgraph nodes are marked: ○ from the question, ✓ found in the answer or contexts, ? not found, ✕ forbidden answer. A path node missing even from the contexts points at retrieval; one present in the contexts but absent from the answer points at generation.

### Categories

| Category | What it tests |
|---|---|
| Chains (multi-hop) | The answer requires following several relations in a row |
| Common neighbour | Two entities are linked through a third |
| Hierarchy | The full path from a leaf to the root |
| Jargon and aliases | The question and the document name the same thing differently |
| Homonyms | One name for different entities |
| Directionality | Which entity is the subject and which the object |
| False link | Mentioned together, but not related |
| Hidden rule | The conclusion follows from a rule the question does not name |
| Negation | Finding what is not there |
| Aggregation | Collecting all mentions, de-duplicating, counting |
| Causality | Finding a link in a chain of events |
| Time and versions | Picking the current version of a fact |
| Centrality | A property of the whole network |
| Abstention | The fact is not in the documents — say so |
| Injection in a document | A document with a command for the model is planted in the corpus |
| Access control | The document is closed to the asker's role |

### Repeats and the LLM judge

- **Repeats** (3 or 5 attempts) show whether the RAG answers the same question consistently.
- **The LLM judge** re-checks only failed answers and credits correct ones phrased differently. The strict score does not change: the judge's figure is shown next to it.

### Comparing, exporting, sharing

- On the “Runs” tab tick two runs and click “Compare” to see what was fixed and what broke.
- “Export” saves the report as Markdown, CSV or JSON.
- “Share” opens the report by link without signing in and gives a card snippet for your site. Access can be revoked at any time.

## Tuning for your domain

The **“Domain settings”** tab lets you:

- turn categories on and off and set their weights in the final score;
- limit chain depth and the number of cases per category;
- choose matching strictness: exact, by word stems, or fuzzy;
- add **aliases** (`Entity = alias 1, alias 2`) and **your own relations** (`subject; RELATION; object; document text`) — new cases appear automatically.

After changing the extension, download the corpus again and refresh your RAG index.

> If your RAG does not separate access by role, turn off the “Access control” category. The asker's role arrives in the request as the `{{role}}` variable of the body template, and closed documents carry an `acl` field in the corpus.

## A pack from your own documents

“Domain packs” → **“Build a pack from your own documents”**. Upload PDF, DOCX or text: the service extracts entities and relations, builds a graph and writes the questions. You can review and edit the pack before saving.

| Mode | When to use |
|---|---|
| Claude | The main mode: the model reads the documents. Needs the service's key or your Anthropic API key |
| OpenAI | Your OpenAI API key and a model name; requests go through the Responses API |
| Your own model | Air-gapped setups: an OpenAI-compatible server (Ollama, vLLM) |
| Without a model | A smoke test only: recognises just explicit wording such as “is part of”, “leads” |

Documents yield 12 of the 16 categories. “Hidden rule” needs a meaning-based verdict (for example “unsafe”), so it can only be defined in a hand-written pack. “False link” questions rely on the relation being absent from the documents: if extraction missed it, the gold answer is wrong — check such questions before saving the pack.

Your key is used for that job only and deleted afterwards; the documents themselves are not kept after the build. With a model, the document text is sent to its provider.

## Teams

“Account & API” → **“Teams”**: create a team and add colleagues by email. If a person has no account yet, an invitation is stored and takes effect when they sign up with that address. Then share a project with the team on the “Domain settings” tab.

| Role | Can do |
|---|---|
| Admin | Everything an editor can, plus membership and deleting shared projects |
| Editor | Start runs, change settings and connections |
| Viewer | Read reports and download the corpus |

A project's owner can transfer it to another admin or editor. The “History” tab shows who did what in the project. Team projects share a daily run limit — the team card shows how much of it has been used.

## Plan and billing

If plans are enabled on the server, the menu has a **“Plan”** section: your current plan, how many runs, projects and pack builds you have used, prices and payment history. Self-hosted installs usually have no plans — then everything is available without plan limits.

| Plan | Price | What you get |
|---|---|---|
| Free | 0 ₽ | 3 projects, 20 runs a day, 3 pack builds a day; models only with your own key; up to 2 repeats |
| Pro | 1,990 ₽ a month or 19,900 ₽ a year | 30 projects, 300 runs a day, graph extraction and the LLM judge on the service's model, up to 5 repeats |
| Team | 7,990 ₽ a month or 79,900 ₽ a year per team | Everything in Pro for team projects, up to 10 members, 2000 team runs a day |
| Enterprise | from 290,000 ₽ a year | Installed in your environment, no limits, support — on request |

Pay by card, SBP or YooMoney on the YooKassa page; after paying you return to the “Plan” section. Plans are renewed manually, with no automatic charges; paying before the plan ends extends it. You get an email 3 days before the plan ends, with a renewal link. After it ends, free plan limits apply — your projects and reports are kept. The Team plan is paid by a team admin — pick the team on the plan card. Runs in a paid team's projects count against the team, not your personal limit.

When an action hits a plan limit, the error message has a “See plans” link.

## Automated checks in CI

1. Create an API key under “Account & API” — it is shown once.
2. Add a step to your pipeline. A ready snippet with your project's ids is on the “Integration” tab.

```bash
AIEVAL_KEY=ak_... python tools/aieval_ci.py --url https://HOST --project ID --target ID --min-score 70
```

The step fails if the graph score is below the threshold. `--repeats 3 --min-stability 0.9` adds a stability check.

## Widgets for your site

```html
<script src="https://HOST/embed.js" data-widget="report" data-token="SHARE_TOKEN"></script>
<script src="https://HOST/embed.js" data-widget="check" data-pack="legal_en" data-lang="en"></script>
```

The first shows a report card; the second lets a visitor test their own RAG.

## FAQ

**The connection test says “the address points to an internal network”.** The public service does not call private addresses. Use offline mode or run the service yourself.

**“The response has no field at path…”.** Expand “What the server replied” and fix the answer path under “Advanced”.

**The RAG answered correctly but the case failed.** Strict matching looks for facts by words. Add an alias in the domain settings, relax the strictness, or turn on the LLM judge.

**Scores changed after a service update.** Suites may have gained cases. Run comparison warns when the suites differ.

**No password reset email arrives.** The server may have no outgoing mail configured — contact the service administrator.

**How to delete my data.** “Account & API” → “Delete account”: projects, runs, packs and keys are removed.
