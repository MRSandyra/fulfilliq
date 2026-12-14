import csv
import io

import pytest
from fulfilliq.operations import Store


@pytest.fixture
def ops_config():
    return dict(
        store_id="demo",
        source_id="csv-v1",
        currency="IDR",
        minor_units=2,
        timezone="Asia/Jakarta",
        dataset_kind="synthetic",
        operators=["a", "b", "c", "d", "e"],
    )


@pytest.fixture
def ops_store(tmp_path, ops_config):
    store = Store(tmp_path / "private")
    store.initialize(ops_config)
    return store


@pytest.fixture
def ops_event():
    return dict(
        dataset_kind="synthetic",
        store_id="demo",
        source_id="csv-v1",
        order_id="order-1",
        revision="1",
        status="shipped",
        ordered_at="2026-12-01T09:00:00+07:00",
        promised_date="2026-12-05",
        delivered_date="",
        amount="12.34",
        currency="IDR",
        updated_at="2026-12-02T10:00:00+07:00",
        source_as_of="2026-12-13T09:00:00+07:00",
    )


@pytest.fixture
def ops_csv():
    def encode(rows):
        out = io.StringIO(newline="")
        w = csv.DictWriter(out, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
        return out.getvalue().encode()

    return encode
