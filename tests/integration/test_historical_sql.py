from decimal import Decimal
from pathlib import Path

import duckdb


def test_reviewed_sql_deduplicates_identical_events_and_fails_closed_on_conflict():
    con = duckdb.connect()
    con.execute("CREATE SCHEMA fulfilliq")
    con.execute("""CREATE TABLE fulfilliq.raw_order_placed AS SELECT 'one' AS order_id,
                   '2026-01-01' AS promised_delivery_date, 12.34::DECIMAL(18,2) AS order_value_brl""")
    con.execute("""CREATE TABLE fulfilliq.raw_delivery_outcome AS SELECT 'one' AS order_id,
                   '2026-01-02' AS delivered_date, 'delivered' AS final_order_status""")
    root = Path(__file__).resolve().parents[2] / "sql"
    con.execute((root / "03_quality_views.sql").read_text())
    con.execute((root / "04_order_facts.sql").read_text())
    con.execute("INSERT INTO fulfilliq.raw_order_placed SELECT * FROM fulfilliq.raw_order_placed")
    assert con.execute(
        "SELECT count(*),sum(order_value_brl) FROM fulfilliq.v_order_delivery"
    ).fetchone() == (1, Decimal("12.34"))
    con.execute("INSERT INTO fulfilliq.raw_order_placed VALUES ('one','2026-01-03',50.00)")
    assert con.execute("SELECT count(*) FROM fulfilliq.v_historical_conflicts").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM fulfilliq.v_order_delivery").fetchone()[0] == 0
    con.close()
