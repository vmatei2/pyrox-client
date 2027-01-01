#!/usr/bin/env bash
# Wait until $HEALTH_URL is healthy and, if a sha256 is given, serves that artifact.
# Usage: wait_for_api.sh TIMEOUT_SECONDS [EXPECTED_SHA256]
set -euo pipefail

timeout="$1"
expected_sha="${2:-}"
deadline=$((SECONDS + timeout))
health="$(mktemp)"

until curl --fail --silent --show-error --max-time 20 "$HEALTH_URL" --output "$health" \
  && jq -e --arg sha "$expected_sha" \
    '.status == "ok" and ($sha == "" or .artifact_sha256 == $sha)' "$health" > /dev/null; do
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "API not healthy${expected_sha:+ on artifact $expected_sha} within ${timeout}s. Last response:" >&2
    cat "$health" >&2
    exit 1
  fi
  sleep "${POLL_SECONDS:-10}"
done
jq . "$health"
