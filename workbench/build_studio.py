"""Build our own portal with the already-installed, pinned frontend toolchain."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

from workbench.common import ROOT, SOURCE, STATE


def build(node):
    version = subprocess.check_output([str(node), "--version"], text=True).strip()
    if int(version.lstrip("v").split(".")[0]) < 22:
        raise ValueError("Node.js 22+ is required")
    frontend = SOURCE / "frontend"
    target = frontend / "studio"
    target.mkdir(exist_ok=True)
    source = ROOT / "workbench/studio-ui"
    for file in source.rglob("*"):
        if file.is_file():
            output = target / file.relative_to(source)
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, output)
    atlas = target / "atlas"
    atlas.mkdir(exist_ok=True)
    for name in ("AtlasScene.ts", "atlasModel.ts"):
        shutil.copyfile(ROOT / "workbench/frontend" / name, atlas / name)
    shutil.copyfile(source / "vite.studio.config.mjs", frontend / "vite.studio.config.mjs")
    checked = subprocess.run([str(node), "node_modules/vue-tsc/bin/vue-tsc.js", "--project", "studio/tsconfig.json", "--noEmit"], cwd=frontend)
    if checked.returncode:
        raise RuntimeError("Studio type check failed; previous live assets are retained")
    result = subprocess.run([str(node), "node_modules/vite/bin/vite.js", "build", "--config", "vite.studio.config.mjs"], cwd=frontend)
    if result.returncode:
        raise RuntimeError("Studio frontend build failed; previous live assets are retained")
    staged, live = STATE / "studio-dist-next", STATE / "studio-dist"
    if not (staged / "index.html").is_file():
        raise RuntimeError("Build produced no studio entry")
    live.mkdir(exist_ok=True)
    for file in staged.rglob("*"):
        if file.is_file() and file.name != "index.html":
            output = live / file.relative_to(staged)
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, output)
    temporary = live / "index.next.html"
    shutil.copyfile(staged / "index.html", temporary)
    temporary.replace(live / "index.html")
    return {"status": "built", "node": version, "entry": str(live / "index.html")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True)
    args = parser.parse_args()
    print(json.dumps(build(Path(args.node))))
