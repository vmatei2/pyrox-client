"""Boot-time fetch of the DuckDB artifact published by the scraping pipeline.

The hyrox_analysis repo builds the database and publishes it to S3 as an
immutable object plus a candidate pointer. The pyrox-client refresh workflow
promotes supported candidates to ``deploy-current.json``. This module downloads
that production pointer, verifies the artifact checksum, and atomically swaps
the file into place before the API starts. If that fails, the service starts on
the last verified artifact instead. The service itself never builds or ingests
data.

Run as a container entrypoint step:

    python -m pyrox_api_service.fetch_db && uvicorn pyrox_api_service.mcp_app:app ...

Environment:
    PYROX_DB_POINTER_URL  URL of deploy-current.json (default: the public CDN pointer)
    PYROX_DUCKDB_PATH     where to place the artifact (default: pyrox_duckdb)
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

logger = logging.getLogger(__name__)

# Highest artifact schema this service understands; the pipeline bumps the
# pointer's schema_version on breaking changes and we refuse to serve those.
SUPPORTED_SCHEMA_VERSION = 3

DEFAULT_POINTER_URL = "https://d2wl4b7sx66tfb.cloudfront.net/db/deploy-current.json"
POINTER_URL_ENV = "PYROX_DB_POINTER_URL"
DUCKDB_PATH_ENV = "PYROX_DUCKDB_PATH"

_DOWNLOAD_TIMEOUT = httpx.Timeout(30.0, read=600.0)

# Space left free on the volume after a download, for the stamp and DuckDB temp files.
_FREE_SPACE_MARGIN_BYTES = 100 * 1024 * 1024


class ArtifactFetchError(RuntimeError):
    """Raised when the pointer or artifact fails validation."""


@dataclass(frozen=True)
class ArtifactPointer:
    key: str
    sha256: str
    size_bytes: int
    schema_version: int
    built_at: str


def parse_pointer(payload: dict[str, Any]) -> ArtifactPointer:
    """Validate a pointer payload and return the artifact contract."""
    for field in ("key", "sha256", "size_bytes", "schema_version"):
        if field not in payload:
            raise ArtifactFetchError(f"pointer is missing required field: {field}")

    schema_version = int(payload["schema_version"])
    if schema_version > SUPPORTED_SCHEMA_VERSION:
        raise ArtifactFetchError(
            f"pointer schema_version {schema_version} is newer than supported "
            f"{SUPPORTED_SCHEMA_VERSION}; upgrade the service before serving it"
        )

    return ArtifactPointer(
        key=str(payload["key"]),
        sha256=str(payload["sha256"]),
        size_bytes=int(payload["size_bytes"]),
        schema_version=schema_version,
        built_at=str(payload.get("built_at", "")),
    )


def artifact_url(pointer_url: str, key: str) -> str:
    """Resolve the artifact URL against the pointer's origin.

    Artifact keys are bucket-root-relative, and the CDN maps to the bucket
    root, so the artifact lives at ``<pointer origin>/<key>``.
    """
    scheme, netloc, _, _, _ = urlsplit(pointer_url)
    return urlunsplit((scheme, netloc, f"/{key.lstrip('/')}", "", ""))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stamp_path(target: Path) -> Path:
    return target.with_name(target.name + ".verified")


def _file_identity(target: Path) -> str:
    stat = target.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def _write_stamp(target: Path, pointer: ArtifactPointer) -> None:
    """Record that ``target`` was verified against ``pointer.sha256``.

    Hashing the ~1.5GB artifact takes over a minute on a Fly machine, longer
    than the proxy waits on a cold boot. The stamp ties the verified sha256 to
    the file's size and mtime so later boots can skip the re-hash.
    """
    _stamp_path(target).write_text(f"{pointer.sha256} {_file_identity(target)}\n")


def verified_sha256(target: Path) -> Optional[str]:
    """Return the sha256 ``target`` was verified against, or None if it was not.

    A file changed since verification no longer matches its stamp.
    """
    stamp = _stamp_path(target)
    if not (target.exists() and stamp.exists()):
        return None
    sha256, _, identity = stamp.read_text().strip().partition(" ")
    return sha256 if identity == _file_identity(target) else None


def _require_free_space(target: Path, size_bytes: int) -> None:
    """Raise if ``target``'s volume cannot hold a second artifact beside the current one."""
    free = shutil.disk_usage(target.parent).free
    needed = size_bytes + _FREE_SPACE_MARGIN_BYTES
    if free < needed:
        raise ArtifactFetchError(
            f"not enough disk space at {target.parent}: {needed} bytes needed, {free} free; "
            "extend the volume"
        )


def fetch_artifact(
    pointer_url: str,
    target_path: Path,
    client: Optional[httpx.Client] = None,
) -> ArtifactPointer:
    """Download the current artifact unless the local copy already matches."""
    own_client = client is None
    http = client or httpx.Client(timeout=_DOWNLOAD_TIMEOUT, follow_redirects=True)
    try:
        # Cache-busting param so a CDN-cached pointer does not pin us to a
        # stale artifact across restarts.
        response = http.get(pointer_url, params={"ts": int(time.time())})
        response.raise_for_status()
        pointer = parse_pointer(response.json())

        target = Path(target_path)
        if verified_sha256(target) == pointer.sha256:
            logger.info("Local artifact stamp matches %s; skipping download", pointer.key)
            return pointer
        if target.exists() and sha256_file(target) == pointer.sha256:
            _write_stamp(target, pointer)
            logger.info("Local artifact already matches %s; skipping download", pointer.key)
            return pointer

        url = artifact_url(pointer_url, pointer.key)
        logger.info("Downloading %s (%s bytes)", url, pointer.size_bytes)
        tmp_target = target.with_name(target.name + ".download")
        tmp_target.unlink(missing_ok=True)  # left behind if a boot was killed mid-download
        _require_free_space(target, pointer.size_bytes)
        try:
            with http.stream("GET", url) as stream:
                stream.raise_for_status()
                with tmp_target.open("wb") as handle:
                    for chunk in stream.iter_bytes():
                        handle.write(chunk)

            actual_sha = sha256_file(tmp_target)
            if actual_sha != pointer.sha256:
                raise ArtifactFetchError(
                    f"sha256 mismatch for {pointer.key}: "
                    f"expected {pointer.sha256}, got {actual_sha}"
                )
            os.replace(tmp_target, target)
        finally:
            tmp_target.unlink(missing_ok=True)
        _write_stamp(target, pointer)

        logger.info("Artifact %s in place at %s", pointer.key, target)
        return pointer
    finally:
        if own_client:
            http.close()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    pointer_url = os.getenv(POINTER_URL_ENV, "").strip() or DEFAULT_POINTER_URL
    target = Path(os.getenv(DUCKDB_PATH_ENV, "").strip() or "pyrox_duckdb")
    try:
        pointer = fetch_artifact(pointer_url, target)
    except Exception:
        # Old data beats no service. The refresh workflow compares the sha256 in
        # /api/health with the one it promoted, so this still fails that run.
        fallback_sha = verified_sha256(target)
        if fallback_sha is None:
            raise
        logger.exception("Artifact refresh failed; serving the previous one, %s", fallback_sha)
        return
    logger.info(
        "Serving artifact key=%s built_at=%s schema_version=%s",
        pointer.key,
        pointer.built_at,
        pointer.schema_version,
    )


if __name__ == "__main__":
    main()
