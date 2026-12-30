"""Tests for the intent-shaped MCP tool functions.

The tools call the FastAPI app in-process (httpx ASGI transport) and shape the
result for an LLM caller. Each test seeds a temporary DuckDB and points the
service at it via PYROX_DUCKDB_PATH, mirroring tests/test_api.py.
"""

from pathlib import Path

import duckdb
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("mcp")

from pyrox_api_service import mcp_tools  # noqa: E402


def _create_db(path: Path) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(path))


def _seed_distribution(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE TABLE race_results (
            result_id VARCHAR, season INTEGER, location VARCHAR, year INTEGER,
            division VARCHAR, gender VARCHAR, age_group VARCHAR,
            total_time_min DOUBLE
        );
        """
    )
    con.executemany(
        "INSERT INTO race_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("d1", 8, "london", 2024, "open", "F", "30-34", 60.0),
            ("d2", 8, "paris", 2024, "open", "F", "30-34", 62.0),
            ("d3", 8, "london", 2024, "open", "female", "35-39", 64.0),
            ("d4", 8, "london", 2024, "open", "M", "30-34", 55.0),
        ],
    )


def test_get_distribution_tool_returns_cohort_payload(tmp_path, monkeypatch):
    """get_distribution should return the service's cohort distribution payload."""
    db_path = tmp_path / "mcp-distribution.db"
    con = _create_db(db_path)
    _seed_distribution(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_distribution(gender="female", season=8, division="open")

    assert result["cohort"]["gender"] == "female"
    assert result["cohort"]["division"] == "open"
    assert result["n"] == 3


def test_tool_returns_error_dict_instead_of_raising(tmp_path, monkeypatch):
    """A service error (e.g. unknown metric) becomes a structured error, not an exception."""
    db_path = tmp_path / "mcp-error.db"
    con = _create_db(db_path)
    _seed_distribution(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_distribution(gender="female", season=8, metric="bogus")

    assert result["status_code"] == 400
    assert "error" in result


def _seed_search(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        "CREATE TABLE athlete_index (athlete_id VARCHAR, canonical_name VARCHAR, "
        "name_lc VARCHAR, gender VARCHAR, nationality VARCHAR, race_count INTEGER);"
    )
    con.execute("CREATE TABLE athlete_results (athlete_id VARCHAR, result_id VARCHAR);")
    con.execute(
        "CREATE TABLE race_results (result_id VARCHAR, event_id VARCHAR, season INTEGER, "
        "location VARCHAR, year INTEGER, name VARCHAR, division VARCHAR, gender VARCHAR, "
        "total_time_min DOUBLE);"
    )
    con.execute(
        "INSERT INTO athlete_index VALUES ('ath_1', 'james ingham', 'james ingham', 'M', 'GB', 2);"
    )
    con.executemany(
        "INSERT INTO athlete_results VALUES (?, ?)",
        [("ath_1", "result_1"), ("ath_1", "result_2")],
    )
    con.executemany(
        "INSERT INTO race_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("result_1", "event_1", 8, "london", 2024, "James Ingham", "open", "M", 62.0),
            ("result_2", "event_2", 8, "manchester", 2024, "James Ingham", "open", "M", 64.0),
        ],
    )


def _seed_ambiguous_search(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        "CREATE TABLE athlete_index (athlete_id VARCHAR, canonical_name VARCHAR, "
        "name_lc VARCHAR, gender VARCHAR, nationality VARCHAR, race_count INTEGER);"
    )
    con.execute("CREATE TABLE athlete_results (athlete_id VARCHAR, result_id VARCHAR);")
    con.execute(
        "CREATE TABLE race_results (result_id VARCHAR, event_id VARCHAR, season INTEGER, "
        "location VARCHAR, year INTEGER, name VARCHAR, division VARCHAR, gender VARCHAR, "
        "total_time_min DOUBLE);"
    )
    con.executemany(
        "INSERT INTO athlete_index VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("ath_1", "james ingham", "james ingham", "M", "GB", 2),
            ("ath_2", "ingham james", "ingham james", "M", "US", 1),
        ],
    )
    con.executemany(
        "INSERT INTO athlete_results VALUES (?, ?)",
        [("ath_1", "result_1"), ("ath_1", "result_2"), ("ath_2", "result_3")],
    )
    con.executemany(
        "INSERT INTO race_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("result_1", "event_1", 8, "london", 2024, "James Ingham", "open", "M", 62.0),
            ("result_2", "event_2", 8, "manchester", 2024, "James Ingham", "open", "M", 64.0),
            ("result_3", "event_3", 8, "newyork", 2024, "Ingham James", "open", "M", 66.0),
        ],
    )


