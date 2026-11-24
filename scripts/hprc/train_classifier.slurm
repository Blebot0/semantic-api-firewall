#!/bin/bash
#SBATCH --job-name=saf-clf-lora
#SBATCH --partition=gpu          # adjust to your HPRC partition
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G
#SBATCH --time=02:00:00
#SBATCH --output=logs/clf-%j.out
#SBATCH --error=logs/clf-%j.err

# Semantic API Firewall — LoRA intent classifier training on HPRC
# Edit modules, conda env, and paths for your cluster account.

set -euo pipefail

module load GCC/12.3.0 CUDA/12.3 2>/dev/null || true
# module load Anaconda3  # uncomment if required on your site

REPO="${REPO:-$PWD}"
cd "$REPO"
mkdir -p logs outputs/classifier

# Optional: export HF_TOKEN from a private file (never commit tokens)
# export HF_TOKEN=$(cat ~/.hf_token)

if [[ -f .venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

python -m pip install -q -r requirements-classifier.txt

python scripts/generate_classifier_seed_data.py
python scripts/train_classifier.py --data-check
python scripts/train_classifier.py \
  --output-dir outputs/classifier \
  --epochs 3 \
  --batch-size 4 \
  --lr 2e-4

python scripts/eval_classifier.py --split held_out --adapter-dir outputs/classifier/adapter
python scripts/eval_classifier.py --split adaptive --adapter-dir outputs/classifier/adapter

echo "Done. Adapter at outputs/classifier/adapter"
