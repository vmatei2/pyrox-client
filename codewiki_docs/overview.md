# pyrox-client architecture

Pyrox makes HYROX race-result data available through two surfaces: a Python
package and a REST/MCP reporting service. This page is the engineering map for humans and agents. It
describes durable boundaries and operating contracts; the source remains the
authority.

**Status (2026-12-31):** the Python client's CDN path (manifest and Parquet)
is live, and new races are collected weekly, on Tuesdays. The hosted REST API and
MCP server pick up new data at the next Refresh Data run, so they can trail the
Python client: the Fly app autostarts and sleeps when idle, and Deploy API and
Refresh Data are enabled. See the [changelog](../CHANGELOG.md) for the races added.

Use [README.md](../README.md) and [docs/](../docs/) for user-facing guides,
maintenance runbooks, and architecture decisions. When documentation and code
disagree, trust code and tests first, then `docs/`, then this overview.

## How the system operates

```mermaid
flowchart LR
    subgraph upstream ["External data pipeline"]
        SCRAPE["hyrox_analysis<br/>scrape and build"]
        CANDIDATE["S3 latest.json<br/>candidate pointer"]
        CDN["CloudFront<br/>manifest, Parquet, DuckDB"]
        SCRAPE --> CANDIDATE
        SCRAPE --> CDN
    end

    subgraph promotion ["Daily production promotion"]
        REFRESH["Refresh Data workflow<br/>validate and compare SHA"]
        PRODUCTION["S3 deploy-current.json<br/>production pointer"]
        CANDIDATE --> REFRESH
        REFRESH --> PRODUCTION
        PRODUCTION --> CDN
    end

    subgraph package ["Published Python package"]
        CLIENT["PyroxClient<br/>download and cache Parquet"]
        REPORTING["ReportingClient<br/>read DuckDB"]
    end

    subgraph fly ["Fly.io reporting service"]
        FETCH["fetch_db<br/>download and verify artifact"]
        VOLUME["Persistent volume<br/>pyrox_duckdb"]
        QUERY["ReportingQueries<br/>cohort and report logic"]
        REST["FastAPI<br/>/api/*"]
        TOOLS["MCP tools<br/>typed intent functions"]
        MCP["FastMCP<br/>/mcp/"]
        FETCH --> VOLUME
        VOLUME --> REPORTING
        REPORTING --> QUERY
        QUERY --> REST
        TOOLS -->|"in-process HTTP"| REST
        MCP --> TOOLS
    end

    CDN --> CLIENT
    CDN --> FETCH
    CLIENT --> PYUSER["Python users"]
    MCP --> AGENT["Claude, Codex,<br/>other MCP clients"]
```

The important boundary is the reporting engine. REST routes adapt HTTP inputs
to `ReportingQueries`; MCP tools call those same REST routes in-process instead
of reimplementing analytics. The Python
client's Parquet path is independent of the hosted service.

## Deliverables and ownership

| Deliverable | Primary code | Runtime and consumers |
|---|---|---|
| `pyrox-client` package | [`src/pyrox/`](../src/pyrox/) | PyPI library for notebooks and Python applications |
| Reporting API and MCP | [`pyrox_api_service/`](../pyrox_api_service/) | One FastAPI process on Fly.io, backed by DuckDB |

The repository consumes race data but does not scrape or build the production
DuckDB database. The external `hyrox_analysis` pipeline publishes immutable
artifacts and the candidate `latest.json` pointer. This repository's daily
[`Refresh Data`](../.github/workflows/refresh-data.yml) workflow validates a
changed candidate and copies that exact JSON to the consumer-owned
`deploy-current.json` pointer before refreshing Fly. On service boot,
[`fetch_db.py`](../pyrox_api_service/fetch_db.py) downloads only the production
pointer's artifact, checks its schema version and SHA-256, then atomically
installs it at `PYROX_DUCKDB_PATH`. If any of that fails, the service starts on the
last artifact it verified.

## Runtime paths

### Python client

[`PyroxClient`](../src/pyrox/core.py) reads a CDN manifest and race Parquet
files, caching them under the configured cache directory. It is the direct,
serverless access path. [`ReportingClient`](../src/pyrox/reporting.py) is an
optional DuckDB-backed helper and supplies the connection seam reused by the
hosted reporting service.

For manifest-backed client queries, a race edition is identified by
`(season, location, year)`. `list_races()` preserves that grain so repeated
locations in one season remain discoverable. A year-specific `get_race()`
returns one edition; omitting `year` intentionally concatenates every matching
edition for that season and location.

These paths have related but different schemas. Do not assume a column name
from CDN Parquet is identical to the reporting database's canonical
`*_time_min` columns. `PyroxClient.get_race()` maps raw Workout Summary times
and places onto paired public names such as `skiErg_time` / `skiErg_place` and
`run1_time` / `run1_place`.

### REST reporting

[`app.py`](../pyrox_api_service/app.py) owns FastAPI routes, query validation,
CORS, logging, rate-limit placement, and error-to-HTTP mapping. It should not
contain cohort math. [`reporting_queries.py`](../pyrox_api_service/reporting_queries.py)
owns searches, filters, race reports, distributions, rankings, profiles, and
planner/deep-dive calculations. [`database.py`](../pyrox_api_service/database.py)
resolves the concrete read-only DuckDB runtime.

The main request shape is:

