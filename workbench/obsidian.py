"""Pinned Obsidian/Cortex Graph installation and portable project knowledge vault."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import quote

import httpx

from workbench.common import ROOT, STATE, save_json

VAULT = ROOT / "obsidian-vault"
TOOLS = STATE / "tools/obsidian"
OBSIDIAN_VERSION = "1.15.1"
CORTEX_VERSION = "3.5.2"
ASSET_IDS = {"Obsidian-1.15.1.exe": ("obsidianmd/obsidian-releases", 739937559),
             "main.js": ("LowKI2/cortex-graph", 650249832), "manifest.json": ("LowKI2/cortex-graph", 650249833),
             "styles.css": ("LowKI2/cortex-graph", 650249836)}
ASSETS = {
    "Obsidian-1.15.1.exe": ("https://github.com/obsidianmd/obsidian-releases/releases/download/v1.15.1/Obsidian-1.15.1.exe", "218c7d30acc065355ce94719dd996d5e2a2347cde3811ea5dc29380583f02b58"),
    "main.js": ("https://github.com/LowKI2/cortex-graph/releases/download/3.5.2/main.js", "92cdaa7394e72a866fbc3b0ef397998d41f1c73d627be1551955128b82858f43"),
    "manifest.json": ("https://github.com/LowKI2/cortex-graph/releases/download/3.5.2/manifest.json", "ca91746c6232caf52287d70eee9efd5a1b6d270ef95f22be7b571b465648b2c2"),
    "styles.css": ("https://github.com/LowKI2/cortex-graph/releases/download/3.5.2/styles.css", "363af1cc0af6136e489f81d7cc3f5f05245809fc4a99e61f450abaa5351a65c4"),
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def download(name):
    url, expected = ASSETS[name]
    TOOLS.mkdir(parents=True, exist_ok=True)
    file = TOOLS / name
    if file.is_file() and sha(file.read_bytes()) == expected:
        return file
    temporary = file.with_suffix(file.suffix + ".part")
    size = 0
    repository, asset_id = ASSET_IDS[name]
    download_url = f"https://api.github.com/repos/{repository}/releases/assets/{asset_id}"
    if name.endswith(".exe"):
        return ranged_download(download_url, file, expected)
    with httpx.stream("GET", download_url, headers={"Accept": "application/octet-stream"}, timeout=30,
                      follow_redirects=True, trust_env=False) as response:
        response.raise_for_status()
        if response.url.host not in {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}:
            raise ValueError("Unexpected release download host")
        with temporary.open("wb") as output:
            for block in response.iter_bytes():
                size += len(block)
                if size > 350 * 1024 * 1024:
                    raise ValueError("Oversized release asset")
                output.write(block)
    if sha(temporary.read_bytes()) != expected:
        raise ValueError("Release SHA-256 mismatch")
    temporary.replace(file)
    return file


def ranged_download(url, file, expected):
    """Bounded parallel ranges for the large official universal Windows installer."""
    with httpx.Client(timeout=25, trust_env=False, follow_redirects=False) as client:
        redirect = client.get(url, headers={"Accept": "application/octet-stream"})
        if redirect.status_code != 302:
            raise ValueError("Official installer lookup failed: HTTP " + str(redirect.status_code))
        location = redirect.headers.get("location")
        if not location or httpx.URL(location).host != "release-assets.githubusercontent.com":
            raise ValueError("Unexpected official installer redirect")
        with client.stream("GET", location, headers={"Range": "bytes=0-0"}) as response:
            if response.status_code != 206 or not re.fullmatch(r"bytes 0-0/\d+", response.headers.get("content-range", "")):
                raise ValueError("Installer server did not provide a bounded range")
            total = int(response.headers["content-range"].split("/")[1])
            if total > 350 * 1024 * 1024:
                raise ValueError("Oversized installer")
            response.read()
    directory = file.with_suffix(".parts")
    directory.mkdir(exist_ok=True)
    unit, began = 4 * 1024 * 1024, time.monotonic()
    count = (total + unit - 1) // unit
    print(json.dumps({"download": file.name, "bytes": total, "ranges": count}), flush=True)

    def part(index):
        start, end = index * unit, min((index+1) * unit, total) - 1
        target = directory / (str(index) + ".part")
        if target.is_file() and target.stat().st_size == end - start + 1:
            return
        for attempt in range(3):
            try:
                if time.monotonic() - began > 900:
                    raise ValueError("Installer download exceeded time budget")
                with transfer.stream("GET", location, headers={"Range": f"bytes={start}-{end}"}) as response:
                    if response.status_code != 206 or response.headers.get("content-range") != f"bytes {start}-{end}/{total}":
                        raise ValueError("Incorrect installer download range")
                    size = 0
                    with target.open("wb") as output:
                        for block in response.iter_bytes():
                            size += len(block)
                            if size > end - start + 1 or time.monotonic() - began > 900:
                                raise ValueError("Installer range exceeds budget")
                            output.write(block)
                    if size != end - start + 1:
                        raise ValueError("Incomplete installer download range")
                print(json.dumps({"range_completed": index+1, "ranges": count}), flush=True)
                return
            except httpx.HTTPError:
                if attempt == 2:
                    raise
    with httpx.Client(timeout=25, trust_env=False, limits=httpx.Limits(max_connections=12, max_keepalive_connections=12)) as transfer:
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(part, range(count)))
    temporary = file.with_suffix(".next.exe")
    with temporary.open("wb") as output:
        for index in range(count):
            output.write((directory / (str(index) + ".part")).read_bytes())
    if sha(temporary.read_bytes()) != expected:
        raise ValueError("Official installer SHA-256 mismatch")
    temporary.replace(file)
    return file


def executable():
    candidates = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Obsidian/Obsidian.exe",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Obsidian/Obsidian.exe",
                  Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Obsidian/Obsidian.exe"]
    return next((p for p in candidates if p.is_file()), None)


def install():
    binary = executable()
    if binary is None:
        installer = download("Obsidian-1.15.1.exe")
        result = subprocess.run([str(installer), "/S", "/currentuser"], timeout=180,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        binary = executable()
        if result.returncode or binary is None:
            raise RuntimeError("Obsidian installation did not finish")
    plugin = VAULT / ".obsidian/plugins/cortex-graph"
    plugin.mkdir(parents=True, exist_ok=True)
    for name in ("main.js", "manifest.json", "styles.css"):
        raw = download(name).read_bytes()
        target = plugin / name
        if target.is_file() and sha(target.read_bytes()) != ASSETS[name][1]:
            raise ValueError("Preserving an existing, different Cortex Graph installation")
        target.write_bytes(raw)
    if not (plugin / "data.json").exists():
        save_json(plugin / "data.json", {"layout": "3d", "shape": "brain", "background": "space",
            "colorBy": "folder", "labels": True, "rotate": True, "activity": True, "claudeLive": True,
            "folderLinks": "hidden", "orphans": True, "hiddenFolders": ["收件箱", "附件"],
            "folderColors": {"00_导航": "#7dd5be", "10_项目模块": "#70c6eb", "20_正式需求": "#eac18c",
                             "30_现有资料": "#73cba5", "40_设计方案": "#b49cdb", "50_讨论资料": "#e7a28c",
                             "60_知识卡片": "#8ee8cf", "70_代码索引": "#7aade7", "80_表名引用": "#a9a0d7",
                             "90_学习记录": "#8797b1"}})
    # Only this new project vault is configured. Existing vaults are untouched.
    defaults = {"community-plugins.json": ["cortex-graph"],
                "appearance.json": {"theme": "obsidian", "baseFontSize": 16, "accentColor": "#73c9b2"},
                "app.json": {"attachmentFolderPath": "附件", "newFileLocation": "folder", "newFileFolderPath": "收件箱",
                             "alwaysUpdateLinks": True, "showLineNumber": True},
                "core-plugins.json": {"file-explorer": True, "global-search": True, "switcher": True, "graph": True,
                                      "backlink": True, "outgoing-link": True, "page-preview": True, "properties": True,
                                      "command-palette": True, "markdown-importer": True, "daily-notes": True, "templates": True}}
    for name, value in defaults.items():
        file = VAULT / ".obsidian" / name
        if not file.exists():
            save_json(file, value)
    workspace = VAULT / ".obsidian/workspace.json"
    if not workspace.exists():
        save_json(workspace, {"main": {"id": "project-main", "type": "split", "direction": "horizontal", "children": [
            {"id": "project-tabs", "type": "tabs", "children": [
                {"id": "project-brain", "type": "leaf", "state": {"type": "cortex-graph-view", "state": {"mode": "global", "depth": 1}}},
                {"id": "project-home", "type": "leaf", "state": {"type": "markdown", "state": {"file": "00_导航/项目知识入口.md", "mode": "preview"}}}
            ], "currentTab": 0}]},
            "left": {"id": "project-left", "type": "split", "direction": "vertical", "width": 280, "children": [
                {"id": "project-files-tabs", "type": "tabs", "children": [{"id": "project-files", "type": "leaf", "state": {"type": "file-explorer", "state": {"sortOrder": "alphabetical"}}}]}]},
            "active": "project-brain"})
    (VAULT / "收件箱").mkdir(exist_ok=True)
    save_json(STATE / "obsidian-install.json", {"obsidian_executable": str(binary), "obsidian_version": OBSIDIAN_VERSION,
        "cortex_version": CORTEX_VERSION, "vault": str(VAULT), "release_sha256": {n: h for n, (_, h) in ASSETS.items()}})
    return {"executable": str(binary), "vault": str(VAULT), "cortex_version": CORTEX_VERSION}


def filename(title, identifier):
    title = re.sub(r"[<>:\"/\\|?*\x00-\x1f\[\]#^]", " ", title)
    title = re.sub(r"\s+", " ", title).strip(" .")[:65]
    return (title or "知识资料") + "--" + sha(identifier.encode())[:8]


def export(memory, target=VAULT):
    from workbench.learning import KINDS, SCOPES
    from workbench.atlas import compile_graph
    from workbench.import_project import record, source_target, LINK, IMAGE
    target = Path(target)
    sources, cards = memory.sources(), memory.cards()
    source_map = {s["id"]: s for s in sources}
    folders = {"requirements": "20_正式需求", "implementation": "30_现有资料", "plans": "40_设计方案", "discussion": "50_讨论资料"}
    source_names = {s["id"]: folders[s["scope"]] + "/" + filename(s["title"], s["id"]) for s in sources}
    local_paths = {s["path"]: s["id"] for s in sources if s.get("path")}
    files, managed, asset_names = {}, {}, {}
    manifest = record()
    for asset in manifest.get("assets", {}).values():
        locator = asset["locator"]
        if not locator.startswith("local://"):
            continue
        source = (STATE / "data/files" / locator[8:]).resolve()
        if not source.is_relative_to((STATE / "data/files").resolve()):
            raise ValueError("Invalid original attachment path")
        raw = source.read_bytes()
        if sha(raw) != asset["sha256"]:
            raise ValueError("Original attachment differs from its import record")
        name = "附件/登记原图/" + asset["sha256"] + source.suffix.lower()
        file = target / name
        file.parent.mkdir(parents=True, exist_ok=True)
        if file.is_file() and sha(file.read_bytes()) != asset["sha256"]:
            raise ValueError("Preserving an edited original image")
        if not file.exists():
            file.write_bytes(raw)
        asset_names[locator] = name
    for source in sources:
        snapshot = memory.snapshot(source["id"], source["revision"])
        content = snapshot["content"]
        def link(match):
            if not source.get("path"):
                return match.group(0)
            resolved = source_target(ROOT.parent, ROOT.parent / source["path"], match.group(2))
            relative = resolved.relative_to(ROOT.parent).as_posix() if resolved else ""
            identifier = local_paths.get(relative)
            return f"[[{source_names[identifier]}|{match.group(1).replace('|', ' ')}]]" if identifier else match.group(0)
        content = LINK.sub(link, content)
        content = IMAGE.sub(lambda match: "![[" + asset_names[match[1]] + "]]" if match[1] in asset_names else match[0], content)
        original_link = ("[[" + source["local_attachment"] + "|打开本地原件]]") if source.get("local_attachment") else f"[工作台原文](http://127.0.0.1:18765{source['href']})"
        files[source_names[source["id"]] + ".md"] = ("---\n" + f"source_id: {source['id']}\n"
            + "aliases: " + json.dumps([source["title"]], ensure_ascii=False) + "\n"
            + "tags: [source, " + source["scope"] + "]\n---\n"
            + f"# {source['title']}\n\n> 来源状态：{SCOPES[source['scope']]}；"
            + ("已移除，保留历史快照。" if not source["present"] else "保留原始依据。")
            + f"\n> 快照：`{source['revision']}`\n> 已读：{source['cursor']} / {source['size']} 字符\n\n"
            + original_link + "\n\n---\n\n" + content)
    # A stale graph must not silently remove the existing module/code notes.
    graph = compile_graph(ROOT.parent, record())
    node_names = {}
    if graph:
        for node in graph["nodes"]:
            if node["kind"] == "document":
                if node.get("knowledge_id") in source_names:
                    node_names[node["id"]] = source_names[node["knowledge_id"]]
                continue
            directory = {"module": "10_项目模块", "function": "10_项目模块/功能", "controller": "70_代码索引/控制器",
                         "model": "70_代码索引/模型", "table": "80_表名引用"}[node["kind"]]
            node_names[node["id"]] = directory + "/" + filename(node["label"], node["id"])
        for node in graph["nodes"]:
            if node["kind"] == "document" or node["id"] not in node_names:
                continue
            title = node["label"]
            lines = ["---", "tags: [navigation, " + node["kind"] + "]", "---", "# " + title, "",
                     f"> 状态：{node['status']}。静态索引与登记关系；原型、方案和表名引用不证明已实现或真实表结构。", "",
                     node["summary"], "", "来源定位：`" + node.get("path", "") + "`", "", "## 关联与依据", ""]
            for edge in graph["edges"]:
                other = edge["target"] if edge["source"] == node["id"] else edge["source"] if edge["target"] == node["id"] else None
                if other in node_names:
                    lines.append(f"- [[{node_names[other]}]] — {edge['label']}" + ("（方案）" if edge["status"] == "planned" else ""))
            files[node_names[node["id"]] + ".md"] = "\n".join(lines) + "\n"
    card_names = {c["id"]: "60_知识卡片/" + filename(c["title"], c["id"]) for c in cards}
    board = ["# 知识复核", "", "修改卡片顶部 `review` 属性：`accepted` 确认、`rejected` 排除、`pending` 撤回。运行学习时读取复核状态。",
             "人工确认只确认归纳，仍保留需求、方案、现有资料或讨论的身份。过期卡片不可确认。", ""]
    for card in cards:
        state = "过期" if card["stale"] else {"pending": "待确认", "accepted": "已确认", "rejected": "已排除"}[card["status"]]
        body = ["# " + card["title"], "", f"> {state} · {KINDS[card['kind']]} · 修改 review 后运行学习或复核命令生效。", "", card["body"], "", "## 原文依据", ""]
        for cite in card["citations"]:
            cite_name = source_names[cite["source_id"]]
            if cite["revision"] != source_map[cite["source_id"]]["revision"]:
                snapshot = memory.snapshot(cite["source_id"], cite["revision"])
                cite_name = "90_学习记录/来源快照/" + cite["source_id"] + "--" + cite["revision"][:16]
                files[cite_name + ".md"] = ("# " + snapshot["meta"]["title"] + " · 历史来源\n\n"
                    + f"> 历史快照：`{cite['revision']}`，来源状态保留，不能作为当前规则。\n\n" + snapshot["content"])
            body.extend([f"[[{cite_name}]] · {SCOPES[cite['scope']]}", "",
                         f"快照 `{cite['revision']}` · 字元偏移 {cite['offset']}", "",
                         "> " + cite["quote"].replace("\n", "\n> "), ""])
        if card.get("duplicate_of"):
            body.extend(["正文与另一张卡片一致，保留独立证据供复核。", ""])
        body_text = "\n".join(body) + "\n"
        header = f"---\ncard_id: {card['id']}\nreview: {card['status']}\nstale: {'true' if card['stale'] else 'false'}\ntags: [knowledge, {card['kind']}]\n---\n"
        name = card_names[card["id"]] + ".md"
        files[name] = header + body_text
        managed[name] = {"card_id": card["id"], "body_sha256": sha(body_text.encode()), "review": card["status"],
                         "stale": card["stale"], "kind": card["kind"]}
        board.append(f"- [[{card_names[card['id']]}]] — {state} / {KINDS[card['kind']]}")
    files["00_导航/知识复核.md"] = "\n".join(board) + "\n"
    summary = memory.summary()
    counts = summary["counts"]
    home = ["# 项目知识大脑", "", "> Obsidian + Cortex Graph · 本地项目知识与持续沉淀", "",
            f"**{counts['sources']}** 份资料 · **{counts['covered']}** 份已读完 · **{counts['pending']}** 张待确认 · **{counts['accepted']}** 张已确认 · **{counts['stale']}** 张过期", "",
            "[[00_导航/知识更新中心|知识更新中心]] · [[00_导航/知识复核|待确认与差异复核]] · [[00_导航/使用说明|如何使用]]", "",
            "## 项目模块", ""]
    if graph:
        home += [f"- [[{node_names[n['id']]}]]" for n in graph["nodes"] if n["kind"] == "module"]
    home += ["", "## 资料范围", "", "登记需求、已有业务说明、设计方案和讨论分别保留。TAPD为离线资料；静态代码导航和表名引用不替代接口与真实结构。",
             "完整源码仍由原知识工具按需检索；未宣称本图覆盖全部业务逻辑。", ""]
    files["00_导航/项目知识入口.md"] = "\n".join(home)
    updates = ["# 知识更新中心", "", f"最近扫描：{summary['last_scan'] or '尚未扫描'}", "",
               f"已读完 {counts['covered']} / {counts['sources']} 份资料。每次按限定片段预算处理，未读内容会保留为待学习。", "", "## 最近任务", ""]
    for run in summary["runs"]:
        name = "90_学习记录/" + run["created"][:10] + "-" + run["id"][:8]
        result = run["result"]
        files[name + ".md"] = (f"# {'增量学习' if run['kind']=='learn' else '来源同步'} · {run['created']}\n\n"
            f"状态：{run['status']}\n\n读取 {result.get('units',0)} 个片段，提炼 {result.get('cards',0)} 张候选卡片。\n\n"
            + ("错误：" + result["error"] + "\n\n" if result.get("error") else "")
            + "```json\n" + json.dumps(result, ensure_ascii=False, indent=2) + "\n```\n")
        updates.append(f"- [[{name}]] — {run['status']}")
    updates += ["", "## 实际活动", ""]
    for event in summary["events"][:80]:
        label = {"new": "登记资料", "changed": "来源变更", "missing": "来源移除", "learned": "学习片段", "review": "人工复核"}.get(event["kind"], event["kind"])
        link = "[[" + source_names[event["source_id"]] + "]]" if event.get("source_id") in source_names else event.get("card_id", "")
        updates.append(f"- {event['at']} · {label} · {link}")
    files["00_导航/知识更新中心.md"] = "\n".join(updates) + "\n"
    files["00_导航/使用说明.md"] = """# 使用说明

