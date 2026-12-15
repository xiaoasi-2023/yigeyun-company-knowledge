"""Repeatable, bounded native build using the project-local compiler and DuckDB DLL."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from workbench.common import ROOT, SOURCE, STATE, save_json
from workbench.native_patch import apply


def environment():
    zig = STATE / "toolchain/ziglang/zig.exe"
    if not zig.is_file():
        zig = STATE / "tools/zig-x86_64-windows-0.15.2/zig.exe"
    if not zig.is_file():
        raise RuntimeError("Install the pinned project-local Zig compiler first")
    cache = Path(subprocess.check_output(["go", "env", "GOMODCACHE"], text=True).strip())
    include = STATE / "toolchain/include"
    include.mkdir(parents=True, exist_ok=True)
    sqlite = cache / "github.com/mattn/go-sqlite3@v1.14.24"
    for source_name, target_name in (("sqlite3-binding.h", "sqlite3.h"), ("sqlite3ext.h", "sqlite3ext.h")):
        target = include / target_name
        source = sqlite / source_name
        if not target.is_file() or target.read_bytes() != source.read_bytes():
            if target.exists():
                target.chmod(0o600)
            shutil.copyfile(source, target)
    env = os.environ.copy()
    compiler = '"' + zig.as_posix() + '"'
    env.update(CGO_ENABLED="1", CC=compiler + " cc -target x86_64-windows-gnu", CXX=compiler + " c++ -target x86_64-windows-gnu",
               CGO_CFLAGS="-O2 -g -I" + include.as_posix(), CGO_CXXFLAGS="-O2 -g -I" + include.as_posix(),
               CGO_LDFLAGS="-L" + (STATE / "tools/duckdb-v1.5.2").as_posix(), GOMAXPROCS="2", GOMEMLIMIT="1200MiB")
    env["PATH"] = str(STATE / "bin") + os.pathsep + str(STATE / "tools/duckdb-v1.5.2") + os.pathsep + env["PATH"]
    return env


def run(command, env, log_name):
    logs = STATE / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / log_name
    print(json.dumps({"step": log_name, "status": "running"}), flush=True)
    with path.open("wb") as output:
        result = subprocess.run(command, cwd=SOURCE, env=env, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        print(path.read_text(encoding="utf-8", errors="replace")[-6000:], flush=True)
        raise RuntimeError(f"Native build step failed; inspect {path}")
    print(json.dumps({"step": log_name, "status": "passed"}), flush=True)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--test-only", action="store_true")
    parser.add_argument("--output", help="Build a staged binary while the current service remains running")
    args = parser.parse_args()
    file = apply()
    env = environment()
    run(["gofmt", "-w", str(file), str(file.parent / "wiki_native_lite_test.go")], env, "native-format.log")
    run(["gofmt", "-w", "internal/types/knowledge_process.go", "internal/types/structured_import_test.go",
         "internal/application/service/knowledge_post_process.go"], env, "native-import-format.log")
    run(["gofmt", "-w", "internal/router/project_studio.go", "internal/router/project_studio_test.go",
         "internal/router/project_workspace_frame.go", "internal/router/project_workspace_frame_test.go",
         "internal/router/router.go", "internal/router/static.go"], env, "native-project-format.log")
    run(["gofmt", "-w", "internal/types/wiki_page.go", "internal/types/wiki_source_update_test.go",
         "internal/handler/wiki_page.go"], env, "native-wiki-source-format.log")
    tags = "sqlite_fts5,duckdb_use_lib"
    run(["go", "test", "-p", "2", "-tags", tags, "./internal/application/repository", "-run", "^TestNativeLiteSourceRefs$", "-count=1"], env, "native-tests.log")
    run(["go", "test", "-p", "2", "-tags", tags, "./internal/types", "-run", "^TestNativeStructuredImportWikiOverride$", "-count=1"], env, "native-import-tests.log")
    run(["go", "test", "-p", "2", "-tags", tags, "./internal/router", "-run",
         "^(TestNativeProjectProxy|TestProjectWorkspaceFramePolicy)$", "-count=1"], env, "native-project-tests.log")
    run(["go", "test", "-p", "2", "-tags", tags, "./internal/types", "-run", "^TestNativeWikiSourceUpdateRequest$", "-count=1"], env, "native-wiki-source-tests.log")
    if not args.test_only:
        binary = Path(args.output).resolve() if args.output else STATE / "bin/WeKnora-lite.exe"
        binary.parent.mkdir(parents=True, exist_ok=True)
        run(["go", "build", "-p", "2", "-tags", tags, "-ldflags",
             "-X github.com/Tencent/WeKnora/internal/handler.Edition=lite -X github.com/Tencent/WeKnora/internal/handler.Version=v0.9.0-native "
             "-X google.golang.org/protobuf/reflect/protoregistry.conflictPolicy=warn", "-o", str(binary), "./cmd/server"], env, "native-build.log")
        dll_source = STATE / "tools/duckdb-v1.5.2/duckdb.dll"
        dll_target = binary.parent / "duckdb.dll"
        if not dll_target.is_file() or dll_target.read_bytes() != dll_source.read_bytes():
            shutil.copyfile(dll_source, dll_target)
        save_json(STATE / "build.json", {"at": datetime.now(timezone.utc).isoformat(), "upstream": "Tencent/WeKnora v0.9.0",
                                        "mode": "native Lite with official DuckDB v1.5.2 DLL", "tags": tags,
                                        "patch": "workbench/native_patch.py", "patch_scope": "SQLite Wiki sources, reference updates, per-document Wiki override and authenticated local project integration",
                                        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                                        "repository_test": "TestNativeLiteSourceRefs, TestNativeStructuredImportWikiOverride, TestNativeProjectProxy, TestProjectWorkspaceFramePolicy and TestNativeWikiSourceUpdateRequest passed"})


if __name__ == "__main__":
    main()
