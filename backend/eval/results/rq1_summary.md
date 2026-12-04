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
