"""Tests for the boot-time DuckDB artifact fetch.

The service no longer bakes the database into the image; it downloads the
artifact referenced by the consumer-owned production pointer.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import httpx
import pytest
import respx

from pyrox_api_service import fetch_db
from pyrox_api_service.fetch_db import (
    DEFAULT_POINTER_URL,
    SUPPORTED_SCHEMA_VERSION,
    ArtifactFetchError,
    ArtifactPointer,
    artifact_url,
    fetch_artifact,
    parse_pointer,
    verified_sha256,
)

POINTER_URL = "https://cdn.example.com/db/deploy-current.json"
DB_BYTES = b"duckdb artifact bytes"
OLD_BYTES = b"previous artifact"
ARTIFACT_URL = "https://cdn.example.com/db/pyrox_duckdb_20260709T123000Z.duckdb"


def _pointer_payload(**overrides) -> dict:
    payload = {
        "bucket": "hyrox-results",
        "key": "db/pyrox_duckdb_20260709T123000Z.duckdb",
        "sha256": hashlib.sha256(DB_BYTES).hexdigest(),
        "size_bytes": len(DB_BYTES),
        "schema_version": SUPPORTED_SCHEMA_VERSION,
        "built_at": "2026-07-09T12:30:00+00:00",
        "source_s3_uri": "s3://hyrox-results/processed/parquet/*",
        "published_at": "2026-07-09T13:00:00+00:00",
    }
    payload.update(overrides)
    return payload


def test_parse_pointer_happy_path():
    pointer = parse_pointer(_pointer_payload())

    assert pointer == ArtifactPointer(
        key="db/pyrox_duckdb_20260709T123000Z.duckdb",
        sha256=hashlib.sha256(DB_BYTES).hexdigest(),
        size_bytes=len(DB_BYTES),
        schema_version=SUPPORTED_SCHEMA_VERSION,
        built_at="2026-07-09T12:30:00+00:00",
    )


def test_default_pointer_uses_consumer_owned_production_pointer():
    assert DEFAULT_POINTER_URL.endswith("/db/deploy-current.json")


def test_parse_pointer_accepts_current_schema_v3():
    pointer = parse_pointer(_pointer_payload(schema_version=3))

    assert SUPPORTED_SCHEMA_VERSION == 3
    assert pointer.schema_version == 3


@pytest.mark.parametrize("missing", ["key", "sha256", "size_bytes", "schema_version"])
def test_parse_pointer_rejects_missing_fields(missing: str):
    payload = _pointer_payload()
    del payload[missing]

    with pytest.raises(ArtifactFetchError, match=missing):
        parse_pointer(payload)


def test_parse_pointer_rejects_newer_schema():
    payload = _pointer_payload(schema_version=SUPPORTED_SCHEMA_VERSION + 1)

    with pytest.raises(ArtifactFetchError, match="schema_version"):
        parse_pointer(payload)


def test_artifact_url_joins_key_to_pointer_origin():
    assert (
        artifact_url(POINTER_URL, "db/pyrox_duckdb_20260709T123000Z.duckdb")
        == "https://cdn.example.com/db/pyrox_duckdb_20260709T123000Z.duckdb"
    )


@respx.mock
def test_fetch_artifact_downloads_and_verifies(tmp_path: Path):
    target = tmp_path / "pyrox_duckdb"
    respx.get(POINTER_URL).respond(200, json=_pointer_payload())
    respx.get("https://cdn.example.com/db/pyrox_duckdb_20260709T123000Z.duckdb").respond(
        200, content=DB_BYTES
    )

    pointer = fetch_artifact(POINTER_URL, target)

    assert target.read_bytes() == DB_BYTES
    assert pointer.sha256 == hashlib.sha256(DB_BYTES).hexdigest()


@respx.mock
def test_fetch_artifact_rejects_checksum_mismatch(tmp_path: Path):
    target = tmp_path / "pyrox_duckdb"
    respx.get(POINTER_URL).respond(200, json=_pointer_payload(sha256="0" * 64))
    respx.get("https://cdn.example.com/db/pyrox_duckdb_20260709T123000Z.duckdb").respond(
        200, content=DB_BYTES
    )

    with pytest.raises(ArtifactFetchError, match="sha256"):
        fetch_artifact(POINTER_URL, target)

    assert not target.exists(), "corrupt download must not be swapped into place"


@respx.mock
def test_fetch_artifact_skips_download_when_current(tmp_path: Path):
    target = tmp_path / "pyrox_duckdb"
    target.write_bytes(DB_BYTES)
    respx.get(POINTER_URL).respond(200, json=_pointer_payload())
    artifact_route = respx.get(
        "https://cdn.example.com/db/pyrox_duckdb_20260709T123000Z.duckdb"
    ).respond(200, content=DB_BYTES)

    pointer = fetch_artifact(POINTER_URL, target)

    assert not artifact_route.called
    assert pointer.key == "db/pyrox_duckdb_20260709T123000Z.duckdb"


@respx.mock
def test_fetch_artifact_reuses_verified_stamp_without_rehashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    target = tmp_path / "pyrox_duckdb"
    target.write_bytes(DB_BYTES)
    respx.get(POINTER_URL).respond(200, json=_pointer_payload())
    artifact_route = respx.get(
        "https://cdn.example.com/db/pyrox_duckdb_20260709T123000Z.duckdb"
    ).respond(200, content=DB_BYTES)
    fetch_artifact(POINTER_URL, target)  # first boot hashes once and stamps

    def _no_hash(path: Path) -> str:
        raise AssertionError("verified artifact should not be re-hashed")

    monkeypatch.setattr("pyrox_api_service.fetch_db.sha256_file", _no_hash)
    pointer = fetch_artifact(POINTER_URL, target)

    assert not artifact_route.called
    assert pointer.key == "db/pyrox_duckdb_20260709T123000Z.duckdb"


@respx.mock
def test_fetch_artifact_ignores_stamp_when_file_changed(tmp_path: Path):
    target = tmp_path / "pyrox_duckdb"
    target.write_bytes(DB_BYTES)
    respx.get(POINTER_URL).respond(200, json=_pointer_payload())
    artifact_route = respx.get(
        "https://cdn.example.com/db/pyrox_duckdb_20260709T123000Z.duckdb"
    ).respond(200, content=DB_BYTES)
    fetch_artifact(POINTER_URL, target)

    target.write_bytes(b"tampered artifact bytes")  # same stamp, different file
    fetch_artifact(POINTER_URL, target)

    assert artifact_route.called
    assert target.read_bytes() == DB_BYTES


@respx.mock
def test_fetch_artifact_surfaces_pointer_http_errors(tmp_path: Path):
    respx.get(POINTER_URL).respond(503)

    with pytest.raises(httpx.HTTPStatusError):
        fetch_artifact(POINTER_URL, tmp_path / "pyrox_duckdb")


def _install_previous(target: Path) -> str:
    """Put a verified older artifact in place, as a past successful boot leaves it."""
    target.write_bytes(OLD_BYTES)
    sha256 = hashlib.sha256(OLD_BYTES).hexdigest()
    fetch_db._write_stamp(target, parse_pointer(_pointer_payload(sha256=sha256)))
    return sha256


def _run_main(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYROX_DB_POINTER_URL", POINTER_URL)
    monkeypatch.setenv("PYROX_DUCKDB_PATH", str(target))
    fetch_db.main()


def _set_free_space(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    usage = shutil.disk_usage("/")._replace(free=free)
    monkeypatch.setattr("pyrox_api_service.fetch_db.shutil.disk_usage", lambda _: usage)


@respx.mock
def test_full_disk_is_detected_before_downloading(tmp_path: Path, monkeypatch):
    """The 2026-12-31 outage: the volume could not hold the old and new databases."""
    target = tmp_path / "pyrox_duckdb"
    previous_sha = _install_previous(target)
    respx.get(POINTER_URL).respond(200, json=_pointer_payload())
    artifact_route = respx.get(ARTIFACT_URL).respond(200, content=DB_BYTES)
    _set_free_space(monkeypatch, len(DB_BYTES))

    with pytest.raises(ArtifactFetchError, match="not enough disk space"):
        fetch_artifact(POINTER_URL, target)
    _run_main(target, monkeypatch)  # starts on the previous artifact

    assert not artifact_route.called
    assert target.read_bytes() == OLD_BYTES
    assert verified_sha256(target) == previous_sha


@respx.mock
@pytest.mark.parametrize(
    ("pointer", "artifact"),
    [
        (httpx.Response(503), httpx.Response(200, content=DB_BYTES)),
        (httpx.Response(200, json=_pointer_payload()), httpx.Response(404)),
        (httpx.Response(200, json=_pointer_payload()), httpx.Response(200, content=b"corrupt")),
        (
            httpx.Response(200, json=_pointer_payload(schema_version=SUPPORTED_SCHEMA_VERSION + 1)),
            httpx.Response(200, content=DB_BYTES),
        ),
    ],
)
def test_main_serves_previous_artifact_when_refresh_fails(
    pointer: httpx.Response, artifact: httpx.Response, tmp_path: Path, monkeypatch
):
    target = tmp_path / "pyrox_duckdb"
    previous_sha = _install_previous(target)
    respx.get(POINTER_URL).mock(return_value=pointer)
    respx.get(ARTIFACT_URL).mock(return_value=artifact)

    _run_main(target, monkeypatch)

    assert target.read_bytes() == OLD_BYTES
    assert verified_sha256(target) == previous_sha
    assert not (tmp_path / "pyrox_duckdb.download").exists()


@respx.mock
def test_main_fails_without_a_verified_previous_artifact(tmp_path: Path, monkeypatch):
    target = tmp_path / "pyrox_duckdb"
    _install_previous(target)
    target.write_bytes(b"changed since it was verified")
    respx.get(POINTER_URL).respond(503)

    with pytest.raises(httpx.HTTPStatusError):
        _run_main(target, monkeypatch)


@respx.mock
def test_partial_download_from_a_killed_boot_is_removed_first(tmp_path: Path, monkeypatch):
    target = tmp_path / "pyrox_duckdb"
    partial = tmp_path / "pyrox_duckdb.download"
    partial.write_bytes(b"partial")
    respx.get(POINTER_URL).respond(200, json=_pointer_payload())
    _set_free_space(monkeypatch, 0)

    with pytest.raises(ArtifactFetchError, match="not enough disk space"):
        fetch_artifact(POINTER_URL, target)

    assert not partial.exists()
