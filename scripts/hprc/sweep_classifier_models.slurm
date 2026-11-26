#!/bin/bash
# Model sweep — similar-sized open instruct LMs + LoRA (Grace A100, fp32).
# Fixed: lora_r=16, alpha=32, epochs=3, batch=4
# Grid: 4 models × 2 lr  → 8 runs (max 4 concurrent)
#
#   sbatch scripts/hprc/sweep_classifier_models.slurm
#   python scripts/summarize_classifier_sweep.py
#
# Writes under outputs/classifier/sweep/<tag>/  (same layout as hparam sweep)

##NECESSARY JOB SPECIFICATIONS
#SBATCH --job-name=saf-clf-models
#SBATCH --time=01:30:00
#SBATCH --ntasks=1
#SBATCH --mem=40G
#SBATCH --output=logs/%x.%A_%a.out
#SBATCH --error=logs/%x.%A_%a.err
#SBATCH --gres=gpu:a100:1
#SBATCH --partition=gpu
#SBATCH --array=0-7%4

source ~/.bashrc
module load WebProxy/0000

cd /scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall
module load GCCcore/13.2.0 Python/3.11.5
source ./venv/bin/activate
set -euo pipefail

mkdir -p logs .tmp outputs/classifier/sweep
export HF_HOME=/scratch/user/keshav-kapur/hf_cache
export TMPDIR=/scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall/.tmp
export TORCH_HOME=/scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall/.torch
export XDG_CACHE_HOME=/scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall/.cache
export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$HF_HOME" "$TMPDIR" "$TORCH_HOME" "$XDG_CACHE_HOME"
export HF_TOKEN="$(tr -d '[:space:]' < /scratch/user/keshav-kapur/hf_cache/token)"

# ~0.3B–1.5B instruct models (demo-friendly)
MODELS=(
  "Qwen/Qwen2.5-0.5B-Instruct"
  "HuggingFaceTB/SmolLM2-360M-Instruct"
  "Qwen/Qwen2.5-1.5B-Instruct"
  "TinyLlama/TinyLlama-1.1B-Chat-v1.0"
)
LRS=(1e-4 2e-4)
RANK=16
ALPHA=32
EPOCHS=3
BATCH=4

idx=${SLURM_ARRAY_TASK_ID}
n_lr=${#LRS[@]}
model_i=$((idx / n_lr))
lr_i=$((idx % n_lr))
MODEL=${MODELS[$model_i]}
LR=${LRS[$lr_i]}
# filesystem-safe short tag
MODEL_TAG=${MODEL//\//__}
TAG="model_${MODEL_TAG}_lr${LR}_r${RANK}"
OUT="outputs/classifier/sweep/${TAG}"

echo "=== model-sweep task=${idx} model=${MODEL} lr=${LR} host=$(hostname) ==="
python -V
python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"
wc -l data/classifier/*.jsonl

mkdir -p "$OUT"
python - <<PY
import json
from pathlib import Path
Path("${OUT}/hparams.json").write_text(json.dumps({
    "base_model": "${MODEL}",
    "lr": float("${LR}"),
    "lora_r": ${RANK},
    "lora_alpha": ${ALPHA},
    "epochs": ${EPOCHS},
    "batch_size": ${BATCH},
    "tag": "${TAG}",
    "array_task": ${idx},
    "job_id": "${SLURM_ARRAY_JOB_ID:-}",
}, indent=2) + "\n")
PY

PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True python scripts/train_classifier.py \
  --base-model "$MODEL" \
  --output-dir "$OUT" \
  --epochs "$EPOCHS" \
  --batch-size "$BATCH" \
  --lr "$LR" \
  --lora-r "$RANK" \
  --lora-alpha "$ALPHA"

python scripts/eval_classifier.py --split held_out --adapter-dir "${OUT}/adapter" --out "${OUT}/eval_held_out.json"
python scripts/eval_classifier.py --split adaptive --adapter-dir "${OUT}/adapter" --out "${OUT}/eval_adaptive.json"

echo "Model-sweep task done → ${OUT}"