def test_find_athlete_caps_matches_and_reports_total(tmp_path, monkeypatch):
    """find_athlete returns the true total but only a capped page of matches."""
    db_path = tmp_path / "mcp-search.db"
    con = _create_db(db_path)
    _seed_search(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.find_athlete("James Ingham", limit=1)

    assert result["total"] == 2
    assert result["returned"] == 1
    assert len(result["matches"]) == 1


def test_find_athlete_returns_candidates_for_ambiguous_names_by_default(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-search-ambiguous.db"
    con = _create_db(db_path)
    _seed_ambiguous_search(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.find_athlete("James Ingham", limit=2)

    assert "error" not in result
    assert result["total"] == 3
    assert result["returned"] == 2
    assert len(result["matches"]) == 2


def test_find_athlete_strict_mode_keeps_ambiguity_error(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-search-strict.db"
    con = _create_db(db_path)
    _seed_ambiguous_search(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.find_athlete("James Ingham", require_unique=True)

    assert result["status_code"] == 400
    assert "Multiple athletes matched" in result["error"]


def test_find_athlete_forwards_match_nationality_and_limit(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-search-filters.db"
    con = _create_db(db_path)
    _seed_ambiguous_search(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.find_athlete(
        "James Ingham",
        match="exact",
        nationality="US",
        limit=5,
    )

    assert result["total"] == 1
    assert result["returned"] == 1
    assert result["matches"][0]["athlete_id"] == "ath_2"


def _seed_rankings(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        "CREATE TABLE race_results (result_id VARCHAR, event_name VARCHAR, event_id VARCHAR, "
        "season INTEGER, location VARCHAR, year INTEGER, division VARCHAR, gender VARCHAR, "
        "age_group VARCHAR, name VARCHAR, total_time_min DOUBLE);"
    )
    con.executemany(
        "INSERT INTO race_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("r1", "London Open", "e1", 8, "london", 2024, "open", "F", "30-34", "A", 60.0),
            ("r2", "London Open", "e1", 8, "london", 2024, "open", "F", "30-34", "B", 61.0),
            ("r3", "London Open", "e1", 8, "london", 2024, "open", "F", "30-34", "C", 62.0),
            ("r4", "Paris Open", "e2", 8, "paris", 2024, "open", "F", "30-34", "D", 63.0),
            ("r5", "Paris Open", "e2", 8, "paris", 2024, "open", "F", "30-34", "E", 64.0),
        ],
    )


def test_get_rankings_respects_limit_but_keeps_full_count(tmp_path, monkeypatch):
    """get_rankings returns the full cohort count but only `limit` rows."""
    db_path = tmp_path / "mcp-rankings.db"
    con = _create_db(db_path)
    _seed_rankings(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_rankings(season=8, division="open", gender="female", limit=2)

    assert result["count"] == 5
    assert len(result["rows"]) == 2


def _seed_missing_report_lookup(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        "CREATE TABLE race_results (result_id VARCHAR, season INTEGER, location VARCHAR, "
        "division VARCHAR, gender VARCHAR, age_group VARCHAR, total_time_min DOUBLE);"
    )
    con.execute(
        "CREATE TABLE race_rankings (result_id VARCHAR, season_rank INTEGER, "
        "season_size INTEGER, season_percentile DOUBLE, overall_rank INTEGER, "
        "overall_size INTEGER, overall_percentile DOUBLE);"
    )


def test_get_race_report_returns_404_error_dict_for_missing_result(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-report-missing.db"
    con = _create_db(db_path)
    _seed_missing_report_lookup(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_race_report("no_such_result")

    assert result["status_code"] == 404
    assert result["error"] == "result_id not found: no_such_result"


def _seed_missing_deepdive_lookup(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        "CREATE TABLE race_results (result_id VARCHAR, name VARCHAR, event_name VARCHAR, "
        "event_id VARCHAR, location VARCHAR, season INTEGER, year INTEGER, "
        "division VARCHAR, gender VARCHAR, age_group VARCHAR, total_time_min DOUBLE);"
    )


def test_get_deepdive_returns_404_error_dict_for_missing_result(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-deepdive-missing.db"
    con = _create_db(db_path)
    _seed_missing_deepdive_lookup(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_deepdive("no_such_result", season=8)

    assert result["status_code"] == 404
    assert result["error"] == "result_id not found: no_such_result"


def test_get_athlete_profile_requires_name_or_id(tmp_path, monkeypatch):
    """Calling get_athlete_profile with neither identifier returns an error, not a crash."""
    db_path = tmp_path / "mcp-profile-noargs.db"
    con = _create_db(db_path)
    con.execute("CREATE TABLE race_results (result_id VARCHAR);")
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_athlete_profile()
    assert result["status_code"] == 400


def test_list_filters_returns_distinct_cohort_values(tmp_path, monkeypatch):
    """list_filters surfaces the distinct seasons/divisions available to query."""
    db_path = tmp_path / "mcp-filters.db"
    con = _create_db(db_path)
    con.execute(
        "CREATE TABLE race_results (result_id VARCHAR, season INTEGER, location VARCHAR, "
        "year INTEGER, division VARCHAR, gender VARCHAR, age_group VARCHAR);"
    )
    con.executemany(
        "INSERT INTO race_results VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ("f1", 8, "london", 2024, "open", "F", "30-34"),
            ("f2", 7, "paris", 2023, "pro", "M", "35-39"),
        ],
    )
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.list_filters()
    assert result["seasons"] == [8, 7]
    assert set(result["divisions"]) == {"open", "pro"}


def _seed_races(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE TABLE race_results (
            result_id VARCHAR, event_name VARCHAR, event_id VARCHAR,
            season INTEGER, location VARCHAR, year INTEGER,
            division VARCHAR, gender VARCHAR, age_group VARCHAR,
            total_time_min DOUBLE
        );
        """
    )
    con.executemany(
        "INSERT INTO race_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("r1", "London Open", "e1", 8, "london", 2024, "open", "F", "30-34", 60.0),
            ("r2", "London Open", "e1", 8, "london", 2024, "open", "F", "30-34", 62.0),
            ("r3", "London Open", "e1", 8, "london", 2024, "open", "M", "30-34", 55.0),
            ("r4", "Paris Open", "e2", 8, "paris", 2024, "open", "F", "30-34", 63.0),
            ("r5", "Berlin S7", "e3", 7, "berlin", 2023, "open", "M", "35-39", 58.0),
        ],
    )


def test_list_races_returns_distinct_races_with_counts(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-races.db"
    con = _create_db(db_path)
    _seed_races(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.list_races()

    assert result["count"] == 3
    london = next(r for r in result["races"] if r["location"] == "london")
    assert london["participant_count"] == 3


def test_list_races_includes_event_start_date(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-races-dates.db"
    con = _create_db(db_path)
    _seed_races(con)
    con.execute("ALTER TABLE race_results ADD COLUMN start_date DATE;")
    con.execute("UPDATE race_results SET start_date = DATE '2024-05-03' WHERE location = 'london';")
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.list_races()

    dates = {r["location"]: r["start_date"] for r in result["races"]}
    assert dates == {"london": "2024-05-03", "paris": None, "berlin": None}


def test_list_races_start_date_is_null_without_column(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-races-no-dates.db"
    con = _create_db(db_path)
    _seed_races(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.list_races()

    assert all(r["start_date"] is None for r in result["races"])


def test_list_races_filters_by_season(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-races-season.db"
    con = _create_db(db_path)
    _seed_races(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.list_races(season=7)

    assert result["count"] == 1
    assert result["races"][0]["location"] == "berlin"


def test_list_races_filters_by_gender(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-races-gender.db"
    con = _create_db(db_path)
    _seed_races(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.list_races(gender="female")

    assert result["count"] == 2
    locations = {r["location"] for r in result["races"]}
    assert locations == {"london", "paris"}


def _seed_race_summary(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE TABLE race_results (
            result_id VARCHAR, event_name VARCHAR, event_id VARCHAR,
            season INTEGER, location VARCHAR, year INTEGER,
            division VARCHAR, gender VARCHAR, age_group VARCHAR,
            total_time_min DOUBLE,
            run_time_min DOUBLE, work_time_min DOUBLE, roxzone_time_min DOUBLE,
            run1_time_min DOUBLE, skiErg_time_min DOUBLE
        );
        """
    )
    rows = []
    for i in range(1, 21):
        rows.append((
            f"r{i}", "London Open", "e1", 8, "london", 2024,
            "open", "F", "30-34",
            50.0 + i,
            25.0 + i * 0.5, 20.0 + i * 0.3, 5.0 + i * 0.2,
            3.0 + i * 0.1, 4.0 + i * 0.1,
        ))
    con.executemany(
        "INSERT INTO race_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def test_get_race_summary_returns_segment_stats(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-summary.db"
    con = _create_db(db_path)
    _seed_race_summary(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_race_summary(season=8, location="london")

    assert result["total_count"] == 20
    assert result["filtered_count"] == 20
    assert result["percentile_threshold_min"] is None
    keys = [s["key"] for s in result["segments"]]
    assert "total_time_min" in keys
    total_seg = next(s for s in result["segments"] if s["key"] == "total_time_min")
    assert total_seg["stats"]["count"] == 20
    assert "mean" in total_seg["stats"]
    assert "median" in total_seg["stats"]
    assert "p10" in total_seg["stats"]


def test_get_race_summary_percentile_filter(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-summary-pct.db"
    con = _create_db(db_path)
    _seed_race_summary(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_race_summary(season=8, location="london", top_percentile=10)

    assert result["total_count"] == 20
    assert result["filtered_count"] < 20
    assert result["percentile_threshold_min"] is not None


def test_get_race_summary_not_found(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-summary-nf.db"
    con = _create_db(db_path)
    _seed_race_summary(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_race_summary(season=99, location="nonexistent")

    assert "error" in result
    assert result["status_code"] == 404


def _seed_cohort_segments(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE TABLE race_results (
            result_id VARCHAR, event_name VARCHAR, event_id VARCHAR,
            season INTEGER, location VARCHAR, year INTEGER,
            division VARCHAR, gender VARCHAR, age_group VARCHAR,
            total_time_min DOUBLE,
            run_time_min DOUBLE, work_time_min DOUBLE, roxzone_time_min DOUBLE,
            run1_time_min DOUBLE, run2_time_min DOUBLE,
            run3_time_min DOUBLE, run4_time_min DOUBLE,
            run5_time_min DOUBLE, run6_time_min DOUBLE,
            run7_time_min DOUBLE, run8_time_min DOUBLE,
            skiErg_time_min DOUBLE, sledPush_time_min DOUBLE,
            sledPull_time_min DOUBLE, burpeeBroadJump_time_min DOUBLE,
            rowErg_time_min DOUBLE, farmersCarry_time_min DOUBLE,
            sandbagLunges_time_min DOUBLE, wallBalls_time_min DOUBLE
        );
        """
    )
    rows = []
    for i in range(1, 21):
        run = 3.0 + i * 0.2
        station = 4.0 + i * 0.15
        rows.append((
            f"r{i}", "London Open", "e1", 7, "london", 2023,
            "open", "M", "30-34",
            (run * 8) + (station * 8),
            run * 8, station * 8, i * 0.5,
            run, run, run, run, run, run, run, run,
            station, station, station, station,
            station, station, station, station,
        ))
    con.executemany(
        "INSERT INTO race_results VALUES ("
        + ", ".join(["?"] * 29) + ")",
        rows,
    )


def test_get_cohort_segment_averages_top_n(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-cohort-top.db"
    con = _create_db(db_path)
    _seed_cohort_segments(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_cohort_segment_averages(season=7, location="london", top_n=5)

    assert result["total_count"] == 20
    assert result["slice_count"] == 5
    assert result["filters"]["slice"] == "top"
    assert result["filters"]["n"] == 5
    assert len(result["runs"]) == 8
    assert len(result["stations"]) == 8
    top_run1_mean = result["runs"][0]["stats"]["mean"]
    assert top_run1_mean < 4.5


def test_get_cohort_segment_averages_bottom_n(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-cohort-bottom.db"
    con = _create_db(db_path)
    _seed_cohort_segments(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_cohort_segment_averages(season=7, location="london", bottom_n=5)

    assert result["total_count"] == 20
    assert result["slice_count"] == 5
    assert result["filters"]["slice"] == "bottom"
    bottom_run1_mean = result["runs"][0]["stats"]["mean"]
    assert bottom_run1_mean > 6.0


def test_get_cohort_segment_averages_all(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-cohort-all.db"
    con = _create_db(db_path)
    _seed_cohort_segments(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_cohort_segment_averages(season=7, location="london")

    assert result["total_count"] == 20
    assert result["slice_count"] == 20
    assert result["filters"]["slice"] == "all"
    assert result["filters"]["n"] is None


def test_get_cohort_segment_averages_mutual_exclusion(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-cohort-exclusive.db"
    con = _create_db(db_path)
    _seed_cohort_segments(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_cohort_segment_averages(
        season=7, location="london", top_n=5, bottom_n=5,
    )

    assert "error" in result
    assert result["status_code"] == 400


def test_get_cohort_segment_averages_top_n_exceeds_total(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-cohort-overflow.db"
    con = _create_db(db_path)
    _seed_cohort_segments(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_cohort_segment_averages(season=7, location="london", top_n=100)

    assert result["total_count"] == 20
    assert result["slice_count"] == 20


def test_get_cohort_segment_averages_group_averages(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-cohort-groups.db"
    con = _create_db(db_path)
    _seed_cohort_segments(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_cohort_segment_averages(season=7, location="london", top_n=5)

    run_means = [r["stats"]["mean"] for r in result["runs"]]
    station_means = [s["stats"]["mean"] for s in result["stations"]]
    expected_avg_run = sum(run_means) / len(run_means)
    expected_avg_station = sum(station_means) / len(station_means)
    assert abs(result["group_averages"]["avg_run_time_min"] - expected_avg_run) < 0.001
    assert abs(result["group_averages"]["avg_station_time_min"] - expected_avg_station) < 0.001


def test_get_cohort_segment_averages_not_found(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp-cohort-nf.db"
    con = _create_db(db_path)
    _seed_cohort_segments(con)
    con.close()

    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(db_path))
    result = mcp_tools.get_cohort_segment_averages(season=99, location="nonexistent")

    assert "error" in result
    assert result["status_code"] == 404


def test_mcp_server_registers_expected_tools():
    """The MCP server should expose exactly the annotated intent-shaped tool set."""
    import asyncio

    from pyrox_api_service import mcp_app

    tools = asyncio.run(mcp_app.mcp_server.list_tools())
    names = {tool.name for tool in tools}
    assert names == {
        "list_filters",
        "list_races",
        "find_athlete",
        "get_distribution",
        "get_race_summary",
        "get_cohort_segment_averages",
        "get_rankings",
        "get_race_report",
        "get_deepdive",
        "get_athlete_profile",
    }
    assert all(tool.title for tool in tools)
    assert all(tool.annotations.readOnlyHint for tool in tools)
    assert all(tool.annotations.destructiveHint is False for tool in tools)


def test_mcp_tool_schemas_include_all_supported_divisions():
    """Division schemas must not hide supported relay or adaptive cohorts."""
    import asyncio

    from pyrox_api_service import mcp_app

    tools = asyncio.run(mcp_app.mcp_server.list_tools())
    expected_divisions = {"open", "pro", "doubles", "pro_doubles", "relay", "adaptive", "elite", "elite_doubles", "challenger", "challenger_doubles"}

    for tool in tools:
        division_schema = tool.inputSchema["properties"].get("division")
        if division_schema is None:
            continue
        choices = division_schema.get("enum") or division_schema["anyOf"][0]["enum"]
        assert set(choices) == expected_divisions
