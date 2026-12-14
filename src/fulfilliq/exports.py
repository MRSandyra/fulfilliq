from __future__ import annotations

import json
import math
import re
import tempfile
from datetime import UTC, datetime
from numbers import Real
from pathlib import Path

import duckdb
import pandas as pd

from .config import ensure_dir
from .storage import publish_snapshot, resolve_snapshot
from .transform import canonical_json, validate_batch

# This is an allowlist, not a best-effort redaction pass.  A dashboard export is
# a public boundary: adding a new analytics JSON file must be reviewed before it
# can be served by Vite.
DASHBOARD_PUBLIC_FILES = frozenset(
    {
        "manifest.json",
        "overview.json",
        "sla_daily.json",
        "sla_regions.json",
        "sla_categories.json",
        "quality.json",
        "risk_summary.json",
    }
)
FORBIDDEN_DASHBOARD_FIELDS = frozenset(
    {
        "order_id",
        "customer_id",
        "customer_unique_id",
        "seller_id",
        "product_id",
        "email",
        "phone",
        "address",
        "zip_code",
        "postal_code",
        "raw_score",
        "delivered_date",
    }
)
PII_FIELD_TOKENS = frozenset(
    {
        "email",
        "phone",
        "address",
        "street",
        "postal",
        "zip",
        "latitude",
        "longitude",
    }
)


def _json_safe(value: object) -> object:
    """Convert dataframe NaN/Infinity values to JSON's explicit null."""
    if isinstance(value, Real) and not isinstance(value, bool):
        return None if not math.isfinite(float(value)) else value
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(_json_safe(value), indent=2, default=str, allow_nan=False), encoding="utf-8"
    )


def export_local(input_dir: Path, output_dir: Path, *, mode: str = "local") -> dict:
    input_dir = resolve_snapshot(input_dir)
    ensure_dir(output_dir)
    if not list((input_dir / "curated" / "order_placed").glob("*.jsonl")):
        raise ValueError("no curated order_placed batches found")
    con = _curated_connection(input_dir)
    overview = (
        con.execute("""SELECT count(*) total_orders, sum(eligible_delivery) eligible_delivered_orders,
      sum(delivery_late) late_delivered_orders,
      CASE WHEN sum(eligible_delivery)=0 THEN NULL ELSE sum(delivery_late)::DOUBLE/sum(eligible_delivery) END late_delivery_rate,
      round(sum(order_value_brl),2) gmv_brl,
      count(*)-sum(eligible_delivery) undelivered_orders
      FROM facts""")
        .fetchdf()
        .iloc[0]
        .to_dict()
    )
    daily = (
        con.execute("""SELECT substr(event_ts,1,10) purchase_date, count(*) orders_placed,
      sum(eligible_delivery) eligible_delivered_orders, sum(delivery_late) late_delivered_orders,
      CASE WHEN sum(eligible_delivery)=0 THEN NULL ELSE sum(delivery_late)::DOUBLE/sum(eligible_delivery) END late_delivery_rate,
      round(sum(order_value_brl),2) gmv_brl FROM facts GROUP BY 1 ORDER BY 1""")
        .fetchdf()
        .to_dict("records")
    )
    regions = (
        con.execute("""SELECT coalesce(customer_state,'UNKNOWN') customer_state, count(*) orders_placed,
      sum(eligible_delivery) eligible_delivered_orders, sum(delivery_late) late_delivered_orders,
      CASE WHEN sum(eligible_delivery)=0 THEN NULL ELSE sum(delivery_late)::DOUBLE/sum(eligible_delivery) END late_delivery_rate
      FROM facts GROUP BY 1 ORDER BY late_delivery_rate DESC NULLS LAST, customer_state""")
        .fetchdf()
        .to_dict("records")
    )
    categories = (
        con.execute("""SELECT coalesce(product_category_primary,'UNKNOWN') product_category_primary, count(*) orders_placed,
      sum(eligible_delivery) eligible_delivered_orders, sum(delivery_late) late_delivered_orders,
      CASE WHEN sum(eligible_delivery)=0 THEN NULL ELSE sum(delivery_late)::DOUBLE/sum(eligible_delivery) END late_delivery_rate
      FROM facts GROUP BY 1 ORDER BY late_delivery_rate DESC NULLS LAST, product_category_primary LIMIT 30""")
        .fetchdf()
        .to_dict("records")
    )
    ing = input_dir / "ingest_report.json"
    ingest = json.loads(ing.read_text()) if ing.exists() else {}
    quality = {
        "label_coverage": overview["eligible_delivered_orders"] / overview["total_orders"]
        if overview["total_orders"]
        else None,
        "quarantined_batches": ingest.get("quarantined", 0),
        "duplicate_batches": ingest.get("duplicates", 0),
        "orphan_outcomes": _orphan_outcomes(con),
        "definition": "Late means delivered calendar date is after promised calendar date.",
        "source_reconciliation": ingest.get("source_reconciliation"),
    }
    risk = {
        "model_available": False,
        "message": "No measured local model run has been attached to this export.",
    }
    payloads = {
        "overview.json": overview,
        "sla_daily.json": daily,
        "sla_regions.json": regions,
        "sla_categories.json": categories,
        "quality.json": quality,
        "risk_summary.json": risk,
    }
    manifest = {
        "schema_version": 1,
        "dataset_mode": mode,
        "source_name": "Synthetic FulfillIQ fixtures"
        if mode == "synthetic"
        else "Olist Brazilian E-Commerce Public Dataset",
        "source_url": "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce",
        "source_period": "2016-2018" if mode != "synthetic" else "synthetic",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "source_system": "duckdb-local",
        "model_version": None,
        "files": list(payloads),
    }
    with tempfile.TemporaryDirectory(prefix=".export-", dir=output_dir) as temporary:
        stage = Path(temporary)
        for name, value in {**payloads, "manifest.json": manifest}.items():
            _write_json(stage / name, value)
        publish_snapshot(output_dir, {p.name: p.read_bytes() for p in stage.iterdir()})
    con.close()
    return manifest


