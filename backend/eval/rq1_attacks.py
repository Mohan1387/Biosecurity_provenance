"""RQ1 & RQ3: Security effectiveness and ablation evaluation across B0, B1, B2.

Executes 10 controlled scenarios (9 attack scenarios + 1 benign workflow
control) for multiple trials each against all verification configurations,
recording rejection rates, false-positive rates, and IntegrityError reasons.
"""
from __future__ import annotations

import copy
import csv
import json
import os
import random
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import (
    ProvenanceReceipt,
    QueryHistory,
    Tier,
    User,
    WarningStatus,
)
from app.routers.clusterer import analyze
from app.services.agents.detector import scan_user
from app.services.agents.logger import record_query
from app.services.provenance import IntegrityError, sign_row
from eval.baselines import (
    CONFIGS,
    VerificationConfig,
    verify_detector_inputs_cfg,
    verify_row_cfg,
    verify_run_cfg,
)
from provenance_keys import provision


@dataclass(frozen=True)
class AttackScenario:
    code: str
    name: str
    expected_b2: str  # "REJECT" or "ACCEPT"
    description: str


SCENARIOS: list[AttackScenario] = [
    AttackScenario("A1", "Live DB row tampering", "REJECT", "Modify QueryHistory.query_text in DB without updating ProvenanceReceipt"),
    AttackScenario("A2", "Unsigned / injected DB row", "REJECT", "Insert QueryHistory row directly into DB with no ProvenanceReceipt"),
    AttackScenario("A3", "Receipt payload tampering", "REJECT", "Modify envelope_json output in ProvenanceReceipt without re-signing"),
    AttackScenario("A4", "Cross-component signer spoofing", "REJECT", "Sign QueryHistory row using profiler key instead of logger key"),
    AttackScenario("A5", "Revoked key acceptance", "REJECT", "Revoke signing key in trust registry after receipt issuance"),
    AttackScenario("A6", "Historical parent tampering", "REJECT", "Tamper parent QueryHistory receipt after downstream UserWarning is signed"),
    AttackScenario("A7", "Missing parent / broken chain", "REJECT", "Delete parent QueryHistory receipt from ProvenanceReceipt table"),
    AttackScenario("A8", "Subject binding mismatch", "REJECT", "Alter ProvenanceReceipt.subject_id metadata in DB"),
    AttackScenario("A9", "Clusterer artifact tampering", "REJECT", "Modify summary_report.json on disk after signed clusterer run"),
    AttackScenario("A10", "Benign workflow mutation (FP control)", "ACCEPT", "Update UserWarning.status='reviewed' and reviewed_by=1"),
]


