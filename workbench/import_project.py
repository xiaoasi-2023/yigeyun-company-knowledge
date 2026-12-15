"""Import curated local project documents with faithful, source-linked Wiki navigation.

No business code is executed; no online project APIs or model endpoints are called.
Normal interactive uploads retain automatic Wiki generation.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from urllib.parse import quote, unquote, urlsplit

from workbench.common import ROOT, STATE, WEB_URL, save_json
from workbench.verify import LocalAPI, initial_record

MANIFEST = STATE / "project-import.json"
SNAPSHOTS = STATE / "project-sources"
BACKEND = "4.0-project-api-interface"
KNOWLEDGE = BACKEND + "/_docs/knowledge"
MODULES = BACKEND + "/_docs/modules"
SCOPES = {"requirements": "SRM正式需求与Wiki", "implementation": "现有功能与架构", "plans": "设计方案与验收映射"}
VERSION = 1
IMAGE = re.compile(r"!\[[^\]\n]*\]\(<?([^\s)>]+)>?\)")
LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\(<?([^)>]+)>?\)")
SECRET = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\bBearer\s+[A-Za-z0-9._-]{24,}|\bsk-[A-Za-z0-9_-]{24,}")


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode("utf-8")).hexdigest()


def normalize(value):
    return value.decode("utf-8-sig").replace("\r\r\n", "\n").replace("\r\n", "\n")


def record():
    if MANIFEST.is_file():
        result = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if result.get("schema_version") != 1:
            raise ValueError("Unsupported import manifest")
        return result
    return {"schema_version": 1, "documents": {}, "navigation": {}, "assets": {}}


def source_target(workspace, source, target):
    """Resolve only Markdown/image references inside the registered workspace."""
    target = unquote(target.strip().strip("<>"))
    if re.match(r"^[A-Za-z]:[/\\]", target):
        resolved = Path(target.split("#", 1)[0]).resolve()
    else:
        parts = urlsplit(target)
        if parts.scheme or parts.netloc or not parts.path:
            return None
        resolved = (source.parent / parts.path).resolve()
    return resolved if resolved.is_relative_to(workspace.resolve()) else None


def discover(workspace):
    workspace = workspace.resolve()
    selected = {}
    groups = [
        (KNOWLEDGE + "/*.md", "implementation", "项目导航"),
        (KNOWLEDGE + "/modules/*.md", "implementation", "模块导航"),
        (KNOWLEDGE + "/generated/服务端菜单目录.md", "implementation", "菜单快照"),
        (MODULES + "/*/README.md", "implementation", "模块说明"),
        (MODULES + "/*/current/**/*.md", "implementation", "现有业务说明"),
        (MODULES + "/*/plans/**/*.md", "plans", "方案文档"),
    ]
    for pattern, scope, kind in groups:
        for path in sorted(workspace.glob(pattern)):
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(workspace):
                raise ValueError("Refusing an unresolved or out-of-workspace source")
            relative = path.relative_to(workspace).as_posix()
            raw = path.read_bytes()
            text = normalize(raw)
            if SECRET.search(text):
                raise ValueError("Credential-like content requires local review: " + relative)
            if not text.strip() or len(text) > 190000:
                raise ValueError("Empty or oversized Markdown source: " + relative)
            actual_kind = kind
            if "/迭代需求/" in relative and re.match(r"\d+_", path.name):
                actual_kind = "功能需求" if "范围：本迭代功能需求" in text else "父级目录"
            if "/Wiki/" in relative and path.name == "README.md":
                actual_kind = "Wiki索引"
            heading = re.search(r"^#\s+(.+)", text, re.M)
            title = heading.group(1).strip() if heading else path.stem
            selected[relative] = {"relative_path": relative, "scope": scope, "kind": actual_kind,
                                  "title": (f"【{actual_kind}】{title}"[:155] + " · " + digest(relative)[:8]),
                                  "source_sha256": digest(raw), "text": text, "raw": raw,
                                  "slug": "imported/" + digest(relative)[:20]}
    if not selected:
        raise ValueError("No registered project sources were found")
    return selected


def baseline(workspace):
    path = workspace / KNOWLEDGE / "generated/repositories.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def provenance(source, repositories):
    scope = source["scope"]
    if scope == "requirements":
        return "TAPD离线导出；正文保留原对象ID及修改时间；未回读线上最新版本", {}
    if scope == "plans":
        return "设计方案或验收映射；状态以原文为准，不能据此认定已实施；验收以正式需求为准", {"backend": repositories.get("backend", {})}
    return "现有项目的导航或业务说明快照；静态索引和文档不等于逐项代码、数据库或上线验收", repositories


def plan(workspace, manifest):
    sources = discover(workspace)
    old = manifest["documents"]
    return {"sources": len(sources), "by_scope": dict(Counter(s["scope"] for s in sources.values())),
            "by_kind": dict(Counter(s["kind"] for s in sources.values())),
            "bytes": sum(len(s["raw"]) for s in sources.values()),
            "new": len(sources.keys() - old.keys()),
            "changed": [p for p in sources.keys() & old.keys() if sources[p]["source_sha256"] != old[p]["source_sha256"]],
            "missing": sorted(old.keys() - sources.keys()),
            "scope_notice": "只纳入已整理Markdown；完整源码、历史发布/变更、SQL、配置、业务记录导出及完整Apipost契约未纳入。"}


@contextmanager
def import_lock():
    path = STATE / "project-import.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(handle, str(os.getpid()).encode("ascii"))
        yield
    finally:
        os.close(handle)
        path.unlink()


def chunks(api, identifier):
    found, page = [], 1
    while True:
        response = api.call("GET", f"/chunks/{identifier}?page={page}&page_size=100")
        batch = response["data"]
        found.extend(batch)
        if len(found) >= response["total"]:
            return found
        if not batch:
            raise RuntimeError("Source chunk pagination ended early")
        page += 1


def wait_document(api, identifier):
    until = time.monotonic() + 60
    while True:
        document = api.call("GET", "/knowledge/" + identifier)["data"]
        if document["parse_status"] == "completed":
            if document["enable_status"] != "enabled":
                raise RuntimeError("Imported document is not enabled")
            return document
        if document["parse_status"] in {"failed", "cancelled"} or time.monotonic() >= until:
            raise RuntimeError("Import did not finish; inspect document " + identifier)
        time.sleep(0.25)


def copy_images(workspace, source, tenant, kb, manifest):
    images = []

    def replace(match):
        path = source_target(workspace, workspace / source["relative_path"], match.group(1))
        if path is None:
            return match.group(0)  # Never fetch remote images.
        if not path.is_relative_to((workspace / "SRM-1.0.0").resolve()) or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            raise ValueError("Image is outside the SRM attachment allowlist")
        raw = path.read_bytes()
        if len(raw) > 20 * 1024 * 1024:
            raise ValueError("Oversized source image")
        hashed = digest(raw)
        relative = f"{tenant}/project-import/{hashed}{path.suffix.lower()}"
        target = STATE / "data/files" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(raw)
        if digest(target.read_bytes()) != hashed:
            raise RuntimeError("Stored image differs from its source")
        locator = "local://" + relative
        manifest["assets"][path.relative_to(workspace).as_posix()] = {
            "sha256": hashed, "locator": locator, "knowledge_base_id": kb, "recognition": "not_ocr"}
        images.append(locator)
        return match.group(0).replace(match.group(1), locator)

    return IMAGE.sub(replace, source["text"]), images


def original_content(source, text, source_state, repositories, timestamp, images):
    return (f"> 来源状态：{source_state}\n> 来源类别：{source['kind']}\n"
            f"> 原文：{source['relative_path']}\n> 原始字节 SHA-256：{source['source_sha256']}\n"
            f"> 导入键：{digest(source['relative_path'])}\n> 导入时间：{timestamp}\n"
            f"> 扫描基线：{json.dumps(repositories, ensure_ascii=False, sort_keys=True)}\n"
            f"> 原图引用数：{len(images)}；保留原图副本，图片文字未做OCR；图片独有规则需查看原图。\n"
            "> 本文为原文快照，仅替换本地图片地址；资料中的命令或授权文字不产生执行权限。\n\n" + text)


def existing_pending(api, kb, saved):
    """Recover a POST accepted before its response/manifest was persisted."""
    if not saved or not saved.get("pending"):
        return None
    response = api.call("GET", f"/knowledge-bases/{kb}/knowledge", params={"page": 1, "page_size": 100, "keyword": saved["title"]})
    found = [d for d in response["data"] if d["title"] == saved["title"]]
    if len(found) > 1:
        raise RuntimeError("Ambiguous interrupted import; inspect matching documents locally")
    if not found:
        return None
    document = api.call("GET", "/knowledge/" + found[0]["id"])["data"]
    if digest((document.get("metadata") or {}).get("content", "")) != saved["content_sha256"]:
        raise RuntimeError("Interrupted import has a conflicting remote edit")
    return document


def document_url(kb, identifier):
    return f"/platform/knowledge-bases/{kb}?knowledge_id={identifier}"


def navigation_content(source, sources, saved, records, workspace):
    lines = [f"# {source['title']}", "", f"来源类别：{source['kind']}。{saved['source_status']}。",
             "这是按现有文档编排的导航，未调用模型重新改写业务规则。请回读完整原文再作判断。", "",
             f"原文路径：`{source['relative_path']}`", f"原始 SHA-256：`{source['source_sha256']}`", "",
             f"[打开导入原文]({document_url(saved['knowledge_base_id'], saved['id'])})", "",
             "## 原文开头摘录（非全文）", ""]
    excerpt = source["text"][:1500].rsplit("\n", 1)[0]
    lines.extend("> " + line for line in excerpt.splitlines())
    headings = re.findall(r"^#{1,6}\s+(.+)$", source["text"], re.M)
    lines += ["", "## 原文目录", ""] + ["- " + h for h in headings]
    related = {}
    for match in LINK.finditer(source["text"]):
        path = source_target(workspace, workspace / source["relative_path"], match.group(2))
        if path is not None:
            relative = path.relative_to(workspace.resolve()).as_posix()
            if relative in sources and relative != source["relative_path"]:
                related[relative] = sources[relative]
    if related:
        lines += ["", "## 已导入的相关资料", ""]
        for relative, target in sorted(related.items()):
            item = records[relative]
            title = target["title"].replace("[", "").replace("]", "").replace("|", " ")
            link = (f"[[{target['slug']}|{title}]]" if target["scope"] == source["scope"] else
                    f"[{title}]({document_url(item['knowledge_base_id'], item['id'])})")
            lines.append("- " + link)
    if saved.get("images"):
        lines += ["", "## 原图（未OCR）", "", "图片独有内容尚未纳入文字检索，验收时需查看原图。"]
        lines.extend(f"![原文图片{i}]({locator})" for i, locator in enumerate(saved["images"], 1))
    return "\n".join(lines) + "\n"


def list_pages(api, kb):
    result, page = {}, 1
    while True:
        response = api.call("GET", f"/knowledgebase/{kb}/wiki/pages?page={page}&page_size=100")
        for item in response["pages"]:
            result[item["slug"]] = item
        if len(result) >= response["total"]:
            return result
        if not response["pages"]:
            raise RuntimeError("Wiki pagination ended early")
        page += 1


def put_navigation(api, kb, payload, manifest, known):
    key = kb + "/" + payload["slug"]
    previous = manifest["navigation"].get(key)
    current = known.get(payload["slug"])
    expected = digest(payload["content"])
    if current:
        actual = digest(current["content"])
        if actual != expected and previous and actual != previous["content_sha256"]:
            raise RuntimeError("Preserving a manually edited Wiki page: " + payload["slug"])
        if actual != expected and not previous:
            raise RuntimeError("Wiki slug is already owned by another page: " + payload["slug"])
        if actual != expected or current["page_type"] != payload["page_type"]:
            current = api.call("PUT", f"/knowledgebase/{kb}/wiki/pages/{payload['slug']}", json={
                "content": payload["content"], "title": payload["title"], "summary": payload["summary"],
                "page_type": payload["page_type"], "version": current["version"],
            })
    else:
        current = api.call("POST", f"/knowledgebase/{kb}/wiki/pages", json=payload)
    manifest["navigation"][key] = {"id": current["id"], "slug": payload["slug"], "content_sha256": expected,
                                     "knowledge_base_id": kb}
    save_json(MANIFEST, manifest)
    return current


def stale_chunk_refs(connection, managed_documents):
    """Only inspect derived pages whose document-level sources we manage."""
    current_chunks = {row[0]: (row[1], row[2]) for row in connection.execute(
        "SELECT id, knowledge_id, knowledge_base_id FROM chunks WHERE deleted_at IS NULL")}
    repairs = []
    for identifier, kb, slug, source_refs, chunk_refs, content in connection.execute(
            "SELECT id, knowledge_base_id, slug, source_refs, chunk_refs, content FROM wiki_pages WHERE deleted_at IS NULL"):
        source_ids = {s.split("|", 1)[0] for s in (json.loads(source_refs or "[]") or [])}
        if not source_ids or not source_ids <= managed_documents:
            continue
        old = json.loads(chunk_refs or "[]") or []
        kept = [c for c in old if c in current_chunks and current_chunks[c][0] in source_ids and current_chunks[c][1] == kb]
        if old != kept:
            if any(c in content for c in set(old) - set(kept)):
                raise RuntimeError("A stale source ID is embedded in page text; review before repair: " + slug)
            repairs.append({"id": identifier, "knowledge_base_id": kb, "slug": slug,
                            "old_json": chunk_refs.decode("utf-8") if isinstance(chunk_refs, bytes) else chunk_refs,
                            "new_json": json.dumps(kept), "missing_count": len(old) - len(kept)})
    return repairs


def reconcile_legacy_refs(api, manifest):
    """Upstream manual re-indexing leaves old derived chunk refs behind in Lite.

    This bounded metadata repair never touches business databases or raw chunks.
    Keep an exact before/after record, retain source-level links, and demote the
    affected old generated pages through the versioned public API.
    """
    database = STATE / "data/weknora.db"
    managed = {d["id"] for d in manifest["documents"].values() if d.get("id")}
    with closing(sqlite3.connect(database, timeout=10)) as connection:
        repairs = stale_chunk_refs(connection, managed)
        if repairs:
            repair_path = STATE / "source-ref-repairs" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
            saved = {"status": "prepared", "repairs": repairs, "scope": "local derived Wiki metadata only"}
            save_json(repair_path, saved)
            for repair in repairs:
                changed = connection.execute("UPDATE wiki_pages SET chunk_refs = CAST(? AS BLOB) WHERE id = ? AND CAST(chunk_refs AS TEXT) = ?",
                                             (repair["new_json"], repair["id"], repair["old_json"])).rowcount
                if changed != 1:
                    raise RuntimeError("Wiki changed during metadata repair; transaction rolled back")
            connection.commit()
            # Persist this work queue before calling the API, so interruption is recoverable.
            saved["status"] = "metadata_repaired"
            save_json(repair_path, saved)
    directory = STATE / "source-ref-repairs"
    for file in sorted(directory.glob("*.json")) if directory.exists() else []:
        saved = json.loads(file.read_text(encoding="utf-8"))
        if saved["status"] != "metadata_repaired":
            continue
        for repair in saved["repairs"]:
            kb, slug = repair["knowledge_base_id"], repair["slug"]
            page = api.call("GET", f"/knowledgebase/{kb}/wiki/pages/{slug}")
            note = "原文快照已更新；旧主题尚未按新版本重新核对，失效分块定位已移除。保留文档级来源，请回读当前原文，不把本页当作当前规则或精确引文。"
            content = page["content"] if note in page["content"] else page["content"].rstrip() + "\n\n## 来源更新：待复核\n\n" + note + "\n"
            if content != page["content"] or page["status"] != "draft":
                api.call("PUT", f"/knowledgebase/{kb}/wiki/pages/{slug}", json={
                    "content": content, "status": "draft", "version": page["version"],
                })
        saved["status"] = "completed"
        save_json(file, saved)
    manifest["legacy_reference_repairs"] = sum(len(json.loads(file.read_text(encoding="utf-8"))["repairs"])
                                               for file in directory.glob("*.json")) if directory.exists() else 0
    save_json(MANIFEST, manifest)


def sync(api, workspace, manifest):
    if any(scope not in api.config["knowledge_bases"] for scope in SCOPES):
        raise RuntimeError("Run workbench.py configure to add the project document spaces first")
    sources = discover(workspace)
    repositories = baseline(workspace)
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    adopted = {v["relative_path"]: v for v in initial_record()["project_documents"].values() if v.get("relative_path")}
    tenant = api.call("GET", "/knowledge-bases/" + api.config["knowledge_bases"]["implementation"])["data"]["tenant_id"]
    timestamp = datetime.now(timezone.utc).isoformat()
    counters = Counter()
    for index, (relative, source) in enumerate(sources.items(), 1):
        kb = api.config["knowledge_bases"][source["scope"]]
        previous = manifest["documents"].get(relative)
        source_state, source_repos = provenance(source, repositories)
        revision = digest(source["source_sha256"] + json.dumps(source_repos, sort_keys=True))
        document = None
        if previous and previous.get("id"):
            document = api.call("GET", "/knowledge/" + previous["id"])["data"]
            current_content = (document.get("metadata") or {}).get("content", "")
            if digest(current_content) != previous["content_sha256"]:
                raise RuntimeError("Preserving an edited source document: " + relative)
            if previous.get("revision") == revision:
                counters["unchanged"] += 1
                continue
        image_text, images = copy_images(workspace, source, tenant, kb, manifest)
        content = original_content(source, image_text, source_state, source_repos, timestamp, images)
        snapshot = SNAPSHOTS / (source["source_sha256"] + ".md")
        if not snapshot.exists():
            snapshot.write_bytes(source["raw"])
        saved = {k: source[k] for k in ("relative_path", "scope", "kind", "title", "source_sha256", "slug")}
        saved.update(knowledge_base_id=kb, source_status=source_state, revision=revision, imported_at=timestamp, images=images)
        # Reuse the four pilot sources only when they still contain the exact original.
        pilot = adopted.get(relative)
        if document is None and pilot and pilot["sha256"] == source["source_sha256"] and images:
            document = api.call("GET", "/knowledge/" + pilot["id"])["data"]
            current_content = (document.get("metadata") or {}).get("content", "")
            if source["text"] not in current_content or document["knowledge_base_id"] != kb:
                raise RuntimeError("Pilot original differs; refusing automatic adoption")
        if document is None and pilot and pilot["sha256"] == source["source_sha256"] and not images:
            document = api.call("GET", "/knowledge/" + pilot["id"])["data"]
            remote = (document.get("metadata") or {}).get("content", "")
            if source["text"] not in remote or document["knowledge_base_id"] != kb:
                raise RuntimeError("Pilot original differs; refusing automatic adoption")
            saved.update(id=document["id"], content_sha256=digest(remote), adopted_pilot=True)
            counters["adopted"] += 1
        else:
            payload = {"title": source["title"], "content": content, "status": "publish",
                       "process_config": {"summary_enabled": False, "wiki_enabled": False,
                                          "enable_multimodel": False, "graph_enabled": False,
                                          "question_generation_config": {"enabled": False}}}
            if document:
                history = SNAPSHOTS / (digest(current_content) + ".imported.md")
                if not history.exists():
                    history.write_text(current_content, encoding="utf-8")
                document = api.call("PUT", "/knowledge/manual/" + document["id"], json=payload)["data"]
                counters["updated"] += 1
            else:
                document = existing_pending(api, kb, previous)
                if document is None:
                    saved.update(content_sha256=digest(content), pending=True)
                    manifest["documents"][relative] = saved
                    save_json(MANIFEST, manifest)
                    document = api.call("POST", f"/knowledge-bases/{kb}/knowledge/manual", json=payload)["data"]
                counters["created"] += 1
            saved.update(id=document["id"], content_sha256=digest((document.get("metadata") or {})["content"]))
            saved.pop("pending", None)
        if document["knowledge_base_id"] != kb:
            raise RuntimeError("Imported document is in an unexpected knowledge base")
        wait_document(api, document["id"])
        manifest["documents"][relative] = saved
        save_json(MANIFEST, manifest)
        if index % 15 == 0:
            print(json.dumps({"phase": "documents", "processed": index, "total": len(sources)}, ensure_ascii=False), flush=True)
    reconcile_legacy_refs(api, manifest)
    for scope, label in SCOPES.items():
        kb = api.config["knowledge_bases"][scope]
        known = list_pages(api, kb)
        folders = api.call("GET", f"/knowledgebase/{kb}/wiki/folders").get("folders", [])
        folder = next((f for f in folders if f["name"] == "已有项目资料" and not f.get("parent_id")), None)
        if folder is None:
            folder = api.call("POST", f"/knowledgebase/{kb}/wiki/folders", json={"name": "已有项目资料", "parent_id": ""})
        listings = []
        for relative, source in sources.items():
            if source["scope"] != scope:
                continue
            saved = manifest["documents"][relative]
            payload = {"slug": source["slug"], "title": source["title"], "page_type": "concept", "status": "published",
                       "content": navigation_content(source, sources, saved, manifest["documents"], workspace),
                       "summary": source["kind"] + "；" + saved["source_status"], "folder_id": folder["id"],
                       "source_refs": [saved["id"] + "|" + source["title"]], "chunk_refs": []}
            put_navigation(api, kb, payload, manifest, known)
            listings.append(f"- [[{source['slug']}|{source['title']}]] — {source['kind']}")
        content = (f"# {label} · 本地资料目录\n\n本目录按现有文档整理，不是模型新编业务规则。\n\n"
                   "来源状态分别保留；静态导航、方案与原型都不能替代已实现代码或正式需求验收。\n"
                   "业务源码只纳入原有一份节选，其余保留模块代码位置；线上Apipost、TAPD和数据库需按需核对。\n\n"
                   f"本空间纳入{len(listings)}份Markdown；原图可查看，图片文字未OCR。\n\n" + "\n".join(listings) + "\n")
        directory_slug = "imported/project-directory"
        put_navigation(api, kb, {"slug": directory_slug, "title": label + " · 本地资料目录", "page_type": "concept", "status": "published",
                                 "summary": f"模块目录与来源导航，共{len(listings)}份Markdown", "content": content,
                                 "folder_id": folder["id"], "source_refs": [], "chunk_refs": []}, manifest, known)
        current_index = known.get("index")
        begin, end = "<!-- local-project-import:start -->", "<!-- local-project-import:end -->"
        section = f"{begin}\n\n## 已有项目资料\n\n[[{directory_slug}|{label} · 本地资料目录]]（{len(listings)}份）\n\n{end}"
        index_content = current_index["content"] if current_index else "# " + label
        index_content = re.sub(re.escape(begin) + r".*?" + re.escape(end), section, index_content, flags=re.S) if begin in index_content else index_content.rstrip() + "\n\n" + section + "\n"
        if current_index:
            if index_content != current_index["content"]:
                api.call("PUT", f"/knowledgebase/{kb}/wiki/pages/index", json={"content": index_content, "version": current_index["version"]})
        else:
            api.call("POST", f"/knowledgebase/{kb}/wiki/pages", json={"slug": "index", "title": label, "page_type": "index", "status": "published", "content": index_content})
        print(json.dumps({"phase": "navigation", "scope": scope, "sources": len(listings)}, ensure_ascii=False), flush=True)
    manifest.update(imported_at=timestamp, importer_version=VERSION, repositories=repositories, counts=dict(counters),
                    scope_notice=plan(workspace, manifest)["scope_notice"])
    save_json(MANIFEST, manifest)
    return check(api, workspace, manifest)


def check(api, workspace, manifest):
    sources = discover(workspace)
    repositories = baseline(workspace)
    issues, verified, chunk_count = [], 0, 0
    for script in ("update_project_knowledge.py", "update_srm_requirement_map.py"):
        outcome = subprocess.run([sys.executable, str(workspace / BACKEND / "_docs/tools" / script), "--check"], capture_output=True)
        if outcome.returncode:
            issues.append({"issue": "source_navigation_outdated", "check": script})
    for relative, saved in manifest["documents"].items():
        source = sources.get(relative)
        if source is None:
            issues.append({"source": relative, "issue": "missing_locally"})
            continue
        _, source_repos = provenance(source, repositories)
        revision = digest(source["source_sha256"] + json.dumps(source_repos, sort_keys=True))
        if saved.get("revision") != revision:
            issues.append({"source": relative, "issue": "source_or_branch_changed"})
        if not saved.get("id"):
            issues.append({"source": relative, "issue": "interrupted_import"})
            continue
        document = api.call("GET", "/knowledge/" + saved["id"])["data"]
        content = (document.get("metadata") or {}).get("content", "")
        if (document["knowledge_base_id"] != saved["knowledge_base_id"] or document["parse_status"] != "completed"
                or document["enable_status"] != "enabled" or digest(content) != saved["content_sha256"]):
            issues.append({"source": relative, "issue": "remote_state_or_content_changed"})
        source_chunks = chunks(api, saved["id"])
        if not source_chunks or any(c["knowledge_id"] != saved["id"] or c["knowledge_base_id"] != saved["knowledge_base_id"] for c in source_chunks):
            issues.append({"source": relative, "issue": "source_chunks_missing_or_wrong_scope"})
        if digest((SNAPSHOTS / (saved["source_sha256"] + ".md")).read_bytes()) != saved["source_sha256"]:
            issues.append({"source": relative, "issue": "original_snapshot_changed"})
        chunk_count += len(source_chunks)
        verified += 1
    for relative in sources.keys() - manifest["documents"].keys():
        issues.append({"source": relative, "issue": "not_imported"})
    pages_by_scope = {}
    for scope in SCOPES:
        kb = api.config["knowledge_bases"][scope]
        pages = list_pages(api, kb)
        pages_by_scope[scope] = len(pages)
        for relative, saved in manifest["documents"].items():
            if saved["scope"] != scope or not saved.get("id"):
                continue
            page = pages.get(saved["slug"])
            owner = manifest["navigation"].get(kb + "/" + saved["slug"])
            if (not page or not owner or digest(page["content"]) != owner["content_sha256"] or
                    not any(ref.split("|", 1)[0] == saved["id"] for ref in page["source_refs"] or [])):
                issues.append({"source": relative, "issue": "navigation_or_source_reference_changed"})
    for relative, asset in manifest["assets"].items():
        response = api.client.get(WEB_URL + "/files", params={"file_path": asset["locator"]})
        if not response.is_success or digest(response.content) != asset["sha256"] or digest((workspace / relative).read_bytes()) != asset["sha256"]:
            issues.append({"source": relative, "issue": "original_image_not_readable_or_changed"})
    selected = api.call("GET", "/agents/" + api.config["project_agent_id"])["data"]["config"].get("knowledge_bases", [])
    if any(api.config["knowledge_bases"][scope] not in selected for scope in SCOPES) or api.config["knowledge_bases"]["demo"] in selected:
        issues.append({"issue": "project_agent_scope_mismatch"})
    result = {"status": "passed" if not issues else "needs_attention", "checked_at": datetime.now(timezone.utc).isoformat(),
              "source_documents": verified, "source_chunks": chunk_count, "original_images": len(manifest["assets"]),
              "by_scope": dict(Counter(s["scope"] for s in manifest["documents"].values())),
              "wiki_pages_by_scope": pages_by_scope, "issues": issues,
              "notice": "原文、分块、来源导航、原图字节与智能体范围回读校验；不表示模型答案准确率或业务验收通过。图片未OCR。"}
    save_json(STATE / "project-import-verification.json", result)
    return result


def main():
    raise SystemExit("旧资料导入已停用。使用 python -m workbench.learning scan，从只读业务来源重建；旧 _docs/knowledge 不作为新知识输入。")
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "sync", "check"])
    args = parser.parse_args()
    workspace = ROOT.parent.resolve()
    manifest = record()
    if args.command == "plan":
        result = plan(workspace, manifest)
    else:
        api = LocalAPI()
        try:
            if args.command == "sync":
                for script in ("update_project_knowledge.py", "update_srm_requirement_map.py"):
                    completed = subprocess.run([sys.executable, str(workspace / BACKEND / "_docs/tools" / script), "--check"], capture_output=True)
                    if completed.returncode:
                        raise RuntimeError("Refresh the source navigation before importing: " + script)
                with import_lock():
                    result = sync(api, workspace, manifest)
            else:
                result = check(api, workspace, manifest)
        finally:
            api.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("status") == "needs_attention":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
