# Maine News Ecosystem Map

An evidence-backed map of how information is produced, distributed, and consumed across Maine.

The project catalogs traditional newsrooms alongside the informal channels many Maine towns actually rely on - town-manager mailing lists, Substack newsletters, tribal media, and the Facebook group that functions as a town's real information hub.
The purpose is to show where information is abundant and where it is scarce, so municipalities, newsrooms, funders, researchers, and community organizations can act on something better than anecdote.

Full scope, audiences, and the six data layers are in `Ecosystem mapping document.docx.pdf`.

## Current state

**Layer A (Local Producers of News) collection agent is implemented.**
Layers B through F, the deterministic Census/FCC ETL, the read API, and the ArcGIS publish step are not yet built.

| Area | State |
| --- | --- |
| Collection agent (discover, dedupe, enrich, human review) | Working, never run against the live API |
| Municipal geography (529 subdivisions, name to GEOID) | Working |
| Read-side query layer | Working, no data to answer from yet |
| render_map contract | Defined and tested |
| ArcGIS Online REST client (geocoding, feature queries) | Wired, needs a credential to test against |
| Cost accounting and per-run spend ceiling | Working |
| Persistence | JSONL file store; PostGIS schema drafted but parked |
| News desert map | Working, provisional until the window holds 90 days; definition in `docs/question-desert-score-methodology.md` § 6 |
| Resilience scores | Not started |
| Frontend interactive map | Not started. Stack chosen: React, TypeScript, Vite |
| Layers B-F, ETL connectors, publish step | Not started |

The registry is currently empty.
The collection agent works but has not been run against the live API, so there are no outlets to answer questions about, score, or map.
That is the next gate, and it needs a small API budget.

## Architecture

```
                    ┌─────────────────────────────────────────┐
                    │  LangGraph collection graph             │
  scope ──────────► │                                         │
  "Washington       │  plan → discover → dedupe               │
   County, Maine"   │            ▲          │ fan out         │
                    │            │          ▼                 │
                    │            │      enrich_one (parallel) │
                    │            │          │                 │
                    │            └── sweep_gate               │
                    │                       │                 │
                    │              review (interrupt) ────────┼──► human
                    │                       │                 │
                    │                   finalize              │
                    └───────┬───────────────────────┬─────────┘
                            │                       │
              Claude Opus 5 │                       │ ArcGIS Online
              + web search  │                       │ REST API
              + web fetch   │                       │ (geocode, query)
                            ▼                       ▼
                     Anthropic API            ArcGIS Online
```

Four decisions shape everything else.

**Municipality is the join key.**
Every layer resolves to a 10-digit Census county-subdivision GEOID - roughly 490 Maine towns, cities, plantations, and unorganized territories.
Source data is loaded at its native resolution and apportioned through crosswalk tables, never by a lossy centroid-in-polygon guess.
Counties are too coarse to show a news desert; census tracts do not align with the selectboards and school boards the project is actually about.

**The agent never writes to the registry.**
Discovery stages candidates and stops at a human review step.
This is the step most prone to confident errors - defunct papers whose sites are still up, aggregators misread as newsrooms, one outlet found under four names - and a bad row propagates into every map built on top of it.

**Nothing an LLM asserts is trusted silently.**
Every extracted field carries evidence: a source URL, a verbatim excerpt, a confidence score, and the model that produced it.
That excerpt is what gets shown to a newsroom that disputes what the map says about them.

**Esri's services are consumed, not rebuilt.**
The agent geocodes and queries hosted layers through the ArcGIS REST API rather than us maintaining a geocoder and a spatial query API.

The tool names given to the model - `query_data`, `describe_layer`, `find_address_candidates`, `search_portal_content` - are those of the ArcGIS Enterprise MCP catalog this project first targeted.
They were kept when the project moved to ArcGIS Online, which publishes no equivalent MCP catalog over an organisation's own items.
The abstraction boundary here is the tool name set, not the client class, so swapping the backend left the prompts, the per-node allowlists, and every graph node untouched.

## Stack

