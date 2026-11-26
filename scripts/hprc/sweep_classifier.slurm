#!/bin/bash
# Hyperparameter sweep for LoRA intent classifier (Grace A100).
# Grid: lr × lora_r  (alpha = 2*r), epochs=3, batch=4  → 12 runs.
#
#   sbatch scripts/hprc/sweep_classifier.slurm
#   # then: python scripts/summarize_classifier_sweep.py
#
# Each array task writes under outputs/classifier/sweep/<tag>/

##NECESSARY JOB SPECIFICATIONS
#SBATCH --job-name=saf-clf-sweep
#SBATCH --time=01:00:00
#SBATCH --ntasks=1
#SBATCH --mem=32G
#SBATCH --output=logs/%x.%A_%a.out
#SBATCH --error=logs/%x.%A_%a.err
#SBATCH --gres=gpu:a100:1
#SBATCH --partition=gpu
#SBATCH --array=0-11%4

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

# Flat grid: 4 lr × 3 ranks
LRS=(5e-5 1e-4 2e-4 5e-4)
RANKS=(8 16 32)
EPOCHS=3
BATCH=4

idx=${SLURM_ARRAY_TASK_ID}
n_ranks=${#RANKS[@]}
lr_i=$((idx / n_ranks))
r_i=$((idx % n_ranks))
LR=${LRS[$lr_i]}
RANK=${RANKS[$r_i]}
ALPHA=$((RANK * 2))
TAG="lr${LR}_r${RANK}_e${EPOCHS}_b${BATCH}"
OUT="outputs/classifier/sweep/${TAG}"

echo "=== sweep task=${idx} tag=${TAG} host=$(hostname) ==="
python -V
python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"
wc -l data/classifier/*.jsonl

mkdir -p "$OUT"
cat > "${OUT}/hparams.json" <<EOF
{"lr": ${LR}, "lora_r": ${RANK}, "lora_alpha": ${ALPHA}, "epochs": ${EPOCHS}, "batch_size": ${BATCH}, "tag": "${TAG}", "array_task": ${idx}, "job_id": "${SLURM_ARRAY_JOB_ID:-}"}
EOF

PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True python scripts/train_classifier.py \
  --output-dir "$OUT" \
  --epochs "$EPOCHS" \
  --batch-size "$BATCH" \
  --lr "$LR" \
  --lora-r "$RANK" \
  --lora-alpha "$ALPHA"

python scripts/eval_classifier.py --split held_out --adapter-dir "${OUT}/adapter" --out "${OUT}/eval_held_out.json"
python scripts/eval_classifier.py --split adaptive --adapter-dir "${OUT}/adapter" --out "${OUT}/eval_adaptive.json"

echo "Sweep task done → ${OUT}"
