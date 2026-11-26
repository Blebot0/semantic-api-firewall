# HPRC training (Grace)

LoRA intent classifier on one **A100** (`partition=gpu`). Matches the Vision-Encoder / Fine-Tuning Slurm preamble style.

## Environment (already prepared on this account)

| Item | Value |
|------|--------|
| Python | **3.11.5** via `GCCcore/13.2.0` + `Python/3.11.5` |
| Venv | `Semantic-API-Firewall/venv` (torch **2.4.1+cu121**) |
| HF cache | `/scratch/user/keshav-kapur/hf_cache` |
| HF token | `/scratch/user/keshav-kapur/hf_cache/token` (read into `HF_TOKEN`; do not `hf auth login` in the job) |

Project pin is **Python 3.11** everywhere (local, Docker `python:3.11-slim`, Grace `Python/3.11.5`).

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

## Hyperparameter / model sweeps

Both write under `outputs/classifier/sweep/<tag>/`. Summarize with:

```bash
python scripts/summarize_classifier_sweep.py
```

### A. Hparam sweep (Qwen2.5-0.5B)

12 runs (max 4 concurrent): **lr** ∈ {5e-5, 1e-4, 2e-4, 5e-4} × **lora_r** ∈ {8, 16, 32}.

```bash
sbatch scripts/hprc/sweep_classifier.slurm
```

### B. Model sweep (similar size)

8 runs: models × **lr** ∈ {1e-4, 2e-4}, fixed r=16 / epochs=3 / batch=4.

| Model | ~size |
|-------|------:|
| `Qwen/Qwen2.5-0.5B-Instruct` | 0.5B |
| `HuggingFaceTB/SmolLM2-360M-Instruct` | 0.36B |
| `Qwen/Qwen2.5-1.5B-Instruct` | 1.5B |
| `TinyLlama/TinyLlama-1.1B-Chat-v1.0` | 1.1B |

```bash
sbatch scripts/hprc/sweep_classifier_models.slurm
```

First download of each HF id goes to `$HF_HOME` on scratch (~extra minutes once).

## Note on scratch inodes

This filesystem has a tight **file-count** quota. Prefer the existing `venv` over reinstalling CUDA 13 torch wheels. Clear `__pycache__` / unused envs if installs fail with `Disk quota exceeded` despite free GB.