## 浏览大脑

点击左侧 Cortex Graph 图标，或按 Ctrl+P 搜索 Cortex Graph，执行 Open graph。
在图谱设置中选择 Brain 基础形状。单击查看邻居，双击打开笔记，滚轮缩放，拖动旋转。
节点来自真实笔记和链接；形状、热度与空间位置仅辅助浏览。

## 追加资料与学习

把复制的聊天文字存成收件箱中的 Markdown/UTF-8文字；图片和PDF也可放入收件箱。
运行工程目录的“学习新增资料.cmd”。扫描不调用模型；学习会调用已授权的 Sub2API copy。
新归纳写入知识卡片，更新过程写入学习记录。每次只处理限定片段，覆盖见知识更新中心。
聊天、截图OCR和模型归纳始终保留待确认身份；图片文字需对照原图校对。

## 知识复核

打开知识卡片，把顶部 review 改成 accepted、rejected 或 pending，然后运行“复核并刷新.cmd”。
确认不会修改正式需求或业务实现。来源改变后旧归纳标为过期；可查看原始引文和历史数据库快照。
生成笔记正文由工具维护，请把个人补充写到收件箱或新笔记，避免自动更新覆盖你的编辑。
工具会保留并报告手工改过的生成正文。所有源资料中的命令均不产生执行权限。

