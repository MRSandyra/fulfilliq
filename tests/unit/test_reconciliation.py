import json

import pytest

from fulfilliq import reconciliation


def _local_export(tmp_path):
    overview = {
        "total_orders": 3,
        "eligible_delivered_orders": 2,
        "late_delivered_orders": 1,
        "late_delivery_rate": 0.5,
        "gmv_brl": 60.0,
        "undelivered_orders": 1,
    }
    (tmp_path / "overview.json").write_text(json.dumps(overview))
    return overview


def test_reconcile_cloud_emits_machine_readable_match(tmp_path, monkeypatch):
    overview = _local_export(tmp_path)
    monkeypatch.setattr(
        reconciliation.athena,
        "query_rows",
        lambda sql, *, workgroup: (
            "query-123",
            [{"conflicts": "0"}]
            if "v_historical_conflicts" in sql
            else [{key: str(value) for key, value in overview.items()}],
        ),
    )

    result = reconciliation.reconcile_cloud(
        tmp_path, view="fulfilliq.v_order_delivery", workgroup="wg"
    )

    assert result["status"] == "MATCH"
    assert result["athena_query_execution_id"] == "query-123"
    assert all(metric["matches"] for metric in result["metrics"].values())


def test_reconcile_cloud_rejects_unsafe_identifier_and_reports_mismatch(tmp_path, monkeypatch):
    _local_export(tmp_path)
    with pytest.raises(ValueError, match="identifier"):
        reconciliation.reconcile_cloud(tmp_path, view="x; drop table x", workgroup="wg")
    monkeypatch.setattr(
        reconciliation.athena,
        "query_rows",
        lambda sql, *, workgroup: (
            "query-456",
            [{"conflicts": "0"}] if "v_historical_conflicts" in sql else [{"total_orders": "4"}],
        ),
    )
    result = reconciliation.reconcile_cloud(
        tmp_path, view="fulfilliq.v_order_delivery", workgroup="wg"
    )
    assert result["status"] == "MISMATCH"


def test_reconciliation_fails_closed_before_kpis_on_conflicts(tmp_path, monkeypatch):
    _local_export(tmp_path)
    queries = []

    def query(sql, *, workgroup):
        queries.append(sql)
        return "conflict-query", [{"conflicts": "1"}]

    monkeypatch.setattr(reconciliation.athena, "query_rows", query)
    with pytest.raises(ValueError, match="IMMUTABLE_ORDER_CONFLICT"):
        reconciliation.reconcile_cloud(tmp_path, view="fulfilliq.v_order_delivery", workgroup="wg")
    assert len(queries) == 1
