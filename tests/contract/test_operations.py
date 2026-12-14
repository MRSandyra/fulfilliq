import csv
import io
from datetime import UTC, datetime
from decimal import Decimal
from itertools import permutations

import pytest
from fulfilliq.operations import OperationError, Store, minor_units, parse_files


@pytest.fixture
def config():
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
def store(tmp_path, config):
    result = Store(tmp_path / "private")
    result.initialize(config)
    return result


def event(**changes):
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
        **changes,
    )


def csv_bytes(rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode()


def upload(store, rows):
    return store.import_files([("orders.csv", csv_bytes(rows))])


def test_rows_money_and_missing_values_reconcile_independently(store):
    rows = [
        event(),
        dict(event(), order_id="cancel", status="canceled", amount="", promised_date=""),
        dict(
            event(), order_id="late", status="delivered", delivered_date="2026-12-06", amount="0.01"
        ),
    ]
    report = upload(store, rows)
    assert report["rows"] == sum(report["counts"].values()) == 3
    state = store.snapshot(now=datetime(2026, 12, 13, tzinfo=UTC))
    assert {r["order_id"] for r in state["orders"]} == {"order-1", "cancel", "late"}
    assert state["metrics"]["known_amount_minor"] == str(
        int((Decimal("12.34") + Decimal("0.01")) * 100)
    )
    assert state["metrics"]["amount_minor"] is None
    assert state["metrics"]["eligible_deliveries"] == state["metrics"]["late_deliveries"] == 1
    assert next(r for r in state["orders"] if r["order_id"] == "order-1")["overdue"]
    assert upload(store, rows)["counts"]["duplicate"] == 3


@pytest.mark.parametrize(
    "amount", ["NaN", "Infinity", "-1", "1e100", "2.675", "99999999999999999999", "1.001"]
)
def test_invalid_money_never_changes_previous_dataset(store, amount):
    upload(store, [event()])
    before = store.snapshot()["orders"]
    with pytest.raises(OperationError) as error:
        upload(store, [dict(event(), order_id="other", amount=amount)])
    assert error.value.report["ledger"][0]["reason"] == "AMOUNT_INVALID_OR_EXCESS_PRECISION"
    assert store.snapshot()["orders"] == before


def test_revision_permutations_and_equal_version_conflicts(tmp_path, config):
    rows = [event(), dict(event(), revision="2", promised_date="2026-12-08")]
    for i, order in enumerate(permutations(rows)):
        store = Store(tmp_path / str(i))
        store.initialize(config)
        upload(store, list(order))
        assert store.snapshot()["orders"][0]["promised_date"] == "2026-12-08"
        assert len(store.detail("order-1")["versions"]) == 2
        before = store.snapshot()["orders"]
        with pytest.raises(OperationError):
            upload(store, [dict(rows[1], amount="99.00")])
        assert store.snapshot()["orders"] == before


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"status": "returned"}, "UNSUPPORTED_SHIPPING_STATUS"),
        ({"shipment_count": "2"}, "SPLIT_SHIPMENT_UNSUPPORTED"),
        ({"dataset_kind": "olist"}, "SOURCE_NAMESPACE_OR_CURRENCY_MISMATCH"),
        ({"updated_at": "01/02/2026"}, "TIMESTAMP_REQUIRES_ISO8601_OFFSET"),
    ],
)
def test_unsupported_business_cases_have_safe_row_ledger(store, changes, code):
    with pytest.raises(OperationError) as error:
        upload(store, [dict(event(), **changes)])
    assert error.value.report["ledger"][0]["line"] == 2
    assert error.value.report["ledger"][0]["reason"] == code
    assert not store.snapshot()["orders"]


def test_bytes_rows_orders_limits_and_multifile_sum(config, monkeypatch):
    import fulfilliq.operations as ops

    body = csv_bytes([event()])
    monkeypatch.setattr(ops, "MAX_BYTES", len(body))
    assert len(parse_files([("one", body)], config)[1]) == 1
    with pytest.raises(OperationError, match="50_MIB"):
        parse_files([("one", body + b" ")], config)
    with pytest.raises(OperationError, match="50_MIB"):
        parse_files([("a", body), ("b", body)], config)
    monkeypatch.setattr(ops, "MAX_BYTES", 50 * 1024 * 1024)
    monkeypatch.setattr(ops, "MAX_ROWS", 2)
    assert len(parse_files([("a", csv_bytes([event(), event()]))], config)[1]) == 2
    with pytest.raises(OperationError, match="50000"):
        parse_files([("a", csv_bytes([event()] * 3))], config)
    monkeypatch.setattr(ops, "MAX_ROWS", 50_000)
    monkeypatch.setattr(ops, "MAX_ORDERS", 2)
    parse_files([("a", csv_bytes([event(), dict(event(), order_id="two")]))], config)
    with pytest.raises(OperationError, match="10000"):
        parse_files(
            [
                (
                    "a",
                    csv_bytes(
                        [event(), dict(event(), order_id="two"), dict(event(), order_id="three")]
                    ),
                )
            ],
            config,
        )


def test_empty_encoding_and_blank_rows_are_controlled(config):
    for body in [b"", b"\xff\xfe", b"[]", b"null"]:
        with pytest.raises(OperationError):
            parse_files([("file", body)], config)
    rows, ledger = parse_files([("file", csv_bytes([event()]) + b"\n")], config)
    assert len(rows) == 1 and ledger[-1]["result"] == "rejected"


def test_minor_units_exact_boundary():
    assert minor_units("9999999999.99", 2) == 999_999_999_999
    with pytest.raises(OperationError):
        minor_units("10000000000.00", 2)
