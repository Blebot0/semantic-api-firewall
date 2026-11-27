#!/usr/bin/env bash
# Local bootstrap: venv, deps, .env, HF LoRA adapters → outputs/classifier/adapter/
#
#   ./setup.sh              # default: 1.5B champion + 0.5B contingency copy
#   ./setup.sh --lite       # promote 0.5B as CLASSIFIER_ADAPTER_DIR target
#   ./setup.sh --minimal    # skip torch/peft (adapters + runtime-only deps)
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

LITE=0
MINIMAL=0
for arg in "$@"; do
  case "$arg" in
    --lite) LITE=1 ;;
    --minimal) MINIMAL=1 ;;
    -h|--help)
      sed -n '2,10p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg (try --help)" >&2
      exit 1
      ;;
  esac
done

HF_REPO="Blebot0/semantic-api-firewall-classifier-lora"
BUNDLE_DIR="$ROOT/outputs/classifier/adapter-bundle"
ADAPTER_15="$ROOT/outputs/classifier/adapter"
ADAPTER_05="$ROOT/outputs/classifier/adapter-0.5b"

echo "==> repo: $ROOT"

# --- Grace / HPRC: venv needs the cluster Python shared library ---
# Without this you get: error while loading shared libraries: libpython3.11.so.1.0
_load_grace_python() {
  if [[ -n "${LMOD_VERSION:-}" ]] || command -v module >/dev/null 2>&1; then
    # shellcheck disable=SC1091
    if [[ -f /etc/profile.d/modules.sh ]]; then
      # shellcheck disable=SC1091
      source /etc/profile.d/modules.sh 2>/dev/null || true
    fi
    module load GCCcore/13.2.0 Python/3.11.5 2>/dev/null || true
    module load WebProxy/0000 2>/dev/null || true
  fi
}
_load_grace_python

# --- Python ---
if ! command -v python3.11 >/dev/null 2>&1 && ! command -v python3 >/dev/null 2>&1; then
  echo "Need python3.11 (or python3). On Grace: module load GCCcore/13.2.0 Python/3.11.5" >&2
  exit 1
fi
PY=python3.11
command -v python3.11 >/dev/null 2>&1 || PY=python3

# --- venv ---
if [[ -d "$ROOT/.venv" ]]; then
  VENV="$ROOT/.venv"
elif [[ -d "$ROOT/venv" ]]; then
  VENV="$ROOT/venv"
else
  echo "==> creating .venv with $PY"
  "$PY" -m venv "$ROOT/.venv"
  VENV="$ROOT/.venv"
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"
if ! python -V >/dev/null 2>&1; then
  echo "venv python cannot start (missing libpython?). On Grace run:" >&2
  echo "  module load GCCcore/13.2.0 Python/3.11.5" >&2
  echo "  ./setup.sh" >&2
  exit 1
fi
echo "==> venv: $VENV ($(python -V))"

echo "==> pip install requirements"
python -m pip install -U pip
python -m pip install -r requirements.txt
python -m pip install "huggingface_hub>=0.23"
if [[ "$MINIMAL" -eq 0 ]]; then
  echo "==> pip install requirements-classifier (torch / transformers / peft)"
  python -m pip install -r requirements-classifier.txt
else
  echo "==> --minimal: skipping requirements-classifier.txt"
fi

# --- .env ---
if [[ ! -f "$ROOT/.env" ]]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
  echo "==> wrote .env from .env.example"
else
  echo "==> .env already exists (left unchanged)"
fi

# --- download adapters via Python (no hf / huggingface-cli required) ---
echo "==> downloading $HF_REPO → $BUNDLE_DIR"
mkdir -p "$BUNDLE_DIR"
python - <<PY
from pathlib import Path
from huggingface_hub import snapshot_download
import os

repo = "${HF_REPO}"
dest = Path("${BUNDLE_DIR}")
token = os.environ.get("HF_TOKEN") or None
# If .env has HF_TOKEN, load it lightly
env_path = Path("${ROOT}") / ".env"
if token is None and env_path.is_file():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("HF_TOKEN=") and not line.endswith("="):
            token = line.split("=", 1)[1].strip().strip("'\"") or None
            break

snapshot_download(
    repo_id=repo,
    local_dir=str(dest),
    token=token,
)
print("download ok:", dest)
PY

# Hub layouts vary: either qwen15b/ at top level or nested under repo name
resolve_subdir() {
  local name="$1"
  if [[ -d "$BUNDLE_DIR/$name" ]]; then
    echo "$BUNDLE_DIR/$name"
  elif [[ -d "$BUNDLE_DIR/semantic-api-firewall-classifier-lora/$name" ]]; then
    echo "$BUNDLE_DIR/semantic-api-firewall-classifier-lora/$name"
  else
    # search one level
    local found
    found="$(find "$BUNDLE_DIR" -type d -name "$name" 2>/dev/null | head -1 || true)"
    if [[ -n "$found" ]]; then
      echo "$found"
    else
      return 1
    fi
  fi
}

SRC_15="$(resolve_subdir qwen15b)" || {
  echo "ERROR: qwen15b/ not found under $BUNDLE_DIR" >&2
  find "$BUNDLE_DIR" -maxdepth 3 -type d >&2 || true
  exit 1
}
SRC_05="$(resolve_subdir qwen05b)" || {
  echo "ERROR: qwen05b/ not found under $BUNDLE_DIR" >&2
  exit 1
}

echo "==> promoting adapters"
mkdir -p "$ADAPTER_15" "$ADAPTER_05"
# portable copy (macOS + Linux)
copy_tree() {
  local src="$1" dst="$2"
  rm -rf "${dst:?}/"*
  (cd "$src" && tar cf - .) | (cd "$dst" && tar xf -)
}
copy_tree "$SRC_15" "$ADAPTER_15"
copy_tree "$SRC_05" "$ADAPTER_05"
echo "    1.5B → $ADAPTER_15"
echo "    0.5B → $ADAPTER_05"

# --- optionally retarget .env for --lite ---
if [[ "$LITE" -eq 1 ]]; then
  echo "==> --lite: pointing .env at 0.5B contingency"
  if grep -q '^CLASSIFIER_BASE_MODEL=' "$ROOT/.env"; then
    sed -i.bak 's|^CLASSIFIER_BASE_MODEL=.*|CLASSIFIER_BASE_MODEL=Qwen/Qwen2.5-0.5B-Instruct|' "$ROOT/.env"
  else
    echo 'CLASSIFIER_BASE_MODEL=Qwen/Qwen2.5-0.5B-Instruct' >> "$ROOT/.env"
  fi
  if grep -q '^CLASSIFIER_ADAPTER_DIR=' "$ROOT/.env"; then
    sed -i.bak 's|^CLASSIFIER_ADAPTER_DIR=.*|CLASSIFIER_ADAPTER_DIR=outputs/classifier/adapter-0.5b|' "$ROOT/.env"
  else
    echo 'CLASSIFIER_ADAPTER_DIR=outputs/classifier/adapter-0.5b' >> "$ROOT/.env"
  fi
  rm -f "$ROOT/.env.bak"
fi

echo
echo "Setup complete."
echo "  Activate:  source ${VENV#$ROOT/}/bin/activate   # from repo root: source .venv/bin/activate"
echo "  Classifier:"
echo "    uvicorn src.classifier.main:app --host 127.0.0.1 --port 8002"
echo "  Smoke:     curl -s localhost:8002/health   # expect mode: model"
echo "  UI:        http://127.0.0.1:8002/"
echo "  Stack:     docker compose up --build"