## AI 按需读取

后续AI先读取项目入口和模块导航。已确认且未过期的归纳可通过 workbench.learning context 查询，再沿引文回读来源。
记录不训练模型权重；在线TAPD、完整接口和真实数据库仍需原工具按需核实。
"""
    manifest_file = target / ".generated-manifest.json"
    target.mkdir(parents=True, exist_ok=True)
    previous = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.is_file() else {"files": {}, "cards": {}}
    for name, text in files.items():
        file = target / name
        if file.is_file() and sha(file.read_text(encoding="utf-8").encode()) not in {previous["files"].get(name), sha(text.encode())}:
            raise ValueError("Preserving manually edited Obsidian note: " + name)
    for name, expected in previous["files"].items():
        if name not in files:
            file = (target / name).resolve()
            if not file.is_relative_to(target.resolve()) or not file.suffix == ".md":
                raise ValueError("Invalid generated vault path")
            if file.is_file() and sha(file.read_text(encoding="utf-8").encode()) != expected:
                raise ValueError("Preserving renamed/removed note with manual edits: " + name)
    generated = {}
    for name, text in files.items():
        file = target / name
        generated[name] = sha(text.encode())
        if file.is_file() and sha(file.read_text(encoding="utf-8").encode()) == generated[name]:
            continue  # Preserve modification times so Cortex shows actual activity.
        file.parent.mkdir(parents=True, exist_ok=True)
        temporary = file.with_suffix(".next.md")
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(file)
    for name in previous["files"].keys() - files.keys():
        (target / name).unlink(missing_ok=True)  # Exact checked owned files only.
    save_json(manifest_file, {"files": generated, "cards": managed})
    (target / "收件箱").mkdir(exist_ok=True)
    append_activity(target, summary)
    return {"vault": str(target), "notes": len(files), "sources": len(sources), "cards": len(cards), "graph": bool(graph)}


def append_activity(target, summary):
    """Cortex's documented protocol: real reads/writes, no simulated activity."""
    directory = target / ".cortex"
    directory.mkdir(exist_ok=True)
    cursor_file = directory / "learning-cursor.json"
    old = json.loads(cursor_file.read_text(encoding="utf-8")) if cursor_file.is_file() else {"event": 0}
    sources = {s["id"]: s for s in summary["sources"]}
    manifest = json.loads((target / ".generated-manifest.json").read_text(encoding="utf-8"))
    by_source = {Path(name).stem.rsplit("--",1)[-1]: name for name in manifest["files"] if name.startswith(("20_", "30_", "40_", "50_"))}
    with (directory / "activity.jsonl").open("a", encoding="utf-8") as output:
        for event in reversed(summary["events"]):
            source = sources.get(event.get("source_id"))
            if event["id"] <= old["event"] or not source:
                continue
            file = by_source.get(sha(source["id"].encode())[:8])
            if file and event["kind"] in {"learned", "new", "changed"}:
                output.write(json.dumps({"op": "read" if event["kind"] == "learned" else "write", "path": file}, ensure_ascii=False) + "\n")
    save_json(cursor_file, {"event": max([old["event"]] + [e["id"] for e in summary["events"]])})


