#!/bin/bash
# One cell. Same preamble style as Vision-Encoder-Proposal train.slurm.
# LoRA intent classifier on a 40GB A100 (Qwen2.5-0.5B-Instruct).
# Python 3.11.5 (Grace module) — matches existing HPRC stack.
#
#   sbatch scripts/hprc/train_classifier.slurm
#   sbatch --job-name=saf-clf-lora-dry scripts/hprc/train_classifier.slurm --dry-run

##NECESSARY JOB SPECIFICATIONS
#SBATCH --job-name=saf-clf-lora
#SBATCH --time=02:00:00
#SBATCH --ntasks=1
#SBATCH --mem=32G
#SBATCH --output=logs/%x.%j.out
#SBATCH --error=logs/%x.%j.err
#SBATCH --gres=gpu:a100:1
#SBATCH --partition=gpu

#First Executable Line
source ~/.bashrc

module load WebProxy/0000

cd /scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall
module load GCCcore/13.2.0 Python/3.11.5

source ./venv/bin/activate
set -euo pipefail

mkdir -p logs .tmp outputs/classifier
export HF_HOME=/scratch/user/keshav-kapur/hf_cache
export TMPDIR=/scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall/.tmp
export TORCH_HOME=/scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall/.torch
export XDG_CACHE_HOME=/scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall/.cache
export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$HF_HOME" "$TMPDIR" "$TORCH_HOME" "$XDG_CACHE_HOME"

# Read the token into the environment. Do not call `hf auth login` here:
# parallel jobs rewrite the shared token store and some of them fail.
export HF_TOKEN="$(tr -d '[:space:]' < /scratch/user/keshav-kapur/hf_cache/token)"

MODE=${1:-full}

echo "=== saf-clf-lora mode=$MODE host=$(hostname) cuda=${CUDA_VISIBLE_DEVICES:-unset} ==="
python -V
python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"

# Do NOT regenerate seed data here — it overwrites Nikitha's
# data/classifier/*.jsonl. Train on whatever is already on disk.
python scripts/train_classifier.py --data-check
echo "Data files:"
wc -l data/classifier/*.jsonl


if [[ "$MODE" == "--dry-run" || "$MODE" == "dry-run" ]]; then
  PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True python scripts/train_classifier.py \
    --subset 32 \
    --max-steps 5 \
    --output-dir outputs/classifier-dryrun \
    --epochs 1 \
    --batch-size 4 \
    --lr 2e-4
  echo "Dry-run done. Adapter at outputs/classifier-dryrun/adapter"
  exit 0
fi

PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True python scripts/train_classifier.py \
  --output-dir outputs/classifier \
  --epochs 3 \
  --batch-size 4 \
  --lr 2e-4

python scripts/eval_classifier.py --split held_out --adapter-dir outputs/classifier/adapter
python scripts/eval_classifier.py --split adaptive --adapter-dir outputs/classifier/adapter

echo "Script Ended. Adapter at outputs/classifier/adapter"
