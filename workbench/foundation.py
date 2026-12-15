"""Read-only business source discovery. All generated output stays in ai-knowledge.

No repository scripts, imports of business code, Git writes or SQL are executed.
Static references are navigation evidence, not runtime calls or verified schemas.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import sys

from workbench.common import ROOT, save_json

CONFIG = ROOT / "sources.json"
DIRECTORY = ROOT / "state/foundation"
TEXT_SUFFIXES = {".php", ".js", ".ts", ".vue", ".json", ".md"}
SKIP = {".git", ".idea", ".agents", ".codex", "node_modules", "vendor", "dist", "build", "runtime", "logs",
        "unpackage", "uni_modules", "static", "assets", "fonts", "__pycache__", "coverage", "config", "configs",
        "secrets", "certs", "mock", "mocks", ".cache"}
PRIVATE_NAME = re.compile(r"(^|[._-])(secrets?|credentials?|private.?key|password|tokens?)([._-]|$)", re.I)
# Values are never printed. Files with embedded credentials are omitted rather than redacted:
# redaction would break exact source hashes and line quotations.
CREDENTIAL = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{18,}|\bBearer\s+[A-Za-z0-9._-]{16,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    r"(?:api[_-]?key|access[_-]?token|secret[_-]?key|access[_-]?key[_-]?secret|appsecret|password|passwd)\s*['\"]?\s*[:=]\s*['\"][^'\"\s]{12,}['\"])", re.I)
DERIVED = {"全需求功能脑图.md", "功能脑图配置.json", "功能脑图数据.json", "ai_knowledge_context_plan.md"}
BOUNDARIES = {
    "implementation_source": "当前检出源码；静态观察，不等于运行验收",
    "historical_source": "旧版本源码；不能直接作为当前行为",
    "prototype_or_ui_unverified": "原型或前端交互；不能证明后端及真实数据库已实现",
    "existing_record_unverified": "原有记录，保留原文；正确性及当前适用性待核对",
    "planned": "原有设计方案；未证明实施",
    "requirements_export_offline": "TAPD离线需求；线上时效及验收版本待核对",
    "observed_metadata_offline": "只读MCP结构观察快照；仅限记录的库及时间",
}


def digest(raw):
    return hashlib.sha256(raw.encode("utf-8") if isinstance(raw, str) else raw).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def normalize(text):
    return "\n".join(line.rstrip("\r") for line in text.split("\n")) if "\n" in text else text.replace("\r", "\n")


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def bounded(root, relative):
    if not relative or ":" in relative or Path(relative).is_absolute() or ".." in relative.replace("\\", "/").split("/"):
        raise ValueError("Invalid registered source path")
    target = root / relative
    current = target
    while current != root:
        if linked(current):
            raise ValueError("Source links/junctions are not allowed")
        current = current.parent
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Source escaped registered workspace")
    return target


def git_metadata(path):
    def run(*args):
        result = subprocess.run(["git", "--no-optional-locks", "-c", "core.quotePath=false", "-C", str(path), *args],
                                capture_output=True, timeout=45, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
        if result.returncode:
            raise ValueError("Repository baseline unavailable: " + path.name)
        return result.stdout.decode("utf-8").strip()
    status = run("status", "--porcelain", "-uall")
    return dict(branch=run("branch", "--show-current"), head=run("rev-parse", "HEAD"), dirty=bool(status),
                git_status_hash=digest(status))


class Catalog:
    def __init__(self, config=CONFIG, workspace=None, output=None):
        self.config_path = Path(config).resolve()
        self.config = read_json(self.config_path)
        if self.config.get("schema_version") != 1 or self.config.get("business_roots_read_only") is not True:
            raise ValueError("Source policy must explicitly require read-only business roots")
        self.workspace = Path(workspace or self.config_path.parent.parent).resolve()
        self.owner = self.config_path.parent.resolve()
        self.output = Path(output or self.owner / "state/foundation").resolve()
        if not self.output.is_relative_to(self.owner):
            raise ValueError("Knowledge output must stay inside the knowledge project")
        for repo in self.config["repositories"].values():
            root = bounded(self.workspace, repo["directory"]).resolve()
            if self.owner.is_relative_to(root) or self.output.is_relative_to(root):
                raise ValueError("Knowledge project/output overlaps a business source")

    def paths(self):
        found = {}
        excluded = Counter()
        explicit_exclusions = self.config.get("excluded_previous_knowledge", [])
        business_exports = set(self.config.get("excluded_business_exports", []))

        def add(path, role, repo):
            relative = path.relative_to(self.workspace).as_posix()
            if linked(path):
                excluded["link"] += 1
            elif any(relative == p or relative.startswith(p + "/") for p in explicit_exclusions):
                excluded["previous_knowledge"] += 1
            elif relative in business_exports:
                excluded["business_record_export"] += 1
            elif path.name in DERIVED or "ai_knowledge_context" in path.parts or path.name.startswith(".env"):
                excluded["previous_derived_or_environment"] += 1
            elif PRIVATE_NAME.search(path.name) or path.name.lower() in {"database.php", "config.php", "db.php", "config.js", "config.ts"}:
                excluded["connection_or_secret_name"] += 1
            elif self.config.get("code_only") and path.suffix.lower() == ".md":
                excluded["non_code_source"] += 1
            elif path.suffix.lower() in TEXT_SUFFIXES and not path.name.endswith((".min.js", ".d.ts")):
                found[relative] = (role, repo)
            else:
                excluded["outside_text_allowlist"] += 1

        def walk(relative, role, repo):
            root = bounded(self.workspace, relative)
            if not root.is_dir():
                return
            for base, dirs, files in os.walk(root, followlinks=False):
                selected = []
                for name in sorted(dirs):
                    path = Path(base) / name
                    rel = path.relative_to(self.workspace).as_posix()
                    if name in SKIP or linked(path) or any(rel == p or rel.startswith(p + "/") for p in explicit_exclusions):
                        excluded["excluded_directory"] += 1
                    else:
                        selected.append(name)
                dirs[:] = selected
                for name in sorted(files):
                    add(Path(base) / name, role, repo)

        for key, repo in self.config["repositories"].items():
            root = bounded(self.workspace, repo["directory"])
            if not root.is_dir():
                raise ValueError("Required business project missing: " + repo["directory"])
            for part in repo["include"]:
                walk(repo["directory"] + "/" + part, "source", key)
            for name in repo.get("entries", []):
                target = bounded(root, name)
                if target.is_file():
                    add(target, "source", key)
        if not self.config.get("code_only"):
            if self.config.get("existing_records"):
                walk(self.config["existing_records"], "record", "backend")
            if self.config.get("offline_requirements"):
                walk(self.config["offline_requirements"], "requirement", "")
            # Live metadata is captured separately through MCP, never from business credentials.
            metadata = self.owner / "inputs/schema"
            if metadata.is_dir():
                for path in sorted(metadata.glob("*.md")):
                    add(path, "schema", "")
        return found, dict(excluded)

    def classify(self, path, role):
        lower = path.lower()
        historical = any(part in {"v4_0_0", "4.0.0"} for part in lower.split("/"))
        # Specific business paths take precedence over broad Stock/quote vocabulary.
        priority = ["srm", "finance", "mes", "stock_purchase", "stock_sales", "crm", "identity", "quote", "platform", "stock_inventory", "integration"]
        modules = {m["id"]: m for m in self.config["modules"]}
        module = next((key for key in priority if key in modules and any(pattern.lower() in lower for pattern in modules[key]["patterns"])), "shared")
        lifecycle = "historical_source" if historical else "implementation_source"
        frontend = any(lower.startswith(repo["directory"].lower() + "/")
                       for key, repo in self.config["repositories"].items() if key != "backend")
        if role == "source" and frontend and any(part in lower for part in ("/srm/", "/prototype/", "/prototypes/")):
            lifecycle = "prototype_or_ui_unverified"
        if role == "record":
            lifecycle = "planned" if "/plans/" in lower else "existing_record_unverified"
        elif role == "requirement":
            lifecycle = "requirements_export_offline"
            if "/inputs/tapd/" in lower:
                candidate = lower.split("/inputs/tapd/", 1)[1].split("/")
                if len(candidate) >= 3 and candidate[1] in modules:
                    module = candidate[1]
        elif role == "schema":
            lifecycle = "observed_metadata_offline"
        kind = "code" if role == "source" else "document"
        return dict(module=module, scope="historical" if historical else "current", kind=kind, lifecycle=lifecycle,
                    boundary=BOUNDARIES[lifecycle], role=role)

    def scan(self, *, extract=True, include_content=False):
        paths, excluded = self.paths()
        repos = {key: dict(directory=repo["directory"], title=repo["title"], **git_metadata(bounded(self.workspace, repo["directory"])))
                 for key, repo in self.config["repositories"].items()}
        entries, omitted = [], []
        for relative, (role, repo) in sorted(paths.items()):
            raw = bounded(self.workspace, relative).read_bytes()
            if len(raw) > 4_000_000:
                omitted.append(dict(path=relative, reason="max_file_bytes", sha256=digest(raw)))
                continue
            try:
                text = normalize(raw.decode("utf-8-sig"))
            except UnicodeError:
                omitted.append(dict(path=relative, reason="non_utf8", sha256=digest(raw)))
                continue
            if CREDENTIAL.search(text):
                omitted.append(dict(path=relative, reason="credential_like_content", sha256=digest(raw)))
                continue
            description = self.classify(relative, role)
            heading = re.search(r"^#\s+(.+)", text, re.M) if role != "source" else None
            title = heading[1] if heading else relative.split("/")[-1]
            entry = dict(path=relative, sha256=digest(raw), id="src_" + digest(relative)[:24], title=title,
                         repository=repo, line_count=len(text.splitlines()), chars=len(text), **description)
            if repo:
                entry["version"] = {k: repos[repo][k] for k in ("branch", "head", "git_status_hash")}
            else:
                entry["version"] = {"online_verified": False}
            if extract:
                entry.update(extract_references(relative, text, role))
            if include_content:
                entry["content"] = text
            entries.append(entry)
        version = dict(files={e["path"]: e["sha256"] for e in entries}, repositories=repos,
                       policy=digest(self.config_path.read_bytes()), scanner=digest(Path(__file__).read_bytes()), omitted=omitted)
        return dict(schema_version=1, code_only=bool(self.config.get("code_only")), snapshot_id=digest(canonical(version))[:24],
                    scanned_at=datetime.now(timezone.utc).isoformat(), repositories=repos, entries=entries,
                    omitted=omitted, exclusions=excluded, modules=self.config["modules"],
                    provenance="fresh read-only scan; static observations only; old derived knowledge excluded")

    def refresh(self):
        report = self.scan(extract=True)
        save_json(self.output / "catalog.json", report)
        generate_navigation(self.owner, report)
        return report

    def documents(self):
        result = self.scan(extract=False, include_content=True)
        documents = []
        for entry in result["entries"]:
            # Historical code remains searchable but is not daily learning priority.
            scope = {"requirements_export_offline": "requirements", "planned": "plans",
                     "existing_record_unverified": "records", "historical_source": "historical",
                     "prototype_or_ui_unverified": "prototype", "observed_metadata_offline": "schema"}.get(entry["lifecycle"], "implementation")
            meta = {k: entry[k] for k in ("title", "path", "boundary", "module", "repository", "version", "lifecycle")}
            meta.update(scope=scope, href="", source_sha256=entry["sha256"], kb="readonly-source-catalog")
            meta["priority"] = learning_priority(entry)
            # Better titles make the transparent lexical context selection useful.
            if entry["kind"] == "code":
                meta["title"] = entry["path"].split("/", 1)[1]
            documents.append(dict(id=entry["id"], content=entry["content"], meta=meta))
        return documents


def extract_references(path, text, role):
    if role != "source":
        return dict(methods=[], imports=[], urls=[], tables=[], actions=[], headings=[dict(name=m[1], line=text.count("\n", 0, m.start())+1)
                    for m in re.finditer(r"^#{1,4}\s+(.+)", text, re.M)])
    offsets = [m.start() for m in re.finditer("\n", text)]
    # Keep source offsets intact while ignoring obvious commented examples.
    # This lightweight extraction is deliberately not advertised as a language AST.
    token = re.compile(r'''("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|//[^\n]*|/\*[\s\S]*?\*/|<!--[\s\S]*?-->''')
    observed = token.sub(lambda m: m[0] if m[1] is not None else re.sub(r"[^\n]", " ", m[0]), text)
    def matches(pattern, kind, flags=0):
        return [dict(name=m[1], line=bisect_right(offsets, m.start())+1, kind=kind) for m in re.finditer(pattern, observed, flags)]
    methods = matches(r"\b(?:public\s+|protected\s+|private\s+)?(?:static\s+)?function\s+([A-Za-z_][A-Za-z_0-9]*)\s*\(", "method")
    methods += matches(r"\bclass\s+([A-Za-z_][A-Za-z_0-9]*)\b", "class")
    imports = matches(r"\buse\s+([A-Za-z_\\][A-Za-z_0-9\\]*)\s*(?:;|\bas\b)", "php_import")
    imports += matches(r"\bnew\s+\\?(app\\[A-Za-z_0-9\\]+)\s*\(", "php_constructor")
    imports += matches(r"(?:\bfrom\s*|\bimport\s*\(|\brequire\s*\()\s*['\"]([^'\"\n]+)['\"]", "frontend_import")
    urls = matches(r"\burl\s*:\s*['\"]([^'\"\n]+)['\"]", "request_literal")
    # The router may compose prefixes dynamically; a literal is only a candidate route.
    tables = matches(r"\bDb::(?:name|table)\s*\(\s*['\"]([A-Za-z_][A-Za-z_0-9]*)['\"]", "db_literal", re.I)
    tables += matches(r"\$(?:name|table)\s*=\s*['\"]([A-Za-z_][A-Za-z_0-9]*)['\"]", "model_table_literal")
    tables += matches(r"->(?:name|table|join)\s*\(\s*['\"]([A-Za-z_][A-Za-z_0-9]*)['\"]", "query_literal")
    actions = []
    if "/controller/" in path:
        block = re.search(r"\$ReqMethod\s*=\s*\[(.*?)\];", observed, re.S)
        if block:
            for group in re.finditer(r"['\"](GET|POST|PUT|PATCH|DELETE|OPTIONS)['\"]\s*=>\s*\[([^\]]*)\]", block[1], re.S):
                for action in re.finditer(r"['\"]([A-Za-z_][A-Za-z_0-9]*)['\"]", group[2]):
                    declared = next((m for m in methods if m["kind"] == "method" and m["name"] == action[1]), None)
                    # Inherited/dynamic methods remain whitelist observations, not declared actions.
                    if declared:
                        actions.append(dict(name=action[1], http_method=group[1], line=declared["line"],
                                            whitelist_line=bisect_right(offsets, block.start())+1))
    return dict(methods=methods, imports=imports, urls=urls, tables=tables, actions=actions, headings=[])


def learning_priority(entry):
    path = entry["path"].lower()
    if entry["scope"] == "historical":
        return 50
    if entry["role"] == "record":
        return 30
    # Establish a four-client architecture before traversing thousands of details.
    if any(path.endswith(p) for p in ("/router/index.js", "/router/index.ts", "/api/mini-program-entry.js", "/pages.json",
                                     "/v4_0_1/shop_api/controller/base.php", "/v4_0_1/applet_api/controller/base.php",
                                     "/admin_api/controller/common.php", "/v4_0_1/model/base.php", "/route/route.php")):
        return 0
    if "/v4_0_1/" in path and "/controller/" in path:
        return 5
    if entry["role"] == "source":
        return 8
    return 20


def source_graph(report):
    nodes, edges = {}, []
    def edge(a, b, kind, label, evidence=None):
        edges.append(dict(source=a, target=b, kind=kind, label=label, status="reference", evidence=evidence or [],
                          reason="静态来源定位；需回读及核对运行路径"))
    for module in report["modules"]:
        key = "module:" + module["id"]
        nodes[key] = dict(id=key, kind="module", label=module["title"], module=module["id"], group=module["group"],
                          status="indexed", summary="本轮源码重新归类；文件名与路径分类，不保证功能或调用关系完整。", path="", href="")
    modules = {m["id"]: m for m in report["modules"]}
    entry_by_path = {e["path"]: e for e in report["entries"]}
    action_lookup = {}
    def normalized(value):
        return re.sub(r"[_-]", "", value).lower()
    for entry in report["entries"]:
        identifier = "document:" + entry["id"]
        kind = "controller" if "/controller/" in entry["path"] else "model" if "/model/" in entry["path"] else "document"
        group = modules[entry["module"]]["group"]
        status = {"planned": "planned", "requirements_export_offline": "requirement"}.get(entry["lifecycle"],
                  "review" if entry["role"] == "record" or entry["lifecycle"] == "prototype_or_ui_unverified" else "indexed")
        nodes[identifier] = dict(id=identifier, kind=kind, label=entry["title"], module=entry["module"], group=group,
                                status=status, summary=entry["boundary"], path=entry["path"], href="", sha256=entry["sha256"],
                                source_id=entry["id"], scope=entry["scope"], functions=[m["name"] for m in entry.get("methods", [])])
        edge("module:" + entry["module"], identifier, "classification", "路径归类")
        for action in entry.get("actions", []):
            key = "function:" + entry["id"] + ":" + action["name"]
            nodes[key] = dict(id=key, kind="function", label=Path(entry["path"]).stem + "." + action["name"],
                             module=entry["module"], group=group, status="reference", path=entry["path"], href="",
                             source_id=entry["id"], scope=entry["scope"],
                             summary=f"源码ReqMethod声明 {action['http_method']}，方法位于L{action['line']}；实际路由、权限及契约需继续核对。")
            edge(identifier, key, "action_declaration", "声明允许的方法",
                 [entry["path"] + "#L" + str(action["line"]) + "@" + entry["sha256"]])
            action_lookup.setdefault((normalized(Path(entry["path"]).stem), normalized(action["name"])), []).append((key, entry))
        for table in entry.get("tables", []):
            key = "table:" + table["name"]
            nodes.setdefault(key, dict(id=key, kind="table", label=table["name"], module=entry["module"], group=group,
                                      status="reference", summary="源码表名字面量；未证明实际库、字段、外键或本次操作。", path="", href=""))
            evidence = [entry["path"] + "#L" + str(table["line"]) + "@" + entry["sha256"]]
            edge(identifier, key, table["kind"], "表名字面量", evidence)
    # Preserve import navigation only when a fully qualified PHP name resolves uniquely.
    classes = {}
    for entry in report["entries"]:
        for method in entry.get("methods", []):
            if method["kind"] == "class":
                classes.setdefault(method["name"], []).append(entry)
    for entry in report["entries"]:
        for imp in entry.get("imports", []):
            if imp["kind"] == "frontend_import":
                relative = imp["name"]
                repo = report["repositories"].get(entry["repository"], {})
                root = repo.get("directory", "")
                candidates = []
                if relative.startswith(("@/", "/@/")):
                    tail = relative.split("@/", 1)[1]
                    stem = root + ("/" if entry["repository"] == "tenant_mini" else "/src/") + tail
                elif relative.startswith("."):
                    stem = posixpath.normpath(posixpath.dirname(entry["path"]) + "/" + relative)
                else:
                    continue
                for suffix in ("", ".js", ".ts", ".vue", "/index.js", "/index.ts", "/index.vue"):
                    if stem + suffix in entry_by_path:
                        candidates.append(entry_by_path[stem + suffix])
                if len(candidates) == 1:
                    edge("document:" + entry["id"], "document:" + candidates[0]["id"], "import", "源码导入",
                         [entry["path"] + "#L" + str(imp["line"]) + "@" + entry["sha256"]])
                continue
            if imp["kind"] not in {"php_import", "php_constructor"}:
                continue
            suffix = imp["name"].replace("\\", "/").removeprefix("app/") + ".php"
            candidates = [e for e in classes.get(imp["name"].split("\\")[-1], []) if e["path"].endswith("/application/" + suffix)]
            if len(candidates) == 1:
                edge("document:" + entry["id"], "document:" + candidates[0]["id"], "import", "源码类引用",
                     [entry["path"] + "#L" + str(imp["line"]) + "@" + entry["sha256"]])
        for url in entry.get("urls", []):
            if entry["repository"] not in {"tenant_pc", "tenant_mini", "platform_pc"}:
                continue
            parts = url["name"].split("?", 1)[0].strip("/").split("/")
            if len(parts) < 2 or "{" in url["name"] or url["name"].startswith("http"):
                continue
            candidates = action_lookup.get((normalized(parts[-2]), normalized(parts[-1])), [])
            surface = {"tenant_pc": "shop_api", "tenant_mini": "applet_api", "platform_pc": "admin_api"}[entry["repository"]]
            candidates = [(key, e) for key, e in candidates if "/"+surface+"/controller/" in e["path"] and e["scope"] == entry["scope"]]
            if len(candidates) == 1:
                edge("document:" + entry["id"], candidates[0][0], "url_candidate", "请求地址匹配候选",
                     [entry["path"] + "#L" + str(url["line"]) + "@" + entry["sha256"]])
    # Collapse repeated occurrences into one navigable edge while retaining every locator.
    merged = {}
    for item in edges:
        key = item["source"], item["target"], item["kind"]
        if key in merged:
            merged[key]["evidence"].extend(item["evidence"])
        else:
            merged[key] = item
    return dict(schema_version=1, nodes=list(nodes.values()), edges=list(merged.values()), counts=dict(Counter(n["kind"] for n in nodes.values())),
                snapshot_id=report["snapshot_id"], imported_at=report["scanned_at"], module_relations=0,
                provenance=report["provenance"], repositories=report["repositories"])


def generate_navigation(owner, report):
    output = owner / "knowledge-base"
    if not output.resolve().is_relative_to(owner.resolve()) or linked(output):
        raise ValueError("Knowledge navigation escaped the knowledge project")
    output.mkdir(parents=True, exist_ok=True)
    lines = ["# 四端项目知识入口", "", "本目录由 ai-knowledge 自有只读扫描器生成。业务项目及原有 _docs 不被写入。",
             "旧AI结论不参与本轮学习；这里从当前四个检出目录重新建立导航。索引登记不等于模型精读或业务确认。", "",
             f"来源集合：`{report['snapshot_id']}`；扫描时间：{report['scanned_at']}。", "",
             "详细阅读：[架构与关系](architecture.md) · [差异与待核](conflicts.md) · [学习进度](学习进度.md) · [重建规则](../docs/只读重建与持续学习.md)。", "", "## 当前分支", "",
             "| 项目 | 分支 | 提交 |", "|---|---|---|"]
    if report.get("code_only"):
        lines.insert(5, "当前学习与项目检索仅包含登记仓库的代码和入口配置；需求、Wiki、方案及资料不进入自动学习。\n")
    for key, repo in report["repositories"].items():
        lines.append(f"| {repo['title']} | `{repo['branch']}` | `{repo['head'][:12]}` |")
    lines += ["", "## 模块目录", "", "先定位模块，再查源码、相邻导入和表名引用；需求与原有记录分别回读。", ""]
    for module in report["modules"]:
        entries = [e for e in report["entries"] if e["module"] == module["id"]]
        lines.append(f"- [{module['title']}](modules/{module['id']}.md)：{len(entries)} 份来源")
        target = output / "modules" / (module["id"] + ".md")
        target.parent.mkdir(exist_ok=True)
        body = ["# " + module["title"], "", "分类依据：路径/标识符静态匹配，归属待业务核对；不能据此宣称全功能已实现。", "",
                "## 当前控制器方法", "", "以下同时存在本类方法声明和ReqMethod白名单。继承方法、动态路由、别名及未匹配动作需要另查；HTTP声明不等于线上契约和验收。", "",
                "| 控制器.方法 | HTTP声明 | 源码定位 |", "|---|---|---|"]
        for e in entries:
            if e["scope"] == "historical":
                continue
            for action in e.get("actions", []):
                body.append(f"| `{Path(e['path']).stem}.{action['name']}` | {action['http_method']} | [{e['path']}:{action['line']}](../../../{e['path']}#L{action['line']}) |")
        body += ["", "## 来源文件", "", "| 来源文件 | 状态 | 方法/请求/表名引用数 |", "|---|---|---|"]
        for e in entries:
            path = e["path"]
            body.append(f"| [{path}](../../../{path}) | {e['lifecycle']} | {len(e.get('methods', []))}/{len(e.get('urls', []))}/{len(e.get('tables', []))} |")
        target.write_text("\n".join(body) + "\n", encoding="utf-8")
    counts = Counter(e["lifecycle"] for e in report["entries"])
    lines += ["", "## 覆盖与缺口", "", f"共登记 {len(report['entries'])} 份来源。", ""]
    lines += [f"- {key}：{value}" for key, value in sorted(counts.items())]
    lines += ["", "精读进度与候选知识在自有工作台显示；未人工确认的卡片不能作为已批准规则。",
              "源码静态引用不等于接口契约、真实表结构、运行调用链或测试验收；原有记录按待核材料保留。",
              "未检出工作树、其它分支、图片独有规则及线上最新需求需另查。", ""]
    (output / "README.md").write_text("\n".join(lines), encoding="utf-8")


def protected_inventory(workspace, config):
    """Hash protected source files, including every byte of _docs; never copy their text."""
    result = {}
    for repo in config["repositories"].values():
        root = bounded(workspace, repo["directory"])
        for base, dirs, files in os.walk(root, followlinks=False):
            in_docs = "_docs" in Path(base).relative_to(root).parts
            dirs[:] = sorted(d for d in dirs if not linked(Path(base) / d) and
                             (in_docs or d == "_docs" or d not in SKIP | {".vscode"}))
            for name in sorted(files):
                path = Path(base) / name
                if not linked(path):
                    result[path.relative_to(workspace).as_posix()] = digest(path.read_bytes())
    return result


def protected_verification(catalog):
    """Keep the initial baseline; permit only the user's recorded legacy-directory removal."""
    old = read_json(catalog.output / "protected-baseline.json")["files"]
    expected = dict(old)
    journal = catalog.output / "authorized-removals.json"
    removed = {}
    if journal.is_file():
        record = read_json(journal)
        allowed = catalog.config["repositories"]["backend"]["directory"] + "/_docs/knowledge/"
        if record.get("status") == "deleted":
            removed = record["files"]
            if any(not path.startswith(allowed) or old.get(path) != hashed for path, hashed in removed.items()):
                raise ValueError("Removal exception escaped the authorized legacy directory or original hashes")
            for path in removed:
                expected.pop(path)
    current = protected_inventory(catalog.workspace, catalog.config)
    return dict(unchanged=expected == current, protected_files=len(current), initial_protected_files=len(old),
                authorized_removed_files=len(removed),
                changed=sorted(p for p in expected.keys() & current.keys() if expected[p] != current[p]),
                added=sorted(current.keys() - expected.keys()), missing=sorted(expected.keys() - current.keys()))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["scan", "guard", "check-guard"])
    args = parser.parse_args()
    catalog = Catalog()
    if args.command == "scan":
        report = catalog.refresh()
        result = dict(snapshot_id=report["snapshot_id"], sources=len(report["entries"]), repositories=report["repositories"],
                      lifecycle_counts=dict(Counter(e["lifecycle"] for e in report["entries"])), omitted=len(report["omitted"]))
    else:
        file = catalog.output / "protected-baseline.json"
        current = protected_inventory(catalog.workspace, catalog.config)
        if args.command == "guard":
            if file.exists():
                raise ValueError("Protected baseline already exists; cannot silently replace it")
            save_json(file, dict(created_at=datetime.now(timezone.utc).isoformat(), files=current))
            result = dict(protected_files=len(current), baseline=str(file))
        else:
            result = protected_verification(catalog)
            save_json(catalog.output / "protected-verification.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
