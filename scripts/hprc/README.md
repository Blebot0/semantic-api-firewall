# HPRC training

Use this directory after your HPRC account, GPU partition, and modules are configured.

## Steps

1. Sync this repository to the cluster (git clone or rsync).
2. Edit `train_classifier.slurm`: partition name, modules, memory, time.
3. Ensure `HF_TOKEN` is available in the job environment if the base model requires auth.
4. Submit:

```bash
mkdir -p logs
sbatch scripts/hprc/train_classifier.slurm
```

5. Copy `outputs/classifier/adapter/` back for local / Docker inference:

```bash
export CLASSIFIER_ADAPTER_DIR=/path/to/adapter
```

## Expected runtime

Rough guide for `Qwen/Qwen2.5-0.5B-Instruct` + LoRA on one modern GPU with the seed set (~120 train rows): on the order of **minutes**. Full teammate datasets will take longer; scale `--epochs` / data size accordingly.

## Local dry-run (no HPRC)

```bash
pip install -r requirements-classifier.txt
python scripts/generate_classifier_seed_data.py
python scripts/train_classifier.py --data-check
python scripts/train_classifier.py --subset 32 --max-steps 5 --output-dir outputs/classifier-dryrun
```
