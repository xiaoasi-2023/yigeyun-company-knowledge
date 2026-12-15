"""Persistent studio conversations over the current source index and learning memory."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
import threading
import uuid

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from ask import LABELS, LIFECYCLES, QuestionEngine, QueryError, packed
from knowledge import Knowledge, terms
from model_api import ModelError
from workbench.common import ROOT, STATE
from workbench.learning import now


def response_schema(stage, value):
    def obj(properties):
        return dict(type="object",properties=properties,required=list(properties),additionalProperties=False)
    def array(item, count, minimum=0):
        return dict(type="array",items=item,minItems=minimum,maxItems=count)
    def string(limit, minimum=1):
        return dict(type="string",minLength=minimum,maxLength=limit)
    if stage == "plan":
        search = obj(dict(query=string(100),
                          module=dict(type=["string","null"],enum=[m["id"] for m in value["directory"]] + [None]),
                          lifecycle=dict(type=["string","null"],enum=sorted(LIFECYCLES) + [None])))
        return obj(dict(searches=array(search,6,1),coverage_goals=array(string(600),12)))
    citation = obj(dict(id=dict(type="string",enum=[item["id"] for item in value["evidence"]]),quote=string(300,8)))
    claim = obj(dict(kind=dict(type="string",enum=list(LABELS)),text=string(2000),citations=array(citation,6,1)))
    return obj(dict(claims=array(claim,10,1),gaps=array(string(600),10)))


class ChatKnowledge(Knowledge):
    """Reuse a full freshness check inside one retrieval stage, never across stages."""
    def invalidate(self):
        self._comparison = None

    def compare(self, manifest):
        cached = getattr(self, "_comparison", None)
        if not cached or cached[0] != manifest["snapshot_set_id"]:
            cached = (manifest["snapshot_set_id"], super().compare(manifest))
            self._comparison = cached
        return cached[1]


def exact_location(content, quote, line):
    """Translate a normalized quotation back to the saved physical source text."""
    normalized = content.replace("\r", "")
    start = 0
    for _ in range(line - 1):
        start = normalized.find("\n", start) + 1
        if not start:
            raise QueryError("引用行号不在保存的来源中")
    position = normalized.find(quote.replace("\r", ""), start)
    if position < 0 or normalized[:position].count("\n") + 1 != line:
        raise QueryError("网页原文与问答引用不一致，未发布该回答")
    if "\r" not in content:
        return position, content[position:position + len(quote)]
    positions = [index for index, char in enumerate(content) if char != "\r"]
    first, last = positions[position], positions[position + len(quote.replace("\r", "")) - 1] + 1
    return first, content[first:last]


class StudioQuestionEngine(QuestionEngine):
    def __init__(self, memory, history=(), *, knowledge=None, client=None, progress=None):
        super().__init__(knowledge=knowledge or ChatKnowledge(), client=client, progress=progress)
        self.memory = memory
        self.history = list(history)[-6:]
        self.sources = {s["id"]: s for s in memory.sources() if s["present"]}
        self.paths = {s["path"]: s for s in self.sources.values() if s.get("path")}
        self.used = {}
        self.navigation = []
        self.supplemental = []

    def for_model(self, item):
        value = QuestionEngine.for_model(item)
        source = self.sources.get(item.get("memory_source_id")) or self.paths.get(item["path"])
        if source:
            value.update(source_scope=source["scope"], source_boundary=source["boundary"])
        return value

    def fresh(self, expected=None):
        from workbench.studio import source_current
        if hasattr(self.knowledge, "invalidate"):
            self.knowledge.invalidate()
        result = super().fresh(expected)
        current = {s["id"]: s for s in self.memory.sources()}
        for identifier, source in self.used.items():
            if (identifier not in current or current[identifier]["revision"] != source["revision"]
                    or not source_current(current[identifier])):
                raise QueryError("对话所用资料已变化，请同步资料后重新提问")
        return result

    def prepare(self, question):
        query = question + " " + " ".join(item["text"] for item in self.history if item["role"] == "user")[-1000:]
        tokens = list(dict.fromkeys(terms(query)))[:48]
        def score(text):
            text = text.lower()
            return sum(1 + min(len(token), 6) for token in tokens if token in text)
        candidates = []
        for card in self.memory.cards():
            if card["stale"] or card["status"] == "rejected":
                continue
            if not all(c["source_id"] in self.sources and self.sources[c["source_id"]]["revision"] == c["revision"]
                       for c in card["citations"]):
                continue
            rank = score(card["title"] + " " + card["body"])
            if rank:
                candidates.append((rank, card))
        candidates.sort(key=lambda item: -item[0])
        self.navigation = [dict(title=card["title"], review_status=card["status"],
                                sources=[self.sources[c["source_id"]]["title"] for c in card["citations"]])
                           for _, card in candidates[:8]]
        selected = {}
        for rank, card in candidates[:8]:
            for citation in card["citations"]:
                selected.setdefault(citation["source_id"], (rank, citation["offset"]))
        for source in self.sources.values():
            if not source.get("local_attachment"):
                continue
            raw = self.memory.snapshot(source["id"], source["revision"])["content"]
            rank = score(source["title"] + " " + raw)
            if rank:
                matches = [raw.lower().find(token) for token in tokens if token in raw.lower()]
                selected[source["id"]] = (rank + 10, max(0, min(matches, default=0) - 400))
        self.supplemental = [(self.sources[key], offset) for key, (_, offset) in
                             sorted(selected.items(), key=lambda item: -item[1][0])
                             if self.sources[key]["scope"] != "historical"][:8]

    def call(self, stage, instructions, value, tokens):
        if stage == "plan":
            self.prepare(value["question"])
        value = {**value, "conversation_context": self.history}
        if stage == "plan":
            value["learning_navigation"] = self.navigation
        instructions += ("\nconversation_context仅用于理解追问中的指代，不是本次事实证据；之前回答必须重新查证。"
                         "learning_navigation是有状态的检索线索，pending不是已确认规则，不能据此认定已实施或已验收。"
                         "新追加资料标为讨论待确认；所有事实仍须引用本次原文证据。")
        instructions += "\n严格遵守返回的JSON Schema。每条结论最多6个引用，单条正文不超过2000字符；简洁拆分不同判断。"
        return super().call(stage, instructions, value, tokens, output_schema=response_schema(stage,value))

    def retrieve(self, plan, snapshot, budget):
        from workbench.studio import source_current
        extra = []
        for source, offset in self.supplemental:
            if not source_current(source):
                continue
            snap = self.memory.snapshot(source["id"], source["revision"])
            content = snap["content"]
            offset = max(0, min(offset, max(0, len(content) - 1)))
            # Begin on a physical line so line locators stay exact.
            offset = content.rfind("\n", 0, offset) + 1
            text = content[offset:offset + 3000].replace("\r", "")
            if not text.strip():
                continue
            lifecycle = source.get("lifecycle") or "current_document_unverified"
            if lifecycle == "historical_source":
                continue
            extra.append(dict(id="", evidence_id="memory/" + source["id"] + "@" + source["revision"],
                              path=source.get("path") or source.get("local_attachment") or source["title"],
                              module=source.get("module", "shared"), lifecycle=lifecycle,
                              source_id=source["id"], start_line=content[:offset].count("\n") + 1,
                              end_line=content[:offset + 3000].count("\n") + 1, sha256=source["source_sha256"],
                              version=source.get("version", {}), text=text, read_truncated=offset + 3000 < len(content),
                              local_path="", memory_source_id=source["id"], memory_revision=source["revision"]))
            if len(extra) == 3:
                break
        reserve = min(11000, len(packed([self.for_model(e) for e in extra]))) if extra else 0
        evidence = super().retrieve(plan, snapshot, budget - reserve)
        # Reserve at most three evidence slots for learned-source or inbox matches.
        if extra:
            evidence = evidence[:12 - len(extra)]
        seen = set()
        for item in evidence:
            source = self.paths.get(item["path"])
            if not source or source["source_sha256"] != item["sha256"]:
                raise QueryError("检索结果尚未与工作台资料版本对齐，请同步后重试")
            item.update(memory_source_id=source["id"], memory_revision=source["revision"])
            self.used[source["id"]] = source
            seen.add((source["id"], item["start_line"]))
        for item in extra:
            if (item["memory_source_id"], item["start_line"]) in seen:
                continue
            item["id"] = "E" + str(len(evidence) + 1)
            if len(packed([self.for_model(e) for e in [*evidence, item]])) <= budget:
                evidence.append(item)
                self.used[item["memory_source_id"]] = self.sources[item["memory_source_id"]]
        self.trace["learning_navigation"] = self.navigation
        self.trace["retrieval"].update(evidence_count=len(evidence), evidence_budget_chars=budget,
                                       evidence_payload_chars=len(packed([self.for_model(e) for e in evidence])),
                                       memory_evidence=sum(e["evidence_id"].startswith("memory/") for e in evidence))
        return evidence

    def run(self, question, module=None, evidence_chars=32000):
        result = super().run(question, module, evidence_chars)
        by_id = {e["id"]: e for e in result["evidence"]}
        for claim in result["claims"]:
            for citation in claim["citations"]:
                item = by_id[citation["id"]]
                source = self.used[item["memory_source_id"]]
                raw = self.memory.snapshot(source["id"], source["revision"])["content"]
                offset, quote = exact_location(raw, citation["quote"], citation["start_line"])
                citation.update(source_id=source["id"], revision=source["revision"], offset=offset, quote=quote,
                                title=source["title"], scope=source["scope"], boundary=source["boundary"],
                                version=source.get("version", {}))
        self.fresh(result["snapshot_set_id"])
        return result


class ChatStore:
    def __init__(self, path=STATE / "chat.sqlite3", *, recover=False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS conversations(
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS turns(
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    request_id TEXT NOT NULL, question TEXT NOT NULL, status TEXT NOT NULL,
                    phase TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
                    answer TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '',
                    UNIQUE(conversation_id,request_id));
                CREATE INDEX IF NOT EXISTS turns_conversation ON turns(conversation_id,created);
            """)
            if recover:
                db.execute("UPDATE turns SET status='interrupted',phase='服务重启，回答已中断',"
                           "error='问题已保存，请点击重新查证；不会自动重复调用模型',updated=? "
                           "WHERE status IN ('queued','running')", (now(),))

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self):
        identifier, timestamp = uuid.uuid4().hex, now()
        with self.db() as db:
            db.execute("INSERT INTO conversations VALUES(?,?,?,?)", (identifier, "新对话", timestamp, timestamp))
        return self.get(identifier)

    def listing(self, query="", offset=0):
        if len(query) > 100 or offset < 0:
            raise ValueError("检索条件不正确")
        with self.db() as db:
            rows = db.execute("SELECT c.*,EXISTS(SELECT 1 FROM turns t WHERE t.conversation_id=c.id "
                              "AND t.status IN ('queued','running')) active FROM conversations c "
                              "WHERE instr(lower(c.title),lower(?))>0 ORDER BY c.updated DESC,c.id LIMIT 41 OFFSET ?",
                              (query, offset)).fetchall()
            active = db.execute("SELECT conversation_id FROM turns WHERE status IN ('queued','running') LIMIT 1").fetchone()
        return dict(items=[dict(row) for row in rows[:40]], next_offset=offset + 40 if len(rows) > 40 else None,
                    active_id=active[0] if active else None)

    def get(self, identifier):
        with self.db() as db:
            row = db.execute("SELECT * FROM conversations WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise KeyError(identifier)
            turns = [dict(item) for item in db.execute("SELECT * FROM turns WHERE conversation_id=? ORDER BY created,id", (identifier,))]
        for item in turns:
            item["answer"] = json.loads(item["answer"])
        return dict(**dict(row), turns=turns)

    def begin(self, identifier, question, request_id):
        from workbench.import_project import SECRET
        if not isinstance(question, str) or not question.strip() or len(question) > 1000:
            raise ValueError("请输入1至1000字的问题")
        if SECRET.search(question):
            raise ValueError("问题含疑似凭证，请去掉密钥或密码后提问")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9-]{16,64}", request_id):
            raise ValueError("请求标识不正确，请刷新后重试")
        timestamp, turn_id = now(), uuid.uuid4().hex
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM conversations WHERE id=?", (identifier,)).fetchone():
                raise KeyError(identifier)
            existing = db.execute("SELECT id,question FROM turns WHERE conversation_id=? AND request_id=?", (identifier,request_id)).fetchone()
            if existing:
                if existing["question"] != question.strip():
                    raise ValueError("同一请求标识不能用于不同问题")
                return existing["id"], False
            if db.execute("SELECT 1 FROM turns WHERE status IN ('queued','running')").fetchone():
                raise ValueError("有一个问题正在查证，可先查看历史，完成后再发送")
            if db.execute("SELECT count(*) FROM turns WHERE conversation_id=?", (identifier,)).fetchone()[0] >= 50:
                raise ValueError("本会话已达50轮，请新建对话继续；原会话会保留")
            db.execute("INSERT INTO turns(id,conversation_id,request_id,question,status,phase,created,updated) "
                       "VALUES(?,?,?,?,'queued','等待查证',?,?)", (turn_id,identifier,request_id,question.strip(),timestamp,timestamp))
            db.execute("UPDATE conversations SET updated=?,title=CASE WHEN title='新对话' THEN ? ELSE title END WHERE id=?",
                       (timestamp,question.strip()[:36],identifier))
        return turn_id, True

    def update(self, identifier, status, phase, *, answer=None, error=""):
        with self.db() as db:
            db.execute("UPDATE turns SET status=?,phase=?,answer=?,error=?,updated=? WHERE id=?",
                       (status,phase,packed(answer or {}),error,now(),identifier))
            db.execute("UPDATE conversations SET updated=? WHERE id=(SELECT conversation_id FROM turns WHERE id=?)", (now(),identifier))

    def history(self, conversation, current):
        items = []
        for turn in self.get(conversation)["turns"]:
            if turn["id"] == current:
                break
            if turn["status"] == "answered":
                items.extend([dict(role="user",text=turn["question"]),
                              dict(role="assistant",text="\n".join(c["text"] for c in turn["answer"].get("claims",[]))[:2200])])
        return items[-6:]

    def rename(self, identifier, title):
        if not isinstance(title, str) or not title.strip() or len(title) > 80:
            raise ValueError("对话标题需为1至80字")
        self.get(identifier)
        with self.db() as db:
            db.execute("UPDATE conversations SET title=?,updated=? WHERE id=?", (title.strip(),now(),identifier))

    def delete(self, identifier):
        self.get(identifier)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM turns WHERE conversation_id=? AND status IN ('queued','running')", (identifier,)).fetchone():
                raise ValueError("请等本次回答完成后再删除对话")
            db.execute("DELETE FROM conversations WHERE id=?", (identifier,))


