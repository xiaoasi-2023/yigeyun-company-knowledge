"""Publish current topics and their primary originals into the native library.

This is a deterministic local mirror, not another learning/model pipeline.
Never reads the removed legacy knowledge, invokes its scripts, or changes a
business repository. Immutable source revisions preserve older references.
"""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from workbench.common import ROOT, STATE, save_json
from workbench.learning import Memory, SCOPES
from workbench.topics import read_topic, topic_files
from workbench.verify import LocalAPI

MANIFEST = STATE / "native-project-mirror.json"
LOCK = threading.Lock()


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def plan(memory=None):
    memory = memory or Memory()
    cache = {}
    topics = [read_topic(memory, key, _cache=cache) for key in topic_files()]
    primary = {ref["source_id"] for topic in topics if topic_files()[topic["id"]].parent.name == "topics"
               for ref in topic["references"] if "source_id" in ref}
    sources = {s["id"]:s for s in memory.sources() if s["id"] in primary}
    return topics, sources


def source_document(memory, source):
    text = memory.snapshot(source["id"], source["revision"])["content"]
    fence = "`" * max(3, max((len(value) + 1 for value in re.findall(r"`{3,}", text)), default=3))
    version = source.get("version") or {}
    header = (f"# {source['title']}\n\n来源身份：{SCOPES.get(source['scope'], source['scope'])}。{source['boundary']}\n\n"
              f"来源ID：`{source['id']}`\n\n扫描版本：`{source['revision']}`\n\n"
              f"原始路径：`{source.get('path','')}`\n\n分支：`{version.get('branch','')}`；提交：`{version.get('head','')}`\n\n"
              "这是本轮来源的只读文字快照，不表示已经精读、人工确认、线上核验或业务验收。图片独有内容未因此识别。\n\n"
              f"[按当前版本回读](/platform/project/library?source={source['id']}&revision={source['revision']})\n\n")
    return header + fence + "text\n" + text + "\n" + fence + "\n"


def source_versions(memory, topics, sources):
    """Resolve every cited revision before publishing any native documents."""
    versions = {(source["id"], source["revision"]): source for source in sources.values()}
    registered = {source["id"]: source for source in memory.sources()}
    checked = {}
    for topic in topics:
        for reference in topic["references"]:
            if "source_id" not in reference:
                continue
            identifier, revision = reference["source_id"], reference["revision"]
            key = identifier, revision
            if key in versions:
                continue
            if identifier not in registered:
                raise ValueError("Topic references an unregistered source")
            if key not in checked:
                checked[key] = memory.snapshot(identifier, revision)
            snapshot = checked[key]
            # Module/source catalogs use the versioned library without duplicating
            # every repository file into the native document spaces.
            if identifier not in sources:
                continue
            source = dict(registered[identifier], **snapshot.get("meta", {}))
            source.update(id=identifier, revision=revision)
            versions[key] = source
    return versions


def all_documents(api, kb):
    result, page = {}, 1
    while True:
        response = api.call("GET", f"/knowledge-bases/{kb}/knowledge", params={"page":page,"page_size":100})
        value = response["data"]
        items = value if isinstance(value,list) else value.get("items",value.get("data",[]))
        for item in items:
            result.setdefault(item["title"],[]).append(item)
        total = response.get("total", value.get("total") if isinstance(value,dict) else None)
        if len(items) < 100 or total is not None and sum(map(len,result.values())) >= total:
            return result
        page += 1


def all_pages(api, kb):
    result, page = {}, 1
    while True:
        response = api.call("GET", f"/knowledgebase/{kb}/wiki/pages", params={"page":page,"page_size":100})
        result.update({item["slug"]:item for item in response["pages"]})
        if len(result) >= response["total"]:
            return result
        if not response["pages"]:
            raise RuntimeError("Native Wiki pagination ended early")
        page += 1


def ensure_document(api, manifest, key, kb, title, content, known, file_mode=False):
    expected = digest(content)
    previous = manifest["documents"].get(key)
    if previous:
        item = api.call("GET", "/knowledge/" + previous["id"])["data"]
        if file_mode:
            response = api.client.get("/knowledge/" + previous["id"] + "/download")
            response.raise_for_status()
            actual = hashlib.sha256(response.content).hexdigest()
        else:
            actual = digest((item.get("metadata") or {}).get("content", ""))
        if item["knowledge_base_id"] != kb or actual != expected:
            raise RuntimeError("Native source was edited; preserve it for manual review")
        return previous
    # Recover a create that succeeded just before a local manifest write failed.
    candidates = known[kb].get(title,[]) or known[kb].get(title.removesuffix('.txt'),[])
    if len(candidates) > 1:
        raise RuntimeError("Ambiguous native source title; manual review required")
    if candidates:
        item = api.call("GET", "/knowledge/" + candidates[0]["id"])["data"]
        if file_mode:
            response = api.client.get("/knowledge/" + item["id"] + "/download")
            response.raise_for_status()
            actual = hashlib.sha256(response.content).hexdigest()
        else:
            actual = digest((item.get("metadata") or {}).get("content", ""))
        if actual != expected:
            raise RuntimeError("A different native document already owns the mirror title")
    else:
        payload = {
            "title":title,"content":content,"status":"publish",
            "process_config":{"summary_enabled":False,"wiki_enabled":False,"enable_multimodel":False,
                              "graph_enabled":False,"question_generation_config":{"enabled":False}},
        }
        if file_mode:
            item = api.call("POST", f"/knowledge-bases/{kb}/knowledge/file",
                            files={"file":(digest(key) + '.txt',content.encode('utf-8'),'text/plain')},
                            data={"fileName":title,"enable_multimodel":"false","process_config":json.dumps(payload["process_config"])})["data"]
        else:
            item = api.call("POST", f"/knowledge-bases/{kb}/knowledge/manual", json=payload)["data"]
    saved = dict(id=item["id"],kb=kb,sha256=expected,title=title)
    manifest["documents"][key] = saved
    save_json(MANIFEST,manifest)
    return saved


