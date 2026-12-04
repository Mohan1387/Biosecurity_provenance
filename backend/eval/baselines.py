"""Baseline and ablation verification modes for TCP evaluation (RQ1 & RQ3).

Maps the production provenance checks in `app.services.provenance` and
`app.routers.provenance` into configurable verification modes:
  - B0 (ordinary_logs): no provenance verification
  - B1 (signed_receipt_only): Ed25519 signature + content hash on stored receipt
      only; skips live-record snapshot check, parent chain traversal, and
      clusterer artifact checks
  - B2 (full_tcp): full TCP verification (receipt + chain + live-record + artifacts)
  - Ablations (B2 minus one check at a time) for RQ3
"""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OrcidProfile, ProvenanceReceipt, QueryHistory, User
from app.services.provenance import (
    COMPONENTS,
    IntegrityError,
    canonical,
    digest,
    registry,
    snapshot,
)

ALLOWED_ARTIFACTS = {
    "persona_report.json",
    "anomaly_report.json",
    "summary_report.json",
    "user_feature_matrix.csv",
    "event_anomalies.csv",
    "user_anomalies.csv",
}


@dataclass(frozen=True)
class VerificationConfig:
    name: str
    label: str
    check_receipt_exists: bool = True
    check_signature: bool = True
    check_component: bool = True
    check_revocation: bool = True
    check_chain: bool = True
    check_live_record: bool = True
    check_artifacts: bool = True


CONFIGS: dict[str, VerificationConfig] = {
    "B0": VerificationConfig(
        name="B0",
        label="B0: Ordinary Logs (No Provenance)",
        check_receipt_exists=False,
        check_signature=False,
        check_component=False,
        check_revocation=False,
        check_chain=False,
        check_live_record=False,
        check_artifacts=False,
    ),
    "B1": VerificationConfig(
        name="B1",
        label="B1: Signed Receipts Only (No Live-Record / No Chain)",
        check_receipt_exists=True,
        check_signature=True,
        check_component=True,
        check_revocation=True,
        check_chain=False,
        check_live_record=False,
        check_artifacts=False,
    ),
    "B2": VerificationConfig(
        name="B2",
        label="B2: Full TCP",
        check_receipt_exists=True,
        check_signature=True,
        check_component=True,
        check_revocation=True,
        check_chain=True,
        check_live_record=True,
        check_artifacts=True,
    ),
    "B2_no_live_record": VerificationConfig(
        name="B2_no_live_record",
        label="Ablation: B2 - Live-Record Check",
        check_live_record=False,
    ),
    "B2_no_chain": VerificationConfig(
        name="B2_no_chain",
        label="Ablation: B2 - Parent Chain & Binding Check",
        check_chain=False,
    ),
    "B2_no_signer_check": VerificationConfig(
        name="B2_no_signer_check",
        label="Ablation: B2 - Component Signer Check",
        check_component=False,
    ),
    "B2_no_revocation": VerificationConfig(
        name="B2_no_revocation",
        label="Ablation: B2 - Key Revocation Check",
        check_revocation=False,
    ),
    "B2_no_artifact_check": VerificationConfig(
        name="B2_no_artifact_check",
        label="Ablation: B2 - Clusterer Artifact Hash Check",
        check_artifacts=False,
    ),
}


def verify_signature_cfg(
    envelope: dict,
    cfg: VerificationConfig,
    expected_component: str | None = None,
) -> dict:
    """Parameterized equivalent of `provenance.verify_signature`."""
    if not cfg.check_signature:
        return envelope.get("payload", {})
    try:
        p = envelope["payload"]
        entry = registry()["keys"][p["key_id"]]
        if p["schema"] != "tcp-receipt-v1" or p["component"] not in COMPONENTS:
            raise IntegrityError("unsupported_receipt")
        if cfg.check_component:
            if entry["component"] != p["component"] or (
                expected_component and p["component"] != expected_component
            ):
                raise IntegrityError("wrong_signer")
        if cfg.check_revocation and entry["status"] not in ("active", "retired"):
            raise IntegrityError("revoked_key")
        public = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(entry["public_key"], validate=True)
        )
        public.verify(
            base64.b64decode(envelope["signature"], validate=True),
            canonical(p),
        )
        if p["output_hash"] != digest(p["output"]) or p["input_hash"] != digest(p["inputs"]):
            raise IntegrityError("content_hash_mismatch")
        return p
    except IntegrityError:
        raise
    except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
        raise IntegrityError("invalid_signature_or_receipt") from exc


