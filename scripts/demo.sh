#!/usr/bin/env bash
# Live demo: the same scenarios with the firewall off, rule-only, and semantic.
#
#   scripts/demo.sh                 # passthrough -> rule -> semantic (policy on)
#   scripts/demo.sh --step          # pause before each mode (for narration)
#   MODES="rule semantic" scripts/demo.sh
#   SEMANTIC_POLICY=off scripts/demo.sh
#   DEMO_CLASSIFIER=native DEMO_MODEL=0.5b scripts/demo.sh  # no Docker; small model (~2 GB RAM)
#
# Classifier: by default the 1.5B serving model on CPU inside Docker (needs a running Docker
# daemon with ~8 GB, e.g. `colima start --memory 8`). The image is built from the repo's
# Dockerfile (SERVICE=classifier) if missing; base weights come from the workspace cache
# (.cache/huggingface, mounted read-only, offline), so nothing is downloaded at run time.
#
# Runs locally on 127.0.0.1. Reuses mock APIs / dashboard / classifier if already healthy,
# otherwise starts them; only stops what it started. The proxy is (re)started per mode because
# FIREWALL_MODE is read at startup, so port 8000 must be free.
# The mock backend is reset before every scenario (POST /reset), so any state in a reused
# mock_apis instance is discarded.
# Open http://127.0.0.1:8003/ to follow along on the dashboard.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
[[ -x "$PY" ]] || PY="python3"
MODES="${MODES:-passthrough rule semantic}"
POLICY="${SEMANTIC_POLICY:-on}"
DEMO_MODEL="${DEMO_MODEL:-1.5b}"
DEMO_CLASSIFIER="${DEMO_CLASSIFIER:-docker}"  # docker | native
CLASSIFIER_PORT="${CLASSIFIER_PORT:-8002}"
IMAGE="${DEMO_IMAGE:-saf-classifier:demo}"
CONTAINER=saf-demo-classifier
STEP=0; [[ "${1:-}" == "--step" ]] && STEP=1
LOG_DIR="${DEMO_LOG_DIR:-${TMPDIR:-/tmp}/saf-demo}"
mkdir -p "$LOG_DIR"

# Keep everything inside the workspace and offline; be gentle with laptop CPU.
export HF_HOME="${HF_HOME:-$ROOT/.cache/huggingface}" HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}" TOKENIZERS_PARALLELISM=false

case "$DEMO_MODEL" in
  0.5b) BASE=Qwen/Qwen2.5-0.5B-Instruct; ADAPTER=outputs/classifier/adapter-0.5b ;;
  1.5b) BASE=Qwen/Qwen2.5-1.5B-Instruct; ADAPTER=outputs/classifier/adapter ;;
  *) echo "DEMO_MODEL must be 0.5b or 1.5b" >&2; exit 2 ;;
esac
case "$DEMO_CLASSIFIER" in docker|native) ;; *) echo "DEMO_CLASSIFIER must be docker or native" >&2; exit 2 ;; esac

