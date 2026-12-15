"""Small, resumable end-to-end checks against this workstation's demo knowledge base."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from collections import Counter

import httpx

from workbench.common import ROOT, STATE, WEB_URL, local_config, save_json
from workbench.samples import SAMPLES, create_samples

RECORD = STATE / "verification.json"


class LocalAPI:
    def __init__(self):
        self.config = local_config()
        self.client = httpx.Client(base_url=WEB_URL + "/api/v1", timeout=40, follow_redirects=False, trust_env=False)
        response = self.call("POST", "/auth/login", json={k: self.config[k] for k in ("email", "password")})
        self.client.headers["Authorization"] = "Bearer " + response["token"]

    def call(self, method, path, **kwargs):
        response = self.client.request(method, path, **kwargs)
        if not response.is_success:
            # Keep raw responses out of console and delivery records.
            raise RuntimeError(f"Local API HTTP {response.status_code}: {method} {path}")
        result = response.json()
        if result.get("success") is False:
            raise RuntimeError(f"Local API rejected {method} {path}")
        return result

    def close(self):
        self.client.close()


def initial_record():
    return json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.is_file() else {"demo_documents": {}, "project_documents": {}}


def seed_demo(api, record):
    create_samples()
    kb = api.config["knowledge_bases"]["demo"]
    for label, file in (
        ("digital_pdf", SAMPLES / "output/pdf/demo-text.pdf"),
        ("chat_image", SAMPLES / "合成聊天截图.png"),
        ("scanned_pdf", SAMPLES / "output/pdf/demo-scanned.pdf"),
    ):
        if label in record["demo_documents"]:
            continue
        with file.open("rb") as stream:
            knowledge = api.call("POST", f"/knowledge-bases/{kb}/knowledge/file", files={"file": (file.name, stream)},
                                 data={"enable_multimodel": "true"})["data"]
        record["demo_documents"][label] = {"id": knowledge["id"], "file_name": file.name,
                                           "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}
        save_json(RECORD, record)
    if "pasted_text" not in record["demo_documents"]:
        pasted = (SAMPLES / "可粘贴的合成聊天.txt").read_text(encoding="utf-8")
        document = api.call("POST", f"/knowledge-bases/{kb}/knowledge/manual", json={
            "title": "[合成讨论待确认] 粘贴聊天体验", "content": pasted, "status": "publish",
        })["data"]
        record["demo_documents"]["pasted_text"] = {"id": document["id"]}
        save_json(RECORD, record)


def seed_project(api, record):
    """Explicit small pilot; no recursive import, credentials or business records."""
    workspace = ROOT.parent
    sources = [
        ("crm_login_code", "implementation", "4.0-project-api-interface/application/v4_0_1/model/CrmGuest.php", "现有实现代码节选；仅截取L80-L140，不代表完整调用链"),
    ]
    for label, scope, relative, status in sources:
        if label in record["project_documents"]:
            continue
        path = workspace / relative
        raw = path.read_bytes()
        original = raw.decode("utf-8-sig").replace("\r\r\n", "\n").replace("\r\n", "\n")
        if label == "crm_login_code":
            lines = original.splitlines()
            original = "```php\n" + "\n".join(f"L{n + 1}: {line}" for n, line in enumerate(lines) if 79 <= n < 140) + "\n```\n"
        content = (f"> 来源状态：{status}\n> 原文：{relative}\n> 原始字节 SHA-256：{hashlib.sha256(raw).hexdigest()}\n"
                   "> 本页面是导入快照，原文变更后需重新核对；不代表业务批准或完整扫描。\n\n" + original)
        kb = api.config["knowledge_bases"][scope]
        document = api.call("POST", f"/knowledge-bases/{kb}/knowledge/manual", json={
            "title": "[" + status.split("；")[0] + "] " + path.stem, "content": content, "status": "publish",
        })["data"]
        record["project_documents"][label] = {"id": document["id"], "relative_path": relative,
                                              "sha256": hashlib.sha256(raw).hexdigest(), "source_status": status}
        save_json(RECORD, record)


def retry_demo(api, record):
    expected_kb = api.config["knowledge_bases"]["demo"]
    for saved in record["demo_documents"].values():
        document = api.call("GET", "/knowledge/" + saved["id"])["data"]
        if document.get("knowledge_base_id") != expected_kb:
            raise RuntimeError("Refusing to retry a document outside the synthetic demo knowledge base")
        api.call("POST", "/knowledge/" + saved["id"] + "/reparse", json={})
    record["demo_retried_at"] = datetime.now(timezone.utc).isoformat()
    save_json(RECORD, record)


def check(api, record):
    documents = []
    for group in ("demo_documents", "project_documents"):
        for label, saved in record[group].items():
            document = api.call("GET", "/knowledge/" + saved["id"])["data"]
            saved.update(parse_status=document.get("parse_status"), enable_status=document.get("enable_status"))
            # Safe enum-like states only. Raw parser/model errors stay in the local platform.
            documents.append({"sample": label, "parse_status": saved["parse_status"], "enable_status": saved["enable_status"]})
    wikis = {}
    for scope, kb in api.config["knowledge_bases"].items():
        stats = api.call("GET", f"/knowledgebase/{kb}/wiki/stats")
        wikis[scope] = {k: stats.get(k) for k in ("total_pages", "pages_by_type", "total_links", "pending_tasks", "pending_issues", "is_active")}
    record.update(checked_at=datetime.now(timezone.utc).isoformat(), wiki_stats=wikis)
    save_json(RECORD, record)
    return {"documents": documents, "wiki_stats": wikis, "record": str(RECORD)}


def evidence(api, record):
    """Read stored bytes, locators and Wiki references; never calls a model."""
    # This fifth fixture was intentionally uploaded through the browser.
    browser_id = "97d8dcc6-256a-4dbe-abbb-cef6748ff7df"
    if "browser_markdown" not in record["demo_documents"]:
        browser_document = api.call("GET", "/knowledge/" + browser_id)["data"]
        if browser_document["knowledge_base_id"] != api.config["knowledge_bases"]["demo"]:
            raise RuntimeError("Browser fixture belongs to a different knowledge base")
        record["demo_documents"]["browser_markdown"] = {
            "id": browser_id, "file_name": "体验说明.md",
            "sha256": hashlib.sha256((SAMPLES / "体验说明.md").read_bytes()).hexdigest(),
        }
    documents, chunks_by_id, saved_bytes = {}, {}, 0
    for group in ("demo_documents", "project_documents"):
        for label, saved in record[group].items():
            identifier = saved["id"]
            document = api.call("GET", "/knowledge/" + identifier)["data"]
            chunks = api.call("GET", "/chunks/" + identifier + "?page=1&page_size=100")
            if len(chunks["data"]) != chunks["total"] or not chunks["data"]:
                raise RuntimeError("Incomplete source chunk read: " + label)
            documents[label] = (document, chunks["data"])
            chunks_by_id.update({chunk["id"]: chunk for chunk in chunks["data"]})
            if group == "demo_documents" and saved.get("sha256"):
                response = api.client.get("/knowledge/" + identifier + "/download")
                response.raise_for_status()
                if hashlib.sha256(response.content).hexdigest() != saved["sha256"]:
                    raise RuntimeError("Stored original differs from uploaded fixture: " + label)
                saved_bytes += 1
    text = lambda label: "\n".join(c["content"] for c in documents[label][1])
    if "DEMO-4826" not in text("digital_pdf") or "CHAT-7319" not in text("chat_image"):
        raise RuntimeError("Known text is absent from parsed PDF/image")
    if not all("待校对" in text(label) for label in ("chat_image", "scanned_pdf")):
        raise RuntimeError("Recognition result lost its review status")
    page_locators = {}
    for label, expected in (("digital_pdf", {1, 2}), ("scanned_pdf", {1})):
        document, chunks = documents[label]
        locators = [loc for c in chunks for loc in c.get("source_locators") or []]
        pages = {loc.get("page") for loc in locators if loc.get("type") == "pdf"}
        if pages != expected or any(loc.get("source_hash") != document["file_hash"] for loc in locators):
            raise RuntimeError("Invalid PDF source pages or platform file hash: " + label)
        page_locators[label] = sorted(pages)
    image_locators = [loc for c in documents["chat_image"][1] for loc in c.get("source_locators") or []]
    if any(loc.get("type") == "text" for loc in image_locators):
        raise RuntimeError("Image has invented original-text offsets")
    page_counts, refs = {}, 0
    for scope, kb in api.config["knowledge_bases"].items():
        pages, number = [], 1
        while True:
            listing = api.call("GET", f"/knowledgebase/{kb}/wiki/pages?page={number}&page_size=100")
            pages.extend(listing["pages"])
            if len(pages) >= listing["total"]:
                break
            if not listing["pages"]:
                raise RuntimeError("Wiki verification pagination ended early")
            number += 1
        page_counts[scope] = len(pages)
        for page in pages:
            source_ids = {ref.split("|", 1)[0].strip() for ref in page.get("source_refs") or []}
            for identifier in source_ids:
                source = api.call("GET", "/knowledge/" + identifier)["data"]
                if source["knowledge_base_id"] != kb:
                    raise RuntimeError("Wiki source escaped its knowledge base")
                refs += 1
                if set(page.get("chunk_refs") or []) - chunks_by_id.keys():
                    number, count = 1, 0
                    while True:
                        source_chunks = api.call("GET", f"/chunks/{identifier}?page={number}&page_size=100")
                        chunks_by_id.update({chunk["id"]: chunk for chunk in source_chunks["data"]})
                        count += len(source_chunks["data"])
                        if count >= source_chunks["total"]:
                            break
                        if not source_chunks["data"]:
                            raise RuntimeError("Source verification pagination ended early")
                        number += 1
            for identifier in page.get("chunk_refs") or []:
                chunk = chunks_by_id.get(identifier)
                if not chunk or chunk["knowledge_base_id"] != kb or chunk["knowledge_id"] not in source_ids:
                    raise RuntimeError("Wiki chunk reference cannot be traced to its source")
                refs += 1
    result = {"checked_at": datetime.now(timezone.utc).isoformat(), "original_file_hashes_verified": saved_bytes,
              "pdf_page_locators": page_locators, "ocr_review_labels_present": True,
              "image_original_text_offsets_invented": False, "wiki_pages": page_counts,
              "wiki_source_and_chunk_refs_verified": refs,
              "hash_note": "Download bytes verified with SHA-256; WeKnora source_locators use its stored file_hash (MD5).",
              "notice": "Local storage and traceability checks; generated conclusions still need source review."}
    record["evidence_verification"] = result
    save_json(RECORD, record)
    return result


def ask(api, record, scope, *, retry=False):
    """Run one bounded real-model question, then verify persisted tools and references."""
    chats = record.setdefault("chats", {})
    if scope in chats:
        if not retry:
            raise RuntimeError("This check already has a session; inspect failures before using --retry")
        record.setdefault("previous_chat_attempts", []).append({"scope": scope, **chats[scope]})
    project = scope == "project"
    title = "项目查证 · 供应商登录差异" if project else "合成体验 · 聊天建议确认状态"
    query = ("供应商登录能直接复用CRM游客登录吗？请对照已导入的正式登录需求与CrmGuest代码节选，"
             "先查Wiki再亲自回读这两份原文，每项差异同时引用需求和代码。说明离线快照及代码节选的范围，不超过600字。"
             if project else "合成聊天截图里“记住上次采购方”的建议已经确认了吗？请先查Wiki，再用read_document回读截图原文，"
             "引用可见说话人、时间和核对码。仅查合成演示，最多三次工具调用，不超过250字。")
    session = api.call("POST", "/sessions", json={"title": title})["data"]
    session_id = session["id"]
    saved = chats[scope] = {"session_id": session_id, "title": title, "query": query,
                           "status": "running", "started_at": datetime.now(timezone.utc).isoformat()}
    save_json(RECORD, record)
    payload = {"query": query, "agent_enabled": True,
               "agent_id": api.config["project_agent_id"] if project else api.config["demo_agent_id"],
               "knowledge_base_ids": [api.config["knowledge_bases"][s] for s in
                                      (("requirements", "implementation") if project else ("demo",))],
               "disable_title": True, "channel": "web", "summary_model_id": api.config["KnowledgeQA_model_id"]}
    events, terminal, began = Counter(), None, time.monotonic()
    try:
        with api.client.stream("POST", "/agent-chat/" + session_id, json=payload,
                               timeout=httpx.Timeout(90, connect=10)) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw or raw == "[DONE]":
                    continue
                event = json.loads(raw)
                kind = event.get("response_type") or event.get("type", "unknown")
                events[kind] += 1
                if kind in {"complete", "error", "stop"} or event.get("error") or event.get("success") is False:
                    terminal = kind if kind in {"complete", "stop"} else "error"
                    break
                if time.monotonic() - began > 600:
                    raise RuntimeError("Chat verification exceeded its ten-minute bound")
        if terminal != "complete":
            raise RuntimeError("Chat stream did not complete normally")
        saved.update(seconds=round(time.monotonic() - began, 2), event_counts=dict(events))
        inspect_chat(api, record, scope)
    except Exception:
        saved.update(status="needs_inspection", event_counts=dict(events), terminal=terminal)
        raise
    finally:
        save_json(RECORD, record)
    return {k: saved[k] for k in ("session_id", "status", "answer", "tools", "seconds", "usage")}


def inspect_chat(api, record, scope):
    """Wiki mode persists inline <kb> citations rather than knowledge_references."""
    saved = record["chats"][scope]
    messages = api.call("GET", "/messages/" + saved["session_id"] + "/load?limit=10")["data"]
    assistant = next((m for m in reversed(messages) if m.get("role") == "assistant"), None)
    if not assistant or not assistant.get("is_completed") or not assistant.get("content"):
        raise RuntimeError("Completed answer was not persisted")
    calls = [c for step in assistant.get("agent_steps") or [] for c in step.get("tool_calls") or []]
    names = [c.get("name") for c in calls]
    if set(names) - {"wiki_search", "wiki_read_page", "read_document"}:
        raise RuntimeError("Agent used tools outside the three knowledge-reading tools")
    if "wiki_search" not in names or "read_document" not in names:
        raise RuntimeError("Answer did not search Wiki and read original documents")
    if not any(c["name"] == "wiki_search" and (c.get("result") or {}).get("success") and
               re.search(r'<search_results count="[1-9][0-9]*"', c["result"].get("output", "")) for c in calls):
        raise RuntimeError("Wiki navigation did not return any matching pages")
    observed = {}
    for call in calls:
        result = call.get("result") or {}
        if call["name"] != "read_document" or not result.get("success"):
            continue
        data = result.get("data") or {}
        source = data.get("knowledge_id")
        if not source:
            continue
        actual = api.call("GET", "/chunks/" + source + "?page=1&page_size=100")["data"]
        for chunk in actual:
            if chunk["id"] in (data.get("chunk_ids") or []):
                observed[chunk["id"]] = {"chunk_id": chunk["id"], "knowledge_id": source,
                                         "knowledge_base_id": chunk["knowledge_base_id"]}
    references = []
    for tag in re.findall(r"<kb\b([^>]+)>", assistant["content"]):
        attrs = dict(re.findall(r'([a-z_]+)="([^"]*)"', tag))
        source = observed.get(attrs.get("chunk_id"))
        if not source or attrs.get("kb_id") != source["knowledge_base_id"]:
            raise RuntimeError("Answer cites a chunk that was not read from its original source")
        if source not in references:
            references.append(source)
    if not references:
        raise RuntimeError("Answer has no original-source citations")
    if scope == "project":
        expected = {record["project_documents"][label]["id"] for label in ("requirement_login", "crm_login_code")}
        if not expected <= {ref["knowledge_id"] for ref in references}:
            raise RuntimeError("Project difference must cite both the requirement and the code original")
    saved.update(status="completed", answer=assistant["content"], message_id=assistant["id"],
                 tools=names, references=references, tool_calls=calls, usage=assistant.get("usage"))
    save_json(RECORD, record)
    return {k: saved[k] for k in ("session_id", "status", "answer", "tools", "references", "usage")}


def persistence(api, record, *, after=False):
    snapshot = {"documents": {}, "wiki": {}, "chats": {}}
    for group in ("demo_documents", "project_documents"):
        for label, saved in record[group].items():
            doc = api.call("GET", "/knowledge/" + saved["id"])["data"]
            if doc["parse_status"] != "completed":
                raise RuntimeError("Wait for processing to finish before restart: " + label)
            chunks = api.call("GET", "/chunks/" + saved["id"] + "?page=1&page_size=100")["data"]
            snapshot["documents"][label] = {"id": doc["id"], "kb": doc["knowledge_base_id"],
                "chunks": sorted((c["id"], hashlib.sha256(c["content"].encode("utf-8")).hexdigest()) for c in chunks)}
    for scope, kb in api.config["knowledge_bases"].items():
        if api.call("GET", f"/knowledgebase/{kb}/wiki/stats").get("pending_tasks"):
            raise RuntimeError("Wait for Wiki tasks before restart")
        pages = api.call("GET", f"/knowledgebase/{kb}/wiki/pages?page=1&page_size=100")["pages"]
        snapshot["wiki"][scope] = sorted((p["id"], p["version"], hashlib.sha256(
            json.dumps({k: p.get(k) for k in ("content", "source_refs", "chunk_refs")}, sort_keys=True,
                       ensure_ascii=False).encode("utf-8")).hexdigest()) for p in pages)
    for scope, saved in record.get("chats", {}).items():
        messages = api.call("GET", "/messages/" + saved["session_id"] + "/load?limit=10")["data"]
        snapshot["chats"][scope] = [(m["id"], m["is_completed"], hashlib.sha256(m["content"].encode("utf-8")).hexdigest()) for m in messages]
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode("utf-8")).hexdigest()
    processes = json.loads((STATE / "processes.json").read_text(encoding="utf-8"))
    if not after:
        record["restart_before"] = {"digest": digest, "processes": processes}
    else:
        before = record["restart_before"]
        if before["digest"] != digest or any(before["processes"][name] == processes[name] for name in ("bridge", "weknora")):
            raise RuntimeError("Restart verification failed: data changed or services were not restarted")
        record["restart_verification"] = {"status": "passed", "checked_at": datetime.now(timezone.utc).isoformat(),
            "documents": len(snapshot["documents"]), "wiki_pages": sum(len(p) for p in snapshot["wiki"].values()),
            "chats": len(snapshot["chats"]), "content_fingerprint": digest, "both_processes_restarted": True}
    save_json(RECORD, record)
    return record["restart_verification"] if after else {"status": "restart_snapshot_saved", "digest": digest}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["seed-demo", "seed-project", "retry-demo", "check", "evidence", "ask-demo", "ask-project", "inspect-demo", "inspect-project", "before-restart", "after-restart"])
    parser.add_argument("--retry", action="store_true", help="Repeat an inspected model-backed check, preserving its earlier attempt")
    args = parser.parse_args()
    api = LocalAPI()
    try:
        record = initial_record()
        if args.command == "seed-demo":
            seed_demo(api, record)
        if args.command == "seed-project":
            seed_project(api, record)
        if args.command == "retry-demo":
            retry_demo(api, record)
        if args.command == "evidence":
            result = evidence(api, record)
        elif args.command.startswith("ask-"):
            result = ask(api, record, args.command[4:], retry=args.retry)
        elif args.command.startswith("inspect-"):
            result = inspect_chat(api, record, args.command[8:])
        elif args.command in {"before-restart", "after-restart"}:
            result = persistence(api, record, after=args.command == "after-restart")
        else:
            result = check(api, record)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        api.close()


if __name__ == "__main__":
    main()
