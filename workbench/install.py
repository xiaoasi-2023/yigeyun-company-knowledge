"""Pinned, local-only dependencies for the native knowledge workbench."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state/workbench"
ARTIFACTS = {
    "weknora": {
        "url": "https://codeload.github.com/Tencent/WeKnora/zip/refs/tags/v0.9.0",
        "filename": "WeKnora-v0.9.0.zip",
        "sha256": "b07f7fc6d31b068a01c329c85add0ae2a9a3d6c577c7952f566261fcf2f173b2",
        "destination": "vendor",
    },
    "zig": {
        "url": "https://ziglang.org/download/0.15.2/zig-x86_64-windows-0.15.2.zip",
        "filename": "zig-x86_64-windows-0.15.2.zip",
        "sha256": "3a0ed1e8799a2f8ce2a6e6290a9ff22e6906f8227865911fb7ddedc3cc14cb0c",
        "destination": "tools",
    },
    "duckdb": {
        "url": "https://github.com/duckdb/duckdb/releases/download/v1.5.2/libduckdb-windows-amd64.zip",
        "filename": "libduckdb-windows-amd64-v1.5.2.zip",
        "sha256": "c60bd7deb0ef6c2d5c12a9765b93ed930c34b984d4db79104a8c2955bc57017d",
        "destination": "tools/duckdb-v1.5.2",
    },
}


def request(url, headers=None):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "project-workbench/1", **(headers or {})}), timeout=45)


def download(artifact):
    destination = STATE / "downloads" / artifact["filename"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file() and hashlib.sha256(destination.read_bytes()).hexdigest() == artifact["sha256"]:
        return destination
    partial = destination.with_suffix(destination.suffix + ".part")
    began = time.monotonic()
    with request(artifact["url"]) as response, partial.open("wb") as output:
        total, reported = 0, 0
        expected = int(response.headers.get("Content-Length", 0))
        print(json.dumps({"download": artifact["filename"], "bytes": expected}), flush=True)
        while block := response.read(262144):
            total += len(block)
            if total > 180_000_000:
                raise ValueError("download exceeds limit")
            output.write(block)
            if total - reported >= 5_000_000:
                print(json.dumps({"downloaded": total, "seconds": round(time.monotonic() - began)}), flush=True)
                reported = total
    actual = hashlib.sha256(partial.read_bytes()).hexdigest()
    if actual != artifact["sha256"]:
        raise ValueError("download checksum mismatch")
    partial.replace(destination)
    return destination


def install(name):
    artifact = ARTIFACTS[name]
    archive_path = download(artifact)
    base = STATE / artifact["destination"]
    base.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        if not all((base / item.filename).resolve().is_relative_to(base.resolve()) for item in members):
            raise ValueError("archive path escapes destination")
        if sum(item.file_size for item in members) > 800_000_000:
            raise ValueError("archive expands beyond limit")
        archive.extractall(base)
    print(json.dumps({"installed": name, "destination": str(base), "sha256": artifact["sha256"]}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("artifact", choices=ARTIFACTS)
    args = parser.parse_args()
    install(args.artifact)
