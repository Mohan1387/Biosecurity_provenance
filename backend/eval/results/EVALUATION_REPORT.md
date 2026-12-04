# TCP Experimental Evaluation Report

## Reproducibility Metadata
- **Generated (UTC)**: `2026-12-04T20:45:59.900761+00:00`
- **Git Commit**: `cf35d4a`
- **Python / SQLite**: `3.14.5` / `3.53.1`
- **Platform / CPUs**: `macOS-15.7.9-arm64-arm-64bit-Mach-O` (10 CPUs)
- **Command**: `python -m eval.run_all --output eval/results --trials 20 --seed 42`

---

# RQ1 & RQ3: Security Effectiveness and Ablation Results

Trials per cell: **20** (seed=42). Values show **Rejected / Trials** (Detection Rate for A1–A9, False Positive Rate for A10).

| Scenario | Expected | B0 | B1 | B2 | B2_no_live_record | B2_no_chain | B2_no_signer_check | B2_no_revocation | B2_no_artifact_check |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **A1**: Live DB row tampering | REJECT | 0/20 | 0/20 | 20/20 | 0/20 | 20/20 | 20/20 | 20/20 | 20/20 |
| **A2**: Unsigned / injected DB row | REJECT | 0/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 |
| **A3**: Receipt payload tampering | REJECT | 0/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 |
| **A4**: Cross-component signer spoofing | REJECT | 0/20 | 20/20 | 20/20 | 20/20 | 20/20 | 0/20 | 20/20 | 20/20 |
| **A5**: Revoked key acceptance | REJECT | 0/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 | 0/20 | 20/20 |
| **A6**: Historical parent tampering | REJECT | 0/20 | 0/20 | 20/20 | 20/20 | 0/20 | 20/20 | 20/20 | 20/20 |
| **A7**: Missing parent / broken chain | REJECT | 0/20 | 0/20 | 20/20 | 20/20 | 0/20 | 20/20 | 20/20 | 20/20 |
| **A8**: Subject binding mismatch | REJECT | 0/20 | 0/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 |
| **A9**: Clusterer artifact tampering | REJECT | 0/20 | 0/20 | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 | 0/20 |
| **A10**: Benign workflow mutation (FP control) | ACCEPT | 0/20 | 0/20 | 0/20 | 0/20 | 0/20 | 0/20 | 0/20 | 0/20 |

---

# RQ2: Performance and Storage Overhead Results

## Write-Path Latency (500 individual transactions)

| Mode | p50 (ms) | p95 (ms) | p99 (ms) | Mean (ms) | Throughput (ops/s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| B0_raw_insert | 0.7003 | 4.4483 | 5.6679 | 1.054 | 945.5 |
| B2_signed_record_query | 1.4174 | 2.0267 | 4.9232 | 1.5785 | 632.2 |

## Verification Latency & Throughput Across Scales

| Scale (N) | Config | Sampled | p50 (ms) | p95 (ms) | Throughput (ops/s) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 100 | B0 | 100 | 0.0002 | 0.0002 | 55532.4 |
| 100 | B1 | 100 | 0.9211 | 1.2406 | 1022.2 |
| 100 | B2 | 100 | 0.9739 | 1.41 | 948.0 |
| 1,000 | B0 | 1,000 | 0.0002 | 0.0002 | 186709.4 |
| 1,000 | B1 | 1,000 | 1.0116 | 1.4112 | 825.0 |
| 1,000 | B2 | 1,000 | 1.0836 | 1.6771 | 836.0 |
| 10,000 | B0 | 1,000 | 0.0002 | 0.0002 | 149896.0 |
| 10,000 | B1 | 1,000 | 5.2483 | 6.3458 | 183.7 |
| 10,000 | B2 | 1,000 | 5.0291 | 5.7659 | 196.6 |
| 50,000 | B0 | 1,000 | 0.0002 | 0.0002 | 124435.5 |
| 50,000 | B1 | 1,000 | 21.819 | 27.6861 | 44.0 |
| 50,000 | B2 | 1,000 | 21.7662 | 24.6821 | 44.8 |
| 100,000 | B0 | 1,000 | 0.0002 | 0.0002 | 86422.6 |
| 100,000 | B1 | 1,000 | 42.1325 | 46.2062 | 23.2 |
| 100,000 | B2 | 1,000 | 42.1726 | 47.8584 | 23.3 |

## Storage Overhead (SQLite DB Size)

| Scale (N) | B0 DB (KB) | B2 DB (KB) | Overhead (KB) | Bytes / Receipt | Ratio (B2/B0) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 100 | 104.0 | 212.0 | 108.0 | 1105.9 | 2.04x |
| 1,000 | 180.0 | 1264.0 | 1084.0 | 1110.0 | 7.02x |
| 10,000 | 940.0 | 11812.0 | 10872.0 | 1113.3 | 12.57x |
| 50,000 | 4396.0 | 58848.0 | 54452.0 | 1115.2 | 13.39x |
| 100,000 | 8752.0 | 117788.0 | 109036.0 | 1116.5 | 13.46x |

## Parent Chain Fan-in Scaling

| Parents | Config | p50 (ms) | p95 (ms) | Mean (ms) |
| :---: | :---: | :---: | :---: | :---: |
| 10 | B1 | 0.483 | 0.979 | 0.561 |
| 10 | B2 | 5.595 | 5.836 | 5.535 |
| 100 | B1 | 0.753 | 1.033 | 0.774 |
| 100 | B2 | 50.584 | 60.718 | 52.635 |
| 500 | B1 | 1.627 | 2.041 | 1.685 |
| 500 | B2 | 250.898 | 261.215 | 252.401 |
| 1,000 | B1 | 2.563 | 3.068 | 2.6 |
| 1,000 | B2 | 484.644 | 513.782 | 489.334 |

## End-to-End Agent Workflow Breakdown

| Workflow | Config | Verification (ms) | Total Workflow (ms) | Verification Share |
| :--- | :---: | :---: | :---: | :---: |
| Detector (10 users x 20 queries) | B1 | 213.73 | 246.16 | 86.8% |
| Detector (10 users x 20 queries) | B2 | 218.33 | 246.16 | 88.7% |
| Clusterer (200 queries) | B1 | 235.63 | 296.9 | 79.4% |
| Clusterer (200 queries) | B2 | 212.32 | 296.9 | 71.5% |

---

## Generated Artifacts
- `environment.json`
- `fig1_rq1_detection_heatmap.svg`
- `fig2_rq2_verify_latency.svg`
- `fig3_rq2_storage_overhead.svg`
- `rq1_results.csv`
- `rq1_summary.md`
- `rq2_chain_scaling.csv`
- `rq2_e2e_workflows.csv`
- `rq2_storage.csv`
- `rq2_summary.md`
- `rq2_verify_scaling.csv`
- `rq2_write_latency.csv`
