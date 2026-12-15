"""Compile an evidence-labelled, authenticated project atlas; no model calls.

Only registered navigation, static symbol indexes and imported documents are
used. Geometry belongs to the view; there are no inferred semantic edges.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import unquote

from workbench.common import ROOT, SOURCE, STATE, local_config, save_json

SLUG = "atlas/project-graph"
MARKER = "```project-atlas\n"
RECORD = STATE / "atlas.json"
KNOWLEDGE = "4.0-project-api-interface/_docs/knowledge"
FRONTEND = ROOT / "workbench/frontend"


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def node_id(kind, key):
    return kind + ":" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def compile_graph(workspace, manifest):
    workspace = Path(workspace).resolve()
    registry_path = workspace / KNOWLEDGE / "registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    imported = manifest["documents"]
    nodes, edges, edge_keys = {}, [], set()
    inputs = {str(registry_path.relative_to(workspace)): hashlib.sha256(registry_path.read_bytes()).hexdigest()}

    def add_edge(source, target, kind, label, status, evidence, reason=""):
        key = (source, target, kind)
        if source == target or key in edge_keys:
            return
        edge_keys.add(key)
        edges.append(dict(source=source, target=target, kind=kind, label=label,
                          status=status, evidence=evidence, reason=reason))

    def web_source(saved):
        return (f"/platform/knowledge-bases/{saved['knowledge_base_id']}"
                f"?tab=documents&knowledge_id={saved['id']}")

    modules = {m["id"]: m for m in registry["modules"]}
    for m in modules.values():
        path = KNOWLEDGE + "/modules/" + m["id"] + ".md"
        saved = imported.get(path)
        status = "planned" if m["state"] == "planned" else "indexed"
        if m["id"] == "unclassified":
            status = "review"
        nodes["module:" + m["id"]] = dict(
            id="module:" + m["id"], kind="module", label=m["title"],
            module=m["id"], group=m["group"], status=status,
            summary=m["summary"], path=path,
            href=web_source(saved) if saved else "", functions=m["functions"],
        )
        for title in m["functions"]:
            key = node_id("function", m["id"] + "/" + title)
            nodes[key] = dict(id=key, kind="function", label=title, module=m["id"],
                              group=m["group"], status=status, path=path,
                              summary="人工维护的模块功能目录条目，具体实现与验收请回读来源。",
                              href=web_source(saved) if saved else "")
            add_edge("module:" + m["id"], key, "contains", "功能目录", status, [path])

    for relation in registry["relations"]:
        add_edge("module:" + relation["from"], "module:" + relation["to"],
                 "module_relation", relation["kind"], relation["state"],
                 ["4.0-project-api-interface/" + p for p in relation["evidence"]], relation["reason"])

    # Document ownership is explicit: module navigation paths, registered docs,
    # and exact Markdown references. No keywords are used to guess ownership.
    ownership = {}
    for m in modules.values():
        for path in m.get("docs", []):
            ownership.setdefault("4.0-project-api-interface/" + path, set()).add(m["id"])
        ownership.setdefault(KNOWLEDGE + "/modules/" + m["id"] + ".md", set()).add(m["id"])
    for path, saved in sorted(imported.items()):
        if saved["scope"] == "requirements" or "/modules/srm/" in path:
            ownership.setdefault(path, set()).add("srm")
        label = re.sub(r"^【[^】]+】", "", saved["title"])
        label = re.sub(r" · [0-9a-f]{8}$", "", label)
        owners = sorted(ownership.get(path, []))
        owner = owners[0] if owners else "unclassified"
        status = {"implementation": "indexed", "requirements": "requirement", "plans": "planned"}[saved["scope"]]
        key = "document:" + saved["id"]
        nodes[key] = dict(id=key, label=label, kind="document", module=owner,
                          group=modules[owner]["group"], status=status,
                          summary=saved["source_status"], path=path, href=web_source(saved),
                          knowledge_id=saved["id"], scope=saved["scope"],
                          sha256=saved["source_sha256"], knowledge_base_id=saved["knowledge_base_id"])
        for module in owners:
            add_edge("module:" + module, key, "document", "登记资料", status, [path])
        source = workspace / path
        if not source.is_file() or not source.resolve().is_relative_to(workspace):
            raise ValueError("Registered document missing or outside workspace: " + path)
        raw = source.read_bytes()
        inputs[path] = hashlib.sha256(raw).hexdigest()
        if inputs[path] != saved["source_sha256"]:
            raise ValueError("Sync imported documents before compiling the atlas: " + path)
        content = raw.decode("utf-8-sig")
        # Only imported Markdown destinations become navigable graph edges.
        for destination in re.findall(r"(?<!!)\[[^\]\n]*\]\(<?([^\n)]+?)>?\)", content):
            destination = unquote(destination.strip().strip("<>"))
            if re.match(r"^[a-z]+://", destination, re.I):
                continue
            target = Path(destination.split("#", 1)[0])
            if not target.is_absolute():
                target = source.parent / target
            target = target.resolve()
            if not target.is_relative_to(workspace):
                continue
            relative = target.relative_to(workspace).as_posix()
            if relative in imported:
                add_edge(key, "document:" + imported[relative]["id"], "reference", "原文链接", status, [path])

    # Static definitions and table-name literals are evidence of references,
    # never proof of API contracts, runtime calls, foreign keys or live schema.
    symbols = {}
    for m in modules.values():
        path = workspace / KNOWLEDGE / "generated/modules" / (m["id"] + ".json")
        raw = path.read_bytes()
        inputs[path.relative_to(workspace).as_posix()] = hashlib.sha256(raw).hexdigest()
        index = json.loads(raw)
        for symbol in index["php"]:
            if symbol.get("scope") != "current" or symbol["category"] not in ("controller", "model"):
                continue
            key = node_id(symbol["category"], symbol["path"])
            symbols[symbol["path"]] = (key, symbol, m)
            nodes[key] = dict(id=key, label=symbol["name"], kind=symbol["category"],
                              module=m["id"], group=m["group"], status="indexed",
                              summary="静态源码入口；注册动作不等于完整线上接口契约。",
                              path=symbol["path"], href=nodes["module:" + m["id"]]["href"],
                              actions=symbol.get("registered_actions", []))
            add_edge("module:" + m["id"], key, "code", "静态入口", "indexed", [symbol["path"]])
    for key, symbol, m in symbols.values():
        for path in symbol.get("resolved_models", []):
            if path in symbols:
                add_edge(key, symbols[path][0], "model_reference", "源码模型引用", "indexed", [symbol["path"]])
        for table in symbol.get("table_literals", []):
            tid = node_id("table", table)
            if tid not in nodes:
                nodes[tid] = dict(id=tid, label=table, kind="table", module=m["id"],
                                  group=m["group"], status="reference",
                                  summary="源码中的表名字面量引用；真实表结构、读写行为及外键尚未据此确认。",
                                  path=symbol["path"], href=nodes["module:" + m["id"]]["href"])
            add_edge(key, tid, "table_reference", "源码表名引用", "reference", [symbol["path"]])

    for edge in edges:
        if edge["source"] not in nodes or edge["target"] not in nodes:
            raise ValueError("Dangling graph edge: " + str(edge))
    counts = dict(Counter(n["kind"] for n in nodes.values()))
    return dict(schema_version=1, title="4.0 项目知识大脑", nodes=list(nodes.values()), edges=edges,
                counts=counts, repositories=manifest["repositories"],
                imported_at=manifest["imported_at"],
                snapshot_id=digest(json.dumps(inputs, sort_keys=True) + json.dumps(manifest, sort_keys=True))[:20],
                module_relations=len(registry["relations"]),
                provenance="登记目录、人工模块关系、原文链接和静态源码引用；布局不表示语义距离。",
                knowledge_bases={n["scope"]: n["knowledge_base_id"] for n in nodes.values() if n["kind"] == "document"})


def publish(graph):
    from workbench.verify import LocalAPI
    api = LocalAPI()
    try:
        kb = api.config["knowledge_bases"]["implementation"]
        old = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.is_file() else None
        data_slug = "atlas/snapshots/" + graph["snapshot_id"]
        data_route = f"/knowledgebase/{kb}/wiki/pages/{data_slug}"
        snapshot = api.client.get(data_route)
        if snapshot.status_code == 404:
            data_page = api.call("POST", f"/knowledgebase/{kb}/wiki/pages", json={
                "slug": data_slug, "title": "图谱快照 · " + graph["snapshot_id"], "page_type": "index", "status": "published",
                "summary": "本机图谱机器导航快照。",
                "content": "# 图谱快照\n\n机器导航快照保存在页面元数据中，请通过 [3D知识大脑](/platform/atlas) 浏览。\n",
                "page_metadata": {"project_atlas": graph}, "source_refs": [], "category_path": ["项目图谱"]})
        elif snapshot.is_success:
            data_page = snapshot.json()
        else:
            raise RuntimeError(f"Atlas snapshot API HTTP {snapshot.status_code}")
        if (data_page.get("page_metadata") or {}).get("project_atlas") != graph:
            raise RuntimeError("Preserving an immutable or manually edited graph snapshot")
        # Keep machine data out of business Wiki search. The stable page holds
        # only an authenticated locator; immutable snapshots use JSON metadata.
        content = ("# 项目图谱 · 结构化导航\n\n"
                   "由本机已登记资料编译，不调用模型。请通过 [3D 知识大脑](/platform/atlas) 浏览。\n\n"
                   + graph["provenance"] + "\n\n" + MARKER
                   + json.dumps({"schema_version": 1, "snapshot_slug": data_slug}, separators=(",", ":")) + "\n```\n")
        route = f"/knowledgebase/{kb}/wiki/pages/{SLUG}"
        response = api.client.get(route)
        if response.status_code == 404:
            page = api.call("POST", f"/knowledgebase/{kb}/wiki/pages", json={
                "slug": SLUG, "title": "项目图谱 · 结构化导航", "page_type": "index", "status": "published",
                "summary": "3D项目图谱的本机派生导航数据，含明确来源与关系类型。",
                "content": content, "source_refs": [], "category_path": ["项目图谱"]})
        elif response.is_success:
            page = response.json()
            if old is None or digest(page["content"]) != old["content_sha256"]:
                raise RuntimeError("Preserving an unowned or manually edited atlas page")
            if page["content"] != content:
                page = api.call("PUT", route, json={"content": content, "page_type": "index", "version": page["version"]})
        else:
            raise RuntimeError(f"Atlas API HTTP {response.status_code}")
        reread = api.call("GET", route)
        if reread["content"] != content:
            raise RuntimeError("Atlas round-trip differs")
        record = dict(knowledge_base_id=kb, slug=SLUG, id=page["id"], snapshot_id=graph["snapshot_id"],
                      data_slug=data_slug, data_page_id=data_page["id"],
                      content_sha256=digest(content), counts=graph["counts"], edge_count=len(graph["edges"]),
                      at=datetime.now(timezone.utc).isoformat())
        save_json(RECORD, record)
        return record
    finally:
        api.close()


def patch_frontend(record):
    target = SOURCE / "frontend/src/views/atlas"
    target.mkdir(parents=True, exist_ok=True)
    for source in FRONTEND.iterdir():
        if source.suffix in (".ts", ".vue", ".css"):
            shutil.copyfile(source, target / source.name)
    # Only a KB locator is bundled. All business graph data comes from the
    # existing authenticated Wiki API, never a public JSON asset or the bridge.
    spaces = local_config()["knowledge_bases"]
    save_json(target / "atlas-config.json", {"knowledge_base_id": record["knowledge_base_id"], "slug": SLUG,
              "knowledge_bases": {key: spaces[key] for key in ("implementation", "requirements", "plans", "discussion")}})
    router = SOURCE / "frontend/src/router/index.ts"
    text = router.read_text(encoding="utf-8")
    marker = 'name: "projectAtlas"'
    anchor = '      path: "/platform",'
    if marker not in text:
        if text.count(anchor) != 1:
            raise RuntimeError("Review upstream router before applying atlas entry")
        text = text.replace(anchor, '''      path: "/platform/atlas",
      name: "projectAtlas",
      component: () => import("../views/atlas/KnowledgeAtlas.vue"),
      meta: { requiresInit: true, requiresAuth: true }
    },
    {
''' + anchor, 1)
        router.write_text(text, encoding="utf-8", newline="\n")
    store = SOURCE / "frontend/src/stores/menu.ts"
    text = store.read_text(encoding="utf-8")
    if "path: 'atlas'" not in text:
        anchor = "    { title: '', titleKey: 'menu.knowledgeBase', icon: 'zhishiku', path: 'knowledge-bases' },"
        if text.count(anchor) != 1:
            raise RuntimeError("Review upstream menu before applying atlas entry")
        text = text.replace(anchor, "    { title: '3D 知识大脑', icon: 'zhishiku', path: 'atlas' },\n" + anchor, 1)
        store.write_text(text, encoding="utf-8", newline="\n")
    menu = SOURCE / "frontend/src/components/menu.vue"
    text = menu.read_text(encoding="utf-8")
    text = text.replace("new Set(['creatChat', 'knowledge-bases',", "new Set(['creatChat', 'atlas', 'knowledge-bases',", 1)
    menu.write_text(text, encoding="utf-8", newline="\n")


def build_frontend(node_override=None, config=None, runner=None):
    """Stage assets first, switch HTML last, retaining old hashed assets for open tabs."""
    candidates = ([Path(node_override)] if node_override else [])
    if not node_override:
        candidates += [Path(entry) / "node.exe" for entry in os.environ.get("PATH", "").split(os.pathsep) if entry]
        if shutil.which("node"):
            candidates.append(Path(shutil.which("node")))
    node = None
    for candidate in candidates:
        try:
            version = subprocess.check_output([str(candidate), "--version"], text=True).strip()
            if int(version.lstrip("v").split(".")[0]) >= 22:
                node = candidate
                break
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    if not node:
        raise RuntimeError("Node.js 22+ is required; pass --node with its executable path")
    frontend = SOURCE / "frontend"
    package = json.loads((frontend / "package.json").read_text(encoding="utf-8"))
    needs_deps = (package.get("dependencies", {}).get("three") != "0.180.0"
                  or package.get("devDependencies", {}).get("@types/three") != "0.180.0"
                  or not (frontend / "node_modules/three").is_dir())
    if needs_deps:
        npm = shutil.which("npm")
        cli = Path(npm).parent / "node_modules/npm/bin/npm-cli.js" if npm else None
        if not cli or not cli.is_file():
            raise RuntimeError("Install npm before building the frontend")
        subprocess.run([str(node), str(cli), "install", "--save-exact", "three@0.180.0", "--no-audit", "--no-fund"], cwd=frontend, check=True)
        subprocess.run([str(node), str(cli), "install", "--save-dev", "--save-exact", "@types/three@0.180.0", "--no-audit", "--no-fund"], cwd=frontend, check=True)
    logs = STATE / "logs"
    logs.mkdir(exist_ok=True)
    with (logs / "atlas-frontend-build.log").open("wb") as output:
        args = [str(node), "node_modules/vite/bin/vite.js", "build", "--outDir", "dist-atlas-next"]
        if config:
            args += ["--config", config]
        if runner:
            args = [str(node), runner]
        result = subprocess.run(args,
                                cwd=frontend, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"Frontend build failed with exit code {result.returncode}; inspect state/workbench/logs/atlas-frontend-build.log")
    staged, live = frontend / "dist-atlas-next", frontend / "dist"
    files = [p for p in staged.rglob("*") if p.is_file()]
    for source in files:
        if source.name in ("index.html", "embed.html"):
            continue
        target = live / source.relative_to(staged)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    for name in ("embed.html", "index.html"):
        target = live / name
        previous = STATE / ("atlas-previous-" + name)
        if target.is_file():
            shutil.copyfile(target, previous)
        temporary = target.with_suffix(".next.html")
        shutil.copyfile(staged / name, temporary)
        temporary.replace(target)
    print(json.dumps({"frontend": "built and published", "files": len(files), "node": version}), flush=True)


def check_published(graph):
    """Read back the local atlas and document locators; never call a model."""
    import httpx
    from workbench.common import WEB_URL
    from workbench.verify import LocalAPI
    api = LocalAPI()
    issues = []
    try:
        kb = api.config["knowledge_bases"]["implementation"]
        route = f"/knowledgebase/{kb}/wiki/pages/{SLUG}"
        page = api.call("GET", route)
        locator = json.loads(page["content"].split(MARKER, 1)[1].split("\n```", 1)[0])
        if not re.fullmatch(r"atlas/snapshots/[0-9a-f]{20}", locator["snapshot_slug"]):
            raise RuntimeError("Invalid atlas snapshot locator")
        data_page = api.call("GET", f"/knowledgebase/{kb}/wiki/pages/{locator['snapshot_slug']}")
        stored = (data_page.get("page_metadata") or {}).get("project_atlas")
        if stored != graph:
            issues.append("Published atlas differs from current registered sources; compile it again")
        paths = {p for e in graph["edges"] for p in e["evidence"]}
        for path in paths:
            target = (ROOT.parent / path).resolve()
            if not target.is_relative_to(ROOT.parent.resolve()) or not target.is_file():
                issues.append("Missing or invalid evidence path: " + path)
        online, unlinked = set(), 0
        for scope in ("implementation", "requirements", "plans", "discussion"):
            space = api.config["knowledge_bases"][scope]
            page_number, read_count = 1, 0
            while True:
                result = api.call("GET", f"/knowledge-bases/{space}/knowledge?page={page_number}&page_size=100")
                items = result["data"]
                online.update(item["id"] for item in items)
                read_count += len(items)
                if read_count >= result["total"]:
                    break
                if not items:
                    raise RuntimeError("Document pagination ended early")
                page_number += 1
        expected = {n["knowledge_id"] for n in graph["nodes"] if n["kind"] == "document"}
        if not expected.issubset(online):
            issues.append("Registered source documents missing from local workbench")
        unlinked = len(online - expected)
        anonymous = httpx.get(WEB_URL + "/api/v1" + route, timeout=10, trust_env=False)
        if anonymous.status_code not in (401, 403):
            issues.append("Atlas API did not reject an unauthenticated read")
        report = dict(status="passed" if not issues else "failed", registered_nodes=len(graph["nodes"]),
                      connections=len(graph["edges"]), module_relations=graph["module_relations"],
                      evidence_files=len(paths), source_documents=len(expected), unlinked_documents=unlinked,
                      snapshot_id=graph["snapshot_id"], unauthenticated_http_status=anonymous.status_code,
                      issues=issues, checked_at=datetime.now(timezone.utc).isoformat(),
                      notice="Local data, evidence locators and authentication checks; no model calls or business acceptance test")
        save_json(STATE / "atlas-verification.json", report)
        return report
    finally:
        api.close()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true", help="Compile locally without writing to the local web service")
    parser.add_argument("--check", action="store_true", help="Read back the published graph, source locators and API authentication")
    parser.add_argument("--build", action="store_true", help="Build and publish the local frontend after compilation")
    parser.add_argument("--node", help="Optional Node.js 22+ executable")
    args = parser.parse_args()
    if json.loads((ROOT / "config.json").read_text(encoding="utf-8")).get("source_mode") == "readonly_foundation":
        raise SystemExit("旧图谱发布链路已停用。请运行 python -m workbench.learning scan，并在 /studio/ 查看新来源图谱。")
    manifest = json.loads((STATE / "project-import.json").read_text(encoding="utf-8"))
    graph = compile_graph(ROOT.parent, manifest)
    if args.plan:
        print(json.dumps({"counts": graph["counts"], "edges": len(graph["edges"]), "snapshot_id": graph["snapshot_id"]}))
        return
    if args.check:
        report = check_published(graph)
        print(json.dumps(report, ensure_ascii=False))
        if report["issues"]:
            raise SystemExit(1)
        return
    record = publish(graph)
    patch_frontend(record)
    if args.build:
        build_frontend(args.node)
    print(json.dumps({"status": "published", "counts": graph["counts"], "edges": len(graph["edges"]),
                      "snapshot_id": graph["snapshot_id"], "url": "http://127.0.0.1:18765/platform/atlas"}))


if __name__ == "__main__":
    main()
