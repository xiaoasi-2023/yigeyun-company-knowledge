"""Integrated chat: persistence, bounded evidence, source identities and HTTP access."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ask import QueryError, packed
from model_api import ModelError
from test_ask import FixtureClient, FixtureKnowledge, REQ, CODE, plan
from workbench.chat import ChatStore, StudioQuestionEngine, exact_location
from workbench.learning import Memory, validate_cards
from workbench.studio import issue_ticket, register
from workbench.topics import read_topic, topic_files


class TemporaryCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)


class ConversationStoreTests(TemporaryCase):
    def setUp(self):
        super().setUp()
        self.store = ChatStore(self.root / "chat.sqlite3")
        self.conversation = self.store.create()["id"]

    def begin(self, question="供应商登录的规则是什么？", conversation=None):
        return self.store.begin(conversation or self.conversation, question, uuid.uuid4().hex)[0]

    def test_idempotency_global_exclusion_and_recovery_do_not_retry(self):
        request_id = uuid.uuid4().hex
        first = self.store.begin(self.conversation, "供应商登录", request_id)
        self.assertTrue(first[1])
        self.assertEqual(self.store.begin(self.conversation, "供应商登录", request_id), (first[0], False))
        with self.assertRaises(ValueError):
            self.store.begin(self.conversation, "另一个问题", request_id)
        second = self.store.create()["id"]
        with self.assertRaisesRegex(ValueError, "正在查证"):
            self.begin(conversation=second)
        with self.assertRaises(ValueError):
            self.store.delete(self.conversation)
        # Unrelated connections cannot interrupt an active provider request.
        self.assertEqual(ChatStore(self.store.path).get(self.conversation)["turns"][0]["status"], "queued")
        recovered = ChatStore(self.store.path, recover=True)
        turn = recovered.get(self.conversation)["turns"][0]
        self.assertEqual(turn["status"], "interrupted")
        self.assertIn("不会自动", turn["error"])
        self.assertEqual(recovered.begin(self.conversation, "供应商登录", request_id), (first[0], False))

    def test_history_is_bounded_successful_pairs_and_queries_preserve_database(self):
        for index in range(5):
            turn = self.begin("规则追问" + str(index))
            self.store.update(turn, "answered", "已核对", answer={"claims": [{"text": "本轮分析" + str(index)}]})
        failed = self.begin("失败内容不成为上下文")
        self.store.update(failed, "failed", "未完成", error="不可用")
        current = self.begin("接着问")
        before = self.store.path.read_bytes()
        history = self.store.history(self.conversation, current)
        self.assertEqual(len(history), 6)
        self.assertEqual(history[0]["text"], "规则追问2")
        self.assertNotIn("失败内容", packed(history))
        self.assertEqual(self.store.listing("匹配不到")["active_id"], self.conversation)
        self.store.get(self.conversation)
        self.assertEqual(before, self.store.path.read_bytes())

    def test_pagination_title_and_delete_leave_learning_outside_chat(self):
        for index in range(43):
            identifier = self.store.create()["id"]
            self.store.rename(identifier, "测试会话" + str(index))
        first = self.store.listing("测试会话")
        second = self.store.listing("测试会话", first["next_offset"])
        self.assertEqual((len(first["items"]),len(second["items"])), (40,3))
        self.assertFalse({c["id"] for c in first["items"]} & {c["id"] for c in second["items"]})
        turn = self.begin()
        self.store.update(turn, "answered", "完成", answer={"claims": []})
        self.store.rename(self.conversation, "供应商登录核对")
        self.assertEqual(ChatStore(self.store.path).get(self.conversation)["title"], "供应商登录核对")
        self.store.delete(self.conversation)
        with self.assertRaises(KeyError):
            self.store.get(self.conversation)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM turns WHERE id=?", (turn,)).fetchone()[0], 0)


class EvidenceChatTests(TemporaryCase):
    def setUp(self):
        super().setUp()
        self.knowledge = FixtureKnowledge(self.root)
        self.memory = Memory(self.root / "memory.sqlite3")
        self.documents = []
        for name, scope, lifecycle, text in (("req","requirements","requirements_export_offline",REQ),
                                             ("code","implementation","implementation_source","<?php\n" + CODE)):
            self.documents.append(dict(id=name,content="\n" * 39 + text,meta=dict(
                title=name,path=name + ".txt",href="",scope=scope,lifecycle=lifecycle,
                boundary="离线需求" if name == "req" else "当前源码",source_sha256="b" * 64,
                module="srm" if name == "req" else "crm_portal",version={"head":"fixture"})))
        self.memory.observe(self.documents)
        patcher = patch("workbench.studio.source_current", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def engine(self, client=None, history=()):
        engine = StudioQuestionEngine(self.memory,history,knowledge=self.knowledge,client=client or FixtureClient())
        engine.symbol_lookup = lambda query,manifest: []
        return engine

    def test_followup_disambiguates_but_retrieves_fresh_originals_without_learning_writes(self):
        before = self.memory.path.read_bytes()
        client = FixtureClient()
        history = [dict(role="user" if i % 2 == 0 else "assistant",text="之前讨论供应商" + str(i)) for i in range(8)]
        result = self.engine(client,history).run("那能复用吗？")
        self.assertEqual(client.calls[0]["input"]["conversation_context"], history[-6:])
        self.assertIn("之前回答必须重新查证", client.calls[1]["instructions"])
        schema = client.calls[1]["output_schema"]["properties"]["claims"]["items"]
        self.assertEqual(schema["properties"]["citations"]["maxItems"],6)
        self.assertEqual(schema["properties"]["kind"]["enum"],list(__import__("ask").LABELS))
        self.assertGreater(len(self.knowledge.search_calls), 0)
        self.assertEqual(self.memory.path.read_bytes(), before)
        self.assertFalse(result["validation"]["business_acceptance"])
        for claim in result["claims"]:
            for citation in claim["citations"]:
                raw = self.memory.snapshot(citation["source_id"],citation["revision"])["content"]
                self.assertEqual(raw[citation["offset"]:citation["offset"]+len(citation["quote"])], citation["quote"])

    def test_pending_card_is_navigation_only_and_origin_scope_is_preserved(self):
        unit = self.memory.offer(scope="requirements")
        body = "供应商神奇规则已全部通过生产验收，这是故意错误的候选结论。"
        raw = packed({"cards":[dict(kind="fact",title="供应商账号导航",body=body,citations=[dict(id="S1",quote=REQ)])]})
        self.memory.commit_unit("fixture",unit,validate_cards(raw,unit["evidence"]),{})
        client = FixtureClient()
        result = self.engine(client).run("供应商登录")
        self.assertEqual(client.calls[0]["input"]["learning_navigation"][0]["review_status"], "pending")
        self.assertNotIn(body, packed(client.calls))
        self.assertEqual(result["claims"][0]["citations"][0]["scope"], "requirements")
        self.assertLessEqual(result["retrieval"]["evidence_count"], 12)
        self.assertLessEqual(result["retrieval"]["evidence_payload_chars"], 32000)

    def test_new_discussion_can_be_read_but_cannot_be_promoted_to_implementation(self):
        discussion = dict(id="inbox",content="供应商截图里的讨论建议尚未确认，不应当直接作为验收。",meta=dict(
            title="供应商聊天",scope="discussion",boundary="讨论待确认",path="",href="",local_attachment="chat.md",source_sha256="c" * 64))
        self.memory.observe([*self.documents,discussion])
        self.knowledge.items.clear()
        claim = dict(kind="implementation",text="功能已实施",citations=[dict(id="E1",quote=discussion["content"])])
        with self.assertRaisesRegex(QueryError,"结论标签"):
            self.engine(FixtureClient([plan(),dict(claims=[claim],gaps=[])])).run("供应商聊天")
        claim["kind"] = "document"
        client = FixtureClient([plan(),dict(claims=[claim],gaps=[])])
        result = self.engine(client).run("供应商聊天")
        self.assertEqual(result["claims"][0]["citations"][0]["scope"], "discussion")
        self.assertEqual(client.calls[1]["input"]["evidence"][0]["source_boundary"], "讨论待确认")

    def test_memory_revision_change_during_answer_and_unaligned_index_are_rejected(self):
        def change(count):
            if count == 2:
                docs = deepcopy(self.documents)
                docs[0]["content"] += "新修订"
                self.memory.observe(docs)
        with self.assertRaisesRegex(QueryError,"资料已变化"):
            self.engine(FixtureClient(after_call=change)).run("供应商登录")
        self.memory.observe(self.documents)
        self.knowledge.items["供应商账号"][0]["sha256"] = "c" * 64
        client = FixtureClient()
        with self.assertRaisesRegex(QueryError,"版本对齐"):
            self.engine(client).run("供应商登录")
        self.assertEqual(len(client.calls),1)

    def test_normalized_quote_maps_to_exact_crcrlf_source_and_expected_line(self):
        raw = "标题\r\r\n供应商使用独立账号\r\r\n可选择采购方及供应商身份。\r\r\n"
        offset,quote = exact_location(raw,"供应商使用独立账号\n可选择采购方及供应商身份。",2)
        self.assertEqual(raw[offset:offset+len(quote)],quote)
        self.assertIn("\r\r\n",quote)
        with self.assertRaises(QueryError):
            exact_location(raw,"供应商使用独立账号",3)


class ChatRoutesTests(TemporaryCase):
    def setUp(self):
        super().setUp()
        self.memory = Memory(self.root / "memory.sqlite3")
        self.store = ChatStore(self.root / "chat.sqlite3")
        self.calls = []
        self.entered, self.release = threading.Event(),threading.Event()
        self.release.set()
        self.failure = None
        self.config = dict(gateway_token="fixture-session",email="fixture@local",password="fixture-password")
        self.app = FastAPI()
        register(self.app,self.config,memory=self.memory,graph_builder=lambda _: {},dist=self.root / "dist",
                 chat_store=self.store,chat_runner=self.runner)

    def runner(self, question, history, progress):
        self.calls.append((question,history))
        self.entered.set()
        if not self.release.wait(3):
            raise RuntimeError("fixture timeout")
        if self.failure:
            raise self.failure
        progress("正在回读夹具原文")
        return dict(claims=[dict(kind="document",text="夹具分析待核",citations=[])],gaps=[],notices=[],
                    model=dict(model="fixture"),model_calls=[dict(stage="answer",status="completed",usage=dict(total_tokens=5))])

    def login(self, client):
        client.post("/studio/api/session",json={"ticket":issue_ticket(self.memory)})

    def wait_turn(self, client, identifier):
        for _ in range(100):
            data = client.get("/studio/api/conversations/" + identifier).json()
            if data["turns"][-1]["status"] in {"answered","failed"}:
                return data["turns"][-1]
            time.sleep(.01)
        self.fail("fixture background task did not finish")

    def test_all_new_routes_require_session_and_polling_never_calls_provider(self):
        with TestClient(self.app) as client:
            for path in ("conversations","conversations/unknown","topics","topics/architecture"):
                self.assertEqual(client.get("/studio/api/" + path).status_code,401)
            for path in ("conversations","conversations/unknown/messages","conversations/unknown/title","conversations/unknown/delete"):
                self.assertEqual(client.post("/studio/api/" + path,json={}).status_code,401)
            self.login(client)
            identifier = client.post("/studio/api/conversations",json={}).json()["id"]
            for _ in range(3):
                client.get("/studio/api/conversations")
                client.get("/studio/api/conversations/" + identifier)
            self.assertEqual(self.calls,[])

    def test_duplicate_message_one_provider_run_and_followup_uses_saved_history(self):
        with TestClient(self.app) as client:
            self.login(client)
            identifier = client.post("/studio/api/conversations",json={}).json()["id"]
            self.release.clear()
            try:
                payload = dict(question="第一问",request_id=uuid.uuid4().hex)
                url = "/studio/api/conversations/" + identifier + "/messages"
                first = client.post(url,json=payload)
                self.assertEqual(first.status_code,202)
                self.assertTrue(self.entered.wait(1))
                duplicate = client.post(url,json=payload).json()
                self.assertEqual(first.json()["id"],duplicate["id"])
                self.assertFalse(duplicate["created"])
                self.assertEqual(len(self.calls),1)
                self.assertEqual(client.post(url,json=dict(question="并发第二问",request_id=uuid.uuid4().hex)).status_code,409)
            finally:
                self.release.set()
            self.assertEqual(self.wait_turn(client,identifier)["status"],"answered")
            client.post(url,json=dict(question="追问",request_id=uuid.uuid4().hex))
            self.wait_turn(client,identifier)
            self.assertEqual(self.calls[1][1][0]["text"],"第一问")
            self.assertEqual(self.memory.cards(),[])
            self.assertEqual(ChatStore(self.store.path).get(identifier)["turns"][-1]["status"],"answered")

    def test_failure_never_returns_provider_exception_or_source_data(self):
        with TestClient(self.app) as client:
            self.login(client)
            identifier = client.post("/studio/api/conversations",json={}).json()["id"]
            for failure in (ModelError("secret-fixture-endpoint"),RuntimeError("private-source-content")):
                self.failure = failure
                client.post("/studio/api/conversations/"+identifier+"/messages",json=dict(question="测试失败",request_id=uuid.uuid4().hex))
                turn = self.wait_turn(client,identifier)
                self.assertEqual(turn["status"],"failed")
                self.assertEqual(turn["answer"],{})
                self.assertNotIn(str(failure),packed(turn))


class TopicTests(TemporaryCase):
    def test_only_allowlisted_topics_and_registered_sources_are_read(self):
        root = self.root / "knowledge"
        topics = root / "knowledge-base/topics"
        topics.mkdir(parents=True)
        document = self.root / "code/供应商.txt"
        document.parent.mkdir()
        document.write_text("第一行\n供应商原文\n",encoding="utf-8")
        memory = Memory(self.root / "memory.sqlite3")
        memory.observe([dict(id="source",content=document.read_text(encoding="utf-8"),meta=dict(
            title="供应商原文",scope="implementation",path="code/供应商.txt",source_sha256="fixture"))])
        (topics / "srm.md").write_text("# 采购协同\n\n[原文](../../../code/供应商.txt#L2)\n"
                                       "[架构](../architecture.md)\n[逃逸](../../../../private.txt)\n",encoding="utf-8")
        (root / "knowledge-base/architecture.md").write_text("# 架构\n",encoding="utf-8")
        result = read_topic(memory,"srm",root)
        self.assertEqual(len(result["references"]),2)
        self.assertEqual(result["references"][0]["source_id"],"source")
        self.assertEqual(result["references"][0]["offset"],4)
        self.assertEqual(result["references"][1]["topic"],"architecture")
        self.assertEqual(set(topic_files(root)),{"srm","architecture"})
        with self.assertRaises(KeyError):
            read_topic(memory,"../../private",root)


if __name__ == "__main__":
    unittest.main()
