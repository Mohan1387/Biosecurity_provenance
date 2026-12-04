"""Single-command reproducible evaluation runner for TCP (RQ1, RQ2, RQ3).

Usage (from `backend/`):
    python -m eval.run_all --output eval/results --trials 20
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from eval.plot_results import generate_all_plots
from eval.rq1_attacks import run_rq1
from eval.rq2_benchmarks import run_rq2


def _collect_environment() -> dict:
    git_sha = None
    try:
        git_sha = (
            subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL)
            .decode()
            .strip()
        )
    except Exception:
        pass
    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "sqlite_version": sqlite3.sqlite_version,
        "git_commit": git_sha,
    }


async def main_async(output_dir: Path, trials: int, seed: int) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    env_info = _collect_environment()
    (output_dir / "environment.json").write_text(json.dumps(env_info, indent=2) + "\n")

    print(f"[1/3] Running RQ1 & RQ3 attack/ablation suite (trials={trials}, seed={seed})...")
    await run_rq1(output_dir, trials=trials, seed=seed)

    print("[2/3] Running RQ2 performance & storage benchmarks (up to N=100,000)...")
    await run_rq2(output_dir)

    print("[3/3] Generating SVG figures and consolidated EVALUATION_REPORT.md...")
    figs = generate_all_plots(output_dir)

    rq1_md = (output_dir / "rq1_summary.md").read_text()
    rq2_md = (output_dir / "rq2_summary.md").read_text()

    report = [
        "# TCP Experimental Evaluation Report",
        "",
        "## Reproducibility Metadata",
        f"- **Generated (UTC)**: `{env_info['timestamp_utc']}`",
        f"- **Git Commit**: `{env_info['git_commit']}`",
        f"- **Python / SQLite**: `{env_info['python_version']}` / `{env_info['sqlite_version']}`",
        f"- **Platform / CPUs**: `{env_info['platform']}` ({env_info['cpu_count']} CPUs)",
        f"- **Command**: `python -m eval.run_all --output {output_dir} --trials {trials} --seed {seed}`",
        "",
        "---",
        "",
        rq1_md,
        "---",
        "",
        rq2_md,
        "---",
        "",
        "## Generated Artifacts",
        *[f"- `{f.name}`" for f in sorted(output_dir.iterdir()) if f.is_file()],
        "",
    ]
    (output_dir / "EVALUATION_REPORT.md").write_text("\n".join(report))
    print(f"Done! Report written to {output_dir / 'EVALUATION_REPORT.md'} ({len(figs)} figures).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run TCP RQ1/RQ2/RQ3 evaluation.")
    parser.add_argument("--output", type=Path, default=Path("eval/results"))
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    asyncio.run(main_async(args.output, args.trials, args.seed))


if __name__ == "__main__":
    main()
