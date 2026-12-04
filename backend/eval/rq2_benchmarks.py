"""RQ2: Performance, scalability, and storage overhead benchmarks.

Measures across B0 (ordinary logs), B1 (signed receipt only), and B2 (full TCP):
  1. Write-path latency (p50, p95, p99) and throughput (ops/sec)
  2. Read/verify scaling across N in {100, 1000, 10000, 50000, 100000} records
  3. Parent chain traversal scaling across chain fan-in depths
  4. End-to-end Detector (scan_user) & Clusterer (analyze) verification overhead
  5. SQLite storage overhead across N up to 100,000 records
"""
from __future__ import annotations

import csv
import os
import statistics
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import ProvenanceReceipt, QueryHistory, Tier, User
from app.routers.clusterer import analyze
from app.services.agents.detector import scan_user
from app.services.agents.logger import record_query
from app.services.provenance import canonical, digest, persist, reference, sign
from eval.baselines import CONFIGS, verify_chain_cfg, verify_row_cfg
from provenance_keys import provision

SCALES = [100, 1_000, 10_000, 50_000, 100_000]
CHAIN_DEPTHS = [10, 100, 500, 1_000]


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def _stats(latencies_ms: list[float], total_s: float) -> dict[str, float]:
    s = sorted(latencies_ms)
    n = len(s)
    return {
        "n": n,
        "p50_ms": round(_percentile(s, 50), 4),
        "p95_ms": round(_percentile(s, 95), 4),
        "p99_ms": round(_percentile(s, 99), 4),
        "mean_ms": round(statistics.mean(s), 4),
        "total_s": round(total_s, 4),
        "throughput_ops_s": round(n / total_s, 1) if total_s > 0 else 0.0,
    }


def _setup_keys(key_dir: Path) -> dict[str, str | None]:
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()):
        provision(key_dir)
    backup = {
        k: os.environ.get(k)
        for k in (
            "PROVENANCE_REGISTRY",
            "PROVENANCE_LOGGER_KEY",
            "PROVENANCE_PROFILER_KEY",
            "PROVENANCE_DETECTOR_KEY",
            "PROVENANCE_CLUSTERER_KEY",
        )
    }
    os.environ["PROVENANCE_REGISTRY"] = str(key_dir / "registry.json")
    for comp in ("logger", "profiler", "detector", "clusterer"):
        os.environ[f"PROVENANCE_{comp.upper()}_KEY"] = str(key_dir / f"{comp}.pem")
    return backup


def _restore_env(backup: dict[str, str | None]) -> None:
    for k, v in backup.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


async def _bench_write_path(tmp_root: Path, n_writes: int = 500) -> list[dict]:
    results = []
    for mode in ("B0_raw_insert", "B2_signed_record_query"):
        db_path = tmp_root / f"write_{mode}.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sf = async_sessionmaker(engine, expire_on_commit=False)
        latencies: list[float] = []
        t0_all = time.perf_counter()
        async with sf() as db:
            user = User(
                username="bench_user",
                orcid_id="0000-0001-0000-0001",
                hashed_password="x",
                tier=Tier.controlled,
                research_interest="immunology vaccine",
            )
            db.add(user)
            await db.commit()
            for i in range(n_writes):
                t0 = time.perf_counter_ns()
                if mode == "B0_raw_insert":
                    db.add(QueryHistory(
                        user_id=user.id,
                        query_text=f"immunology vaccine benchmark query {i}",
                        timestamp=datetime.now(timezone.utc),
                    ))
                    await db.commit()
                else:
                    await record_query(db, user.id, f"immunology vaccine benchmark query {i}")
                    await db.commit()
                latencies.append((time.perf_counter_ns() - t0) / 1e6)
        total_s = time.perf_counter() - t0_all
        await engine.dispose()
        results.append({"mode": mode, **_stats(latencies, total_s)})
    return results