`HTTP parameters → FastAPI route → ReportingQueries → ReportingClient/DuckDB → JSON`

### MCP

[`mcp_tools.py`](../pyrox_api_service/mcp_tools.py) contains plain,
intent-shaped functions. Each uses Starlette `TestClient` to enter the real
REST route in-process, so validation and reporting behavior stay shared.
[`mcp_app.py`](../pyrox_api_service/mcp_app.py) derives tool schemas from those
functions' type hints and docstrings, registers read-only annotations, and
mounts stateless streamable HTTP at `/mcp`.

Closed vocabularies must be represented in the type hints because MCP clients
discover their valid values from the generated JSON schema. The supported
`Division` values are:

`open`, `pro`, `doubles`, `pro_doubles`, `relay`, `adaptive`, `elite`, `elite_doubles`,
`challenger`, `challenger_doubles`

Age groups and locations deliberately remain strings because their valid
values change with the dataset; agents discover them with `list_filters`.

## Durable contracts and constraints

- `result_id` is the stable hand-off from athlete search to race report and
  deep-dive requests. Preserve it across REST and MCP changes.
- Python-client race discovery preserves the `(season, location, year)` grain.
  Do not collapse repeated location names across years; callers may select one
  edition with `year` or combine all matching editions by omitting it.
- Elite singles and Elite doubles are separate cohorts. Published fractional
  seconds remain available through the Python client and numeric reporting times.
- Reporting time values use canonical `*_time_min` columns. Friendly metric
  aliases are resolved at the reporting boundary rather than interpolated
  into SQL.
- `reporting_queries.py` is the single home for analytical behavior shared by
  REST and MCP. Protocol adapters validate and reshape; they do not fork the
  calculations.
- The public MCP surface is read-only, idempotent, and unauthenticated.
  External REST and MCP traffic share rate-limit storage; in-process MCP calls
  are exempt from double charging.
- The Fly machine may stop when idle. The persistent `/data` volume prevents a
  full DuckDB download on every cold start.
- `latest.json` is producer-owned candidate state; `deploy-current.json` is the
  consumer-owned live contract. The daily 08:00 UTC refresh workflow promotes
  only a changed pointer accepted by this service's schema-version guard, then
  requires the restarted or awakened API to report the promoted SHA-256 in
  `/api/health`. Otherwise it restores the previous pointer and the run fails.
- `PYROX_MCP_ALLOWED_HOSTS` enables MCP Host/Origin validation. It is
  intentionally unset for the public Fly endpoint because browser/Electron
  connectors send Origin headers and the service is already public,
  read-only, and behind Fly HTTPS.
- The service refuses a data artifact whose schema version is newer than
  [`SUPPORTED_SCHEMA_VERSION`](../pyrox_api_service/fetch_db.py). It currently
  accepts schema version 3, which adds Workout Summary place fields and Best
  Run Lap without changing `result_id` or existing reporting columns.

## Change this here

| Change | Start here | Keep in sync |
|---|---|---|
| CDN download, manifest, or cache behavior | [`src/pyrox/core.py`](../src/pyrox/core.py) | Client tests and public client docs |
| DuckDB metric aliases or low-level reports | [`src/pyrox/reporting.py`](../src/pyrox/reporting.py) | Reporting tests |
| Cohort/reporting behavior | [`reporting_queries.py`](../pyrox_api_service/reporting_queries.py) | FastAPI adapter tests and MCP tools |
| REST endpoint or validation | [`app.py`](../pyrox_api_service/app.py) | MCP wrapper, API tests |
| MCP input schema or tool behavior | [`mcp_tools.py`](../pyrox_api_service/mcp_tools.py) | registration in [`mcp_app.py`](../pyrox_api_service/mcp_app.py), schema tests, [MCP guide](../docs/mcp.md) |
| New MCP tool | [maintainer guide](../docs/maintainers/adding-mcp-tools.md) | REST route first, then tool, registration, tests, smoke script |
| Service boot or deployment | [`Dockerfile`](../Dockerfile), [`fly.toml`](../fly.toml) | [reporting runbook](../docs/maintainers/reporting-service.md) |
| Production data promotion | [`refresh-data.yml`](../.github/workflows/refresh-data.yml) | pointer parser, Fly configuration, and reporting runbook |

## Build, test, and deploy

Source the repository virtual environment before Python commands:

```bash
source .venv/bin/activate
pytest -q
ruff check .
```

Pushes to `main` run Python tests and integration checks. The
[`Deploy API`](../.github/workflows/deploy.yml) workflow deploys Fly
automatically only when backend/package code, `Dockerfile`, `fly.toml`,
`pyproject.toml`, or that workflow changes. Documentation-only commits do not trigger the API deploy. Tagged `v*` commits build and publish the
Python package to PyPI. The daily refresh workflow promotes a supported
candidate pointer after the upstream data publish, refreshes every Fly machine,
waits for the live API to serve it, and rolls back if it does not. Its manual trigger handles out-of-cycle
backfills.

## Maintaining this map

`codewiki_docs/overview.md` must remain the only file in this directory. Run
the `/codewiki` skill after architecture, ownership, stable contracts,
cross-component flows, or operating workflows change.

Do not update the overview for routine internal refactors that leave these
boundaries intact. Do not turn it into an issue tracker or symbol reference;
link to code and durable `docs/` instead. Every file-changing agent task must
finish by recording either that this map was updated or that the diff was
reviewed and did not change the map.
