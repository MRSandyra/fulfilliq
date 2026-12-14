"""Build current Lambda only. Old tracked ZIPs are archival and never selected."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

SOURCE_FILES = ["lambda/handler.py", "lambda/requirements.txt", "requirements-lock.txt"] + [
    "src/fulfilliq/" + name for name in ("__init__.py", "config.py", "contracts.py", "transform.py")
]


def source_digest(root: Path) -> str:
    rows = []
    for name in sorted(SOURCE_FILES):
        body = (root / name).read_bytes().replace(b"\r\n", b"\n")
        rows.append(name + ":" + hashlib.sha256(body).hexdigest())
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def build(root: Path, output: Path, *, base_commit: str | None = None) -> dict:
    if not (root / "requirements-lock.txt").is_file():
        raise ValueError("Locked dependency manifest required")
    with tempfile.TemporaryDirectory(prefix="fulfilliq-lambda-") as temporary:
        stage = Path(temporary)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--target",
                str(stage),
                "--platform",
                "manylinux2014_x86_64",
                "--implementation",
                "cp",
                "--python-version",
                "3.12",
                "--only-binary=:all:",
                "--requirement",
                str(root / "lambda" / "requirements.txt"),
                "--constraint",
                str(root / "requirements-lock.txt"),
            ],
            check=True,
        )
        for name in SOURCE_FILES:
            if name.startswith("src/"):
                target = stage / name.removeprefix("src/")
            elif name == "lambda/handler.py":
                target = stage / "handler.py"
            else:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((root / name).read_bytes().replace(b"\r\n", b"\n"))
        dependencies = sorted(
            [
                {"name": dist.metadata["Name"], "version": dist.version}
                for dist in importlib.metadata.distributions(path=[str(stage)])
            ],
            key=lambda x: x["name"].lower(),
        )
        try:
            commit = subprocess.check_output(
                ["git", "-c", "safe.directory=" + str(root), "-C", str(root), "rev-parse", "HEAD"],
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()
            dirty = bool(
                subprocess.check_output(
                    [
                        "git",
                        "-c",
                        "safe.directory=" + str(root),
                        "-C",
                        str(root),
                        "status",
                        "--porcelain",
                    ],
                    text=True,
                ).strip()
            )
        except subprocess.CalledProcessError:
            commit = base_commit or "UNCOMMITTED_SOURCE_ARCHIVE"
            dirty = True
        manifest = {
            "schema_version": 1,
            "source_commit": commit,
            "working_tree_modified": dirty,
            "deployed_source_sha256": source_digest(root),
            "source_hash_rule": "sorted path:sha256(LF-normalized source), newline joined",
            "source_files": sorted(SOURCE_FILES),
            "dependencies": dependencies,
            "target": "cp312-manylinux2014-x86_64",
        }
        (stage / "build-provenance.json").write_text(
            json.dumps(manifest, sort_keys=True, indent=2), encoding="utf-8"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary_zip = output.with_suffix(".pending")
        try:
            with zipfile.ZipFile(temporary_zip, "w", zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(stage.rglob("*")):
                    if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                        continue
                    name = path.relative_to(stage).as_posix()
                    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o644 << 16
                    archive.writestr(info, path.read_bytes())
            os.replace(temporary_zip, output)
        finally:
            temporary_zip.unlink(missing_ok=True)
        manifest.update(
            zip_sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
            built_at_utc=datetime.now(UTC).isoformat(),
        )
        sidecar = output.with_suffix(".manifest.json")
        temporary_sidecar = sidecar.with_suffix(".pending")
        temporary_sidecar.write_text(
            json.dumps(manifest, sort_keys=True, indent=2), encoding="utf-8"
        )
        os.replace(temporary_sidecar, sidecar)
        return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--base-commit")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    result = build(
        root,
        args.output or root / "artifacts" / "fulfilliq-lambda-current.zip",
        base_commit=args.base_commit,
    )
    print(json.dumps({"status": "BUILT_NOT_DEPLOYED", **result}, indent=2))