def _orphan_outcomes(con: duckdb.DuckDBPyConnection) -> int:
    row = con.execute(
        "SELECT count(*) FROM outcomes o LEFT JOIN placed p USING(order_id) WHERE p.order_id IS NULL"
    ).fetchone()
    if row is None:
        raise RuntimeError("orphan outcome query returned no row")
    return int(row[0])


def copy_dashboard_data(input_dir: Path, output_dir: Path, *, mode: str, failpoint=None) -> None:
    """Publish only reviewed aggregate artifacts to the browser directory.

    The source directory can contain local-only analysis files.  Unknown JSON
    files and identifier-like fields are rejected rather than silently copied.
    """
    ensure_dir(output_dir)
    input_dir = resolve_snapshot(input_dir)
    paths = {path.name: path for path in input_dir.glob("*.json")}
    required = DASHBOARD_PUBLIC_FILES
    missing = required - paths.keys()
    if missing:
        raise ValueError(f"dashboard export is missing required files: {sorted(missing)}")
    unknown = paths.keys() - DASHBOARD_PUBLIC_FILES
    if unknown:
        raise ValueError(f"dashboard export contains unreviewed JSON files: {sorted(unknown)}")
    stale = {
        str(path.relative_to(output_dir))
        for path in output_dir.rglob("*")
        if path.is_file()
        and path.name not in DASHBOARD_PUBLIC_FILES
        and path.name not in {"current.json", ".gitkeep"}
    }
    if stale:
        raise ValueError(f"dashboard output contains stale unreviewed JSON files: {sorted(stale)}")
    payloads = {}
    for name, path in paths.items():
        payload = json.loads(
            path.read_text(encoding="utf-8"), parse_constant=lambda _: _invalid_json()
        )
        _assert_dashboard_safe(payload, source=name)
        _validate_public_file(name, payload)
        payloads[name] = path.read_bytes()
    manifest = json.loads(payloads["manifest.json"])
    if manifest["dataset_mode"] != mode:
        raise ValueError("DATASET_PROVENANCE_CANNOT_BE_RELABELED")
    publish_snapshot(output_dir, payloads, failpoint=failpoint)


def _invalid_json():
    raise ValueError("NON_FINITE_JSON_REJECTED")


def _curated_connection(input_dir: Path):
    """Historical checkout events are immutable. Contradictions are rejected.

    Explicit table types avoid filename tie-breaking and all-null JSON inference.
    """
    con = duckdb.connect()
    for kind, table in (("order_placed", "placed"), ("delivery_outcome", "outcomes")):
        records: dict[str, dict] = {}
        for path in (input_dir / "curated" / kind).glob("*.jsonl"):
            for event in validate_batch(path.read_text(encoding="utf-8")):
                old = records.get(event["order_id"])
                if old and canonical_json(old) != canonical_json(event):
                    con.close()
                    raise ValueError("HISTORICAL_IMMUTABLE_ORDER_CONFLICT")
                records[event["order_id"]] = event
        columns = ["schema_version", "event_type", "order_id", "event_ts", "promised_delivery_date"]
        columns += (
            [
                "customer_state",
                "seller_state",
                "items_count",
                "seller_count",
                "order_value_brl",
                "freight_brl",
                "product_category_primary",
            ]
            if kind == "order_placed"
            else ["delivered_date", "final_order_status"]
        )
        frame = pd.DataFrame(list(records.values()), columns=columns)
        con.register("_" + table, frame)
        expressions = [
            f'CAST("{col}" AS {"DECIMAL(18,2)" if col in {"order_value_brl", "freight_brl"} else "VARCHAR"}) AS "{col}"'
            for col in columns
        ]
        con.execute(f"CREATE TABLE {table} AS SELECT {','.join(expressions)} FROM _{table}")
    con.execute("""CREATE VIEW facts AS SELECT p.*,o.delivered_date,o.final_order_status,
    CASE WHEN o.final_order_status='delivered' AND o.delivered_date IS NOT NULL AND p.promised_delivery_date IS NOT NULL THEN 1 ELSE 0 END eligible_delivery,
    CASE WHEN o.final_order_status='delivered' AND CAST(o.delivered_date AS DATE)>CAST(p.promised_delivery_date AS DATE) THEN 1 ELSE 0 END delivery_late
    FROM placed p LEFT JOIN outcomes o USING(order_id)""")
    return con


