"""Read-only topic navigation with source links confined to registered memory."""
from pathlib import Path
import hashlib
import json
import re
from urllib.parse import unquote

from fastapi import HTTPException, Request

from workbench.common import ROOT


def topic_files(root=ROOT):
    base = Path(root) / "knowledge-base"
    files = {}
    for folder in ("topics", "", "modules", "candidates"):
        for path in sorted((base / folder).glob("*.md")):
            if (path.is_symlink() or not path.resolve().is_relative_to(base.resolve())
                    or any(parent.is_symlink() for parent in path.parents if parent.is_relative_to(base))):
                continue
            key = path.stem if folder in ("", "topics") else folder + "~" + path.stem
            files[key] = path
    return files


def read_topic(memory, identifier, root=ROOT, *, _cache=None):
    cache = {} if _cache is None else _cache
    if "files" not in cache:
        cache["files"] = topic_files(root)
    files = cache["files"]
    if identifier not in files:
        raise KeyError(identifier)
    path = files[identifier]
    content = path.read_text(encoding="utf-8")
    if "sources" not in cache:
        cache["sources"] = memory.sources()
    source_rows = cache["sources"]
    sources = {s.get("path"): s for s in source_rows if s["present"] and s.get("path")}
    # A source can disappear from the working tree while its cited revision remains.
    registered = {s.get("path"): s for s in source_rows if s.get("path")}
    pin_file = Path(root) / "state" / "topic-provenance.json"
    pins = {}
    provenance_status = "unbound"
    if pin_file.is_file():
        try:
            if "manifest" not in cache:
                cache["manifest"] = json.loads(pin_file.read_text(encoding="utf-8"))
            manifest = cache["manifest"]
            if not isinstance(manifest, dict) or not isinstance(manifest.get("topics"), dict):
                raise ValueError("Invalid topic provenance manifest")
            entry = manifest.get("topics", {}).get(identifier, {})
            if not isinstance(entry, dict) or not isinstance(entry.get("references", {}), dict):
                raise ValueError("Invalid topic provenance entry")
            if entry:
                pins = entry.get("references", {})
                provenance_status = "pinned" if entry.get("content_sha256") == hashlib.sha256(content.encode("utf-8")).hexdigest() else "topic_changed"
        except (ValueError, OSError, TypeError):
            provenance_status = "unavailable"
    reverse = {p.resolve(): key for key,p in files.items()}
    references = []
    for value in dict.fromkeys(re.findall(r"\[[^\]\n]*\]\(([^)\n]+)\)", content)):
        href = value.strip().strip("<>")
        relative, _, anchor = href.partition("#")
        if not relative or re.match(r"[a-zA-Z]+:", relative):
            continue
        target = (path.parent / unquote(relative)).resolve()
        if target in reverse:
            references.append(dict(href=href, topic=reverse[target]))
        elif target.is_relative_to(Path(root).parent.resolve()):
            if provenance_status == "unavailable":
                continue
            relative_path = target.relative_to(Path(root).parent.resolve()).as_posix()
            pin = pins.get(href)
            source = registered.get(relative_path) if pin else sources.get(relative_path)
            if not source:
                continue
            revision = source["revision"]
            if pin:
                # A provenance entry never grants access to another registered source.
                if pin.get("source_id") != source["id"] or pin.get("path") != relative_path:
                    continue
                revision = pin.get("revision")
                if not isinstance(revision, str):
                    continue
            try:
                snapshot = memory.snapshot(source["id"],revision)
            except (ValueError, KeyError):
                # Never silently replace a missing historical revision with current text.
                continue
            raw = snapshot["content"]
            line = int(anchor[1:]) if re.fullmatch(r"L\d+",anchor) else 1
            offsets = cache.setdefault("line_offsets", {})
            key = source["id"], revision
            if key not in offsets:
                offsets[key] = [0] + [match.end() for match in re.finditer("\n", raw)]
            if not 1 <= line <= len(offsets[key]):
                continue
            offset = offsets[key][line-1]
            reference = dict(href=href,source_id=source["id"],revision=revision,offset=offset,
                             title=source["title"],scope=snapshot.get("meta", {}).get("scope", source["scope"]),quote="")
            if pin:
                reference.update(pinned=True, current_revision=source["revision"],
                                 matches_current_scan=source["present"] and source["revision"]==revision)
            references.append(reference)
    result = dict(id=identifier,title=next((line[2:] for line in content.splitlines() if line.startswith("# ")),identifier),
                  content=content,references=references,updated=path.stat().st_mtime)
    if provenance_status != "unbound":
        result["provenance_status"] = provenance_status
    return result


def register_topics(app, memory, require, *, root=ROOT):
    def learned_topics():
        from workbench.studio import source_current
        sources = {source["id"]: source for source in memory.sources()}
        topics = []
        for card in memory.cards():
            if card["status"] == "rejected" or card["stale"]:
                continue
            if not all(ref["source_id"] in sources and source_current(sources[ref["source_id"]]) for ref in card["citations"]):
                continue
            tag = "已确认" if card["status"] == "accepted" else "待复核"
            refs = [{**ref, "href": "原文-" + str(index + 1)} for index, ref in enumerate(card["citations"])]
            reference_text = "\n".join(f"- [{ref['title']}]({ref['href']})" for ref in refs)
            topics.append({"id": card["id"], "title": card["title"], "group": tag, "updated": 0,
                          "content": f"# {card['title']}\n\n{tag}\n\n{card['body']}\n\n## 原文\n{reference_text}", "references": refs})
        return topics

    @app.get("/studio/api/topics")
    def listing(request: Request):
        require(request)
        items = [{key: topic[key] for key in ("id", "title", "group", "updated")} for topic in learned_topics()]
        for key,path in topic_files(root).items():
            text = path.read_text(encoding="utf-8")
            title = next((line[2:] for line in text.splitlines() if line.startswith("# ")),key)
            items.append(dict(id=key,title=title,updated=path.stat().st_mtime,
                              group=path.parent.name if path.parent.name != "knowledge-base" else "navigation"))
        return {"items":items}

    @app.get("/studio/api/topics/{identifier}")
    def topic(request: Request, identifier: str):
        require(request)
        try:
            return read_topic(memory,identifier,root)
        except KeyError:
            result = next((topic for topic in learned_topics() if topic["id"] == identifier), None)
            if result is None:
                raise HTTPException(404,"专题不存在") from None
            return result
