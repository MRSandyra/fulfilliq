from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from .storage import atomic_write, publish_snapshot, resolve_snapshot
from .transform import ContractError, event_type, normalized_jsonl, validate_batch, verify_batch_id


def ingest_batches(input_dir: Path, output_dir: Path, *, failpoint=None) -> dict:
    """Serialize imports, validate candidates, and commit one immutable snapshot."""
    output_dir.mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(output_dir / ".ingest-lock.sqlite3", timeout=30)
    try:
        lock.execute("BEGIN IMMEDIATE")
        current = resolve_snapshot(output_dir)
        payloads = {
            str(p.relative_to(current)).replace("\\", "/"): p.read_bytes()
            for p in (current / "curated").glob("*/*.jsonl")
        }
        report: dict[str, Any] = {
            "processed": 0,
            "curated": 0,
            "quarantined": 0,
            "duplicates": 0,
            "not_applied": 0,
            "errors": [],
        }
        added = 0
        for source_index, batch_path in enumerate(sorted(input_dir.glob("*/*.jsonl"))):
            report["processed"] += 1
            body = batch_path.read_bytes()
            safe_id = hashlib.sha256(body).hexdigest()
            try:
                text = body.decode("utf-8")
                events = validate_batch(text)
                verify_batch_id(batch_path.stem, text)
                kind = event_type(events)
                name = f"curated/{kind}/{batch_path.stem}.jsonl"
                content = normalized_jsonl(events)
                if name in payloads:
                    if payloads[name] != content:
                        raise ContractError("IMMUTABLE_CONTENT_CONFLICT")
                    report["duplicates"] += 1
                else:
                    payloads[name] = content
                    added += 1
            except (UnicodeDecodeError, ContractError, ValueError):
                report["quarantined"] += 1
                error = {
                    "batch_id": safe_id,
                    "source_index": source_index,
                    "error": "BATCH_INVALID_REVIEW_PRIVATE_SOURCE",
                }
                report["errors"].append(error)
                atomic_write(
                    output_dir / "quarantine" / f"{safe_id}.json", json.dumps(error).encode()
                )
        manifest = input_dir / "manifest.json"
        if manifest.exists():
            report["source_reconciliation"] = json.loads(manifest.read_text()).get(
                "source_reconciliation"
            )
        if report["quarantined"]:
            report["not_applied"] = added
        else:
            report["curated"] = added
            payloads["ingest_report.json"] = json.dumps(report, allow_nan=False).encode()
            publish_snapshot(output_dir, payloads, failpoint=failpoint)
        atomic_write(
            output_dir / "ingest_report.json", json.dumps(report, allow_nan=False).encode()
        )
        lock.commit()
        return report
    finally:
        lock.close()


def reset_output(path: Path) -> None:
    raise PermissionError("Broad deletion disabled; use a new output directory")
