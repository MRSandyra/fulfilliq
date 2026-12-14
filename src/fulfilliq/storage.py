"""Crash-safe publication primitives. Readers never consume temporary files."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path


def canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def atomic_write(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def immutable_write(path: Path, body: bytes) -> bool:
    """Publish a fully synced inode with an exclusive hard link (NTFS/POSIX).

    Returns True for an identical retry. No fallback to overwriting a target.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        try:
            os.link(temporary, path)
            return False
        except FileExistsError:
            if path.read_bytes() != body:
                raise ValueError("IMMUTABLE_CONTENT_CONFLICT") from None
            return True
    finally:
        Path(temporary).unlink(missing_ok=True)


def publish_snapshot(output: Path, payloads: dict[str, bytes], *, failpoint=None) -> dict:
    hashes = {name: hashlib.sha256(body).hexdigest() for name, body in sorted(payloads.items())}
    snapshot_id = hashlib.sha256(canonical_bytes(hashes)).hexdigest()
    relative = "snapshots/" + snapshot_id
    for name, body in sorted(payloads.items()):
        if Path(name).is_absolute() or ".." in Path(name).parts or "\\" in name:
            raise ValueError("SNAPSHOT_FILENAME_INVALID")
        immutable_write(output / relative / name, body)
        if failpoint:
            failpoint(name)
    pointer = {"snapshot_id": snapshot_id, "snapshot_path": relative, "sha256": hashes}
    atomic_write(output / "current.json", canonical_bytes(pointer))
    return pointer


def resolve_snapshot(directory: Path) -> Path:
    pointer = directory / "current.json"
    if not pointer.exists():
        return directory
    value = json.loads(pointer.read_text())
    relative = value["snapshot_path"]
    if relative != "snapshots/" + value["snapshot_id"] or not __import__("re").fullmatch(
        r"[0-9a-f]{64}", value["snapshot_id"]
    ):
        raise ValueError("SNAPSHOT_POINTER_INVALID")
    target = directory / relative
    for name, expected in value["sha256"].items():
        if (
            Path(name).is_absolute()
            or ".." in Path(name).parts
            or "\\" in name
            or hashlib.sha256((target / name).read_bytes()).hexdigest() != expected
        ):
            raise ValueError("SNAPSHOT_HASH_MISMATCH")
    return target


class FileLease:
    """OS-held advisory lock; released by the kernel when a process exits."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = path.open("a+b")
        if self.stream.tell() == 0:
            self.stream.write(b"0")
            self.stream.flush()
        self.stream.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            raise ValueError("WORKSPACE_SERVER_ACTIVE") from None

    def close(self):
        if not self.stream.closed:
            self.stream.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
            self.stream.close()
