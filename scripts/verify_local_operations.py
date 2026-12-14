"""Reproducible synthetic capacity/recovery evidence; no AWS and no customer data."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import platform
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
import requests
from fulfilliq.operations import OperationError, Store
from fulfilliq.ops_server import LocalServer

CONFIG = dict(
    store_id="capacity-synthetic",
    source_id="generic-v1",
    currency="IDR",
    minor_units=2,
    timezone="Asia/Jakarta",
    dataset_kind="synthetic",
    operators=["a", "b", "c", "d", "e"],
    freshness_hours=36,
)


def fixture(orders: int, versions: int = 1, *, exact_bytes: int | None = None) -> bytes:
    now = datetime.now(UTC)
    today = now.date()
    rows = []
    for i in range(orders):
        status = ["delivered", "delivered", "shipped", "canceled"][i % 4]
        promise = (today - timedelta(days=2)).isoformat()
        delivered = (
            (today - timedelta(days=1 if i % 4 == 0 else 2)).isoformat()
            if status == "delivered"
            else ""
        )
        for revision in range(1, versions + 1):
            rows.append(
                dict(
                    dataset_kind="synthetic",
                    store_id=CONFIG["store_id"],
                    source_id=CONFIG["source_id"],
                    order_id=f"capacity-{i:05}",
                    revision=revision,
                    status=status,
                    ordered_at=(now - timedelta(days=5)).isoformat(),
                    promised_date=promise,
                    delivered_date=delivered,
                    amount="12.34",
                    currency="IDR",
                    updated_at=now.isoformat(),
                    source_as_of=now.isoformat(),
                    source_note="",
                )
            )

    def encode():
        text = io.StringIO(newline="")
        writer = csv.DictWriter(text, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        return text.getvalue().encode()

    initial = encode()
    if exact_bytes:
        padding, remainder = divmod(exact_bytes - len(initial), len(rows))
        assert 0 <= padding < 8192
        for i, row in enumerate(rows):
            row["source_note"] = "x" * (padding + (i < remainder))
        initial = encode()
        assert len(initial) == exact_bytes
    return initial


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=20)
    args = parser.parse_args()
    if args.samples < 20:
        parser.error("At least 20 samples are required for this acceptance protocol")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    body = fixture(10_000, 5, exact_bytes=50 * 1024 * 1024)
    process = psutil.Process()
    memory = []
    stop = threading.Event()

    def monitor():
        while not stop.is_set():
            memory.append(process.memory_info().rss)
            stop.wait(0.02)

    sampler = threading.Thread(target=monitor, daemon=True)
    sampler.start()
    cpu0 = process.cpu_times()
    samples = []
    last = None
    for index in range(args.samples):
        store = Store(output / "imports" / str(index))
        store.initialize(CONFIG)
        start = time.perf_counter()
        receipt = store.import_files([("synthetic.csv", body)])
        state = store.snapshot()
        elapsed = time.perf_counter() - start
        assert receipt["rows"] == 50_000 and receipt["counts"]["accepted"] == 50_000
        assert {o["order_id"] for o in state["orders"]} == {
            f"capacity-{i:05}" for i in range(10_000)
        }
        assert all(o["revision"] == 5 for o in state["orders"])
        assert state["metrics"] == dict(
            total_orders=10_000,
            eligible_deliveries=5_000,
            late_deliveries=2_500,
            late_rate=0.5,
            amount_minor="12340000",
            known_amount_minor="12340000",
            missing_amount_count=0,
        )
        samples.append(elapsed)
        last = store
        print(json.dumps({"import_sample": index + 1, "seconds": elapsed}), flush=True)
    assert last is not None
    before = last.snapshot()
    limit_results = {}
    for label, payload in [
        ("bytes_plus_one", body + b"\n"),
        ("orders_plus_one", fixture(10_001)),
        ("rows_plus_one", fixture(1, 50_001)),
    ]:
        try:
            last.import_files([("limit.csv", payload)])
            raise AssertionError("oversize accepted")
        except OperationError as exc:
            limit_results[label] = exc.code
        assert last.snapshot()["orders"] == before["orders"]
    tokens = last.rotate_keys()
    web = output / "static"
    web.mkdir()
    (web / "index.html").write_text("Synthetic capacity harness")
    server = LocalServer(("127.0.0.1", 0), last, web)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    root = f"http://127.0.0.1:{server.server_address[1]}"
    action_samples = []

    def operator(actor):
        timings = []
        for index in range(20):
            oid = f"capacity-{(ord(actor) - ord('a')) * 20 + index:05}"
            start = time.perf_counter()
            auth = {"Authorization": "Bearer " + tokens[actor]}
            response = requests.post(
                root + "/api/actions/" + oid,
                headers=auth,
                json=dict(
                    expected_revision=0,
                    expected_source_revision=5,
                    status="in_progress",
                    assignee=actor,
                    note="Synthetic capacity action",
                ),
                timeout=15,
            )
            assert response.status_code == 200, (response.status_code, response.text)
            state = requests.get(root + "/api/state", headers=auth, timeout=15)
            assert state.status_code == 200
            detail = requests.get(root + "/api/orders/" + oid, headers=auth, timeout=15)
            assert detail.status_code == 200
            record = detail.json()
            assert (
                record["actions"][-1]["actor"] == actor
                and record["order"]["handling_revision"] == 1
            )
            assert state.json()["metrics"]["known_amount_minor"] == "12340000"
            timings.append(time.perf_counter() - start)
        return timings

    try:
        with ThreadPoolExecutor(5) as pool:
            for result in pool.map(operator, list("abcde")):
                action_samples.extend(result)
    finally:
        server.shutdown()
        server.server_close()
        worker.join()
    with last.connection() as con:
        assert con.execute("SELECT count(*) FROM actions").fetchone()[0] == 100
        assert con.execute("SELECT sum(handling_revision) FROM orders").fetchone()[0] == 100
        inputs = con.execute("SELECT sha256,body FROM inputs").fetchall()
        assert (
            len(inputs) == 1
            and hashlib.sha256(inputs[0]["body"]).hexdigest() == inputs[0]["sha256"]
        )
    backup = output / "recovery" / "snapshot.sqlite3"
    metadata = last.backup(backup)
    last.action(
        "capacity-00000",
        actor="a",
        expected_revision=1,
        expected_source_revision=5,
        status="done",
        assignee="a",
        note="After-backup action intentionally not restored",
    )
    failure_time = datetime.now(UTC)
    start = time.perf_counter()
    restored = Store.restore(backup, output / "isolated-restore")
    restored_state = restored.snapshot()
    restore_seconds = time.perf_counter() - start
    assert restored_state["snapshot_id"] == str(metadata["revision"])
    with restored.connection() as con:
        assert con.execute("SELECT count(*) FROM actions").fetchone()[0] == 100
        latest = con.execute("SELECT max(created_at) FROM actions").fetchone()[0]
    rpo = (failure_time - datetime.fromisoformat(latest)).total_seconds()
    assert rpo <= 3600 and restore_seconds <= 4 * 3600
    alert_start = datetime.now(UTC)
    last.signal("synthetic-controlled-failure", "SYNTHETIC_IMPORT_FAILURE")
    sink = last.monitor_once()
    alert_seconds = (datetime.now(UTC) - alert_start).total_seconds()
    assert sink["delivered"] >= 1 and alert_seconds <= 900
    stop.set()
    sampler.join()
    cpu1 = process.cpu_times()

    def p95(values):
        return sorted(values)[math.ceil(0.95 * len(values)) - 1]

    result = {
        "scope": "VERIFIED_LOCAL_SYNTHETIC_ONLY",
        "profile": {
            "orders": 10000,
            "source_rows": 50000,
            "payload_bytes": len(body),
            "operators": 5,
        },
        "environment": {
            "os": platform.platform(),
            "cpu": platform.processor(),
            "logical_cpus": psutil.cpu_count(),
            "physical_cpus": psutil.cpu_count(logical=False),
            "ram_bytes": psutil.virtual_memory().total,
        },
        "imports": {
            "samples_seconds": samples,
            "p95_seconds": p95(samples),
            "median_seconds": statistics.median(samples),
            "threshold_seconds": 300,
            "passes": p95(samples) <= 300,
            "conditions": "Fresh SQLite workspace per run, Python libraries warm, OS cache not flushed, same synthetic payload; domain import plus ready snapshot validation; not browser upload latency",
        },
        "operator_tasks": {
            "samples_seconds": action_samples,
            "p95_seconds": p95(action_samples),
            "threshold_seconds": 2,
            "passes": p95(action_samples) <= 2,
            "conditions": "5 concurrent registered operators, 20 tasks each, HTTP action+full state+detail roundtrip; Python clients/server share one process; browser render excluded",
            "verified_actions": 100,
        },
        "limits": limit_results,
        "recovery": {
            "restore_seconds": restore_seconds,
            "rpo_seconds": rpo,
            "restored_actions": 100,
            "post_backup_action_not_restored": True,
            "schema_version": 1,
        },
        "monitor": {"test_sink_seconds": alert_seconds, "real_owner_notification": "NOT_VERIFIED"},
        "resources": {
            "peak_combined_process_rss_bytes": max(memory),
            "cpu_user_seconds": cpu1.user - cpu0.user,
            "cpu_system_seconds": cpu1.system - cpu0.system,
        },
    }
    (output / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
