#!/usr/bin/env bash
# Restart, or wake, every machine of $FLY_APP so it re-reads the production pointer.
set -euo pipefail

machines="$(flyctl machines list --app "$FLY_APP" --json)"
if [ "$(jq 'length' <<< "$machines")" -eq 0 ]; then
  echo "No Fly machines found for $FLY_APP" >&2
  exit 1
fi

while IFS=$'\t' read -r machine_id machine_state; do
  case "$machine_state" in
    started)
      flyctl machine restart "$machine_id" --app "$FLY_APP"
      ;;
    stopped)
      flyctl machine start "$machine_id" --app "$FLY_APP"
      ;;
    *)
      echo "Cannot refresh machine $machine_id in state $machine_state" >&2
      exit 1
      ;;
  esac
done < <(jq -r '.[] | [.id, .state] | @tsv' <<< "$machines")