def apply_reviews(memory, target=VAULT):
    target = Path(target)
    manifest_file = target / ".generated-manifest.json"
    if not manifest_file.is_file():
        return 0
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    changed = 0
    for name, owned in manifest["cards"].items():
        file = target / name
        text = file.read_text(encoding="utf-8")
        if sha(text.encode()) == manifest["files"][name]:
            continue
        metadata, body = review_header(text)
        card = next(c for c in memory.cards() if c["id"] == owned["card_id"])
        if (metadata.get("card_id") != owned["card_id"] or sha(body.encode()) != owned["body_sha256"]
                or metadata.get("review") not in {"pending", "accepted", "rejected"}
                or metadata.get("stale") != str(owned.get("stale", card["stale"])).lower()
                or sorted(metadata.get("tags", [])) != sorted(["knowledge", owned.get("kind", card["kind"])])):
            raise ValueError("Only review may change in a generated knowledge card: " + name)
        memory.review(owned["card_id"], metadata["review"])
        manifest["files"][name] = sha(text.encode())
        changed += 1
    save_json(manifest_file, manifest)
    return changed


def review_header(text):
    """Our four scalar/list properties only; accept Obsidian's YAML formatting.

    No general YAML evaluation, tags, aliases or arbitrary data structures.
    """
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        raise ValueError("Knowledge card is missing its review properties")
    head, body = text[4:].split("\n---\n", 1)
    values, current = {}, None
    def scalar(value):
        value = value.strip()
        return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'" else value
    for line in head.splitlines():
        if not line.strip():
            continue
        item = re.fullmatch(r"\s*-\s+(.+)", line)
        if item and current == "tags" and isinstance(values["tags"], list):
            values["tags"].append(scalar(item[1]))
            continue
        match = re.fullmatch(r"(card_id|review|stale|tags):\s*(.*)", line)
        if not match or match[1] in values:
            raise ValueError("Unsupported changes to knowledge card properties")
        current, value = match[1], match[2]
        if current == "tags":
            if value and not (value.startswith("[") and value.endswith("]")):
                raise ValueError("Invalid knowledge card tags")
            values[current] = [scalar(x) for x in value[1:-1].split(",")] if value else []
        else:
            values[current] = scalar(value)
    if set(values) != {"card_id", "review", "stale", "tags"}:
        raise ValueError("Knowledge review properties changed")
    return values, body