| Concern | Choice | Why |
| --- | --- | --- |
| Orchestration | LangGraph (library mode) | Durable `interrupt()` makes human review a resumable step, not a blocking prompt |
| Model | Claude Opus 5, adaptive thinking | Set via `MNEM_LLM_MODEL`; effort via `MNEM_LLM_EFFORT` |
| Search / fetch | Anthropic server-side tools | Run on Anthropic's infrastructure; nothing for us to execute |
| Geospatial | ArcGIS Online REST API | Institutional org, already licensed |
| Publishing target | ArcGIS Online hosted feature layers | Not yet implemented |
| Store | PostGIS (source of truth), JSONL for now | See "Persistence" below |

## Setup

Requires Python 3.12 or newer.
The floor is 3.12 because numpy's type stubs use 3.12+ syntax.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt   # or requirements.txt for runtime only

cp .env.example .env
$EDITOR .env                                     # set ANTHROPIC_API_KEY at minimum

.venv/bin/python main.py doctor                  # reports what is and is not usable
```

`doctor` exits non-zero on blocking problems and prints warnings for degraded capabilities, so it is safe to run in CI.

### Dependency files

Three, deliberately.

- `requirements.txt` - runtime.
- `requirements-dev.txt` - tests, lint, types.
- `requirements-publish.txt` - the `arcgis` package, kept separate. It is very large and pins GDAL-adjacent libraries that can conflict with the geopandas and pyogrio versions used for ETL. Install it into a second virtualenv; the publish step shares no in-process state with the agent, so a separate interpreter costs nothing.

### Configuration

Every setting is read in one place, `src/utils/config.py`, and no other module touches `os.environ`.
See `.env.example` for the full annotated list.

The ones that matter most:

| Variable | Default | Notes |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | - | Required. `langchain-anthropic` reads the environment and does **not** fall back to an `ant auth login` profile the way the raw SDK does |
| `MNEM_RUN_COST_CEILING_USD` | `5.00` | Hard per-run ceiling. The graph aborts and still persists partial results |
| `MNEM_CONTACT_EMAIL` | - | Sent as `User-Agent` when fetching third-party sites. Set it before any real sweep; local newsrooms are small operations and anonymous crawling of their sites is not acceptable |
| `MNEM_ARCGIS_API_KEY` | - | Either this **or** the client id/secret pair. Both work unattended; an interactive OAuth sign-in does not |
| `MNEM_ARCGIS_CLIENT_ID` / `_SECRET` | - | App credentials, for organisations that do not issue API keys |
| `MNEM_ARCGIS_FEATURE_SERVICES` | `{}` | JSON map of layer key to service URL. The model passes a key from this map and never a URL of its own, so an unknown key fails loudly instead of reaching an unrelated service |

Sweeps run without ArcGIS configured.
Addresses are simply left ungeocoded and the run reports the capability it went without, rather than crashing partway through a sweep that has already spent budget.
Geocoding and layer queries degrade independently, so an organisation with a credential but no configured layers still geocodes.

## Usage

```bash
# Ingest municipal boundaries. Do this first; nothing is mappable without it.
.venv/bin/python main.py geo fetch
.venv/bin/python main.py geo resolve "Machias" "Rangeley plantation"

# Run a sweep. Stops for review; nothing is promoted automatically.
.venv/bin/python main.py discover "Washington County, Maine"
.venv/bin/python main.py discover "tribal media across Maine" --target 8 --sweeps 1

# Review staged candidates
.venv/bin/python main.py pending                 # list, no prompts
.venv/bin/python main.py review --reviewer "your name"

# What has this cost so far
.venv/bin/python main.py runs
```

`scope` is free text and goes into the prompt verbatim, so it can be a county, a theme, or an explicit town list.

### Reading outlets from ArcGIS instead

The read side has two implementations of one four-method protocol, so the fetches, the query agent, and the API are identical either way.

```bash
.venv/bin/python main.py arcgis inspect        # what is actually in the layers
```

That reports each configured layer's fields, types, row count, and a sample row.
It asks the layers to describe themselves rather than assuming a schema, which is what turns "we do not know what is in there" into the field map.

Then set `MNEM_ARCGIS_FIELD_MAP` to map those column names onto ours, and `MNEM_READ_SOURCE=arcgis`.

Two things a read of someone else's layer cannot know, and does not pretend to.
Rows were not staged through our human review step, so they are attributed to the source layer rather than to a reviewer.
And there are no collection runs behind them, so what the layer covers must be declared in `MNEM_ARCGIS_COVERAGE_SCOPE`; left unset, every answer reports coverage as unknown rather than inferring a scope from which rows happen to exist.

### The map interface

Two processes, in two terminals.

```bash
.venv/bin/python main.py serve            # read API on :8000

