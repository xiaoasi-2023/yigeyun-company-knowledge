"""Our local knowledge studio: authenticated views over versioned external memory.

The browser never receives a provider credential. Uploads are data; only the
fixed learning worker can parse them. Obsidian is an optional legacy export.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
from collections import Counter
from datetime import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time
import webbrowser

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from workbench.common import BRIDGE_URL, PROJECT_URL, ROOT, STATE, WEB_URL, local_config
from workbench.learning import INBOX, Memory, SCOPES, digest, encoded

DIST = STATE / "studio-dist"
COOKIE = "project_studio"
MAX_UPLOAD = 20 * 1024 * 1024
EXTENSIONS = {".md", ".txt", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}


def issue_ticket(memory):
    token = secrets.token_urlsafe(32)
    with memory.db() as db:
        # Several local launchers may open tabs; tickets are independent and single-use.
        db.execute("DELETE FROM settings WHERE key LIKE 'studio_ticket:%' AND CAST(value AS REAL)<?", (time.time(),))
        db.execute("INSERT INTO settings VALUES(?,?)", ("studio_ticket:" + digest(token), str(time.time() + 90)))
    return token


def consume_ticket(memory, ticket):
    if not isinstance(ticket, str) or not 20 <= len(ticket) <= 100:
        return False
    with memory.db() as db:
        db.execute("BEGIN IMMEDIATE")
        key = "studio_ticket:" + digest(ticket)
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        db.execute("DELETE FROM settings WHERE key=?", (key,))
        return bool(row and float(row[0]) >= time.time())


def session_token(config):
    payload = str(int(time.time()) + 12 * 3600) + "." + secrets.token_hex(16)
    signature = hmac.new(config["gateway_token"].encode(), payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + signature


def authenticated(request, config):
    proxy_token = request.headers.get("x-project-proxy", "")
    if proxy_token and config.get("gateway_token") and request.url.path.startswith("/studio/api/"):
        return hmac.compare_digest(proxy_token.encode(), config["gateway_token"].encode())
    token = request.cookies.get(COOKIE, "")
    try:
        expires, nonce, signature = token.split(".")
        payload = expires + "." + nonce
        expected = hmac.new(config["gateway_token"].encode(), payload.encode(), hashlib.sha256).hexdigest()
        return int(expires) >= time.time() and hmac.compare_digest(signature, expected)
    except (ValueError, TypeError):
        return False


def source_current(source, repo_baselines=None):
    """Local bytes only; a web-only source is verified as of the last scan."""
    if not source.get("present"):
        return False
    if source.get("library_version"):
        from workbench.document_library import source_is_current
        return source_is_current(source)
    if source.get("repository"):
        from workbench.foundation import Catalog, bounded, git_metadata
        key = source["repository"]
        try:
            if repo_baselines is not None:
                live = repo_baselines[key]
            else:
                catalog = Catalog()
                live = git_metadata(bounded(catalog.workspace, catalog.config["repositories"][key]["directory"]))
        except (OSError, ValueError, KeyError):
            return False
        if any(source.get("version", {}).get(k) != live.get(k) for k in ("branch", "head", "git_status_hash")):
            return False
    if source.get("local_attachment"):
        root = INBOX if source.get("inbox_root") == "studio" else ROOT / "obsidian-vault"
        relative = source["local_attachment"]
    elif source.get("path"):
        root, relative = ROOT.parent, source["path"]
    else:
        return True
    path = root / relative
    resolved = path.resolve()
    return (resolved.is_relative_to(root.resolve()) and not path.is_symlink() and resolved.is_file()
            and hashlib.sha256(resolved.read_bytes()).hexdigest() == source["source_sha256"])


def summary(memory):
    data = memory.summary()
    sources = {s["id"]: s for s in data["sources"]}
    from workbench.foundation import Catalog, git_metadata, bounded
    live, repos = {}, {s.get("repository") for s in sources.values() if s.get("repository")}
    if repos:
        catalog = Catalog()
        for key in repos:
            try:
                live[key] = git_metadata(bounded(catalog.workspace, catalog.config["repositories"][key]["directory"]))
            except (OSError, ValueError, KeyError):
                live[key] = {}
    for source in sources.values():
        source["needs_scan"] = not source_current(source, live)
        if source.get("repository"):
            baseline = source.get("version", {})
            source["needs_scan"] |= any(baseline.get(k) != live.get(source["repository"], {}).get(k)
                                         for k in ("branch", "head", "git_status_hash"))
    for card in data["cards"]:
        card["live_stale"] = any(
            c["source_id"] not in sources or sources[c["source_id"]]["needs_scan"]
            or sources[c["source_id"]]["revision"] != c["revision"] for c in card["citations"])
        card["stale"] = card["stale"] or card["live_stale"]
    cards = data["cards"]
    data["counts"].update(pending=sum(c["status"] == "pending" and not c["stale"] for c in cards),
                          accepted=sum(c["status"] == "accepted" and not c["stale"] for c in cards),
                          conflicts=sum(c["kind"] == "conflict" and c["status"] == "pending" and not c["stale"] for c in cards),
                          stale=sum(c["stale"] for c in cards))
    data["inbox"] = []
    data["foundation"] = {"read_only_sources": True, "legacy_knowledge_reused": False,
                          "repositories": live, "knowledge_home": str(ROOT / "knowledge-base"),
                          "notice": "已登记的代码来源按只读方式核对。"} if repos else None
    if INBOX.is_dir():
        indexed = {s.get("local_attachment"): s for s in sources.values() if s.get("inbox_root") == "studio"}
        for path in sorted(INBOX.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.is_file() and not path.is_symlink() and path.suffix.lower() in EXTENSIONS:
                saved = indexed.get(path.name)
                data["inbox"].append(dict(name=path.name, bytes=path.stat().st_size,
                    source_id=saved["id"] if saved else None,
                    state="changed" if saved and saved["needs_scan"] else "indexed" if saved else "waiting"))
    return data


def project_graph(memory):
    from workbench.foundation import DIRECTORY, read_json, source_graph
    data = summary(memory)
    catalog = DIRECTORY / "catalog.json"
    graph = source_graph(read_json(catalog)) if catalog.is_file() else {
        "schema_version": 1, "nodes": [], "edges": [], "snapshot_id": "company-documents",
        "imported_at": data["last_scan"] or "", "module_relations": 0,
        "provenance": "本机公司资料与原文引证", "repositories": {},
    }
    nodes = {n["id"]: n for n in graph["nodes"]}
    sources = {s["id"]: s for s in data["sources"]}
    for source in sources.values():
        if not source["present"]:
            continue
        key = "document:" + source["id"]
        if key not in nodes:
            nodes[key] = dict(id=key, kind="document", label=source["title"], module=source.get("module", "shared"), group="待核对",
                status="review", summary="追加资料；尚未登记业务模块关系。", path=source.get("path", ""), href="", scope=source["scope"])
        nodes[key].update(source_id=source["id"], learned=source["cursor"] >= source["size"],
                          coverage=round(source["cursor"] / max(1, source["size"]), 4), needs_scan=source["needs_scan"])
    for card in data["cards"]:
        key = "card:" + card["id"]
        primary = nodes.get("document:" + card["citations"][0]["source_id"], {})
        nodes[key] = dict(id=key, kind="card", label=card["title"], card_id=card["id"],
            module=primary.get("module", "unclassified"), group=primary.get("group", "待核对"),
            status="stale" if card["stale"] else card["status"], summary=card["body"], path="", href="",
            scope=card["citations"][0]["scope"])
        for citation in card["citations"]:
            target = "document:" + citation["source_id"]
            if target not in nodes:
                source = sources.get(citation["source_id"], {})
                nodes[target] = dict(id=target, kind="document", label=citation["title"],
                    module="unclassified", group="待核对", status="stale", summary="历史来源；以卡片引用版本回读。",
                    path=source.get("path", ""), href="", source_id=citation["source_id"])
            graph["edges"].append(dict(source=key, target=target, kind="citation", label="原文引证", status=nodes[key]["status"],
                evidence=[citation["revision"]], reason=citation["quote"]))
    graph["nodes"] = list(nodes.values())
    graph["counts"] = dict(Counter(n["kind"] for n in nodes.values()))
    graph["learning_scan"] = data["last_scan"]
    return graph


def save_upload(memory, payload):
    from workbench.import_project import SECRET
    name = payload.get("name", "")
    if not isinstance(name, str) or not 1 <= len(name) <= 180 or "/" in name or "\\" in name or ":" in name:
        raise ValueError("文件名不合法")
    suffix = Path(name).suffix.lower()
    if suffix not in EXTENSIONS:
        raise ValueError("支持 PDF、PNG、JPG、WEBP、UTF-8 TXT 和 Markdown")
    try:
        raw = base64.b64decode(payload.get("base64", ""), validate=True)
    except (ValueError, TypeError, binascii.Error):
        raise ValueError("文件内容不完整") from None
    if not 0 < len(raw) <= MAX_UPLOAD:
        raise ValueError("单份资料需在 1 字节至 20 MiB 之间")
    if suffix in {".md", ".txt"}:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError:
            raise ValueError("文字文件需要使用 UTF-8 编码") from None
        if not text.strip() or SECRET.search(text):
            raise ValueError("正文为空或含疑似凭证，请先在本机检查")
    elif suffix == ".pdf":
        if not raw.startswith(b"%PDF-"):
            raise ValueError("PDF 文件头不正确")
    else:
        import io
        from PIL import Image
        try:
            with Image.open(io.BytesIO(raw)) as image:
                if image.width * image.height > 24_000_000:
                    raise ValueError("图片超过 2400 万像素")
                image.verify()
        except (OSError, SyntaxError):
            raise ValueError("图片内容无效") from None
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).stem).strip(" .")[:90] or "资料"
    filename = secrets.token_hex(6) + "_" + safe + suffix
    INBOX.mkdir(parents=True, exist_ok=True)
    if INBOX.is_symlink():
        raise ValueError("收件箱路径不能是符号链接")
    with (INBOX / filename).open("xb") as stream:
        stream.write(raw)
    with memory.db() as db:
        memory.event(db, "inbox", {"title": name, "filename": filename, "bytes": len(raw)})
    return {"filename": filename, "bytes": len(raw), "state": "waiting", "scope": "discussion"}


def register(app, config, *, memory=None, graph_builder=project_graph, worker=None, dist=DIST, chat_store=None, chat_runner=None, upload_handler=None, sync_handler=None, review_handler=None, source_refresh=None):
    """Add one same-origin studio; model/parser endpoints retain service-only access."""
    from workbench.learning import learn
    if memory is None:
        class LazyMemory:
            value = None

            def __getattr__(self, name):
                if self.value is None:
                    self.value = Memory()
                return getattr(self.value, name)
        memory = LazyMemory()
    worker = worker or learn
    upload_handler = upload_handler or save_upload
    tasks = set()
    failures = []

    def require(request):
        if not authenticated(request, config):
            raise HTTPException(401, "请从本机启动入口打开知识工作台，或使用本地账号登录")

    async def body(request, limit=29 * 1024 * 1024):
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > limit:
                raise HTTPException(413, "资料超过请求大小限制")
        try:
            payload = json.loads(data)
            if not isinstance(payload, dict):
                raise ValueError()
            return payload
        except (ValueError, UnicodeError):
            raise HTTPException(400, "请求格式不正确") from None

    from workbench.chat import register_chat
    from workbench.topics import register_topics
    register_chat(app, memory, require, body, store=chat_store, runner=chat_runner)
    register_topics(app, memory, require)

    @app.get("/studio/api/session")
    async def session(request: Request):
        return {"authenticated": authenticated(request, config)}

    @app.post("/studio/api/session")
    async def login(request: Request):
        payload = await body(request, 4096)
        valid = consume_ticket(memory, payload.get("ticket"))
        if not valid:
            # Exact local account only; never accept an arbitrary upstream tenant.
            recent = time.monotonic()
            failures[:] = [t for t in failures if recent - t < 60]
            if len(failures) >= 6:
                raise HTTPException(429, "尝试过于频繁，请稍后重试")
            email, password = payload.get("email", ""), payload.get("password", "")
            valid = (isinstance(email, str) and isinstance(password, str)
                     and hmac.compare_digest(email.encode(), config.get("email", "").encode())
                     and hmac.compare_digest(password.encode(), config.get("password", "").encode())
                     and bool(config.get("password")))
            if not valid:
                failures.append(recent)
                raise HTTPException(401, "启动凭证已失效，请重新双击打开知识大脑.cmd，或核对本地账号")
        response = JSONResponse({"authenticated": True})
        response.set_cookie(COOKIE, session_token(config), max_age=12 * 3600, httponly=True, samesite="strict", path="/studio")
        return response

    @app.post("/studio/api/logout")
    async def logout(request: Request):
        require(request)
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(COOKIE, path="/studio")
        return response

    def schedule_settings():
        with memory.db() as db:
            row = db.execute("SELECT value FROM settings WHERE key='desktop_schedule'").fetchone()
        return json.loads(row[0]) if row else {"enabled": False, "time": "09:00", "last_started": ""}

    @app.get("/studio/api/state")
    def state(request: Request):
        require(request)
        result = summary(memory)
        if source_refresh:
            result["schedule"] = schedule_settings()
        return result

    @app.post("/studio/api/native-sync")
    async def native_sync(request: Request):
        require(request)
        from workbench.native_sync import sync
        try:
            if sync_handler:
                return await asyncio.to_thread(sync_handler, memory)
            return await asyncio.to_thread(sync)
        except (RuntimeError, OSError, ValueError, KeyError):
            raise HTTPException(409, "资料库同步未完成；已保存部分会保留，请核对本地同步记录后重试") from None

    @app.get("/studio/api/graph")
    def graph(request: Request):
        require(request)
        try:
            return graph_builder(memory)
        except (ValueError, OSError, KeyError):
            raise HTTPException(409, "资料导航需要同步，请先执行一次扫描，再刷新图谱") from None

    @app.get("/studio/api/sources/{identifier}")
    def source(request: Request, identifier: str, revision: str = "", offset: int = 0):
        require(request)
        source = next((s for s in memory.sources() if s["id"] == identifier), None)
        if not source or offset < 0:
            raise HTTPException(404, "没有找到这份来源")
        try:
            snap = memory.snapshot(identifier, revision or source["revision"])
        except ValueError:
            raise HTTPException(404, "没有找到指定来源版本") from None
        text = snap["content"]
        end = min(len(text), offset + 16000)
        return dict(source={**source, **snap["meta"]}, revision=snap["revision"], text=text[offset:end], offset=offset,
                    next_offset=end if end < len(text) else None, total=len(text),
                    historical=snap["revision"] != source["revision"], needs_scan=not source_current(source),
                    original_url=f"/studio/api/sources/{identifier}/original" if (source.get("local_attachment") or source.get("library_version")) and snap["revision"] == source["revision"] else "")

    @app.get("/studio/api/sources/{identifier}/original")
    def original(request: Request, identifier: str):
        require(request)
        source = next((s for s in memory.sources() if s["id"] == identifier), None)
        if source and source.get("library_version") and source_current(source):
            from urllib.parse import quote
            from workbench.document_library import source_original
            raw, name, mime = source_original(source)
            return Response(raw, media_type=mime, headers={"Content-Disposition": "inline; filename*=UTF-8''" + quote(name), "Cache-Control": "no-store"})
        if not source or not source.get("local_attachment") or not source_current(source):
            raise HTTPException(409, "原件已变化或尚未登记，请先同步；历史引文请查看保存的文字快照")
        root = INBOX if source.get("inbox_root") == "studio" else ROOT / "obsidian-vault"
        path = (root / source["local_attachment"]).resolve()
        if not path.is_relative_to(root.resolve()) or path.suffix.lower() not in EXTENSIONS:
            raise HTTPException(404, "没有找到原件")
        return FileResponse(path, filename=path.name, content_disposition_type="inline")

    @app.post("/studio/api/cards/{identifier}/review")
    async def review(request: Request, identifier: str):
        require(request)
        payload = await body(request, 4096)
        if source_refresh:
            await asyncio.to_thread(source_refresh, memory)
        card = next((c for c in summary(memory)["cards"] if c["id"] == identifier), None)
        if not card:
            raise HTTPException(404, "没有找到这张知识卡片")
        if card["stale"] and payload.get("decision") == "accepted":
            raise HTTPException(409, "依据已经变化，请先同步并重新学习")
        try:
            memory.review(identifier, payload.get("decision"))
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        if review_handler:
            try:
                await asyncio.to_thread(review_handler, memory)
            except (RuntimeError, ValueError, OSError):
                raise HTTPException(409, "复核已保存，Wiki 同步待处理，请稍后重新同步") from None
        return {"ok": True}

    async def background(identifier, units):
        try:
            await asyncio.to_thread(worker, memory, identifier, max_units=units)
        except Exception:
            # Worker persisted a bounded error and retained its last valid cursor.
            pass

    def launch_run(kind, units):
        if source_refresh and kind == "learn":
            from model_api import model_available
            if not model_available():
                raise ValueError("请先配置公司模型，再启动学习。资料同步和原文查证可以直接使用。")
        identifier = memory.start(kind)
        task = asyncio.create_task(background(identifier, units))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return identifier

    if source_refresh:
        @app.post("/studio/api/schedule")
        async def update_schedule(request: Request):
            require(request)
            payload = await body(request, 4096)
            if type(payload.get("enabled")) is not bool or not isinstance(payload.get("time"), str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", payload["time"]):
                raise HTTPException(400, "自动学习设置不正确")
            settings = {**schedule_settings(), "enabled": payload["enabled"], "time": payload["time"]}
            with memory.db() as db:
                db.execute("INSERT OR REPLACE INTO settings VALUES('desktop_schedule',?)", (encoded(settings),))
            return settings

        async def daily_learning():
            while True:
                try:
                    settings = schedule_settings()
                    local_now = datetime.now()
                    today = local_now.date().isoformat()
                    if settings["enabled"] and settings["last_started"] != today and local_now.strftime("%H:%M") >= settings["time"]:
                        try:
                            launch_run("learn", 2)
                        except ValueError:
                            pass  # A user's ongoing run takes precedence.
                        else:
                            with memory.db() as db:
                                db.execute("INSERT OR REPLACE INTO settings VALUES('desktop_schedule',?)", (encoded({**settings, "last_started": today}),))
                except (OSError, ValueError):
                    pass
                await asyncio.sleep(30)

        @app.on_event("startup")
        async def start_daily_learning():
            with memory.db() as db:
                db.execute("UPDATE runs SET status='interrupted' WHERE status IN ('queued','running')")
            task = asyncio.create_task(daily_learning())
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    @app.post("/studio/api/runs")
    async def run(request: Request):
        require(request)
        payload = await body(request, 4096)
        kind, units = payload.get("kind"), payload.get("max_units", 2)
        if kind not in {"scan", "learn"} or type(units) is not int or not 1 <= units <= 5:
            raise HTTPException(400, "任务类型或片段预算不正确")
        try:
            identifier = launch_run(kind, units)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        return JSONResponse({"id": identifier, "status": "queued"}, status_code=202)

    @app.post("/studio/api/inbox")
    async def upload(request: Request):
        require(request)
        try:
            return await asyncio.to_thread(upload_handler, memory, await body(request))
        except (ValueError, UnicodeError) as error:
            raise HTTPException(400, str(error)) from None

    @app.get("/studio/")
    def index():
        return RedirectResponse(PROJECT_URL, status_code=307, headers={"Cache-Control": "no-store"})

    app.mount("/studio/assets", StaticFiles(directory=str(dist / "assets"), check_dir=False), name="studio-assets")


def open_studio(*, open_browser=True):
    import importlib.util
    # workbench.py and package share a name; load the existing launcher explicitly.
    spec = importlib.util.spec_from_file_location("knowledge_launcher", ROOT / "workbench.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    launcher.start()
    url = PROJECT_URL
    if open_browser:
        webbrowser.open(url)
    return url


def check():
    """Read the live portal and every saved citation; never invoke a model."""
    import httpx
    from workbench.common import save_json
    memory, issues, verified = Memory(), [], 0
    with httpx.Client(base_url=BRIDGE_URL, timeout=60, trust_env=False, follow_redirects=False) as client:
        if client.get("/studio/api/state").status_code != 401:
            issues.append("Anonymous state access was not refused")
        response = client.post("/studio/api/session", headers={"X-Studio-Client": "1"}, json={"ticket": issue_ticket(memory)})
        response.raise_for_status()
        state = client.get("/studio/api/state")
        graph = client.get("/studio/api/graph")
        state.raise_for_status()
        graph.raise_for_status()
        data, network = state.json(), graph.json()
        ids = {n["id"] for n in network["nodes"]}
        if len(ids) != len(network["nodes"]) or any(e["source"] not in ids or e["target"] not in ids for e in network["edges"]):
            issues.append("Graph contains duplicate nodes or unresolved links")
        for card in data["cards"]:
            for citation in card["citations"]:
                response = client.get("/studio/api/sources/" + citation["source_id"], params={"revision": citation["revision"], "offset": citation["offset"]})
                response.raise_for_status()
                if not response.json()["text"].startswith(citation["quote"]):
                    issues.append("A saved citation differs from its source revision")
                verified += 1
    result = {"status": "passed" if not issues else "failed", "nodes": len(ids), "edges": len(network["edges"]),
              "verified_citations": verified, "counts": data["counts"], "issues": issues,
              "notice": "本机接口、图谱与原文引证回读；业务判断与全量学习仍需继续复核。"}
    save_json(STATE / "studio-verification.json", result)
    return result


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["open", "status", "check"])
    args = parser.parse_args()
    if args.command == "open":
        open_studio()
        result = {"status": "opened", "url": BRIDGE_URL + "/studio/"}
    elif args.command == "check":
        result = check()
    else:
        result = summary(Memory())["counts"]
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
