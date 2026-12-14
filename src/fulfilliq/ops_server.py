"""Loopback development server. This is explicitly NOT LAN/internet hosting."""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .operations import IDENTIFIER, MAX_BYTES, OperationError, Store
from .storage import FileLease


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, store: Store, web: Path):
        if address[0] != "127.0.0.1":
            raise OperationError("LOOPBACK_ONLY_LAN_INTERNET_UNSUPPORTED")
        self.store = store
        self.web = web.resolve()
        if store.directory.is_relative_to(self.web):
            raise OperationError("PRIVATE_STATE_INSIDE_WEB_ROOT")
        index_file = self.web / "index.html"
        self.assets = (
            set(
                re.findall(
                    r'(?:src|href)="(/assets/[A-Za-z0-9_-]+\.(?:js|css))"',
                    index_file.read_text(encoding="utf-8"),
                )
            )
            if index_file.is_file()
            else set()
        )
        self.slots = threading.BoundedSemaphore(5)
        self.state_lock = threading.Lock()
        self.state_key: tuple | None = None
        self.state_body = b""
        self.lease = FileLease(store.directory / ".server-lock")
        try:
            super().__init__(address, Handler)
        except BaseException:
            self.lease.close()
            raise

    def server_close(self):
        super().server_close()
        self.lease.close()

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            request.sendall(
                b"HTTP/1.0 429 Too Many Requests\r\nContent-Length: 0\r\nRetry-After: 1\r\n\r\n"
            )
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def state_payload(self) -> bytes:
        # Five operators often refresh the same committed revision together.
        # Share its encoded snapshot; never serve a cache across a committed
        # action/import/alert change, and refresh calculation time each second.
        with self.state_lock:
            with self.store.connection() as con:
                key = (
                    con.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0],
                    con.execute("SELECT count(*) FROM imports").fetchone()[0],
                    con.execute(
                        "SELECT count(*) FROM alerts WHERE delivered_at IS NULL"
                    ).fetchone()[0],
                    int(time.time()),
                )
            if key != self.state_key:
                state = self.store.snapshot(preview_ledger=True)
                self.state_body = json.dumps(state, allow_nan=False, separators=(",", ":")).encode()
                self.state_key = key
            return self.state_body


