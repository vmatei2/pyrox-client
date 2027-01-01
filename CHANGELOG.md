# Changelog

User-visible updates to the Python package, race data and reporting service.
Data updates do not require a Python package upgrade unless stated otherwise.

## 2027-01-01 — Five more Season 9 races

- Added five 2026 races (Season 9) to the Python client, hosted API and MCP server: Barcelona (12,901 results), Gent (10,483), Paris (17,968), Stockholm (8,522) and Vancouver (11,262).
- The hosted API and MCP server were offline from 18:54 UTC on 31 December to 08:06 UTC on 1 January. They are working again.
- If a data update fails, the hosted API and MCP server now stay online with the previous data. `/api/health` also reports which data file is live (`artifact_sha256`).

## 2026-12-30 — 2026 Helsinki results

- Added 2026 Helsinki (Season 9) to the Python client, hosted API and MCP server: 3,672 results from Friday and Saturday. No results are published for Sunday yet.

## 2026-12-30 — Challenger filters in the MCP server

- The hosted MCP tools now accept `challenger` and `challenger_doubles` as division filters.

## 2026-12-28 — 2026 London Excel results

- Added 2026 London Excel (Season 9): 25,239 results across seven day events, including the new `challenger` and `challenger_doubles` divisions.
- Verified fresh downloads through the public CDN. Python client 0.2.7 needs no upgrade; use `use_cache=False` to refresh cached race data. The hosted API and MCP server also include the race.

## 2026-11-15 — Python client, API and MCP available again

- Python client data downloads are available again, covering races up to 17 October 2026. New races aren't being added for now.
- The hosted API and MCP server are back online, with races up to 17 October 2026. New races aren't being added for now.
- The Pyrox web app has been retired.

## 2026-10-18 — Public data access discontinued

- Public data access has been discontinued for now. The Python client can no longer download race data, and the hosted API and MCP server are offline.

## 2026-10-10 — Data publication schedule

- Race results are now published nightly from Thursday to Tuesday instead of weekly. A race day usually reaches the Python client by the next morning (UK time), with heats posted late filled in a day later.
- The hosted API and MCP server now refresh their data every morning at 08:00 UTC, Friday to Wednesday, instead of weekly.

## 2026-10-02 — Hosted API update

- `/api/races` and the MCP `list_races` tool now include `start_date`: the event's first day (`YYYY-MM-DD`), or null if unknown.

## 2026-10-01 — Python client data correction

- Corrected Season 8's 2026 Guadalajara: added the missing open women, men's and women's doubles and team relay results, and removed 1,034 duplicated doubles, pro doubles and pro results. The race now has 4,933 results, matching the official results in every division.
- Doubles and pro doubles team names in this race now list each member once.
- Verified fresh downloads with Python client 0.2.7. No upgrade is required; use `use_cache=False` to refresh previously cached race data. The hosted API and MCP server will include the correction after the next reporting-data refresh.

## 2026-09-26 — Python client data update

- Added 33,214 Season 9 results across six 2026 races: Maastricht, Salt Lake City, Mumbai, Izmir, Rome (Wednesday–Friday) and Oslo (Friday). Rome and Oslo's remaining days will be added once their results are published.
- Nationality in these results is the athlete's country code. Athletes competing under the neutral HYROX flag now show their underlying country (for example `BLR`); results from earlier races may still show `HYROX` for them.
- Verified fresh downloads with Python client 0.2.7. No upgrade is required; use `use_cache=False` to refresh previously cached race data. The hosted API and MCP server will include these races after the next reporting-data refresh.

## 2026-09-14 — Python client data correction

- Corrected Season 6's 2024 Doha All Women's Race: removed unrelated results and restored 181 genuine results across open, doubles, pro doubles and relay. The separate 2024 Doha race remains unchanged.
- Corrected the split times for one doubles team in 2024 Rotterdam to match the official results; its finish time is unchanged.
- Verified fresh downloads with Python client 0.2.7. No upgrade is required; use `use_cache=False` to refresh previously cached race data.

## 2026-09-13 — Python client data update

- Restored 2025 Yokohama in Season 8: 2,254 results across all six supported non-Elite divisions, including available workout-summary places.
- Added 461 Season 8 results across eight races in the `elite` and `elite_doubles` divisions: Hamburg, Melbourne, Phoenix, EMEA London Olympia, APAC Championship Brisbane, Warsaw, Stockholm and Washington DC.
- Preserved published fractional-second times in Elite results.
- Verified both updates through the public Python client against official results. No package upgrade is required; use `use_cache=False` to bypass previously cached race data.
