# pyrox-client architecture

Pyrox serves HYROX race results through a Python package and a hosted REST/MCP
reporting service. This page covers component ownership, data flow, and the
contracts that changes must preserve. When sources disagree, trust code and
tests first, then [`docs/`](../docs/), then this page.

## Data flow

```mermaid
flowchart LR
    PRODUCER["hyrox_analysis<br/>scrape and build"]
    CANDIDATE["S3 latest.json<br/>candidate pointer"]
    REFRESH["Refresh Data workflow<br/>validate and promote"]
    PRODUCTION["S3 deploy-current.json<br/>production pointer"]
    CDN["CloudFront<br/>manifest, Parquet, DuckDB"]
    CLIENT["PyroxClient<br/>download and cache Parquet"]

    subgraph fly ["Fly.io reporting service"]
        FETCH["fetch_db<br/>verify artifact on boot"]
        QUERY["ReportingQueries<br/>via ReportingClient and DuckDB"]
        REST["FastAPI<br/>/api/*"]
        MCP["MCP tools<br/>/mcp/"]
        FETCH --> QUERY
        QUERY --> REST
        REST -->|"in-process HTTP"| MCP
    end

    PRODUCER --> CANDIDATE
    PRODUCER --> CDN
    CANDIDATE --> REFRESH
    REFRESH --> PRODUCTION
    PRODUCTION --> CDN
    CDN --> CLIENT
    CDN --> FETCH
```

`hyrox_analysis` scrapes the data, builds the database, and owns `latest.json`.
This repository owns `deploy-current.json`, the only pointer the live service
reads. The Python client's Parquet path does not depend on the hosted service.

## Where to change things

| Area | Code | Keep in sync |
|---|---|---|
| CDN downloads, manifest, cache, public column names | [`core.py`](../src/pyrox/core.py) | Client tests and user docs |
| DuckDB connection, metric aliases | [`reporting.py`](../src/pyrox/reporting.py) | Reporting tests |
| Cohorts, rankings, reports, and other analytics | [`reporting_queries.py`](../pyrox_api_service/reporting_queries.py) | API and MCP tests |
| REST routes, validation, error mapping | [`app.py`](../pyrox_api_service/app.py) | MCP tools, API tests |
| MCP tool behaviour and input schemas | [`mcp_tools.py`](../pyrox_api_service/mcp_tools.py), registered in [`mcp_app.py`](../pyrox_api_service/mcp_app.py) | [MCP guide](../docs/mcp.md), [adding a tool](../docs/maintainers/adding-mcp-tools.md) |
| Boot, deployment, data promotion | [`fetch_db.py`](../pyrox_api_service/fetch_db.py), [`fly.toml`](../fly.toml), [`refresh-data.yml`](../.github/workflows/refresh-data.yml) | [Reporting service guide](../docs/maintainers/reporting-service.md) |

## Contracts to preserve

**Python client**

- A race edition is `(season, location, year)`. `list_races()` keeps that grain.
  `get_race()` without `year` deliberately combines every matching edition.
- Public columns such as `skiErg_time` / `skiErg_place` are not the reporting
  database's names, which use `*_time_min`.

**Reporting service**

- `reporting_queries.py` is the only home for analytics. REST routes and MCP
  tools validate and reshape; they never repeat a calculation. MCP tools call the
  REST routes in-process.
- `result_id` links an athlete search to race reports and deep dives. Keep it
  stable across REST and MCP.
- Metric aliases are resolved at the reporting boundary, never interpolated into SQL.
- Elite singles and Elite doubles are separate cohorts from `pro` and `pro_doubles`.
- MCP clients read valid values from the generated schema, so fixed vocabularies
  such as `Division` belong in the type hints. Locations and age groups stay
  strings because they change with the data; `list_filters` returns them.
- The public service is read-only and has no login. REST and MCP traffic share
  one rate limit, and in-process calls are not charged.

**Production data**

- Refresh Data promotes a candidate only if its schema version is supported
  (`SUPPORTED_SCHEMA_VERSION` in `fetch_db.py`). It restores the previous pointer
  if the live API does not report the new SHA-256.
- On boot the service verifies the artifact's SHA-256. If a refresh fails, it
  starts on the last artifact it verified.

Merging to `main` deploys the API when service or package code changes, and the
docs site when docs change. PyPI releases happen only from `v*` tags.