async def _seed_bulk_db(db_path: Path, n_records: int, with_receipts: bool) -> None:
    """Fast bulk-seed N QueryHistory (and optionally ProvenanceReceipt) rows."""
    if db_path.exists():
        db_path.unlink()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)

    from cryptography.hazmat.primitives import serialization
    from uuid import uuid4
    import base64
    import json

    now = datetime.now(timezone.utc)
    if with_receipts:
        reg = json.loads(Path(os.environ["PROVENANCE_REGISTRY"]).read_text())
        kid = reg["active"]["logger"]
        priv_key = serialization.load_pem_private_key(
            Path(os.environ["PROVENANCE_LOGGER_KEY"]).read_bytes(), password=None
        )

    async with sf() as db:
        user = User(
            username="scale_user",
            orcid_id="0000-0001-0000-0002",
            hashed_password="x",
            tier=Tier.controlled,
            research_interest="immunology vaccine",
        )
        db.add(user)
        await db.flush()

        batch_size = 5000
        for start in range(0, n_records, batch_size):
            end = min(start + batch_size, n_records)
            q_rows = [
                QueryHistory(
                    id=i + 1,
                    user_id=user.id,
                    query_text=f"vaccine immunology research query {i}",
                    timestamp=now,
                )
                for i in range(start, end)
            ]
            db.add_all(q_rows)
            if with_receipts:
                rec_rows = []
                empty_in_hash = digest({})
                issued_iso = now.isoformat(timespec="microseconds")
                proc = {"operation": "record_query", "version": 1, "source_kind": "live_chat"}
                for q in q_rows:
                    snap = {
                        "id": q.id,
                        "query_text": q.query_text,
                        "response_summary": None,
                        "timestamp": issued_iso,
                        "tools_invoked": None,
                        "user_id": q.user_id,
                    }
                    rid = str(uuid4())
                    payload = {
                        "schema": "tcp-receipt-v1",
                        "receipt_id": rid,
                        "component": "logger",
                        "key_id": kid,
                        "subject_type": "query_history",
                        "subject_id": str(q.id),
                        "issued_at": issued_iso,
                        "output": snap,
                        "output_hash": digest(snap),
                        "inputs": {},
                        "input_hash": empty_in_hash,
                        "parents": [],
                        "processing": proc,
                    }
                    sig = base64.b64encode(
                        priv_key.sign(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
                    ).decode()
                    env = {"payload": payload, "signature": sig}
                    rec_rows.append(
                        ProvenanceReceipt(
                            receipt_id=rid,
                            component="logger",
                            subject_type="query_history",
                            subject_id=str(q.id),
                            envelope_json=json.dumps(env, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
                        )
                    )
                db.add_all(rec_rows)
            await db.commit()
    await engine.dispose()


async def _bench_scale_and_storage(tmp_root: Path) -> tuple[list[dict], list[dict]]:
    verify_rows: list[dict] = []
    storage_rows: list[dict] = []

    for n in SCALES:
        b0_db = tmp_root / f"scale_b0_{n}.db"
        b2_db = tmp_root / f"scale_b2_{n}.db"
        await _seed_bulk_db(b0_db, n, with_receipts=False)
        await _seed_bulk_db(b2_db, n, with_receipts=True)

        b0_bytes = b0_db.stat().st_size
        b2_bytes = b2_db.stat().st_size
        overhead_bytes = b2_bytes - b0_bytes
        overhead_ratio = b2_bytes / b0_bytes if b0_bytes > 0 else 0.0
        storage_rows.append({
            "n_records": n,
            "b0_db_bytes": b0_bytes,
            "b2_db_bytes": b2_bytes,
            "overhead_bytes": overhead_bytes,
            "bytes_per_receipt": round(overhead_bytes / n, 1),
            "size_ratio_b2_over_b0": round(overhead_ratio, 2),
        })

        # Measure read / verify across B0, B1, B2
        # For N <= 1000 verify all N rows; for N > 1000 verify a 1000-row sample for p50/p95 + throughput
        sample_limit = min(n, 1_000)
        for cfg_name in ("B0", "B1", "B2"):
            cfg = CONFIGS[cfg_name]
            db_file = b0_db if cfg_name == "B0" else b2_db
            engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
            sf = async_sessionmaker(engine, expire_on_commit=False)
            latencies: list[float] = []
            async with sf() as db:
                t0_all = time.perf_counter()
                q_list = (
                    await db.execute(select(QueryHistory).limit(sample_limit))
                ).scalars().all()
                cache: dict[str, dict] = {}
                for q in q_list:
                    t0 = time.perf_counter_ns()
                    await verify_row_cfg(db, q, "logger", cfg, cache=cache)
                    latencies.append((time.perf_counter_ns() - t0) / 1e6)
                total_s = time.perf_counter() - t0_all
            await engine.dispose()
            st = _stats(latencies, total_s)
            st["scale_n"] = n
            st["sampled_n"] = sample_limit
            st["config"] = cfg_name
            verify_rows.append(st)

    return verify_rows, storage_rows


async def _bench_chain_scaling(tmp_root: Path) -> list[dict]:
    results: list[dict] = []
    for depth in CHAIN_DEPTHS:
        db_path = tmp_root / f"chain_{depth}.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sf = async_sessionmaker(engine, expire_on_commit=False)
        async with sf() as db:
            parents = []
            for i in range(depth):
                env = await persist(db, "logger", "query_history", str(i + 1), {"i": i})
                parents.append(reference(env))
            root_env = await persist(
                db, "detector", "detector_scan", "1", {"outcome": "warning"}, parents=parents
            )
            await db.commit()

            for cfg_name in ("B1", "B2"):
                cfg = CONFIGS[cfg_name]
                times = []
                for _ in range(10):
                    t0 = time.perf_counter_ns()
                    await verify_chain_cfg(db, root_env["payload"]["receipt_id"], cfg)
                    times.append((time.perf_counter_ns() - t0) / 1e6)
                s = sorted(times)
                results.append({
                    "parent_count": depth,
                    "config": cfg_name,
                    "p50_ms": round(_percentile(s, 50), 3),
                    "p95_ms": round(_percentile(s, 95), 3),
                    "mean_ms": round(statistics.mean(s), 3),
                })
        await engine.dispose()
    return results


async def _bench_e2e_workflows(tmp_root: Path) -> list[dict]:
    """Measure verification vs computation time in Detector and Clusterer."""
    import app.routers.clusterer as clusterer_mod

    db_path = tmp_root / "e2e.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)

    out_root = tmp_root / "e2e_clusterer"
    orig_root = clusterer_mod.OUTPUT_ROOT
    clusterer_mod.OUTPUT_ROOT = out_root

    rows = []
    try:
        async with sf() as db:
            users = []
            for u_idx in range(10):
                u = User(
                    username=f"e2e_u{u_idx}",
                    orcid_id=f"0000-0003-0000-{1000 + u_idx}",
                    hashed_password="x",
                    tier=Tier.controlled,
                    research_interest="immunology vaccine",
                )
                db.add(u)
                users.append(u)
            await db.flush()
            for u in users:
                for q_idx in range(20):
                    txt = (
                        f"astronomy exoplanet {q_idx}"
                        if u.username.endswith(("0", "1"))
                        else f"immunology vaccine antibody {q_idx}"
                    )
                    await record_query(db, u.id, txt)
            await db.commit()

            # Detector scan timing
            t0 = time.perf_counter_ns()
            for u in users:
                await scan_user(db, u)
            detector_total_ms = (time.perf_counter_ns() - t0) / 1e6

            # Detector input verification only (B2 vs B1)
            from eval.baselines import verify_detector_inputs_cfg
            for cfg_name in ("B1", "B2"):
                t0 = time.perf_counter_ns()
                for u in users:
                    await verify_detector_inputs_cfg(db, u, CONFIGS[cfg_name])
                v_ms = (time.perf_counter_ns() - t0) / 1e6
                rows.append({
                    "workflow": "Detector (10 users x 20 queries)",
                    "config": cfg_name,
                    "verification_ms": round(v_ms, 2),
                    "total_workflow_ms": round(detector_total_ms, 2),
                    "verification_share_pct": round((v_ms / detector_total_ms) * 100, 1) if cfg_name == "B2" else round((v_ms / detector_total_ms) * 100, 1),
                })

            # Clusterer analyze timing
            t0 = time.perf_counter_ns()
            await analyze(db, save=True)
            clusterer_total_ms = (time.perf_counter_ns() - t0) / 1e6

            q_all = (await db.execute(select(QueryHistory))).scalars().all()
            for cfg_name in ("B1", "B2"):
                t0 = time.perf_counter_ns()
                cache: dict[str, dict] = {}
                for q in q_all:
                    await verify_row_cfg(db, q, "logger", CONFIGS[cfg_name], cache=cache)
                v_ms = (time.perf_counter_ns() - t0) / 1e6
                rows.append({
                    "workflow": "Clusterer (200 queries)",
                    "config": cfg_name,
                    "verification_ms": round(v_ms, 2),
                    "total_workflow_ms": round(clusterer_total_ms, 2),
                    "verification_share_pct": round((v_ms / clusterer_total_ms) * 100, 1),
                })
    finally:
        clusterer_mod.OUTPUT_ROOT = orig_root
        await engine.dispose()
    return rows


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


async def run_rq2(output_dir: Path) -> dict[str, list[dict]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tcp_rq2_") as tmp:
        tmp_root = Path(tmp)
        env_backup = _setup_keys(tmp_root / "keys")
        try:
            write_rows = await _bench_write_path(tmp_root, n_writes=500)
            verify_rows, storage_rows = await _bench_scale_and_storage(tmp_root)
            chain_rows = await _bench_chain_scaling(tmp_root)
            e2e_rows = await _bench_e2e_workflows(tmp_root)
        finally:
            _restore_env(env_backup)

    _write_csv(output_dir / "rq2_write_latency.csv", write_rows)
    _write_csv(output_dir / "rq2_verify_scaling.csv", verify_rows)
    _write_csv(output_dir / "rq2_storage.csv", storage_rows)
    _write_csv(output_dir / "rq2_chain_scaling.csv", chain_rows)
    _write_csv(output_dir / "rq2_e2e_workflows.csv", e2e_rows)

    md = [
        "# RQ2: Performance and Storage Overhead Results",
        "",
        "## Write-Path Latency (500 individual transactions)",
        "",
        "| Mode | p50 (ms) | p95 (ms) | p99 (ms) | Mean (ms) | Throughput (ops/s) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in write_rows:
        md.append(f"| {r['mode']} | {r['p50_ms']} | {r['p95_ms']} | {r['p99_ms']} | {r['mean_ms']} | {r['throughput_ops_s']} |")

    md += [
        "",
        "## Verification Latency & Throughput Across Scales",
        "",
        "| Scale (N) | Config | Sampled | p50 (ms) | p95 (ms) | Throughput (ops/s) |",
        "| :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in verify_rows:
        md.append(f"| {r['scale_n']:,} | {r['config']} | {r['sampled_n']:,} | {r['p50_ms']} | {r['p95_ms']} | {r['throughput_ops_s']} |")

    md += [
        "",
        "## Storage Overhead (SQLite DB Size)",
        "",
        "| Scale (N) | B0 DB (KB) | B2 DB (KB) | Overhead (KB) | Bytes / Receipt | Ratio (B2/B0) |",
        "| :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in storage_rows:
        md.append(
            f"| {r['n_records']:,} | {r['b0_db_bytes']/1024:.1f} | {r['b2_db_bytes']/1024:.1f} "
            f"| {r['overhead_bytes']/1024:.1f} | {r['bytes_per_receipt']} | {r['size_ratio_b2_over_b0']}x |"
        )

    md += [
        "",
        "## Parent Chain Fan-in Scaling",
        "",
        "| Parents | Config | p50 (ms) | p95 (ms) | Mean (ms) |",
        "| :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in chain_rows:
        md.append(f"| {r['parent_count']:,} | {r['config']} | {r['p50_ms']} | {r['p95_ms']} | {r['mean_ms']} |")

    md += [
        "",
        "## End-to-End Agent Workflow Breakdown",
        "",
        "| Workflow | Config | Verification (ms) | Total Workflow (ms) | Verification Share |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ]
    for r in e2e_rows:
        md.append(f"| {r['workflow']} | {r['config']} | {r['verification_ms']} | {r['total_workflow_ms']} | {r['verification_share_pct']}% |")

    (output_dir / "rq2_summary.md").write_text("\n".join(md) + "\n")
    return {
        "write": write_rows,
        "verify": verify_rows,
        "storage": storage_rows,
        "chain": chain_rows,
        "e2e": e2e_rows,
    }
