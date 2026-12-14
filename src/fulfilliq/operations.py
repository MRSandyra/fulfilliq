"""Provisional, single-store operations. No Olist adaptation and no ML execution."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .storage import atomic_write, canonical_bytes

MAX_BYTES = 50 * 1024 * 1024
MAX_ROWS = 50_000
MAX_ORDERS = 10_000
MAX_MINOR = 999_999_999_999
SCHEMA = 1
STATUSES = {"new", "processing", "shipped", "delivered", "canceled"}
HANDLING = {"untouched", "in_progress", "done"}
IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
COLUMNS = {
    "dataset_kind",
    "store_id",
    "source_id",
    "order_id",
    "revision",
    "status",
    "ordered_at",
    "promised_date",
    "delivered_date",
    "amount",
    "currency",
    "updated_at",
    "source_as_of",
}
OPTIONAL = {"source_note", "shipment_count"}


class OperationError(ValueError):
    """Safe, operator-actionable code. Never interpolate an untrusted input value."""

    def __init__(self, code: str, *, report: dict | None = None):
        self.code = code
        self.report = report
        super().__init__(code)


def utcnow() -> datetime:
    return datetime.now(UTC)


@lru_cache(maxsize=10_000)
def _decoded_event(body: str) -> dict:
    # Immutable source bodies repeat across handling-only revisions.
    return json.loads(body)


@lru_cache(maxsize=1)
def _receipt_preview(body: str) -> str:
    # Retain only the encoded preview, not fifty thousand ledger dictionaries.
    # The full original receipt remains durable and independently downloadable.
    report = json.loads(body)
    report["ledger_truncated"] = len(report["ledger"]) > 50
    report["ledger"] = report["ledger"][:50]
    return json.dumps(report, separators=(",", ":"), allow_nan=False)


def timestamp(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(UTC).isoformat()
    except (ValueError, TypeError):
        raise OperationError("TIMESTAMP_REQUIRES_ISO8601_OFFSET") from None


def calendar_date(value: str) -> str | None:
    if not value:
        return None
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise OperationError("DATE_REQUIRES_YYYY_MM_DD") from None


def minor_units(value: str, precision: int) -> int | None:
    if value == "":
        return None
    try:
        if len(value) > 32 or not re.fullmatch(r"\d+(?:\.\d+)?", value):
            raise ValueError
        amount = Decimal(value)
        scaled = amount * (10**precision)
        if not amount.is_finite() or scaled != scaled.to_integral_value():
            raise ValueError
        if not 0 <= scaled <= MAX_MINOR:
            raise ValueError
        return int(scaled)
    except (ValueError, InvalidOperation, OverflowError):
        raise OperationError("AMOUNT_INVALID_OR_EXCESS_PRECISION") from None


def validate_config(config: dict) -> dict:
    required = {
        "store_id",
        "source_id",
        "currency",
        "minor_units",
        "timezone",
        "dataset_kind",
        "operators",
    }
    if not isinstance(config, dict) or not required <= config.keys():
        raise OperationError("CONFIG_EXPLICIT_FIELDS_REQUIRED")
    result = dict(config)
    for field in ("store_id", "source_id"):
        if not isinstance(result[field], str) or not IDENTIFIER.fullmatch(result[field]):
            raise OperationError("CONFIG_IDENTIFIER_INVALID")
    if result["dataset_kind"] not in {"synthetic", "operational"}:
        raise OperationError("OLIST_NOT_AN_OPERATIONAL_SOURCE")
    if not re.fullmatch(r"[A-Z]{3}", result["currency"]):
        raise OperationError("CURRENCY_REQUIRES_EXPLICIT_CODE")
    if type(result["minor_units"]) is not int or not 0 <= result["minor_units"] <= 4:
        raise OperationError("CURRENCY_PRECISION_INVALID")
    try:
        ZoneInfo(result["timezone"])
    except (ValueError, KeyError, TypeError):
        raise OperationError("TIMEZONE_INVALID") from None
    operators = result["operators"]
    if (
        not isinstance(operators, list)
        or not 1 <= len(operators) <= 5
        or len(set(operators)) != len(operators)
    ):
        raise OperationError("ONE_TO_FIVE_REGISTERED_OPERATORS_REQUIRED")
    if any(not isinstance(x, str) or not IDENTIFIER.fullmatch(x) for x in operators):
        raise OperationError("OPERATOR_IDENTIFIER_INVALID")
    result.setdefault("freshness_hours", 36)
    if type(result["freshness_hours"]) is not int or not 1 <= result["freshness_hours"] <= 168:
        raise OperationError("FRESHNESS_HOURS_INVALID")
    result.setdefault("operational_owner", None)
    result.setdefault("backup_owner", None)
    result.setdefault("monitoring_owner", None)
    result["contract"] = "generic-order-csv-v1-provisional"
    result["ml_enabled"] = False
    return result


def parse_row(row: dict, config: dict) -> dict:
    if None in row or any(v is None for v in row.values()):
        raise OperationError("CSV_COLUMN_COUNT_MISMATCH")
    if any(not isinstance(v, str) or "\n" in v or "\r" in v for v in row.values()):
        raise OperationError("MULTILINE_FIELDS_UNSUPPORTED")
    row = {k: v.strip() for k, v in row.items()}
    for field in ("dataset_kind", "store_id", "source_id", "currency"):
        if row[field] != config[field]:
            raise OperationError("SOURCE_NAMESPACE_OR_CURRENCY_MISMATCH")
    if not IDENTIFIER.fullmatch(row["order_id"]):
        raise OperationError("ORDER_IDENTIFIER_INVALID")
    if not re.fullmatch(r"[1-9]\d{0,8}", row["revision"]):
        raise OperationError("REVISION_REQUIRES_POSITIVE_INTEGER")
    if row["status"] not in STATUSES:
        raise OperationError("UNSUPPORTED_SHIPPING_STATUS")
    if row.get("shipment_count", "1") not in {"", "1"}:
        raise OperationError("SPLIT_SHIPMENT_UNSUPPORTED")
    if len(row.get("source_note", "")) > 8192:
        raise OperationError("SOURCE_NOTE_TOO_LONG")
    delivered = calendar_date(row["delivered_date"])
    if delivered and row["status"] != "delivered":
        raise OperationError("DELIVERY_DATE_STATUS_MISMATCH")
    updated = timestamp(row["updated_at"])
    source_as_of = timestamp(row["source_as_of"])
    if datetime.fromisoformat(source_as_of) > utcnow() + timedelta(minutes=5):
        raise OperationError("SOURCE_AS_OF_IS_IN_THE_FUTURE")
    if updated > source_as_of:
        raise OperationError("SOURCE_AS_OF_PRECEDES_UPDATE")
    ordered = timestamp(row["ordered_at"]) if row["ordered_at"] else None
    if ordered and updated < ordered:
        raise OperationError("UPDATE_PRECEDES_ORDER")
    return {
        "order_id": row["order_id"],
        "revision": int(row["revision"]),
        "status": row["status"],
        "ordered_at": ordered,
        "promised_date": calendar_date(row["promised_date"]),
        "delivered_date": delivered,
        "amount_minor": minor_units(row["amount"], config["minor_units"]),
        "updated_at": updated,
        "_source_as_of": source_as_of,
    }


def parse_files(files: list[tuple[str, bytes]], config: dict) -> tuple[list[dict], list[dict]]:
    """The byte/row/order limits apply to the SUM of all files, not to each file."""
    if not 1 <= len(files) <= 20:
        raise OperationError("ONE_TO_TWENTY_CSV_FILES_REQUIRED")
    if sum(len(body) for _, body in files) > MAX_BYTES:
        raise OperationError("IMPORT_EXCEEDS_50_MIB")
    csv.field_size_limit(1024 * 1024)
    ledger: list[dict] = []
    parsed: list[dict] = []
    ids: set[str] = set()
    physical = 0
    for index, (_, body) in enumerate(files):
        try:
            text = body.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError:
            raise OperationError("ENCODING_REQUIRES_UTF8") from None
        physical += max(0, len(text.splitlines()) - 1)
        if physical > MAX_ROWS:
            raise OperationError("IMPORT_EXCEEDS_50000_SOURCE_LINES")
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        try:
            header = next(reader)
            if (
                len(set(header)) != len(header)
                or not COLUMNS <= set(header)
                or set(header) - COLUMNS - OPTIONAL
            ):
                raise OperationError("CSV_HEADER_REQUIRES_GENERIC_V1_CONTRACT")
            previous_line = reader.line_num
            for values in reader:
                entry: dict[str, Any] = {
                    "file_index": index,
                    "line": previous_line + 1,
                    "end_line": reader.line_num,
                }
                previous_line = reader.line_num
                try:
                    if len(values) != len(header):
                        raise OperationError("CSV_COLUMN_COUNT_MISMATCH")
                    event = parse_row(dict(zip(header, values, strict=True)), config)
                    source_as_of = event.pop("_source_as_of")
                    ids.add(event["order_id"])
                    entry.update(
                        order_id=event["order_id"],
                        revision=event["revision"],
                        result="candidate",
                        reason=None,
                    )
                    parsed.append(
                        {"event": event, "ledger_index": len(ledger), "source_as_of": source_as_of}
                    )
                except OperationError as exc:
                    entry.update(result="rejected", reason=exc.code)
                ledger.append(entry)
                if len(ledger) > MAX_ROWS:
                    raise OperationError("IMPORT_EXCEEDS_50000_ROWS")
                if len(ids) > MAX_ORDERS:
                    raise OperationError("IMPORT_EXCEEDS_10000_ORDERS")
        except StopIteration:
            raise OperationError("CSV_HEADER_MISSING") from None
        except csv.Error:
            raise OperationError("CSV_MALFORMED") from None
    if not ledger:
        raise OperationError("CSV_HAS_NO_DATA_ROWS")
    if len({entry["source_as_of"] for entry in parsed}) > 1:
        raise OperationError("IMPORT_REQUIRES_ONE_SOURCE_SNAPSHOT_TIME")
    return parsed, ledger


class Store:
    def __init__(self, directory: Path):
        self.directory = directory.resolve()
        web = Path(__file__).resolve().parents[2] / "web"
        if self.directory.is_relative_to(web):
            raise OperationError("STATE_MUST_BE_OUTSIDE_WEB")
        self.db = self.directory / "operations.sqlite3"

    @contextmanager
    def connection(self, *, write: bool = False):
        con = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA synchronous=FULL")
            if con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA:
                raise OperationError("SCHEMA_UNSUPPORTED_RESTORE_WITH_MATCHING_VERSION")
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def initialize(self, config: dict) -> None:
        config = validate_config(config)
        self.directory.mkdir(parents=True, exist_ok=True)
        if self.db.exists():
            if self.config() != config:
                raise OperationError("EXISTING_WORKSPACE_CONFIG_IMMUTABLE")
            return
        con = sqlite3.connect(self.db)
        try:
            con.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE imports(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,status TEXT NOT NULL,report TEXT NOT NULL);
            CREATE TABLE inputs(import_id TEXT NOT NULL REFERENCES imports(id),file_index INTEGER NOT NULL,sha256 TEXT NOT NULL,body BLOB NOT NULL,PRIMARY KEY(import_id,file_index));
            CREATE TABLE import_fingerprints(fingerprint TEXT PRIMARY KEY,import_id TEXT NOT NULL REFERENCES imports(id));
            CREATE TABLE versions(order_id TEXT NOT NULL,revision INTEGER NOT NULL,body TEXT NOT NULL,import_id TEXT NOT NULL REFERENCES imports(id),PRIMARY KEY(order_id,revision));
            CREATE TABLE orders(order_id TEXT PRIMARY KEY,body TEXT NOT NULL,handling_revision INTEGER NOT NULL DEFAULT 0,handling_status TEXT NOT NULL DEFAULT 'untouched',assignee TEXT,changed_at TEXT);
            CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,order_id TEXT NOT NULL REFERENCES orders(order_id),actor TEXT NOT NULL,created_at TEXT NOT NULL,body TEXT NOT NULL);
            CREATE TABLE operators(id TEXT PRIMARY KEY,token_hash TEXT NOT NULL);
            CREATE TABLE alerts(key TEXT PRIMARY KEY,created_at TEXT NOT NULL,code TEXT NOT NULL,delivered_at TEXT);
            CREATE TABLE backup_catalog(path TEXT PRIMARY KEY,sha256 TEXT NOT NULL);
            """)
            con.execute(
                "INSERT INTO meta VALUES('config',?)", (json.dumps(config, sort_keys=True),)
            )
            con.execute("INSERT INTO meta VALUES('revision','0')")
            con.execute(f"PRAGMA user_version={SCHEMA}")
            con.commit()
        finally:
            con.close()
        self.db.chmod(0o600)

    def config(self) -> dict:
        with self.connection() as con:
            return json.loads(
                con.execute("SELECT value FROM meta WHERE key='config'").fetchone()[0]
            )

    def rotate_keys(self) -> dict[str, str]:
        tokens = {name: secrets.token_urlsafe(32) for name in self.config()["operators"]}
        with self.connection(write=True) as con:
            con.execute("DELETE FROM operators")
            con.executemany(
                "INSERT INTO operators VALUES(?,?)",
                [
                    (name, hashlib.sha256(token.encode()).hexdigest())
                    for name, token in tokens.items()
                ],
            )
        atomic_write(self.directory / "local-access-keys.json", canonical_bytes(tokens))
        return tokens

    def authenticate(self, token: str) -> str:
        if not isinstance(token, str) or len(token) > 128:
            raise OperationError("UNAUTHORIZED")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.connection() as con:
            row = con.execute("SELECT id FROM operators WHERE token_hash=?", (digest,)).fetchone()
        if row is None:
            raise OperationError("UNAUTHORIZED")
        return str(row[0])

    def revoke(self, actor: str) -> None:
        with self.connection(write=True) as con:
            con.execute("DELETE FROM operators WHERE id=?", (actor,))

    @staticmethod
    def bump(con) -> None:
        con.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='revision'")

    def import_files(self, files: list[tuple[str, bytes]], *, failpoint=None) -> dict:
        config = self.config()
        if sum(len(body) for _, body in files) > MAX_BYTES:
            self.signal("import-rejected:" + uuid.uuid4().hex, "IMPORT_EXCEEDS_50_MIB")
            raise OperationError("IMPORT_EXCEEDS_50_MIB")
        fingerprint = hashlib.sha256(
            canonical_bytes([hashlib.sha256(body).hexdigest() for _, body in files])
        ).hexdigest()
        with self.connection() as con:
            existing = con.execute(
                "SELECT i.report FROM import_fingerprints f JOIN imports i ON i.id=f.import_id WHERE f.fingerprint=?",
                (fingerprint,),
            ).fetchone()
        if existing:
            receipt = json.loads(existing[0])
            receipt["counts"] = {
                "accepted": 0,
                "duplicate": receipt["rows"],
                "rejected": 0,
                "not_applied": 0,
            }
            for row in receipt["ledger"]:
                row.update(result="duplicate", reason="IDENTICAL_COMMITTED_IMPORT")
            return receipt
        try:
            candidates, ledger = parse_files(files, config)
        except OperationError as exc:
            self.signal("import-rejected:" + uuid.uuid4().hex, exc.code)
            raise
        run_id = uuid.uuid4().hex
        created = utcnow().isoformat()
        failed = any(row["result"] == "rejected" for row in ledger)
        with self.connection(write=True) as con:
            retry = con.execute(
                "SELECT i.report FROM import_fingerprints f JOIN imports i ON i.id=f.import_id WHERE f.fingerprint=?",
                (fingerprint,),
            ).fetchone()
            if retry:
                receipt = json.loads(retry[0])
                receipt["counts"] = {
                    "accepted": 0,
                    "duplicate": receipt["rows"],
                    "rejected": 0,
                    "not_applied": 0,
                }
                for entry in receipt["ledger"]:
                    entry.update(result="duplicate", reason="IDENTICAL_COMMITTED_IMPORT")
                return receipt
            grouped: dict[tuple[str, int], list[dict]] = {}
            for candidate in candidates:
                e = candidate["event"]
                grouped.setdefault((e["order_id"], e["revision"]), []).append(candidate)
            for (oid, revision), group in sorted(grouped.items()):
                bodies = {canonical_bytes(x["event"]).decode() for x in group}
                existing = con.execute(
                    "SELECT body FROM versions WHERE order_id=? AND revision=?", (oid, revision)
                ).fetchone()
                if len(bodies) != 1 or (existing and existing[0] not in bodies):
                    failed = True
                    for x in group:
                        ledger[x["ledger_index"]].update(
                            result="rejected", reason="REVISION_CONTENT_CONFLICT"
                        )
                else:
                    for number, x in enumerate(group):
                        ledger[x["ledger_index"]]["result"] = (
                            "duplicate" if existing or number else "accepted"
                        )
            if failed:
                for entry in ledger:
                    if entry["result"] == "accepted":
                        entry.update(result="not_applied", reason="IMPORT_ATOMICALLY_REJECTED")
            report = {
                "schema_version": SCHEMA,
                "import_id": run_id,
                "status": "rejected" if failed else "committed",
                "created_at": created,
                "source_as_of": max((entry["source_as_of"] for entry in candidates), default=None),
                "rows": len(ledger),
                "ledger": ledger,
                "counts": {
                    key: sum(e["result"] == key for e in ledger)
                    for key in ("accepted", "duplicate", "rejected", "not_applied")
                },
            }
            con.execute(
                "INSERT INTO imports VALUES(?,?,?,?)",
                (run_id, created, report["status"], json.dumps(report)),
            )
            con.executemany(
                "INSERT INTO inputs VALUES(?,?,?,?)",
                [
                    (run_id, i, hashlib.sha256(body).hexdigest(), body)
                    for i, (_, body) in enumerate(files)
                ],
            )
            if failpoint:
                failpoint("after_inputs")
            if not failed:
                con.execute("INSERT INTO import_fingerprints VALUES(?,?)", (fingerprint, run_id))
                for candidate in sorted(
                    candidates, key=lambda x: (x["event"]["order_id"], x["event"]["revision"])
                ):
                    if ledger[candidate["ledger_index"]]["result"] != "accepted":
                        continue
                    e = candidate["event"]
                    body = canonical_bytes(e).decode()
                    con.execute(
                        "INSERT INTO versions VALUES(?,?,?,?)",
                        (e["order_id"], e["revision"], body, run_id),
                    )
                    current = con.execute(
                        "SELECT body FROM orders WHERE order_id=?", (e["order_id"],)
                    ).fetchone()
                    if current is None:
                        con.execute(
                            "INSERT INTO orders(order_id,body) VALUES(?,?)", (e["order_id"], body)
                        )
                    elif json.loads(current[0])["revision"] < e["revision"]:
                        con.execute(
                            "UPDATE orders SET body=? WHERE order_id=?", (body, e["order_id"])
                        )
                    if failpoint:
                        failpoint("after_order")
                self.bump(con)
            else:
                con.execute(
                    "INSERT INTO alerts VALUES(?,?,?,NULL)",
                    ("import:" + run_id, created, "IMPORT_REJECTED"),
                )
            if failpoint:
                failpoint("before_commit")
        if failed:
            raise OperationError("IMPORT_REJECTED_REVIEW_ROW_LEDGER", report=report)
        return report

    def action(
        self,
        order_id: str,
        *,
        actor: str,
        expected_revision: int,
        status: str,
        assignee: str | None,
        note: str,
        expected_source_revision: int | None = None,
        failpoint=None,
    ) -> dict:
        config = self.config()
        if actor not in config["operators"] or (
            assignee is not None and assignee not in config["operators"]
        ):
            raise OperationError("REGISTERED_OPERATOR_REQUIRED")
        if (
            status not in HANDLING
            or type(expected_revision) is not int
            or not isinstance(note, str)
            or len(note) > 2000
        ):
            raise OperationError("ACTION_INVALID")
        now = utcnow().isoformat()
        with self.connection(write=True) as con:
            current = con.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
            if current is None:
                raise OperationError("ORDER_NOT_FOUND")
            if current["handling_revision"] != expected_revision:
                raise OperationError("CONCURRENT_UPDATE_REFRESH_REQUIRED")
            if (
                expected_source_revision is not None
                and json.loads(current["body"])["revision"] != expected_source_revision
            ):
                raise OperationError("CONCURRENT_UPDATE_REFRESH_REQUIRED")
            body = {
                "handling_status": status,
                "assignee": assignee,
                "note": note.strip(),
                "previous_status": current["handling_status"],
                "previous_assignee": current["assignee"],
                "revision": expected_revision + 1,
            }
            con.execute(
                "UPDATE orders SET handling_revision=?,handling_status=?,assignee=?,changed_at=? WHERE order_id=?",
                (expected_revision + 1, status, assignee, now, order_id),
            )
            con.execute(
                "INSERT INTO actions(order_id,actor,created_at,body) VALUES(?,?,?,?)",
                (order_id, actor, now, json.dumps(body)),
            )
            self.bump(con)
            if failpoint:
                failpoint("before_commit")
        return {"order_id": order_id, "handling_revision": expected_revision + 1}

    def snapshot(self, *, now: datetime | None = None, preview_ledger: bool = False) -> dict:
        now = now or utcnow()
        with self.connection() as con:
            config = json.loads(
                con.execute("SELECT value FROM meta WHERE key='config'").fetchone()[0]
            )
            revision = int(con.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0])
            records = [dict(r) for r in con.execute("SELECT * FROM orders ORDER BY order_id")]
            last = con.execute(
                "SELECT id,created_at,json_extract(report,'$.source_as_of') AS source_as_of FROM imports WHERE status='committed' ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            latest_attempt = con.execute(
                "SELECT report FROM imports ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            failed_imports = con.execute(
                "SELECT count(*) FROM imports WHERE status='rejected'"
            ).fetchone()[0]
            pending_alerts = con.execute(
                "SELECT count(*) FROM alerts WHERE delivered_at IS NULL"
            ).fetchone()[0]
        today = now.astimezone(ZoneInfo(config["timezone"])).date()
        orders = []
        eligible = late = missing_money = 0
        total_money = 0
        for record in records:
            event = dict(_decoded_event(record.pop("body")))
            event.update(record)
            issues = [
                field
                for field in ("ordered_at", "promised_date", "amount_minor")
                if event[field] is None
            ]
            if event["status"] == "delivered" and event["delivered_date"] is None:
                issues.append("delivered_date")
            active = event["status"] not in {"delivered", "canceled"}
            promise = date.fromisoformat(event["promised_date"]) if event["promised_date"] else None
            overdue = active and promise is not None and promise < today
            due = active and promise is not None and promise <= today + timedelta(days=1)
            priority = (
                0 if overdue else 1 if due else 2 if active and issues else 3 if active else 4
            )
            reasons = (["OVERDUE"] if overdue else ["DEADLINE_WITHIN_ONE_DAY"] if due else []) + (
                ["INCOMPLETE_DATA"] if issues else []
            )
            event.update(
                priority=priority,
                reasons=reasons or ["ACTIVE" if active else "TERMINAL"],
                issues=issues,
                overdue=overdue,
            )
            if event["amount_minor"] is None:
                missing_money += 1
            else:
                total_money += event["amount_minor"]
            if event["status"] == "delivered" and promise and event["delivered_date"]:
                eligible += 1
                late += date.fromisoformat(event["delivered_date"]) > promise
            orders.append(event)
        orders.sort(key=lambda e: (e["priority"], e["promised_date"] or "9999", e["order_id"]))
        source = last["source_as_of"] if last else None
        imported = last["created_at"] if last else None
        stale = any(
            value is None
            or (now - datetime.fromisoformat(value)).total_seconds()
            > config["freshness_hours"] * 3600
            for value in (source, imported)
        )
        return {
            "schema_version": SCHEMA,
            "snapshot_id": str(revision),
            "config": config,
            "orders": orders,
            "metrics": {
                "total_orders": len(orders),
                "eligible_deliveries": eligible,
                "late_deliveries": int(late),
                "late_rate": late / eligible if eligible else None,
                "amount_minor": None if missing_money else str(total_money),
                "known_amount_minor": str(total_money),
                "missing_amount_count": missing_money,
            },
            "freshness": {
                "source_as_of": source,
                "imported_at": imported,
                "calculated_at": now.isoformat(),
                "stale": stale,
                "limit_hours": config["freshness_hours"],
            },
            "quality": {
                "last_import": json.loads(
                    _receipt_preview(latest_attempt["report"])
                    if preview_ledger
                    else latest_attempt["report"]
                )
                if latest_attempt
                else None,
                "rejected_imports": failed_imports,
                "pending_alerts": pending_alerts,
            },
            "ml_enabled": False,
        }

    def detail(self, order_id: str) -> dict:
        with self.connection() as con:
            order = con.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
            if order is None:
                raise OperationError("ORDER_NOT_FOUND")
            return {
                "order": dict(order),
                "actions": [
                    {**dict(r), "body": json.loads(r["body"])}
                    for r in con.execute(
                        "SELECT * FROM actions WHERE order_id=? ORDER BY id", (order_id,)
                    )
                ],
                "versions": [
                    json.loads(r[0])
                    for r in con.execute(
                        "SELECT body FROM versions WHERE order_id=? ORDER BY revision", (order_id,)
                    )
                ],
            }

    def signal(self, key: str, code: str) -> None:
        with self.connection(write=True) as con:
            con.execute(
                "INSERT OR IGNORE INTO alerts VALUES(?,?,?,NULL)", (key, utcnow().isoformat(), code)
            )

    def monitor_once(self, *, now: datetime | None = None) -> dict:
        now = now or utcnow()
        state = self.snapshot(now=now, preview_ledger=True)
        if state["freshness"]["stale"]:
            self.signal(
                "freshness:" + str(state["freshness"]["imported_at"]), "DATA_STALE_OR_MISSING"
            )
        sink = self.directory / "local-alert-sink.jsonl"
        with self.connection(write=True) as con:
            pending = list(con.execute("SELECT * FROM alerts WHERE delivered_at IS NULL"))
            existing = sink.read_bytes() if sink.exists() else b""
            payload = existing + b"".join(
                canonical_bytes(
                    {
                        "alert_id": r["key"],
                        "code": r["code"],
                        "detected_at": r["created_at"],
                        "delivered_at": now.isoformat(),
                        "receiver": "LOCAL_TEST_SINK",
                        "owner_configured": bool(state["config"].get("monitoring_owner")),
                    }
                )
                + b"\n"
                for r in pending
            )
            atomic_write(sink, payload)
            con.executemany(
                "UPDATE alerts SET delivered_at=? WHERE key=?",
                [(now.isoformat(), r["key"]) for r in pending],
            )
        return {"delivered": len(pending), "receiver": "LOCAL_TEST_SINK", "owner_verified": False}

    def backup(self, destination: Path) -> dict:
        destination = destination.resolve()
        if (
            destination == self.db
            or destination.exists()
            or destination.with_suffix(".json").exists()
        ):
            raise OperationError("BACKUP_REQUIRES_NEW_DESTINATION")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".pending")
        try:
            with self.connection() as source:
                target = sqlite3.connect(temporary)
                try:
                    source.backup(target)
                    revision = int(
                        target.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0]
                    )
                    assert target.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                finally:
                    target.close()
            from .storage import immutable_write

            immutable_write(destination, temporary.read_bytes())
            result = {
                "schema_version": SCHEMA,
                "created_at": utcnow().isoformat(),
                "revision": revision,
                "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
            }
            atomic_write(destination.with_suffix(".json"), canonical_bytes(result))
            with self.connection(write=True) as con:
                con.execute(
                    "INSERT INTO backup_catalog VALUES(?,?)", (str(destination), result["sha256"])
                )
            return result
        finally:
            temporary.unlink(missing_ok=True)

    @classmethod
    def restore(cls, backup: Path, target: Path) -> Store:
        metadata = json.loads(backup.with_suffix(".json").read_text())
        body = backup.read_bytes()
        if (
            metadata["schema_version"] != SCHEMA
            or hashlib.sha256(body).hexdigest() != metadata["sha256"]
        ):
            raise OperationError("BACKUP_INTEGRITY_OR_SCHEMA_INVALID")
        check = sqlite3.connect(backup.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            if (
                check.execute("PRAGMA user_version").fetchone()[0] != SCHEMA
                or check.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            ):
                raise OperationError("BACKUP_INTEGRITY_OR_SCHEMA_INVALID")
        finally:
            check.close()
        store = cls(target)
        if store.db.exists():
            raise OperationError("RESTORE_REQUIRES_EMPTY_TARGET")
        from .storage import immutable_write

        immutable_write(store.db, body)
        with store.connection(write=True) as con:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise OperationError("RESTORED_DATABASE_INVALID")
            con.execute("DELETE FROM operators")
        return store

    def erase(self, *, confirmation: str, include_external_backups: bool = False) -> dict:
        """Explicit erasure of this workspace and catalogued copies; no recursive deletion."""
        from .storage import FileLease

        if confirmation != self.config()["store_id"]:
            raise OperationError("ERASURE_REQUIRES_EXACT_STORE_CONFIRMATION")
        lease = FileLease(self.directory / ".server-lock")
        try:
            with self.connection() as con:
                backups = list(con.execute("SELECT * FROM backup_catalog"))
            targets = []
            for row in backups:
                path = Path(row["path"]).resolve()
                if not path.is_relative_to(self.directory) and not include_external_backups:
                    raise OperationError("EXTERNAL_BACKUP_ERASURE_REQUIRES_EXPLICIT_OPT_IN")
                if path.exists():
                    if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
                        raise OperationError("BACKUP_CHANGED_REFUSING_ERASURE")
                    targets += [path, path.with_suffix(".json")]
            core = {
                "operations.sqlite3",
                "operations.sqlite3-wal",
                "operations.sqlite3-shm",
                "local-access-keys.json",
                "local-alert-sink.jsonl",
                ".server-lock",
            }
            known = {p.resolve() for p in targets} | {self.directory / name for name in core}
            files = [p for p in self.directory.rglob("*") if p.is_file()]
            if any(p.resolve() not in known for p in files):
                raise OperationError("UNRECOGNIZED_FILES_REFUSING_ERASURE")
            for path in set(targets + [p for p in files if p.name != ".server-lock"]):
                path.unlink(missing_ok=True)
            _decoded_event.cache_clear()
            _receipt_preview.cache_clear()
            return {
                "erased": True,
                "scope": "workspace-and-catalogued-backups",
                "physical_media_sanitization": "NOT_VERIFIED",
            }
        finally:
            lease.close()

    def maintenance(self) -> dict:
        result = self.monitor_once()
        backups = self.directory / "backups"
        latest = max((p.stat().st_mtime for p in backups.glob("*.sqlite3")), default=0)
        if utcnow().timestamp() - latest >= 300:
            revision = self.snapshot()["snapshot_id"]
            newest = max(backups.glob("*.json"), key=lambda p: p.stat().st_mtime, default=None)
            saved_revision = str(json.loads(newest.read_text())["revision"]) if newest else None
            if revision != saved_revision:
                self.backup(backups / (uuid.uuid4().hex + ".sqlite3"))
                result["backup_created"] = True
        return result
