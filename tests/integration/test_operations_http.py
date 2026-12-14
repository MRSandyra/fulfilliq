import threading

import pytest
import requests
from fulfilliq.operations import OperationError
from fulfilliq.ops_server import LocalServer


@pytest.fixture
def local_http(ops_store, tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text(
        '<h1>Synthetic app</h1><script src="/assets/index-synthetic.js"></script>'
    )
    (web / "orders.csv").write_text("PRIVATE_CANARY_MUST_NOT_BE_SERVED")
    (web / "assets").mkdir()
    (web / "assets" / "orders.csv").write_text("PRIVATE_CANARY_MUST_NOT_BE_SERVED")
    (web / "assets" / "orders.js").write_text("PRIVATE_CANARY_MUST_NOT_BE_SERVED")
    (web / "assets" / "index-synthetic.js").write_text("/* synthetic reviewed build asset */")
    tokens = ops_store.rotate_keys()
    server = LocalServer(("127.0.0.1", 0), ops_store, web)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", tokens
    server.shutdown()
    server.server_close()
    worker.join()


def test_e2e_auth_import_detail_action_restart_and_revocation(
    local_http, ops_store, ops_event, ops_csv
):
    root, tokens = local_http
    auth = {"Authorization": "Bearer " + tokens["a"]}
    assert requests.get(root + "/api/state", timeout=5).status_code == 401
    for path in [
        "/orders.csv",
        "/data/orders.csv",
        "/assets/orders.csv",
        "/assets/orders.js",
        "/operations.sqlite3",
        "/assets/../operations.sqlite3",
    ]:
        r = requests.get(root + path, timeout=5)
        assert r.status_code == 404 and "PRIVATE_CANARY" not in r.text
    assert requests.get(root + "/assets/index-synthetic.js", timeout=5).status_code == 200
    assert (
        requests.get(
            root + "/api/state",
            headers={**auth, "Origin": "https://evil.example.invalid"},
            timeout=5,
        ).status_code
        == 403
    )
    assert (
        requests.get(
            root + "/api/state", headers={**auth, "Host": "evil.example.invalid"}, timeout=5
        ).status_code
        == 403
    )
    r = requests.post(
        root + "/api/import",
        headers={**auth, "Content-Type": "text/csv"},
        data=ops_csv([ops_event]),
        timeout=5,
    )
    assert r.status_code == 200 and r.json()["counts"]["accepted"] == 1
    payload = {
        "expected_revision": 0,
        "expected_source_revision": 1,
        "status": "in_progress",
        "assignee": "a",
        "note": "PRIVATE_NOTE_CANARY",
    }
    r = requests.post(root + "/api/actions/order-1", headers=auth, json=payload, timeout=5)
    assert r.status_code == 200
    first_state = requests.get(root + "/api/state", headers=auth, timeout=5).json()
    assert first_state["orders"][0]["handling_revision"] == 1
    second_payload = dict(payload, expected_revision=1, status="done")
    assert (
        requests.post(
            root + "/api/actions/order-1", headers=auth, json=second_payload, timeout=5
        ).status_code
        == 200
    )
    second_state = requests.get(root + "/api/state", headers=auth, timeout=5).json()
    assert second_state["orders"][0]["handling_revision"] == 2
    assert int(second_state["snapshot_id"]) > int(first_state["snapshot_id"])
    bad_import = requests.post(
        root + "/api/import",
        headers={**auth, "Content-Type": "text/csv"},
        data=ops_csv([dict(ops_event, amount="NaN")]),
        timeout=5,
    )
    assert bad_import.status_code == 422
    quality_state = requests.get(root + "/api/state", headers=auth, timeout=5).json()
    assert quality_state["orders"] == second_state["orders"]
    assert quality_state["quality"]["last_import"]["status"] == "rejected"
    assert quality_state["quality"]["rejected_imports"] == 1
    assert (
        requests.post(
            root + "/api/actions/order-1", headers=auth, json=payload, timeout=5
        ).status_code
        == 409
    )
    detail = requests.get(root + "/api/orders/order-1", headers=auth, timeout=5).json()
    assert (
        detail["actions"][0]["actor"] == "a"
        and detail["actions"][0]["body"]["note"] == "PRIVATE_NOTE_CANARY"
    )
    assert requests.get(root + "/ops", timeout=5).headers["Cache-Control"] == "no-store"
    assert requests.post(root + "/api/logout", headers=auth, timeout=5).status_code == 200
    assert requests.get(root + "/api/state", headers=auth, timeout=5).status_code == 401


def test_rejects_lan_bind_and_erasure_while_serving(local_http, ops_store, tmp_path):
    with pytest.raises(OperationError, match="LOOPBACK_ONLY"):
        LocalServer(("0.0.0.0", 0), ops_store, tmp_path)
    with pytest.raises(ValueError, match="WORKSPACE_SERVER_ACTIVE"):
        ops_store.erase(confirmation="demo")


def test_malformed_request_is_controlled(local_http):
    root, tokens = local_http
    headers = {"Authorization": "Bearer " + tokens["a"], "Content-Type": "application/json"}
    for body in [b"null", b"[]", b"{}", b"\xff", b"{broken"]:
        r = requests.post(root + "/api/actions/order-1", headers=headers, data=body, timeout=5)
        assert r.status_code == 422 and "Traceback" not in r.text
