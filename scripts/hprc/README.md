# HPRC training (Grace)

LoRA intent classifier on one **A100** (`partition=gpu`). Matches the Vision-Encoder / Fine-Tuning Slurm preamble style.

## Environment (already prepared on this account)

| Item | Value |
|------|--------|
| Python | **3.11.5** via `GCCcore/13.2.0` + `Python/3.11.5` |
| Venv | `Semantic-API-Firewall/venv` (torch **2.4.1+cu121**) |
| HF cache | `/scratch/user/keshav-kapur/hf_cache` |
| HF token | `/scratch/user/keshav-kapur/hf_cache/token` (read into `HF_TOKEN`; do not `hf auth login` in the job) |

Project docs still pin Python 3.12 for local/Docker teammates. On Grace, use **3.11** as above (inode/space constraints and existing module stack).

## Submit

```bash
cd /scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall
mkdir -p logs
sbatch scripts/hprc/train_classifier.slurm
# optional short smoke:
# sbatch --job-name=saf-clf-lora-dry scripts/hprc/train_classifier.slurm --dry-run
squeue -u $USER
```

Logs: `logs/saf-clf-lora.<jobid>.out` / `.err`.

## After the job

Adapter and metrics land under:

- `outputs/classifier/adapter/`
- `outputs/classifier/eval_held_out.json` (via eval script)
- `outputs/classifier/eval_adaptive.json`

Point the classifier service at the adapter:

```bash
export CLASSIFIER_ADAPTER_DIR=/scratch/user/keshav-kapur/Cybersecurity-Risk/Semantic-API-Firewall/outputs/classifier/adapter
```

## Note on scratch inodes

This filesystem has a tight **file-count** quota. Prefer the existing `venv` over reinstalling CUDA 13 torch wheels. Clear `__pycache__` / unused envs if installs fail with `Disk quota exceeded` despite free GB.