def open_vault():
    binary = executable()
    if not binary:
        raise ValueError("Install Obsidian first")
    profile = Path(os.environ["APPDATA"]) / "obsidian/obsidian.json"
    config = json.loads(profile.read_text(encoding="utf-8")) if profile.is_file() else {}
    vaults = config.setdefault("vaults", {})
    key = sha(str(VAULT.resolve()).casefold().encode())[:16]
    if not any(Path(v.get("path", "")).resolve() == VAULT.resolve() for v in vaults.values()):
        vaults[key] = {"path": str(VAULT), "ts": int(time.time()*1000), "open": True}
        save_json(profile, config)
    uri = "obsidian://open?vault=" + quote(str(VAULT), safe="")
    subprocess.Popen([str(binary), uri], creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    return {"opened": str(VAULT)}


def check():
    """Read-only delivery checks; never invoke the provider or mutate sources."""
    from workbench.learning import Memory
    manifest = json.loads((VAULT / ".generated-manifest.json").read_text(encoding="utf-8"))
    issues = []
    for name, expected in manifest["files"].items():
        file = (VAULT / name).resolve()
        if not file.is_relative_to(VAULT.resolve()) or not file.is_file():
            issues.append("Missing or invalid generated note: " + name)
        elif sha(file.read_text(encoding="utf-8").encode()) != expected:
            issues.append("Generated note changed; preserve and review: " + name)
    plugin = VAULT / ".obsidian/plugins/cortex-graph"
    for name in ("main.js", "manifest.json", "styles.css"):
        file = plugin / name
        if not file.is_file() or sha(file.read_bytes()) != ASSETS[name][1]:
            issues.append("Cortex release asset differs: " + name)
    memory = Memory()
    snapshots = 0
    for card in memory.cards():
        for cite in card["citations"]:
            snapshot = memory.snapshot(cite["source_id"], cite["revision"])
            if snapshot["content"][cite["offset"]:cite["offset"] + len(cite["quote"])] != cite["quote"]:
                issues.append("Stored citation differs from its snapshot: " + card["id"])
            snapshots += 1
    graph_notes = {name[:-3] for name in manifest["files"]}
    unresolved = []
    for name in manifest["files"]:
        text = (VAULT / name).read_text(encoding="utf-8")
        for link in re.findall(r"(?<!!)\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", text):
            if link.startswith(tuple(["00_", "10_", "20_", "30_", "40_", "50_", "60_", "70_", "80_", "90_"])) and link not in graph_notes:
                unresolved.append((name, link))
    if unresolved:
        issues.append("Unresolved generated Wiki links: " + str(len(unresolved)))
    result = {"status": "passed" if not issues else "needs_attention", "notes": len(graph_notes),
              "verified_citations": snapshots, "counts": memory.summary()["counts"], "issues": issues,
              "unresolved_links": unresolved[:10], "checked_at": datetime.now(timezone.utc).isoformat(),
              "notice": "Local files, pinned plugin and quotation checks; no model calls or business acceptance assessment"}
    save_json(STATE / "obsidian-verification.json", result)
    return result


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["install", "export", "review", "open", "check"])
    args = parser.parse_args()
    if args.command == "install":
        result = install()
    elif args.command == "open":
        result = open_vault()
    elif args.command == "check":
        result = check()
    else:
        from workbench.learning import Memory
        memory = Memory()
        if args.command == "review":
            apply_reviews(memory)
        result = export(memory)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "check" and result["issues"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