def ensure_page(api, manifest, kb, slug, title, content, references, known, folder="", manifest_path=MANIFEST):
    previous = manifest["pages"].get(slug)
    current = known.get(slug)
    expected = digest(content)
    if current:
        actual = digest(current["content"])
        if actual != expected and (not previous or actual != previous["sha256"]):
            raise RuntimeError("Native Wiki was manually edited; preserving it")
        actual_refs = sorted(current.get("source_refs") or [])
        if previous and "source_refs" in previous and actual_refs not in (sorted(previous["source_refs"]), sorted(references)):
            raise RuntimeError("Native Wiki references were manually edited; preserving them")
        if previous and "source_refs" not in previous:
            tracked = {item["id"] for item in manifest["documents"].values()}
            if any(ref.split("|", 1)[0].strip() not in tracked for ref in actual_refs):
                raise RuntimeError("Native Wiki has untracked references; preserving them")
        if (actual != expected and (not previous or previous.get("source_sha256") != expected)) or sorted(current.get("source_refs") or []) != sorted(references):
            current = api.call("PUT", f"/knowledgebase/{kb}/wiki/pages/{slug}", json={
                "content":content,"title":title,"source_refs":references,"chunk_refs":[],"version":current["version"],"page_type":"index" if slug == "index" else "concept"})
    else:
        current = api.call("POST", f"/knowledgebase/{kb}/wiki/pages", json={
            "slug":slug,"title":title,"content":content,"source_refs":references,"chunk_refs":[],
            "page_type":"index" if slug == "index" else "concept","status":"published","folder_id":folder,
        })
    current = api.call("GET", f"/knowledgebase/{kb}/wiki/pages/{slug}")
    if sorted(current.get("source_refs") or []) != sorted(references) or current.get("chunk_refs"):
        raise RuntimeError("Native Wiki did not preserve current source references; update the pinned backend before syncing")
    manifest["pages"][slug] = dict(sha256=digest(current["content"]),source_sha256=expected,
                                   source_refs=sorted(references),version=current["version"])
    save_json(manifest_path,manifest)


def sync(api=None, memory=None):
    if not LOCK.acquire(blocking=False):
        raise RuntimeError("Native project synchronization is already running")
    stream, locked = None, False
    try:
        STATE.mkdir(parents=True,exist_ok=True)
        stream = (STATE / "native-mirror.lock").open("a+b")
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            raise RuntimeError("Native project synchronization is already running") from None
        if api is None:
            with closing(LocalAPI()) as client:
                return sync_locked(client,memory or Memory())
        return sync_locked(api,memory or Memory())
    finally:
        if locked:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
        if stream is not None:
            stream.close()
        LOCK.release()