def register_chat(app, memory, require, body, *, store=None, runner=None):
    # Lazy creation keeps anonymous requests and unrelated tests out of persistent state.
    lock = threading.Lock()
    def storage():
        nonlocal store
        with lock:
            if store is None:
                store = ChatStore(recover=True)
        return store

    def default_runner(question, history, progress):
        return StudioQuestionEngine(memory,history,progress=progress).run(question)
    runner = runner or default_runner
    tasks = set()

    def guarded(operation):
        try:
            return operation()
        except KeyError:
            raise HTTPException(404,"对话不存在") from None
        except ValueError as error:
            raise HTTPException(409,str(error)) from None

    @app.get("/studio/api/conversations")
    def conversations(request: Request, query: str = "", offset: int = 0):
        require(request)
        return guarded(lambda: storage().listing(query,offset))

    @app.post("/studio/api/conversations")
    async def create(request: Request):
        require(request)
        await body(request,4096)
        return storage().create()

    @app.get("/studio/api/conversations/{identifier}")
    def conversation(request: Request, identifier: str):
        require(request)
        return guarded(lambda: storage().get(identifier))

    @app.post("/studio/api/conversations/{identifier}/title")
    async def rename(request: Request, identifier: str):
        require(request)
        payload = await body(request,4096)
        guarded(lambda: storage().rename(identifier,payload.get("title")))
        return {"ok":True}

    @app.post("/studio/api/conversations/{identifier}/delete")
    async def delete(request: Request, identifier: str):
        require(request)
        await body(request,4096)
        guarded(lambda: storage().delete(identifier))
        return {"ok":True}

    def execute(conversation_id, turn_id, question):
        history = storage().history(conversation_id,turn_id)
        def progress(phase):
            storage().update(turn_id,"running",phase)
        try:
            progress("正在核对资料与来源版本…")
            result = runner(question,history,progress)
            # Only validated answers from the fixed server runner reach the browser.
            public = {key:result.get(key) for key in ("claims","gaps","completed_at","snapshot_set_id","notices","validation","retrieval")}
            public["usage"] = {key:sum(c.get("usage",{}).get(key,0) for c in result.get("model_calls",[]))
                               for key in ("input_tokens","output_tokens","total_tokens")}
            public["model"] = result.get("model",{}).get("model","")
            public["stages"] = [{key:c[key] for key in ("stage","status","input_chars") if key in c} for c in result.get("model_calls",[])]
            storage().update(turn_id,"answered","已核对原文引用",answer=public)
        except QueryError as error:
            storage().update(turn_id,"failed","本次未发布回答",error=str(error))
        except ModelError:
            storage().update(turn_id,"failed","模型请求未完成",error="模型服务暂未完成响应，问题已保留，可重新查证")
        except Exception:
            storage().update(turn_id,"failed","本次查证未完成",error="本地读取或回答校验未完成，未发布未经校验的回答，请重试")

    @app.post("/studio/api/conversations/{identifier}/messages")
    async def send(request: Request, identifier: str):
        require(request)
        payload = await body(request,8192)
        turn_id, created = guarded(lambda: storage().begin(identifier,payload.get("question"),payload.get("request_id")))
        if created:
            task = asyncio.create_task(asyncio.to_thread(execute,identifier,turn_id,payload["question"].strip()))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        return JSONResponse({"id":turn_id,"created":created},status_code=202)
