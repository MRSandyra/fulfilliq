import importlib.util
import json
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from fulfilliq.storage import resolve_snapshot

from fulfilliq import datasets, exports, local_pipeline, replay
from fulfilliq.transform import canonical_json, validate_batch


def pipeline(tmp_path):
    source = Path(__file__).parents[2] / "data" / "synthetic"
    datasets.prepare(source, tmp_path / "prepared")
    replay.create_batches(tmp_path / "prepared", tmp_path / "batches")
    local_pipeline.ingest_batches(tmp_path / "batches", tmp_path / "curated")
    exports.export_local(tmp_path / "curated", tmp_path / "exports", mode="synthetic")
    return source


def test_historical_reconciliation_and_snapshot_failure(tmp_path):
    pipeline(tmp_path)
    prepared = resolve_snapshot(tmp_path / "prepared")
    ledger = json.loads((prepared / "reconciliation.json").read_text())
    assert len(ledger) == 9 and sum(x["result"] == "accepted" for x in ledger) == 7
    assert {x["order_id"] for x in ledger if x["result"] == "rejected"} == {
        "fixture-order-c",
        "fixture-order-d",
    }
    overview = json.loads((resolve_snapshot(tmp_path / "exports") / "overview.json").read_text())
    assert (
        overview["total_orders"] == 7
        and overview["gmv_brl"] == 280
        and overview["late_delivered_orders"] == 6
    )
    public = tmp_path / "public"
    exports.copy_dashboard_data(tmp_path / "exports", public, mode="synthetic")
    before = (public / "current.json").read_bytes()

    def fail(_):
        raise OSError("failure before pointer commit")

    with pytest.raises(OSError):
        exports.copy_dashboard_data(tmp_path / "exports", public, mode="synthetic", failpoint=fail)
    assert (public / "current.json").read_bytes() == before
    with pytest.raises(ValueError):
        exports.copy_dashboard_data(tmp_path / "exports", public, mode="local")
    (public / "orders.csv").write_text("private-canary")
    with pytest.raises(ValueError, match="stale"):
        exports.copy_dashboard_data(tmp_path / "exports", public, mode="synthetic")


def test_no_outcomes_and_immutable_order_conflict(tmp_path):
    source = Path(__file__).parents[2] / "data" / "synthetic"
    datasets.prepare(source, tmp_path / "prepared")
    prepared = resolve_snapshot(tmp_path / "prepared")
    event = json.loads((prepared / "order_placed.jsonl").read_text().splitlines()[0])
    body = (canonical_json(event) + "\n").encode()
    folder = tmp_path / "curated" / "curated" / "order_placed"
    folder.mkdir(parents=True)
    (folder / "a.jsonl").write_bytes(body)
    exports.export_local(tmp_path / "curated", tmp_path / "export", mode="synthetic")
    ov = json.loads((resolve_snapshot(tmp_path / "export") / "overview.json").read_text())
    assert ov["total_orders"] == 1 and ov["late_delivery_rate"] is None
    (folder / "b.jsonl").write_text(canonical_json(dict(event, order_value_brl=99)) + "\n")
    with pytest.raises(ValueError, match="IMMUTABLE_ORDER_CONFLICT"):
        exports.export_local(tmp_path / "curated", tmp_path / "export", mode="synthetic")


def test_cardinality_failure_preserves_previous_prepared_snapshot(tmp_path):
    source = pipeline(tmp_path)
    bad = tmp_path / "bad-source"
    shutil.copytree(source, bad)
    product = bad / "olist_products_dataset.csv"
    lines = product.read_text().splitlines()
    product.write_text("\n".join(lines + [lines[1]]) + "\n")
    before = (tmp_path / "prepared" / "current.json").read_bytes()
    with pytest.raises(datasets.SourceValidationError, match="DUPLICATE_PRIMARY_KEY"):
        datasets.prepare(bad, tmp_path / "prepared")
    assert (tmp_path / "prepared" / "current.json").read_bytes() == before


def test_conditional_s3_first_retry_concurrent_conflict_and_access_denial():
    spec = importlib.util.spec_from_file_location(
        "lambda_safety", Path(__file__).parents[2] / "lambda" / "handler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class S3:
        def __init__(self):
            self.objects = {}
            self.lock = threading.Lock()
            self.gets = 0
            self.deny = False

        def put_object(self, *, Bucket, Key, Body, IfNoneMatch, **kw):
            assert IfNoneMatch == "*"
            if self.deny:
                raise ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")
            with self.lock:
                if Key in self.objects:
                    raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
                self.objects[Key] = Body

        def get_object(self, *, Bucket, Key):
            self.gets += 1
            if Key not in self.objects:
                raise ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
            return {"Body": BytesIO(self.objects[Key])}

    s3 = S3()

    def put(body):
        return module._put_immutable(
            s3, bucket="test", key="curated/key", body=body, content_type="application/json"
        )

    assert put(b"one") is False and s3.gets == 0
    assert put(b"one") is True
    with pytest.raises(ValueError):
        put(b"two")
    s3.deny = True
    with pytest.raises(ClientError):
        put(b"one")
    s3 = S3()
    barrier = threading.Barrier(2)

    def writer(body):
        barrier.wait()
        try:
            return put(body)
        except ValueError:
            return "CONFLICT"

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(writer, [b"a", b"b"]))
    assert results.count(False) == 1 and results.count("CONFLICT") == 1


@pytest.mark.parametrize("raw", ["null", "[]", "42", '"text"', "{broken"])
def test_json_root_is_redacted_and_controlled(raw):
    with pytest.raises(ValueError) as err:
        validate_batch(raw + "\n")
    assert raw not in str(err.value) or raw == "42" and "42" not in str(err.value)
