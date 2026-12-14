import importlib.util
import json
from io import BytesIO
from pathlib import Path

from botocore.exceptions import ClientError

from fulfilliq.transform import batch_id_from_bytes, canonical_json


class FakeS3:
    def __init__(self, objects: dict[str, bytes]):
        self.objects = objects
        self.puts: list[str] = []

    def get_object(self, *, Bucket, Key):
        return {"Body": BytesIO(self.objects[Key])}

    def put_object(self, *, Bucket, Key, Body, **kwargs):
        if kwargs.get("IfNoneMatch") == "*" and Key in self.objects:
            raise ClientError(
                {
                    "Error": {"Code": "PreconditionFailed"},
                    "ResponseMetadata": {"HTTPStatusCode": 412},
                },
                "PutObject",
            )
        self.objects[Key] = Body
        self.puts.append(Key)


def load_handler():
    path = Path(__file__).parents[2] / "lambda" / "handler.py"
    spec = importlib.util.spec_from_file_location("fulfilliq_lambda_handler", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.handler


def test_namespaced_olist_event_is_written_outside_the_smoke_prefix():
    event = {
        "schema_version": 1,
        "event_type": "order_placed",
        "order_id": "fixture-order",
        "event_ts": "2018-03-01T09:00:00",
        "promised_delivery_date": "2018-03-10",
        "customer_state": "SP",
        "seller_state": "RJ",
        "items_count": 1,
        "seller_count": 1,
        "order_value_brl": 10,
        "freight_brl": 2,
        "product_category_primary": "housewares",
    }
    batch_id = batch_id_from_bytes((canonical_json(event) + "\n").encode())
    raw_key = f"raw/olist/olist-2018-08-31-100/order_placed/{batch_id}.jsonl"
    s3 = FakeS3({raw_key: (json.dumps(event) + "\n").encode()})
    invoke_event = {"Records": [{"s3": {"bucket": {"name": "bucket"}, "object": {"key": raw_key}}}]}

    response = load_handler()(invoke_event, None, s3_client=s3)

    assert response["records"][0]["status"] == "curated"
    assert f"curated/olist/olist-2018-08-31-100/order_placed/{batch_id}.jsonl" in s3.objects
    assert f"curated/order_placed/{batch_id}.jsonl" not in s3.objects

    duplicate = load_handler()(invoke_event, None, s3_client=s3)
    assert duplicate["records"][0]["status"] == "duplicate"
    assert s3.puts == [f"curated/olist/olist-2018-08-31-100/order_placed/{batch_id}.jsonl"]


def test_multi_record_delivery_quarantines_bad_batch_and_keeps_duplicate_idempotent():
    good = {
        "schema_version": 1,
        "event_type": "order_placed",
        "order_id": "batch-good",
        "event_ts": "2018-03-01T09:00:00",
        "promised_delivery_date": "2018-03-10",
        "customer_state": "SP",
        "seller_state": "RJ",
        "items_count": 1,
        "seller_count": 1,
        "order_value_brl": 10,
        "freight_brl": 2,
        "product_category_primary": "housewares",
    }
    batch_id = batch_id_from_bytes((canonical_json(good) + "\n").encode())
    good_key = f"raw/order_placed/{batch_id}.jsonl"
    bad_key = "raw/order_placed/bad.jsonl"
    s3 = FakeS3({good_key: (json.dumps(good) + "\n").encode(), bad_key: b"{broken\n"})
    event = {
        "Records": [
            {"s3": {"bucket": {"name": "bucket"}, "object": {"key": good_key}}},
            {"s3": {"bucket": {"name": "bucket"}, "object": {"key": bad_key}}},
        ]
    }

    first = load_handler()(event, None, s3_client=s3)
    retry = load_handler()(
        {"Records": [event["Records"][0], event["Records"][0]]}, None, s3_client=s3
    )

    assert [row["status"] for row in first["records"]] == ["curated", "quarantined"]
    assert [row["status"] for row in retry["records"]] == ["duplicate", "duplicate"]
    assert s3.puts.count(f"curated/order_placed/{batch_id}.jsonl") == 1
    assert any(key.startswith("quarantine/") for key in s3.objects)
