#!/usr/bin/env bash
# Run bounded RC action batches while keeping the traffic workload continuous.
# The FlexRIC monitor currently has a long-session crash in its synchronous RC
# response path; reconnecting between batches prevents partial long campaigns.
set -euo pipefail

source_file="${RANLAB_ACTION_FILE:?RANLAB_ACTION_FILE is required}"
xapp="/usr/local/flexric/xApp/c/monitor/xapp_kpm_moni"
tmpdir="$(mktemp -d /tmp/ranlab-xapp-chunks.XXXXXX)"
trap 'rm -rf "$tmpdir"' EXIT

if [[ "${RANLAB_SEPARATE_ACTION_CLIENT:-0}" == "1" ]]; then
  # Keep one long-lived KPM subscriber, but run the RC schedule through a
  # second FlexRIC client which never subscribes to KPM. This isolates the
  # synchronous RC control loop from the monitor's high-rate indication path
  # and avoids reconnecting either the E2 node or the Near-RT RIC between
  # action batches.
  unset RANLAB_ACTION_FILE RANLAB_EXIT_AFTER_ACTION_SCHEDULE RANLAB_DISABLE_KPM
  stdbuf -o0 "$xapp" &
  monitor_pid=$!
  stop_monitor() { kill "$monitor_pid" 2>/dev/null || true; }
  trap 'stop_monitor; rm -rf "$tmpdir"' EXIT
  sleep 2
  chunk_size="${RANLAB_ACTION_CHUNK_SIZE:-0}"
  if [[ "$chunk_size" =~ ^[1-9][0-9]*$ ]]; then
    chunk_file="$tmpdir/actions.csv"
    chunk=0
    rows=0
    run_action_chunk() {
      chunk=$((chunk + 1))
      printf 'RANLAB_XAPP_CHUNK_START chunk=%s rows=%s\n' "$chunk" "$rows"
      RANLAB_ACTION_FILE="$chunk_file" RANLAB_DISABLE_KPM=1 \
        RANLAB_EXIT_AFTER_ACTION_SCHEDULE=1 stdbuf -o0 "$xapp"
      printf 'RANLAB_XAPP_CHUNK_COMPLETE chunk=%s rows=%s\n' "$chunk" "$rows"
      : > "$chunk_file"
      rows=0
    }
    : > "$chunk_file"
    while IFS= read -r line || [[ -n "$line" ]]; do
      [[ -z "$line" ]] && continue
      printf '%s\n' "$line" >> "$chunk_file"
      rows=$((rows + 1))
      if (( rows >= chunk_size )); then run_action_chunk; fi
    done < "$source_file"
    if (( rows > 0 )); then run_action_chunk; fi
  else
    RANLAB_ACTION_FILE="$source_file" RANLAB_DISABLE_KPM=1 \
      RANLAB_EXIT_AFTER_ACTION_SCHEDULE=1 stdbuf -o0 "$xapp"
  fi
  wait "$monitor_pid"
  exit 0
fi

chunk_size="${RANLAB_ACTION_CHUNK_SIZE:?RANLAB_ACTION_CHUNK_SIZE is required}"
restart_delay="${RANLAB_ACTION_CHUNK_RESTART_DELAY_SECONDS:-30}"

chunk_file="$tmpdir/actions.csv"
chunk=0
rows=0

run_chunk() {
  chunk=$((chunk + 1))
  printf 'RANLAB_XAPP_CHUNK_START chunk=%s rows=%s\n' "$chunk" "$rows"
  RANLAB_ACTION_FILE="$chunk_file" stdbuf -o0 "$xapp"
  printf 'RANLAB_XAPP_CHUNK_COMPLETE chunk=%s rows=%s\n' "$chunk" "$rows"
  : > "$chunk_file"
  rows=0
  # Give the E2 node a short gap to retire the previous xApp subscription.
  sleep "$restart_delay"
}

: > "$chunk_file"
while IFS= read -r line || [[ -n "$line" ]]; do
  [[ -z "$line" ]] && continue
  printf '%s\n' "$line" >> "$chunk_file"
  rows=$((rows + 1))
  if (( rows >= chunk_size )); then
    run_chunk
  fi
done < "$source_file"

if (( rows > 0 )); then
  run_chunk
fi

# Keep the KPM feed alive through traffic completion after the last action
# batch. The C xApp's no-schedule mode remains a monitor-only KPM subscriber.
unset RANLAB_ACTION_FILE
printf 'RANLAB_XAPP_MONITOR_ONLY start=1\n'
stdbuf -o0 "$xapp"
