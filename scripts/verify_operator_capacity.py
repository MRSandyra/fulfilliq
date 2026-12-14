"""Repeat only operator capacity after an HTTP change; reuse a maximum-size fixture."""

from __future__ import annotations

import argparse
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from fulfilliq.operations import Store
from fulfilliq.ops_server import LocalServer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--state", type=Path, required=True, help="Synthetic capacity workspace only"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Evidence destination must be new")
    store = Store(args.state)
    state = store.snapshot()
    assert state["config"]["dataset_kind"] == "synthetic"
    assert state["metrics"]["total_orders"] == 10_000
    assert state["metrics"]["known_amount_minor"] == "12340000"
    ids = [o["order_id"] for o in state["orders"] if o["handling_revision"] == 0][:100]
    assert len(ids) == 100
    with store.connection() as con:
        before = con.execute("SELECT count(*) FROM actions").fetchone()[0]
    keys = store.rotate_keys()
    server = LocalServer(("127.0.0.1", 0), store, args.output.parent / "capacity-static")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = f"http://127.0.0.1:{server.server_address[1]}"

    def operator(index):
        actor = "abcde"[index]
        auth = {"Authorization": "Bearer " + keys[actor]}
        samples = []
        for oid in ids[index * 20 : (index + 1) * 20]:
            start = time.perf_counter()
            response = requests.post(
                root + "/api/actions/" + oid,
                headers=auth,
                json=dict(
                    expected_revision=0,
                    expected_source_revision=5,
                    status="in_progress",
                    assignee=actor,
                    note="Synthetic capacity verification",
                ),
                timeout=15,
            )
            assert response.status_code == 200, (response.status_code, response.text)
            current = requests.get(root + "/api/state", headers=auth, timeout=15)
            detail = requests.get(root + "/api/orders/" + oid, headers=auth, timeout=15)
            assert current.status_code == detail.status_code == 200
            assert current.json()["metrics"]["known_amount_minor"] == "12340000"
            record = detail.json()
            assert record["order"]["handling_revision"] == 1
            assert record["actions"][-1]["actor"] == actor
            samples.append(time.perf_counter() - start)
        return samples

    try:
        with ThreadPoolExecutor(5) as pool:
            samples = [sample for group in pool.map(operator, range(5)) for sample in group]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    with store.connection() as con:
        assert con.execute("SELECT count(*) FROM actions").fetchone()[0] == before + 100
    final = store.snapshot()
    assert final["metrics"] == state["metrics"]
    assert {o["order_id"] for o in final["orders"]} == {o["order_id"] for o in state["orders"]}
    p95 = sorted(samples)[math.ceil(0.95 * len(samples)) - 1]
    result = dict(
        scope="VERIFIED_LOCAL_SYNTHETIC_ONLY",
        samples_seconds=samples,
        p95_seconds=p95,
        threshold_seconds=2,
        passes=p95 <= 2,
        verified_new_actions=100,
        initial_actions=before,
        final_actions=before + 100,
        conditions="5 concurrent threads, 20 HTTP action+full-state+detail tasks each, "
        "maximum-size imported store reused; client/server in one process, render excluded; "
        "first cache cold and subsequent revision invalidation exercised",
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
