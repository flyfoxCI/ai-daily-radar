#!/usr/bin/env bash
set -euo pipefail

# Reliable external trigger for Daily AI Radar via GitHub Actions workflow_dispatch.
# Bypasses GitHub Actions native `on: schedule` multi-hour queue delays.
#
# Usage:
#   scripts/trigger_daily.sh              # Idempotent daily trigger (safe for cron retries)
#   scripts/trigger_daily.sh --dry-run    # Check status and print action without dispatching
#   scripts/trigger_daily.sh --force      # Dispatch regardless of today's existing data

# Ensure predictable environment under cron and avoid broken shell proxy env vars.
export PATH="/home/king/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy

REPO="flyfoxCI/ai-daily-radar"
WORKFLOW_FILE="daily-radar.yml"
BRANCH="main"
PAGES_INDEX_URL="https://flyfoxci.github.io/ai-daily-radar/data/index.json"
STATE_DIR="${RADAR_TRIGGER_STATE_DIR:-$HOME/.local/state/ai-daily-radar}"
LOCK_FILE="${STATE_DIR}/trigger.lock"

DRY_RUN="false"
FORCE="false"
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN="true" ;;
    --force) FORCE="true" ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

mkdir -p "$STATE_DIR"

log() {
  printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "SKIP: another trigger_daily.sh instance is already running."
  exit 0
fi

GH_BIN="$(command -v gh || true)"
if [ -z "$GH_BIN" ]; then
  log "ERROR: gh CLI not found in PATH=${PATH}"
  exit 1
fi

TODAY="$(TZ=Asia/Shanghai date +%Y-%m-%d)"
log "CHECK: date=${TODAY} (Asia/Shanghai) repo=${REPO} dry_run=${DRY_RUN} force=${FORCE}"

if [ "$FORCE" != "true" ]; then
  # 1. Avoid duplicate dispatch if a run is already queued/in progress.
  ACTIVE_RUN="$("$GH_BIN" api "repos/${REPO}/actions/workflows/${WORKFLOW_FILE}/runs?per_page=10" \
    --jq '.workflow_runs[] | select(.status == "queued" or .status == "in_progress" or .status == "waiting" or .status == "requested" or .status == "pending") | "\(.id) \(.status) \(.event) \(.created_at)"' \
    | head -n 1 || true)"
  if [ -n "$ACTIVE_RUN" ]; then
    log "SKIP: workflow run already active (${ACTIVE_RUN})."
    exit 0
  fi

  # 2. Check radar-data branch for today's LLM-curated payload.
  DATA_MODE="missing"
  if RAW_JSON="$("$GH_BIN" api "repos/${REPO}/contents/site/data/${TODAY}.json?ref=radar-data" \
    -H "Accept: application/vnd.github.raw" 2>/dev/null)"; then
    DATA_MODE="$(printf '%s' "$RAW_JSON" | python3 -c 'import json,sys; d=json.load(sys.stdin); print((d.get("meta") or {}).get("curation_mode") or "unknown")' 2>/dev/null || echo "invalid")"
  fi

  # 3. Check live GitHub Pages index.json.
  LIVE_LATEST="unknown"
  if INDEX_JSON="$(curl -fsSL --max-time 15 "${PAGES_INDEX_URL}?t=$(date +%s)" 2>/dev/null)"; then
    LIVE_LATEST="$(printf '%s' "$INDEX_JSON" | python3 -c 'import json,sys; print((json.load(sys.stdin) or {}).get("latest") or "")' 2>/dev/null || echo "invalid")"
  fi

  if [ "$DATA_MODE" = "llm" ] && [ "$LIVE_LATEST" = "$TODAY" ]; then
    log "SKIP: ${TODAY} already generated (curation_mode=llm) and live on Pages."
    exit 0
  fi

  log "NEED_RUN: data_mode=${DATA_MODE} live_latest=${LIVE_LATEST}"
fi

if [ "$DRY_RUN" = "true" ]; then
  log "DRY_RUN: would run ${GH_BIN} workflow run ${WORKFLOW_FILE} --repo ${REPO} --ref ${BRANCH}"
  exit 0
fi

"$GH_BIN" workflow run "$WORKFLOW_FILE" --repo "$REPO" --ref "$BRANCH"
log "DISPATCHED: triggered ${WORKFLOW_FILE} on ${REPO}@${BRANCH} for ${TODAY}."