class Handler(BaseHTTPRequestHandler):
    server: LocalServer

    def log_message(self, format, *args):
        pass  # No URL, payload, token, or customer data in access logs.

    def respond(self, status: int, payload: object):
        body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
        self.respond_bytes(status, body)

    def respond_bytes(self, status: int, body: bytes):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.security_headers()
        self.end_headers()
        self.wfile.write(body)

    def security_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )

    def context(self) -> tuple[str, str]:
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            raise OperationError("HOST_NOT_ALLOWED")
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}",
        }:
            raise OperationError("ORIGIN_NOT_ALLOWED")
        path = unquote(urlsplit(self.path).path)
        if path.startswith("/api/"):
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                raise OperationError("UNAUTHORIZED")
            return path, self.server.store.authenticate(auth[7:])
        return path, ""

    def body(self, limit: int) -> bytes:
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isdigit() or self.headers.get("Transfer-Encoding"):
            raise OperationError("CONTENT_LENGTH_REQUIRED")
        length = int(lengths[0])
        if not 0 < length <= limit:
            raise OperationError("REQUEST_TOO_LARGE_OR_EMPTY")
        self.connection.settimeout(30)
        data = self.rfile.read(length)
        if len(data) != length:
            raise OperationError("REQUEST_INTERRUPTED")
        return data

    def dispatch(self):
        path, actor = self.context()
        store = self.server.store
        if self.command == "GET":
            if path == "/api/me":
                return self.respond(
                    200, {"operator_id": actor, "deployment": "LOOPBACK_DEVELOPMENT_ONLY"}
                )
            if path == "/api/state":
                return self.respond_bytes(200, self.server.state_payload())
            if path.startswith("/api/orders/"):
                order_id = path.removeprefix("/api/orders/")
                if not IDENTIFIER.fullmatch(order_id):
                    raise OperationError("ORDER_NOT_FOUND")
                return self.respond(200, store.detail(order_id))
            if path.startswith("/api/imports/"):
                run_id = path.removeprefix("/api/imports/")
                if not __import__("re").fullmatch(r"[a-f0-9]{32}", run_id):
                    raise OperationError("NOT_FOUND")
                with store.connection() as con:
                    row = con.execute("SELECT report FROM imports WHERE id=?", (run_id,)).fetchone()
                if row is None:
                    raise OperationError("NOT_FOUND")
                return self.respond(200, json.loads(row[0]))
            if path.startswith("/api/"):
                raise OperationError("NOT_FOUND")
            return self.static(path)
        if self.command == "POST":
            if path == "/api/import":
                if self.headers.get_content_type() != "text/csv":
                    raise OperationError("IMPORT_REQUIRES_TEXT_CSV")
                return self.respond(
                    200, store.import_files([("browser-upload.csv", self.body(MAX_BYTES))])
                )
            if path == "/api/logout":
                store.revoke(actor)
                return self.respond(200, {"revoked": True})
            if path.startswith("/api/actions/"):
                order_id = path.removeprefix("/api/actions/")
                if not IDENTIFIER.fullmatch(order_id):
                    raise OperationError("ORDER_NOT_FOUND")
                try:
                    payload = json.loads(
                        self.body(16 * 1024),
                        parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
                    )
                    if (
                        not isinstance(payload, dict)
                        or set(payload)
                        != {
                            "expected_revision",
                            "expected_source_revision",
                            "status",
                            "assignee",
                            "note",
                        }
                        or type(payload["expected_source_revision"]) is not int
                    ):
                        raise ValueError
                    result = store.action(order_id, actor=actor, **payload)
                except (json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError) as exc:
                    if isinstance(exc, OperationError):
                        raise
                    raise OperationError("ACTION_SCHEMA_INVALID") from None
                return self.respond(200, result)
        raise OperationError("NOT_FOUND")

    def static(self, path: str):
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/ops")
            self.end_headers()
            return
        if path in {"/ops", "/ops/"}:
            target = self.server.web / "index.html"
        elif path in self.server.assets and ".." not in path.split("/"):
            target = (self.server.web / path.lstrip("/")).resolve()
            if not target.is_relative_to(self.server.web / "assets"):
                raise OperationError("NOT_FOUND")
        else:
            raise OperationError("NOT_FOUND")
        if not target.is_file():
            raise OperationError("BUILD_WEB_FIRST")
        body = target.read_bytes()
        self.send_response(200)
        self.send_header(
            "Content-Type", mimetypes.guess_type(target)[0] or "application/octet-stream"
        )
        self.send_header("Content-Length", str(len(body)))
        self.security_headers()
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self):
        try:
            self.dispatch()
        except OperationError as exc:
            status = (
                401
                if exc.code == "UNAUTHORIZED"
                else 403
                if exc.code in {"HOST_NOT_ALLOWED", "ORIGIN_NOT_ALLOWED"}
                else 409
                if exc.code == "CONCURRENT_UPDATE_REFRESH_REQUIRED"
                else 404
                if exc.code in {"NOT_FOUND", "ORDER_NOT_FOUND"}
                else 422
            )
            self.respond(status, {"error": exc.code, "report": exc.report})
        except (ConnectionError, TimeoutError):
            pass
        except Exception:
            self.server.store.signal(
                "server-error:" + __import__("uuid").uuid4().hex, "SERVER_REQUEST_FAILED"
            )
            self.respond(500, {"error": "SERVER_REQUEST_FAILED_RETRY_OR_CHECK_LOCAL_ALERT_SINK"})

    do_GET = handle_request
    do_POST = handle_request
    do_OPTIONS = handle_request


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="FulfillIQ provisional operations; loopback only, ML OFF"
    )
    parser.add_argument(
        "command",
        choices=["init", "serve", "import", "backup", "restore", "monitor", "keys", "erase"],
    )
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--input", type=Path, nargs="+")
    parser.add_argument("--backup", type=Path)
    parser.add_argument(
        "--web", type=Path, default=Path(__file__).resolve().parents[2] / "web" / "dist"
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--confirm-store")
    parser.add_argument("--include-external-backups", action="store_true")
    args = parser.parse_args(argv)
    store = Store(args.state)
    if args.command == "init":
        if not args.config:
            parser.error("--config required (currency/timezone must be explicit)")
        store.initialize(json.loads(args.config.read_text(encoding="utf-8")))
        store.rotate_keys()
        print("Local registered operator keys: " + str(store.directory / "local-access-keys.json"))
    elif args.command == "keys":
        store.rotate_keys()
        print("Rotated local keys; existing sessions revoked.")
    elif args.command == "import":
        if not args.input:
            parser.error("--input required")
        if sum(path.stat().st_size for path in args.input) > MAX_BYTES:
            raise OperationError("IMPORT_EXCEEDS_50_MIB")
        print(
            json.dumps(store.import_files([(path.name, path.read_bytes()) for path in args.input]))
        )
    elif args.command == "backup":
        if not args.backup:
            parser.error("--backup required")
        print(json.dumps(store.backup(args.backup)))
    elif args.command == "restore":
        if not args.backup:
            parser.error("--backup required")
        Store.restore(args.backup, args.state)
        print("Restored to isolated target; use keys to create fresh access.")
    elif args.command == "monitor":
        print(json.dumps(store.maintenance()))
    elif args.command == "erase":
        print(
            json.dumps(
                store.erase(
                    confirmation=args.confirm_store,
                    include_external_backups=args.include_external_backups,
                )
            )
        )
    elif args.command == "serve":
        if not (args.web / "index.html").is_file():
            parser.error("Build web first: cd web; npm ci; npm run build")
        store.config()
        server = LocalServer(("127.0.0.1", args.port), store, args.web)
        stop = threading.Event()

        def maintenance():
            while not stop.is_set():
                try:
                    store.maintenance()
                except Exception:
                    store.signal("maintenance-failed", "LOCAL_BACKUP_OR_MONITOR_FAILED")
                stop.wait(30)

        worker = threading.Thread(target=maintenance, daemon=True)
        worker.start()
        print(
            f"Development only: http://127.0.0.1:{server.server_address[1]}/ops — ML OFF",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            server.server_close()
            worker.join(timeout=5)


if __name__ == "__main__":
    main()
