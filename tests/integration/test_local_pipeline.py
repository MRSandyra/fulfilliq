from fulfilliq.storage import resolve_snapshot

from fulfilliq.local_pipeline import ingest_batches
from fulfilliq.transform import batch_id_from_bytes, canonical_json


def event():
    return {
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


def test_local_ingest_idempotence_and_quarantine(tmp_path):
    source = tmp_path / "batches" / "order_placed"
    source.mkdir(parents=True)
    body = (canonical_json(event()) + "\n").encode()
    (source / (batch_id_from_bytes(body) + ".jsonl")).write_bytes(body)
    output = tmp_path / "output"
    first = ingest_batches(tmp_path / "batches", output)
    before = (output / "current.json").read_bytes()
    (source / "bad.jsonl").write_text("{broken\n")
    second = ingest_batches(tmp_path / "batches", output)
    assert first["curated"] == 1 and first["quarantined"] == 0
    assert second["quarantined"] == 1
    assert second["duplicates"] == 1
    assert list((output / "quarantine").glob("*.json"))
    assert (output / "current.json").read_bytes() == before
    assert len(list(resolve_snapshot(output).glob("curated/*/*.jsonl"))) == 1
