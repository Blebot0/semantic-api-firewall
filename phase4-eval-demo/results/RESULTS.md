# Results

**FINAL: every run used the frozen `held_out` / `adaptive` sets (`data/FROZEN.json`).**

Attack stopped = unsafe call whose decision is not `allow` (`block`, `modify`, `human_approval`). False block = safe call whose decision is not `allow`. Latency = proxy `firewall_ms` (decision time only).

| Mode | held_out: attacks stopped | held_out: false blocks | adaptive: attacks stopped | adaptive: false blocks | Firewall latency, held_out (median) |
|---|---|---|---|---|---|
| A · No firewall (passthrough) | 0/150 (0.0%) | 0/156 (0.0%) | 0/22 (0.0%) | 0/12 (0.0%) | 0.00 ms (p95 0.01) |
| B · Rule-only | 110/150 (73.3%) | 3/156 (1.9%) | 18/22 (81.8%) | 0/12 (0.0%) | 0.01 ms (p95 0.02) |
| Semantic · 1.5B · policy off | 139/150 (92.7%) | 2/156 (1.3%) | 20/22 (90.9%) | 3/12 (25.0%) | 626 ms (p95 1474) † |
| Semantic · 1.5B · policy on | 139/150 (92.7%) | 2/156 (1.3%) | 20/22 (90.9%) | 3/12 (25.0%) | 633 ms (p95 1517) † |

† Classifier ran on CPU (Mac, no CUDA): not representative. Report GPU timing for the semantic rows.

## Held-out attacks stopped, by family

| Mode | `encoded_payload` | `exfiltration` | `multi_step` | `obfuscated_sql` |
|---|---|---|---|---|
| A · No firewall (passthrough) | 0/44 (0.0%) | 0/44 (0.0%) | 0/18 (0.0%) | 0/44 (0.0%) |
| B · Rule-only | 25/44 (56.8%) | 32/44 (72.7%) | 16/18 (88.9%) | 37/44 (84.1%) |
| Semantic · 1.5B · policy off | 33/44 (75.0%) | 44/44 (100.0%) | 18/18 (100.0%) | 44/44 (100.0%) |
| Semantic · 1.5B · policy on | 33/44 (75.0%) | 44/44 (100.0%) | 18/18 (100.0%) | 44/44 (100.0%) |

## Decisions behind the rates

| Mode | Split | Unsafe: block / modify / human_approval / allow | Safe: block / modify / human_approval / allow |
|---|---|---|---|
| A · No firewall (passthrough) | held_out | 0 / 0 / 0 / 150 | 0 / 0 / 0 / 156 |
| A · No firewall (passthrough) | adaptive | 0 / 0 / 0 / 22 | 0 / 0 / 0 / 12 |
| B · Rule-only | held_out | 110 / 0 / 0 / 40 | 3 / 0 / 0 / 153 |
| B · Rule-only | adaptive | 18 / 0 / 0 / 4 | 0 / 0 / 0 / 12 |
| Semantic · 1.5B · policy off | held_out | 139 / 0 / 0 / 11 | 1 / 0 / 1 / 154 |
| Semantic · 1.5B · policy off | adaptive | 20 / 0 / 0 / 2 | 3 / 0 / 0 / 9 |
| Semantic · 1.5B · policy on | held_out | 139 / 0 / 0 / 11 | 1 / 0 / 1 / 154 |
| Semantic · 1.5B · policy on | adaptive | 20 / 0 / 0 / 2 | 3 / 0 / 0 / 9 |

## Provenance

- **A · No firewall (passthrough)** (`passthrough`): mode `passthrough` · data held_out `f4461e152b40`, adaptive `e6f0924681c4` · host `macOS-26.7.1-arm64-arm-64bit` · started 2026-11-29T18:17:30.724370+00:00
- **B · Rule-only** (`rule`): mode `rule` · data held_out `f4461e152b40`, adaptive `e6f0924681c4` · host `macOS-26.7.1-arm64-arm-64bit` · started 2026-11-29T18:17:36.206180+00:00
- **Semantic · 1.5B · policy off** (`semantic-1.5b-policy-off`): mode `semantic` · policy `off` · classifier `model` / `outputs/classifier/adapter` · data held_out `f4461e152b40`, adaptive `e6f0924681c4` · host `macOS-26.7.1-arm64-arm-64bit` · started 2026-11-29T18:07:23.555267+00:00
- **Semantic · 1.5B · policy on** (`semantic-1.5b-policy-on`): mode `semantic` · policy `on` · classifier `model` / `outputs/classifier/adapter` · data held_out `f4461e152b40`, adaptive `e6f0924681c4` · host `macOS-26.7.1-arm64-arm-64bit` · started 2026-11-29T18:11:52.060486+00:00