cd frontend && npm install && npm run dev  # interface on :5173
```

Chat on the left, a persistent map on the right that redraws with each answer.
Every answer that has something to draw keeps its own map spec, so a message can be restored from the transcript without re-asking - questions are billable and scrolling back must not be.

Geometry crosses the wire once. The browser loads all 529 boundaries on first paint and each subsequent answer sends only GEOID-to-value pairs, so a message costs a few kilobytes rather than 400.
Answers are rendered by swapping the layer's renderer rather than reloading its features, which is why switching between them is instant and the view's zoom and centre survive.

### The news map

The interface opens on a second mode, **News map**: every story Media Cloud indexed from Maine outlets over a rolling window of up to 90 days (`MNEM_NEWS_WINDOW_DAYS`), geotagged by Claude. Each update adds the newest days and, once the window is full, drops the oldest.

```bash
.venv/bin/python main.py news update             # the daily cycle: run + geotag + snapshot
.venv/bin/python main.py news run                 # ingest the newest days, fetch article text, dedup (free)
.venv/bin/python main.py news geotag --sample 20  # tag a few directly; check quality and cost
.venv/bin/python main.py news geotag              # tag the rest in one Message Batch (half price)
.venv/bin/python main.py news topics              # topics for stories geotagged before topics existed
.venv/bin/python main.py news status              # counts, and what needs a human look
.venv/bin/python main.py news export              # stories, places and copies as CSV (no article text)
```

- **Ingest** pulls the "Maine, United States - State & Local" collection for the window, skipping the New Hampshire papers Media Cloud files there.
- **Text**: Media Cloud withholds article text from ordinary keys, so each URL is fetched and extracted with trafilatura - robots.txt honoured, one request per domain at a time. Paywalled or blocked pages are recorded as such and geotagged from the headline, and the interface labels them. Once Media Cloud grants text access, set `MNEM_MEDIACLOUD_TEXT_ACCESS=true` and ingest stores its text instead.
- **Dedup** merges copies of one story (same URL, same or near-identical headline, near-identical body), keeping every outlet that ran it.
- **Geotag** asks Claude (`MNEM_NEWS_GEOTAG_MODEL`, default Sonnet 5.5; the Ask tab reasons with `MNEM_LLM_MODEL`, Opus 5.5) which Maine places each story is about, as primary subject or passing mention, with a quote as evidence. The gazetteer checks every name against the Census subdivisions, county included; anything it rejects is kept for review, never mapped. A pre-run estimate is checked against `MNEM_NEWS_GEOTAG_COST_CEILING_USD`.
- **Topics** come from the same call: one main topic per story and up to three secondary ones, from ten local information needs (public safety, health, schools, transportation, jobs and housing, environment, community services and events, local government and elections, sports and recreation, community life) plus "other". The list and its wording live in `src/prompts/topic_prompts.py`. Stories geotagged before topics existed get them from `news topics`, which uses the same model, effort and story text; both commands share one spend ledger and one cap.

Three views: **Written about** counts each distinct story once at the places it is about; **Published from** counts each outlet's copy at the outlet's home town (`src/news/outlets.py`, where unverified home towns are flagged); **Deserts** puts every place in a category by how much of its coverage is about its local government or schools (`src/news/deserts.py`; the rule is § 6 of `docs/question-desert-score-methodology.md`). Click a place for the stories behind its count. `?tab=map&view=deserts` links straight to the desert map, whose headline population comes from `python main.py geo population`.
Counts describe Media Cloud's index, not every newsroom in Maine - the banner says so.

The **Ask** tab answers plain-language questions from the same stories: what the news was in a town, which towns had the most or no stories (for a topic or a county), what an outlet covers. Those answers draw their counts on the map and carry the window's caveat; questions about who an outlet is still go to the reviewed registry, and older news to a live Media Cloud search. The four news tools are in `src/query/news_fetches.py`.

The **Network** tab filters the outlet-to-place graph, the flow view and the table by topic, and adds a **Topics** view: an outlet-by-topic matrix showing what each newsroom covered, as counts or as each outlet's share of its own stories. Every count uses a story's main topic only, so a story is never counted twice; secondary topics appear on each story.

### Updating every day

`scripts/daily-update.sh` runs `news update --yes` and pushes the refreshed snapshot to `main`, so Render redeploys with the new days. It commits from its own worktree of `origin/main` (`.publish/`), so the branch checked out here and anything staged never reach production. A failed run, or tagging paused at the cap, posts a macOS notification. `scripts/com.mainenewsmap.daily-update.plist` schedules it for 12:00 with launchd. Only new stories are fetched and tagged: about 265 a day, roughly $1. Each run fetches only complete days it has not fetched before, up to yesterday, so a run on Oct 9 adds Oct 8 whatever time it runs, and a missed run is made up by the next. Stories Media Cloud indexes more than a day late (about 1% in testing) are not picked up. Tagging stops before `MNEM_NEWS_GEOTAG_COST_CEILING_USD`, which is a cap per calendar month.

### Deploying

One Render web service hosts the whole site: the Docker image builds the interface and serves it from the same FastAPI app as the data, so there is one URL and no CORS to configure. Data comes from `deploy/snapshot/`, a copy of the news database with every article body removed.

```bash
.venv/bin/python main.py news snapshot   # after each week's geotag run
git push origin main                     # Render rebuilds automatically
```

To create the service: Render dashboard → New → Blueprint → this repository (`render.yaml`), then enter `ANTHROPIC_API_KEY` (for the Ask tab) and optionally `MNEM_MEDIACLOUD_API_KEY`. It runs on the Starter plan, which stays awake; the free plan slept after 15 idle minutes and took up to a minute to wake.

The basemap is OpenStreetMap, which needs no credential.
Switching to an Esri basemap is one line once an API key exists.

`--auto-approve` exists for dry runs only.
Candidates promoted that way are recorded as machine-approved so they stay distinguishable from human-reviewed rows.

## Layout

Follows the project's standard AI-agent structure, with four additions noted below.

```
src/
  agent/        collection graph
    agent.py        EcosystemAgent - the public facade
    graph.py        StateGraph wiring
    nodes.py        node implementations and routing
    executor.py     tool loop + structured extraction
    state.py        graph state channels
    schemas.py      structured-output contracts
    repository.py   persistence boundary (protocol + in-memory/JSONL)
    memory.py       cross-sweep dedupe
  tools/          agent tools
    search.py         Anthropic server-side web search / fetch
    arcgis_online.py  ArcGIS Online REST client
  geo/            municipal geography - the join key everything resolves to
    tiger.py        Census TIGERweb fetch, deterministic
    gazetteer.py    town name -> GEOID, refuses to guess when ambiguous
    store.py        on-disk boundary cache with a provenance manifest
  models/         LLM clients (not ORM models)
    llm_client.py   client construction + cost accounting
    embeddings.py   deliberately unimplemented; see the module docstring
  prompts/
    system_prompts.py   stable, cacheable instructions
    agent_prompts.py    per-run task messages
  api/            HTTP layer over the query agent - routes only, no domain logic
  utils/          config, logging
  db/             PARKED - drafted PostGIS schema, not wired up
  vocab.py        controlled vocabularies, single source of truth
