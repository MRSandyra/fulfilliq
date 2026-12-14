import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fulfilliq.operations import OperationError, Store
from fulfilliq.storage import immutable_write


def test_five_writers_detect_conflict_and_actions_survive_restart(ops_store, ops_event, ops_csv):
    ops_store.import_files([("input", ops_csv([ops_event]))])
    barrier = threading.Barrier(5)

    def write(actor):
        barrier.wait()
        try:
            return ops_store.action(
                "order-1",
                actor=actor,
                expected_revision=0,
                status="in_progress",
                assignee=actor,
                note="reviewed",
            )
        except OperationError as e:
            return e.code

    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(write, list("abcde")))
    assert sum(isinstance(r, dict) for r in results) == 1
    assert results.count("CONCURRENT_UPDATE_REFRESH_REQUIRED") == 4
    restarted = Store(ops_store.directory)
    detail = restarted.detail("order-1")
    assert len(detail["actions"]) == 1
    assert detail["order"]["handling_revision"] == 1
    assert detail["actions"][0]["body"]["note"] == "reviewed"


@pytest.mark.parametrize("stage", ["after_inputs", "after_order", "before_commit"])
def test_import_failure_rolls_back_data_inputs_and_revision(ops_store, ops_event, ops_csv, stage):
    ops_store.import_files([("input", ops_csv([ops_event]))])
    before = ops_store.snapshot()

    def fail(point):
        if point == stage:
            raise OSError("synthetic failure")

    with pytest.raises(OSError):
        ops_store.import_files(
            [("input", ops_csv([dict(ops_event, order_id="new")]))], failpoint=fail
        )
    after = ops_store.snapshot()
    assert before["snapshot_id"] == after["snapshot_id"]
    assert before["orders"] == after["orders"]
    with ops_store.connection() as con:
        assert con.execute("SELECT count(*) FROM inputs").fetchone()[0] == 1
        assert con.execute("SELECT count(*) FROM imports").fetchone()[0] == 1


def test_action_failure_is_not_a_partial_audit_entry(ops_store, ops_event, ops_csv):
    ops_store.import_files([("input", ops_csv([ops_event]))])

    def fail(_):
        raise OSError("synthetic failure")

    with pytest.raises(OSError):
        ops_store.action(
            "order-1",
            actor="a",
            expected_revision=0,
            status="done",
            assignee=None,
            note="no commit",
            failpoint=fail,
        )
    assert ops_store.detail("order-1")["actions"] == []
    assert ops_store.detail("order-1")["order"]["handling_revision"] == 0


def test_backup_restore_rollback_and_canary_erasure(ops_store, ops_event, ops_csv, tmp_path):
    ops_store.import_files([("input", ops_csv([ops_event]))])
    ops_store.action(
        "order-1",
        actor="a",
        expected_revision=0,
        status="in_progress",
        assignee="a",
        note="SYNTHETIC-CANARY-PRIVATE",
    )
    path = ops_store.directory / "backups" / "test.sqlite3"
    backup = ops_store.backup(path)
    ops_store.action(
        "order-1", actor="b", expected_revision=1, status="done", assignee="b", note="after backup"
    )
    restored = Store.restore(path, tmp_path / "restore")
    assert restored.detail("order-1")["order"]["handling_revision"] == 1
    assert restored.detail("order-1")["actions"][0]["body"]["note"] == "SYNTHETIC-CANARY-PRIVATE"
    assert restored.snapshot()["snapshot_id"] == str(backup["revision"])
    with pytest.raises(OperationError):
        Store.restore(path, ops_store.directory)
    restored.erase(confirmation="demo")
    ops_store.erase(confirmation="demo")
    for folder in (ops_store.directory, restored.directory):
        assert not any(
            b"SYNTHETIC-CANARY-PRIVATE" in p.read_bytes() for p in folder.rglob("*") if p.is_file()
        )


def test_monitor_local_sink_and_safe_errors(ops_store, ops_event, ops_csv):
    canary = "private-canary@example.invalid"
    with pytest.raises(OperationError) as err:
        ops_store.import_files([("input", ops_csv([dict(ops_event, amount=canary)]))])
    assert canary not in str(err.value) and canary not in json.dumps(err.value.report)
    result = ops_store.monitor_once(now=datetime(2026, 12, 13, tzinfo=UTC))
    assert result["delivered"] >= 1 and result["receiver"] == "LOCAL_TEST_SINK"
    sink = (ops_store.directory / "local-alert-sink.jsonl").read_text()
    assert canary not in sink and "IMPORT_REJECTED" in sink


def test_immutable_first_retry_conflict_and_failure(tmp_path):
    target = tmp_path / "curated.jsonl"
    barrier = threading.Barrier(2)

    def write(body):
        barrier.wait()
        try:
            return immutable_write(target, body)
        except ValueError:
            return "CONFLICT"

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(write, [b"a", b"b"]))
    assert results.count(False) == 1 and results.count("CONFLICT") == 1
    assert immutable_write(target, target.read_bytes()) is True


def test_concurrent_identical_import_has_one_durable_input(ops_store, ops_event, ops_csv):
    barrier = threading.Barrier(2)

    def import_once(_):
        barrier.wait()
        return ops_store.import_files([("same", ops_csv([ops_event]))])

    with ThreadPoolExecutor(2) as pool:
        receipts = list(pool.map(import_once, range(2)))
    assert sorted(r["counts"]["accepted"] for r in receipts) == [0, 1]
    assert sum(r["counts"]["duplicate"] for r in receipts) == 1
    with ops_store.connection() as con:
        assert con.execute("SELECT count(*) FROM inputs").fetchone()[0] == 1


def test_imported_correction_blocks_stale_operator_action(ops_store, ops_event, ops_csv):
    ops_store.import_files([("v1", ops_csv([ops_event]))])
    ops_store.import_files(
        [("v2", ops_csv([dict(ops_event, revision="2", promised_date="2026-12-12")]))]
    )
    with pytest.raises(OperationError, match="CONCURRENT_UPDATE"):
        ops_store.action(
            "order-1",
            actor="a",
            expected_revision=0,
            expected_source_revision=1,
            status="done",
            assignee="a",
            note="stale promise",
        )
    assert ops_store.detail("order-1")["actions"] == []


def test_receipt_preview_does_not_truncate_durable_ledger_or_mutate_cached_orders(
    ops_store, ops_event, ops_csv
):
    ops_store.import_files(
        [("input", ops_csv([dict(ops_event, order_id=f"item-{i}") for i in range(60)]))]
    )
    preview = ops_store.snapshot(preview_ledger=True)
    assert preview["quality"]["last_import"]["ledger_truncated"] is True
    assert len(preview["quality"]["last_import"]["ledger"]) == 50
    preview["orders"][0]["status"] = "canceled"
    original = ops_store.snapshot()
    assert len(original["quality"]["last_import"]["ledger"]) == 60
    assert original["orders"][0]["status"] == ops_event["status"]