def sync_locked(api, memory):
    from workbench.topic_provenance import freeze_topic_provenance
    freeze_topic_provenance(memory)
    topics, sources = plan(memory)
    versions = source_versions(memory, topics, sources)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else dict(schema_version=1,documents={},pages={})
    spaces = api.config["knowledge_bases"]
    if "learning_topics" not in spaces:
        items = api.call("GET", "/knowledge-bases")["data"]
        name = "项目知识 · 本轮专题与学习"
        existing = next((item for item in items if item["name"] == name),None)
        kb = existing or api.call("POST", "/knowledge-bases", json={
            "name":name,"description":"本轮源码学习的专题导航与待核归纳；保留源码、需求、原型、方案和讨论身份。不是人工批准或验收结论。",
            "type":"document","summary_model_id":api.config["KnowledgeQA_model_id"],
            "indexing_strategy":{"vector_enabled":False,"keyword_enabled":False,"wiki_enabled":True,"graph_enabled":False},
        })["data"]
        spaces["learning_topics"] = kb["id"]
        save_json(STATE / "local.json",api.config)
    topic_kb = spaces["learning_topics"]
    targets = {topic_kb} | {spaces["requirements" if s["scope"] == "requirements" else "plans" if s["scope"] in {"plans","prototype","records","historical"} else "discussion" if s["scope"] == "discussion" else "implementation"] for s in versions.values()}
    for kb in targets:
        settings = api.call("GET", "/knowledge-bases/" + kb)["data"]
        strategy = settings.get("indexing_strategy") or {}
        if strategy.get("vector_enabled") or strategy.get("keyword_enabled") or strategy.get("graph_enabled"):
            raise RuntimeError("Local mirror requires a source-only space without model indexing")
        if any((settings.get(name) or {}).get("enabled") for name in ("profile_config", "auto_tag_config", "extract_config")):
            raise RuntimeError("Local mirror requires automatic model enrichment to be disabled")
    known = {kb:all_documents(api,kb) for kb in targets}
    originals = {}
    for (identifier,revision),source in versions.items():
        scope = source["scope"]
        group = "requirements" if scope == "requirements" else "plans" if scope in {"plans","prototype","records","historical"} else "discussion" if scope == "discussion" else "implementation"
        key = "file:" + identifier + ":" + source["revision"]
        content = source_document(memory,source)
        parts = [(key,"",content)]
        originals[identifier,revision] = []
        for part_key,suffix,body in parts:
            name = re.split(r'[/\\]',source['title'])[-1]
            name = re.sub(r'[<>:"/\\|?*]','_',name)
            title = "[" + SCOPES.get(scope,scope) + "] " + name + suffix + " · " + digest(part_key)[:10] + '.txt'
            originals[identifier,revision].append(ensure_document(api,manifest,part_key,spaces[group],title,body,known,file_mode=True))
    pages = all_pages(api,topic_kb)
    existing_folders = api.call("GET",f"/knowledgebase/{topic_kb}/wiki/folders").get("folders",[])
    groups = {"topics":"业务专题","modules":"模块源码索引","candidates":"待确认候选","knowledge-base":"架构与总目录"}
    folders = {}
    for key,label in groups.items():
        folder = next((item for item in existing_folders if item["name"] == label and not item.get("parent_id")),None)
        if folder is None:
            folder = api.call("POST",f"/knowledgebase/{topic_kb}/wiki/folders",json={"name":label,"parent_id":""})
        folders[key] = folder["id"]
    files = topic_files()
    for topic in topics:
        text = ("本轮学习导航与待核归纳；不等于已实施、人工批准或验收通过。\n\n" + topic["content"])
        refs = []
        for ref in topic["references"]:
            if "topic" in ref:
                replacement = f"/platform/project/topics?topic={ref['topic']}"
            else:
                parts = originals.get((ref["source_id"], ref["revision"]))
                if parts:
                    refs.extend(item["id"] + "|" + item["title"] for item in parts)
                    item = parts[0]
                    replacement = f"/platform/knowledge-bases/{item['kb']}?knowledge_id={item['id']}"
                else:
                    replacement = f"/platform/project/library?source={ref['source_id']}&revision={ref['revision']}&offset={ref['offset']}"
            text = text.replace("](" + ref["href"] + ")", "](" + replacement + ")")
        key = "file:topic:" + topic["id"] + ":" + digest(text)
        title = "[本轮专题·待核] " + re.sub(r'[<>:"/\\|?*]','_',topic["title"]) + " · " + digest(key)[:10] + '.txt'
        document = ensure_document(api,manifest,key,topic_kb,title,text,known,file_mode=True)
        refs.append(document["id"] + "|" + topic["title"])
        slug = "index" if topic["id"] == "README" else "rebuild/" + topic["id"]
        ensure_page(api,manifest,topic_kb,slug,topic["title"],text,list(dict.fromkeys(refs)),pages,folders[files[topic["id"]].parent.name])
    # Let the existing native project agent read the current source spaces and
    # topic index without widening its tools, model, MCP or command permissions.
    for identifier in filter(None,(api.config.get("project_agent_id"),"builtin-smart-reasoning","builtin-wiki-researcher")):
        agent = api.call("GET", "/agents/" + identifier)["data"]
        if topic_kb not in agent["config"].get("knowledge_bases",[]):
            agent["config"]["knowledge_bases"] = agent["config"].get("knowledge_bases",[]) + [topic_kb]
            api.call("PUT", "/agents/" + identifier,json={"name":agent["name"],"description":agent.get("description",""),"config":agent["config"]})
    deadline = time.monotonic() + 180
    for item in manifest["documents"].values():
        while True:
            document = api.call("GET", "/knowledge/" + item["id"])["data"]
            state = document.get("parse_status")
            if state in {"completed","failed"}:
                if state == "failed": raise RuntimeError("A mirrored native document failed local parsing")
                break
            if time.monotonic() >= deadline: raise RuntimeError("Native source parsing is still running; sync can be resumed")
            time.sleep(.3)
    manifest["last_sync"] = datetime.now(timezone.utc).isoformat()
    manifest["latest"] = dict(topics=len(topics),original_sources=len({key[0] for key in versions}),source_versions=len(versions),library_documents=len(manifest["documents"]),model_calls=0,
                              notice="镜像当前专题及其直接引用的原文；完整来源索引由项目查证和来源面板读取，固定学习快照与实时检索版本分别统计。")
    save_json(MANIFEST,manifest)
    return manifest["latest"]


if __name__ == "__main__":
    print(json.dumps(sync(),ensure_ascii=False))