frontend/         React + TypeScript + Vite, ArcGIS Maps SDK
  src/map/          stateColouring.ts is the three-state rule, unit tested
  src/chat/         conversation, each answer keeping its own map spec
tests/
data/             collection_state.jsonl lives here
logs/             mnem.log - JSON audit trail, one line per event
main.py           CLI entry point
```

Additions to the standard structure, and why:

- `src/db/` - `src/models/` is taken by LLM clients per the convention, so ORM tables need their own home.
- `src/vocab.py` - the controlled vocabularies are domain, not storage. Keeping them framework-free lets the agent, API, and MCP server share one definition without importing SQLAlchemy.
- `src/sources/` and `src/publish/` - not yet created; deterministic ETL connectors and the ArcGIS publish step will land there.

## Persistence

The PostGIS schema in `src/db/models.py` is a **draft and is not wired up**.
The project targets an existing PostGIS deployment whose real schema has not been reconciled with it yet.

Until then the agent reaches storage through `src.agent.repository.Repository`, a nine-method protocol covering dedupe keys, run bookkeeping, staged candidates, and review decisions.
Two implementations ship: `InMemoryRepository` for tests and `JsonlRepository` for local runs.

The JSONL store is append-only and replayed on load.
Append-only rather than rewrite-in-place because it doubles as an audit trail of what the agent proposed and what a human decided, which is worth having while the schema is still moving.
A truncated final line from a hard kill is skipped rather than treated as fatal.

Adding a `PostgresRepository` implementing the same protocol requires no changes to the graph, the CLI, or the tests.

## Prompt caching

Two conventions in the code exist only to protect cache hits across a sweep, and both are easy to break by accident.

Requests render as `tools` → `system` → `messages`, so anything earlier in that order invalidates everything after it.

1. `src/prompts/system_prompts.py` holds only stable text. Run-specific content - town lists, scope, retrieved pages - goes in `agent_prompts.py`.
2. Tool definitions are built deterministically and sorted by name in `ToolBundle.all_tools`. A tool list that varies between calls silently destroys the cache prefix.

There is a test pinning both.

## Development

```bash
.venv/bin/python -m pytest        # 151 tests, no network, no API cost
.venv/bin/ruff check .
.venv/bin/ruff format .
.venv/bin/mypy src main.py
```

`scripts/audit_network_counts.sh` checks every count the Network tab shows against the database, for a fixed set of filter scenarios (one outlet, one topic, one county, mentions, a link minimum…): each place and outlet, the stories in view, the Topics matrix, the counts beside the filters, and the drawer's story lists. It needs the API running on :8765. Every number in the tab counts distinct stories in view, never a sum over links, so a story three outlets ran, or one about two towns, counts once.

The suite runs entirely offline.
Node functions that would call the API are exercised through their routing logic and injected fakes.
`conftest.py` sets a dummy key and blanks the ArcGIS variables before any `src` import, since `Settings` is built at import time.

Two markers are registered for tests that need more: `db` for a live PostGIS instance and `llm` for a real billable API call.
Nothing currently uses either.

## Known gaps

Worth being explicit about, since several are load-bearing for later layers.

- **Coverage claims are not yet joined to GEOIDs.** `src/geo` resolves town names to GEOIDs and the boundary set is ingested, but `CoverageClaim.municipality_geoid` is still populated nowhere. Wiring the gazetteer into enrichment is a small change, gated only on there being collected data to wire it for.
- **Four Maine town names are irreducibly ambiguous.** Rangeley, Lincoln, Unity, and Penobscot Indian Island each name two subdivisions. Rangeley town and Rangeley plantation are both in Franklin County, so a county qualifier cannot separate them. The gazetteer returns `ambiguous` rather than guessing, and callers have to handle it.
- **Fuzzy dedupe is conservative.** It matches on registrable domain and normalized name only. "The Ellsworth American" and "Ellsworth American Inc." collide correctly; a rebranded outlet will not. False merges are much more costly than duplicates a reviewer rejects, so this errs toward letting duplicates through to review.
- **Cost figures are estimates.** The pricing table in `llm_client.py` is a static snapshot; the Anthropic Console is authoritative. Unknown model ids are billed at the most expensive tier, so an unrecognized model stops a run early rather than overspending.
- **`status` needs the Postgres checkpointer to be useful.** The default in-memory checkpointer does not survive the process, so cross-process inspection of a paused run requires wiring `postgres_checkpointer()` in `src/agent/graph.py`.
- **Political orientation is in the vocabulary but not collected.** The brief lists it as a Layer A field. It is the most contestable field in the schema and needs a documented methodology before an agent populates it.