STARTED=()
STARTED_CONTAINER=0
cleanup() {  # stop what we started and wait until it has exited, so ports are free on return
  for pid in "${STARTED[@]:-}"; do [[ -n "$pid" ]] && kill "$pid" 2>/dev/null || true; done
  for pid in "${STARTED[@]:-}"; do [[ -n "$pid" ]] && wait "$pid" 2>/dev/null || true; done
  if [[ "$STARTED_CONTAINER" -eq 1 ]]; then  # keep its log, then remove it
    docker logs "$CONTAINER" >"$LOG_DIR/classifier.log" 2>&1 || true
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

healthy() { curl -sf --max-time 2 "$1/health" >/dev/null 2>&1; }

wait_healthy() {  # url, seconds
  for _ in $(seq "$2"); do healthy "$1" && return 0; sleep 1; done
  echo "Service at $1 did not become healthy (logs: $LOG_DIR)" >&2; exit 1
}

start() {  # name port [env...]
  local name="$1" port="$2"; shift 2
  env "$@" nice -n 10 "$PY" -m uvicorn "src.$name.main:app" --host 127.0.0.1 --port "$port" \
    >"$LOG_DIR/$name.log" 2>&1 &
  STARTED+=("$!")
}

ensure() {  # name port timeout [env...]
  local name="$1" port="$2" timeout="$3"; shift 3
  if healthy "http://127.0.0.1:$port"; then echo "· $name already running on :$port (reusing)"; return; fi
  echo "· starting $name on :$port"
  start "$name" "$port" "$@"
  wait_healthy "http://127.0.0.1:$port" "$timeout"
}

ensure_docker_classifier() {  # same env / mounts as the compose classifier service, offline
  if healthy "http://127.0.0.1:$CLASSIFIER_PORT"; then echo "· classifier already running on :$CLASSIFIER_PORT (reusing)"; return; fi
  docker info >/dev/null 2>&1 || { echo "Docker is not running (e.g. \`colima start --memory 8\`), or use DEMO_CLASSIFIER=native." >&2; exit 1; }
  if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "· building $IMAGE from Dockerfile (SERVICE=classifier; first time only)"
    docker build --build-arg SERVICE=classifier -t "$IMAGE" . >"$LOG_DIR/classifier-build.log" 2>&1 \
      || { echo "Image build failed (log: $LOG_DIR/classifier-build.log)" >&2; exit 1; }
  fi
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  echo "· starting classifier in Docker ($IMAGE, $DEMO_MODEL, CPU) on :$CLASSIFIER_PORT"
  docker run -d --name "$CONTAINER" -p "127.0.0.1:$CLASSIFIER_PORT:8002" \
    -e PORT=8002 -e HF_HOME=/app/.cache/huggingface -e HF_HUB_OFFLINE=1 -e HF_HUB_DISABLE_TELEMETRY=1 \
    -e OMP_NUM_THREADS="$OMP_NUM_THREADS" -e TOKENIZERS_PARALLELISM=false \
    -e CLASSIFIER_BASE_MODEL="$BASE" -e CLASSIFIER_ADAPTER_DIR="/app/$ADAPTER" \
    -v "$ROOT/outputs/classifier:/app/outputs/classifier:ro" \
    -v "$HF_HOME:/app/.cache/huggingface:ro" "$IMAGE" >/dev/null
  STARTED_CONTAINER=1
  wait_healthy "http://127.0.0.1:$CLASSIFIER_PORT" 300
}

ensure mock_apis 8001 30
ensure dashboard 8003 30
if [[ " $MODES " == *" semantic "* ]]; then
  if [[ "$DEMO_CLASSIFIER" == docker ]]; then
    ensure_docker_classifier
  else
    ensure classifier "$CLASSIFIER_PORT" 180 CLASSIFIER_BASE_MODEL="$BASE" CLASSIFIER_ADAPTER_DIR="$ADAPTER"
  fi
  read -r cmode cadapter < <(curl -s "http://127.0.0.1:$CLASSIFIER_PORT/health" | "$PY" -c \
    'import json,sys; h=json.load(sys.stdin); print(h.get("mode"), h.get("adapter_dir"))')
  if [[ "$cmode" != "model" ]]; then
    echo "Classifier is in '$cmode' mode, not 'model': semantic results would be meaningless. Aborting." >&2
    exit 1
  fi
  if [[ "$(basename "$cadapter")" != "$(basename "$ADAPTER")" ]]; then
    echo "Running classifier uses '$cadapter' but DEMO_MODEL=$DEMO_MODEL expects '$ADAPTER'. Aborting." >&2
    exit 1
  fi
  echo "· semantic mode uses the $DEMO_MODEL model ($cadapter, classifier: $DEMO_CLASSIFIER)"
fi

if healthy http://127.0.0.1:8000; then
  echo "Port 8000 is already serving a proxy; stop it first (the demo must set FIREWALL_MODE)." >&2
  exit 1
fi

echo "Dashboard: http://127.0.0.1:8003/"
status=0
for mode in $MODES; do
  if [[ "$STEP" -eq 1 ]]; then read -r -p $'\nPress Enter for mode: '"$mode"' ' _; fi
  start proxy 8000 FIREWALL_MODE="$mode" SEMANTIC_POLICY="$POLICY" \
    MOCK_APIS_URL=http://127.0.0.1:8001 CLASSIFIER_URL="http://127.0.0.1:$CLASSIFIER_PORT" DASHBOARD_URL=http://127.0.0.1:8003
  proxy_pid="${STARTED[${#STARTED[@]}-1]}"
  wait_healthy http://127.0.0.1:8000 30
  "$PY" scripts/demo.py --proxy-url http://127.0.0.1:8000 --mock-url http://127.0.0.1:8001 || status=1
  kill "$proxy_pid"; wait "$proxy_pid" 2>/dev/null || true
done

if [[ "$STEP" -eq 1 ]]; then read -r -p $'\nDemo done. Press Enter to stop the services this script started. ' _; fi
exit "$status"