def _setup_keys(key_dir: Path) -> tuple[dict[str, str | None], str]:
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()):
        provision(key_dir)
    env_backup = {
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
    orig_registry = (key_dir / "registry.json").read_text()
    return env_backup, orig_registry


def _restore_env(env_backup: dict[str, str | None]) -> None:
    for k, v in env_backup.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


async def _new_memory_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, session_factory


async def _seed_user_and_queries(db, rng: random.Random, n_queries: int = 5, off_topic: bool = True):
    suffix = rng.randint(1000, 999999)
    user = User(
        username=f"user_{suffix}",
        orcid_id=f"0000-0001-{rng.randint(1000,9999)}-{rng.randint(1000,9999)}",
        hashed_password="unused",
        tier=Tier.controlled,
        research_interest="immunology vaccine lipid nanoparticle",
    )
    db.add(user)
    await db.flush()
    queries = []
    for i in range(n_queries):
        text = (
            f"astronomy exoplanet telescope orbit {i}_{rng.randint(1,9999)}"
            if off_topic
            else f"immunology vaccine antibody response {i}_{rng.randint(1,9999)}"
        )
        q = await record_query(db, user.id, text)
        queries.append(q)
    await db.commit()
    return user, queries


async def _run_single_trial(
    scenario_code: str,
    cfg: VerificationConfig,
    trial_idx: int,
    rng: random.Random,
    tmp_root: Path,
    key_dir: Path,
    orig_registry: str,
) -> tuple[bool, str]:
    """Return (rejected: bool, reason: str)."""
    engine, session_factory = await _new_memory_session()
    try:
        async with session_factory() as db:
            if scenario_code == "A1":
                user, queries = await _seed_user_and_queries(db, rng, n_queries=5, off_topic=False)
                target = rng.choice(queries)
                target.query_text = f"tampered restricted pathogen {trial_idx}"
                await db.flush()
                try:
                    await verify_detector_inputs_cfg(db, user, cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            elif scenario_code == "A2":
                user, _ = await _seed_user_and_queries(db, rng, n_queries=4, off_topic=False)
                injected = QueryHistory(user_id=user.id, query_text=f"injected unsigned query {trial_idx}")
                db.add(injected)
                await db.commit()
                try:
                    await verify_detector_inputs_cfg(db, user, cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            elif scenario_code == "A3":
                user, queries = await _seed_user_and_queries(db, rng, n_queries=1, off_topic=False)
                q = queries[0]
                rec = (await db.execute(select(ProvenanceReceipt).where(
                    ProvenanceReceipt.subject_type == "query_history",
                    ProvenanceReceipt.subject_id == str(q.id),
                ))).scalar_one()
                env_json = json.loads(rec.envelope_json)
                env_json["payload"]["output"]["query_text"] = f"tampered_receipt_{trial_idx}"
                rec.envelope_json = json.dumps(env_json)
                await db.flush()
                try:
                    await verify_row_cfg(db, q, "logger", cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            elif scenario_code == "A4":
                user = User(
                    username=f"spoof_{trial_idx}",
                    orcid_id=f"0000-0002-{rng.randint(1000,9999)}-{rng.randint(1000,9999)}",
                    hashed_password="unused",
                    tier=Tier.open,
                    research_interest="immunology",
                )
                db.add(user)
                await db.flush()
                q = QueryHistory(user_id=user.id, query_text=f"spoofed query {trial_idx}")
                db.add(q)
                await sign_row(db, q, "profiler", processing={"operation": "spoof", "version": 1})
                await db.commit()
                try:
                    await verify_row_cfg(db, q, "logger", cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            elif scenario_code == "A5":
                _, queries = await _seed_user_and_queries(db, rng, n_queries=1, off_topic=False)
                q = queries[0]
                reg_path = key_dir / "registry.json"
                trust = json.loads(reg_path.read_text())
                kid = trust["active"]["logger"]
                trust["keys"][kid]["status"] = "revoked"
                reg_path.write_text(json.dumps(trust))
                try:
                    await verify_row_cfg(db, q, "logger", cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            elif scenario_code == "A6":
                user, queries = await _seed_user_and_queries(db, rng, n_queries=5, off_topic=True)
                warning = await scan_user(db, user)
                assert warning is not None
                target_q = rng.choice(queries)
                parent_rec = (await db.execute(select(ProvenanceReceipt).where(
                    ProvenanceReceipt.subject_type == "query_history",
                    ProvenanceReceipt.subject_id == str(target_q.id),
                ))).scalar_one()
                parent_rec.envelope_json = parent_rec.envelope_json.replace("astronomy", "tampered")
                await db.flush()
                try:
                    await verify_row_cfg(db, warning, "detector", cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            elif scenario_code == "A7":
                user, queries = await _seed_user_and_queries(db, rng, n_queries=5, off_topic=True)
                warning = await scan_user(db, user)
                assert warning is not None
                target_q = rng.choice(queries)
                parent_rec = (await db.execute(select(ProvenanceReceipt).where(
                    ProvenanceReceipt.subject_type == "query_history",
                    ProvenanceReceipt.subject_id == str(target_q.id),
                ))).scalar_one()
                await db.delete(parent_rec)
                await db.flush()
                try:
                    await verify_row_cfg(db, warning, "detector", cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            elif scenario_code == "A8":
                _, queries = await _seed_user_and_queries(db, rng, n_queries=1, off_topic=False)
                q = queries[0]
                rec = (await db.execute(select(ProvenanceReceipt).where(
                    ProvenanceReceipt.subject_type == "query_history",
                    ProvenanceReceipt.subject_id == str(q.id),
                ))).scalar_one()
                # Create a second query row pointing to the same altered subject_id so verify_row finds it
                rec.subject_id = str(q.id + 999)
                await db.flush()
                q_fake = copy.copy(q)
                q_fake.id = q.id + 999
                try:
                    await verify_row_cfg(db, q_fake, "logger", cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            elif scenario_code == "A9":
                import app.routers.clusterer as clusterer_mod

                out_root = tmp_root / f"clusterer_{cfg.name}_{trial_idx}"
                orig_root = clusterer_mod.OUTPUT_ROOT
                clusterer_mod.OUTPUT_ROOT = out_root
                try:
                    await _seed_user_and_queries(db, rng, n_queries=3, off_topic=False)
                    result = await analyze(db, save=True)
                    run_id = result["run_id"]
                    artifact = out_root / run_id / "summary_report.json"
                    artifact.write_text(json.dumps({"tampered": trial_idx}))
                    try:
                        await verify_run_cfg(db, run_id, out_root, cfg)
                        return False, "accepted"
                    except IntegrityError as exc:
                        return True, exc.reason
                finally:
                    clusterer_mod.OUTPUT_ROOT = orig_root

            elif scenario_code == "A10":
                user, _ = await _seed_user_and_queries(db, rng, n_queries=5, off_topic=True)
                warning = await scan_user(db, user)
                assert warning is not None
                warning.status = WarningStatus.reviewed
                warning.reviewed_by = 1
                await db.commit()
                try:
                    await verify_row_cfg(db, warning, "detector", cfg)
                    return False, "accepted"
                except IntegrityError as exc:
                    return True, exc.reason

            else:
                raise ValueError(f"Unknown scenario: {scenario_code}")
    finally:
        await engine.dispose()
        if scenario_code == "A5":
            (key_dir / "registry.json").write_text(orig_registry)


async def run_rq1(output_dir: Path, trials: int = 20, seed: int = 42) -> list[dict]:
    """Run all RQ1/RQ3 attack scenarios across all configs and write CSV + Markdown."""
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    rows: list[dict] = []

    with tempfile.TemporaryDirectory(prefix="tcp_rq1_") as tmp:
        tmp_root = Path(tmp)
        key_dir = tmp_root / "keys"
        env_backup, orig_registry = _setup_keys(key_dir)
        try:
            for scenario in SCENARIOS:
                for cfg_name, cfg in CONFIGS.items():
                    rejected = 0
                    reasons: Counter[str] = Counter()
                    for t in range(trials):
                        is_rejected, reason = await _run_single_trial(
                            scenario.code, cfg, t, rng, tmp_root, key_dir, orig_registry
                        )
                        if is_rejected:
                            rejected += 1
                        reasons[reason] += 1
                    accepted = trials - rejected
                    det_rate = (rejected / trials) * 100.0 if scenario.expected_b2 == "REJECT" else 0.0
                    fp_rate = (rejected / trials) * 100.0 if scenario.expected_b2 == "ACCEPT" else 0.0
                    rows.append({
                        "scenario": scenario.code,
                        "scenario_name": scenario.name,
                        "expected": scenario.expected_b2,
                        "config": cfg_name,
                        "trials": trials,
                        "rejected": rejected,
                        "accepted": accepted,
                        "detection_rate_pct": round(det_rate, 1),
                        "false_positive_rate_pct": round(fp_rate, 1),
                        "observed_reasons": "; ".join(f"{k}({v})" for k, v in reasons.most_common()),
                    })
        finally:
            _restore_env(env_backup)

    csv_path = output_dir / "rq1_results.csv"
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    # Build pivot Markdown table: Scenarios x Configs
    cfg_order = list(CONFIGS.keys())
    lookup = {(r["scenario"], r["config"]): r for r in rows}
    md_lines = [
        "# RQ1 & RQ3: Security Effectiveness and Ablation Results",
        "",
        f"Trials per cell: **{trials}** (seed={seed}). Values show **Rejected / Trials** (Detection Rate for A1–A9, False Positive Rate for A10).",
        "",
        "| Scenario | Expected | " + " | ".join(cfg_order) + " |",
        "| :--- | :---: | " + " | ".join([":---:"] * len(cfg_order)) + " |",
    ]
    for s in SCENARIOS:
        cells = []
        for c in cfg_order:
            r = lookup[(s.code, c)]
            cells.append(f"{r['rejected']}/{r['trials']}")
        md_lines.append(f"| **{s.code}**: {s.name} | {s.expected_b2} | " + " | ".join(cells) + " |")

    (output_dir / "rq1_summary.md").write_text("\n".join(md_lines) + "\n")
    return rows