def _validate_public_file(name: str, payload: object) -> None:
    def count(value):
        return (
            type(value) in {int, float}
            and math.isfinite(value)
            and value >= 0
            and int(value) == value
        )

    def rate(value):
        return (
            value is None
            or type(value) in {int, float}
            and math.isfinite(value)
            and 0 <= value <= 1
        )

    valid = False
    if name == "manifest.json" and isinstance(payload, dict):
        valid = (
            payload.get("schema_version") == 1
            and payload.get("dataset_mode") in {"synthetic", "local"}
            and payload.get("source_name")
            in {"Synthetic FulfillIQ fixtures", "Olist Brazilian E-Commerce Public Dataset"}
            and payload.get("source_url")
            == "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce"
            and set(payload)
            == {
                "schema_version",
                "dataset_mode",
                "source_name",
                "source_url",
                "source_period",
                "generated_at_utc",
                "source_system",
                "model_version",
                "files",
            }
        )
        if valid:
            datetime.fromisoformat(payload["generated_at_utc"])
    elif name == "overview.json" and isinstance(payload, dict):
        valid = (
            set(payload)
            == {
                "total_orders",
                "eligible_delivered_orders",
                "late_delivered_orders",
                "late_delivery_rate",
                "gmv_brl",
                "undelivered_orders",
            }
            and all(
                count(payload.get(k))
                for k in (
                    "total_orders",
                    "eligible_delivered_orders",
                    "late_delivered_orders",
                    "undelivered_orders",
                )
            )
            and rate(payload.get("late_delivery_rate"))
            and payload.get("gmv_brl") is not None
        )
        if valid:
            total, eligible, late = (
                payload[k]
                for k in ("total_orders", "eligible_delivered_orders", "late_delivered_orders")
            )
            valid = (
                late <= eligible <= total
                and payload["undelivered_orders"] == total - eligible
                and payload["late_delivery_rate"] == (late / eligible if eligible else None)
            )
    elif name.startswith("sla_") and isinstance(payload, list):
        key = {
            "sla_daily.json": "purchase_date",
            "sla_regions.json": "customer_state",
            "sla_categories.json": "product_category_primary",
        }[name]
        valid = True
        for row in payload:
            if (
                not isinstance(row, dict)
                or set(row)
                - {
                    key,
                    "orders_placed",
                    "eligible_delivered_orders",
                    "late_delivered_orders",
                    "late_delivery_rate",
                    "gmv_brl",
                }
                or not all(
                    count(row.get(k))
                    for k in ("orders_placed", "eligible_delivered_orders", "late_delivered_orders")
                )
                or not rate(row.get("late_delivery_rate"))
            ):
                valid = False
                break
            value = row.get(key)
            pattern = (
                r"\d{4}-\d{2}-\d{2}"
                if key == "purchase_date"
                else r"[A-Z]{2,8}"
                if key == "customer_state"
                else r"[\w -]{1,128}"
            )
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                valid = False
                break
    elif name == "quality.json" and isinstance(payload, dict):
        valid = (
            set(payload)
            <= {
                "label_coverage",
                "quarantined_batches",
                "duplicate_batches",
                "orphan_outcomes",
                "definition",
                "source_reconciliation",
            }
            and rate(payload.get("label_coverage"))
            and all(
                count(payload.get(k))
                for k in ("quarantined_batches", "duplicate_batches", "orphan_outcomes")
            )
            and payload.get("definition")
            == "Late means delivered calendar date is after promised calendar date."
        )
    elif name == "risk_summary.json" and isinstance(payload, dict):
        valid = (
            payload.get("model_available") is False
            and set(payload) <= {"model_available", "message"}
            and isinstance(payload.get("message", ""), str)
            and "@" not in payload.get("message", "")
        )
    if not valid:
        raise ValueError("PUBLIC_SCHEMA_INVALID: " + name)


def _assert_dashboard_safe(value: object, *, source: str, path: str = "$") -> None:
    """Reject fields that can identify people, orders, or individual outcomes."""
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = key.lower().replace("-", "_")
            if _is_forbidden_dashboard_field(normalized):
                raise ValueError(f"dashboard privacy boundary rejected {source}:{path}.{key}")
            _assert_dashboard_safe(child, source=source, path=f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _assert_dashboard_safe(child, source=source, path=f"{path}[{index}]")


def _is_forbidden_dashboard_field(field: str) -> bool:
    tokens = set(field.split("_"))
    return (
        field in FORBIDDEN_DASHBOARD_FIELDS
        or field == "id"
        or field.endswith("_id")
        or (field.endswith("_name") and field != "source_name")
        or bool(tokens & PII_FIELD_TOKENS)
    )