async def verify_chain_cfg(
    db: AsyncSession,
    receipt_id: str,
    cfg: VerificationConfig,
    *,
    seen: set[str] | None = None,
    cache: dict[str, dict] | None = None,
) -> dict:
    """Parameterized equivalent of `provenance.verify_chain`."""
    seen = set() if seen is None else seen
    cache = {} if cache is None else cache
    if receipt_id in seen or len(seen) >= 32:
        raise IntegrityError("cyclic_or_excessive_chain", receipt_id)
    if receipt_id in cache:
        return cache[receipt_id]

    row = (
        await db.execute(
            select(ProvenanceReceipt).where(ProvenanceReceipt.receipt_id == receipt_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise IntegrityError("missing_receipt", receipt_id)
    try:
        envelope = json.loads(row.envelope_json)
    except ValueError as exc:
        raise IntegrityError("malformed_receipt", receipt_id) from exc

    p = verify_signature_cfg(envelope, cfg)
    if cfg.check_chain:
        if (p["receipt_id"], p["component"], p["subject_type"], p["subject_id"]) != (
            row.receipt_id,
            row.component,
            row.subject_type,
            row.subject_id,
        ):
            raise IntegrityError("receipt_binding_mismatch", receipt_id)
        for parent in p.get("parents", []):
            result = await verify_chain_cfg(
                db,
                parent["receipt_id"],
                cfg,
                seen=seen | {receipt_id},
                cache=cache,
            )
            if digest(result) != parent["receipt_hash"]:
                raise IntegrityError("parent_hash_mismatch", receipt_id)
    cache[receipt_id] = envelope
    return envelope


async def verify_row_cfg(
    db: AsyncSession,
    row,
    component: str,
    cfg: VerificationConfig,
    *,
    cache: dict[str, dict] | None = None,
) -> dict | None:
    """Parameterized equivalent of `provenance.verify_row`."""
    if not cfg.check_receipt_exists:
        return None
    record = (
        await db.execute(
            select(ProvenanceReceipt)
            .where(
                ProvenanceReceipt.subject_type == row.__tablename__,
                ProvenanceReceipt.subject_id == str(row.id),
            )
            .order_by(ProvenanceReceipt.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if record is None:
        raise IntegrityError("unsigned_input", f"{row.__tablename__}/{row.id}")

    envelope = await verify_chain_cfg(db, record.receipt_id, cfg, cache=cache)
    p = verify_signature_cfg(envelope, cfg, expected_component=component)
    if cfg.check_live_record and p["output_hash"] != digest(snapshot(row)):
        raise IntegrityError("live_record_mismatch", f"{row.__tablename__}/{row.id}")
    return envelope


async def verify_detector_inputs_cfg(
    db: AsyncSession,
    user: User,
    cfg: VerificationConfig,
) -> list[dict | None]:
    """Verify all inputs consumed by `detector.scan_user` under `cfg`."""
    queries = (
        await db.execute(
            select(QueryHistory)
            .where(QueryHistory.user_id == user.id)
            .order_by(QueryHistory.timestamp.desc())
            .limit(100)
        )
    ).scalars().all()
    cache: dict[str, dict] = {}
    evidence = [await verify_row_cfg(db, q, "logger", cfg, cache=cache) for q in queries]
    profile = (
        await db.execute(select(OrcidProfile).where(OrcidProfile.user_id == user.id))
    ).scalar_one_or_none()
    if profile is not None:
        evidence.append(await verify_row_cfg(db, profile, "profiler", cfg, cache=cache))
        if cfg.check_live_record and profile.orcid_id != user.orcid_id:
            raise IntegrityError("profile_identity_mismatch", str(user.id))
    return evidence


async def verify_run_cfg(
    db: AsyncSession,
    run_id: str,
    output_root: Path,
    cfg: VerificationConfig,
) -> dict:
    """Parameterized equivalent of `routers.provenance.verify_run`."""
    if not cfg.check_receipt_exists:
        return {"verified": True, "mode": cfg.name}
    try:
        UUID(run_id)
    except ValueError as exc:
        raise IntegrityError("invalid_run_id") from exc

    row = (
        await db.execute(
            select(ProvenanceReceipt).where(
                ProvenanceReceipt.subject_type == "clusterer_run",
                ProvenanceReceipt.subject_id == run_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise IntegrityError("missing_run", run_id)

    envelope = await verify_chain_cfg(db, row.receipt_id, cfg)
    p = verify_signature_cfg(envelope, cfg, expected_component="clusterer")

    if cfg.check_artifacts:
        if p["output"]["artifacts"]:
            receipt_file = output_root / run_id / "receipt.json"
            if not receipt_file.is_file() or receipt_file.read_bytes() != canonical(envelope):
                raise IntegrityError("artifact_mismatch", "receipt.json")
        for name, expected in p["output"]["artifacts"].items():
            if name not in ALLOWED_ARTIFACTS:
                raise IntegrityError("invalid_artifact_name")
            path = output_root / run_id / name
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise IntegrityError("artifact_mismatch", name)

    return {"verified": True, "receipt_id": row.receipt_id}
