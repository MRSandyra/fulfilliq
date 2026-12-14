"""Generate explicitly synthetic generic CSV; never read or transform Olist."""

from __future__ import annotations

import argparse
import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    today = now.date()
    config = dict(
        store_id="demo",
        source_id="csv-v1",
        currency="IDR",
        minor_units=2,
        timezone="Asia/Jakarta",
        dataset_kind="synthetic",
        operators=["demo-1", "demo-2", "demo-3", "demo-4", "demo-5"],
        freshness_hours=36,
        operational_owner=None,
        backup_owner=None,
        monitoring_owner=None,
    )
    (args.output / "demo-config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    rows = []
    for index, status in enumerate(["shipped", "processing", "new", "canceled", "delivered"]):
        promise = (today + timedelta(days=index - 2)).isoformat() if index != 2 else ""
        rows.append(
            dict(
                dataset_kind="synthetic",
                store_id="demo",
                source_id="csv-v1",
                order_id=f"demo-order-{index + 1}",
                revision=1,
                status=status,
                ordered_at=(now - timedelta(days=5)).isoformat(),
                promised_date=promise,
                delivered_date=today.isoformat() if status == "delivered" else "",
                amount="" if index == 2 else "125000.50",
                currency="IDR",
                updated_at=now.isoformat(),
                source_as_of=now.isoformat(),
            )
        )
    with (args.output / "demo-orders.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(
        "Synthetic fixtures written. Currency/timezone are example configuration, not agreed store semantics."
    )


if __name__ == "__main__":
    main()
