"""Own-portal permissions, evidence, import and worker checks; temporary data only."""
import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from workbench.learning import Memory, collect_inbox, validate_cards
from workbench.studio import COOKIE, consume_ticket, issue_ticket, register, save_upload, summary


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.memory = Memory(self.root / "memory.sqlite3")
        self.inbox = self.root / "inbox"
        self.vault = self.root / "legacy"
        for target in ("workbench.learning.INBOX", "workbench.studio.INBOX"):
            patcher = patch(target, self.inbox)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("workbench.obsidian.VAULT", self.vault)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = {"gateway_token": "fixture-not-a-real-key", "parser_token": "fixture-parser", "email": "fixture@knowledge.local", "password": "fixture-local"}
        self.app = FastAPI()
        register(self.app, self.config, memory=self.memory, graph_builder=lambda m: {"nodes": []}, worker=self.worker, dist=self.root / "dist")
        self.client = TestClient(self.app, base_url="http://127.0.0.1:18966")
        self.addCleanup(self.client.close)

    @staticmethod
    def worker(memory, identifier, **kwargs):
        memory.progress(identifier, "completed", {"units": 0, "fixture": True})

    def login(self):
        ticket = issue_ticket(self.memory)
        response = self.client.post("/studio/api/session", json={"ticket": ticket})
        self.assertEqual(response.status_code, 200)
        return response

    def document(self, text="供应商可选择采购方，聊天里的建议尚未确认。"):
        return {"id": "fixture", "content": text, "meta": {"title": "供应商讨论", "scope": "discussion", "boundary": "讨论待确认", "path": "", "href": "", "source_sha256": "fixture", "kb": "test"}}

    def make_card(self):
        document = self.document()
        self.memory.observe([document])
        unit = self.memory.offer()
        raw = json.dumps({"cards": [{"kind": "fact", "title": "供应商身份", "body": "讨论保留采购方选择。", "citations": [{"id": "S1", "quote": document["content"]}]}]})
        self.memory.commit_unit("fixture", unit, validate_cards(raw, unit["evidence"]), {})
        return self.memory.cards()[0]

    def test_ticket_is_single_use_and_cookie_is_http_only(self):
        response = self.login()
        cookie = response.headers["set-cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)
        self.assertIn("Path=/studio", cookie)
        ticket = issue_ticket(self.memory)
        self.assertTrue(consume_ticket(self.memory, ticket))
        self.assertFalse(consume_ticket(self.memory, ticket))
        with self.memory.db() as db:
            db.execute("INSERT INTO settings VALUES(?,?)", ("studio_ticket:" + hashlib.sha256(b"expired" * 6).hexdigest(), "0"))
        self.assertFalse(consume_ticket(self.memory, "expired" * 6))

    def test_anonymous_and_tampered_sessions_cannot_read_sources_or_graph(self):
        for url in ("state", "graph", "sources/fixture"):
            self.assertEqual(self.client.get("/studio/api/" + url).status_code, 401)
        self.client.cookies.set(COOKIE, "99999999999.nonce.forged")
        self.assertEqual(self.client.get("/studio/api/state").status_code, 401)
        self.assertFalse(self.client.get("/studio/api/session").json()["authenticated"])

    def test_source_pagination_and_historical_revision_are_exact(self):
        text = "原文长段落及中文换行。\n" * 2000
        self.memory.observe([self.document(text)])
        revision = self.memory.sources()[0]["revision"]
        self.memory.observe([self.document("已修改的讨论内容，需要保留旧版本。")])
        self.login()
        first = self.client.get("/studio/api/sources/fixture", params={"revision": revision}).json()
        self.assertTrue(first["historical"])
        second = self.client.get("/studio/api/sources/fixture", params={"revision": revision, "offset": first["next_offset"]}).json()
        self.assertEqual(first["text"] + second["text"], text)
        self.assertIsNone(second["next_offset"])

    def test_review_persists_and_keeps_discussion_identity(self):
        card = self.make_card()
        self.login()
        response = self.client.post(f"/studio/api/cards/{card['id']}/review", json={"decision": "accepted"})
        self.assertEqual(response.status_code, 200)
        current = self.memory.cards()[0]
        self.assertEqual(current["status"], "accepted")
        self.assertEqual(current["citations"][0]["scope"], "discussion")
        self.memory.observe([self.document("来源修改后，旧规则需要重新核对。")])
        self.assertEqual(self.client.post(f"/studio/api/cards/{card['id']}/review", json={"decision": "accepted"}).status_code, 409)

    def test_historical_attachment_never_points_to_a_new_original(self):
        self.inbox.mkdir()
        file = self.inbox / "讨论.md"
        file.write_text("第一版讨论原文，规则尚未确认。", encoding="utf-8")
        documents, _ = collect_inbox(self.memory)
        self.memory.observe(documents)
        source = self.memory.sources()[0]
        file.write_text("第二版讨论原文，改为重新核对。", encoding="utf-8")
        documents, _ = collect_inbox(self.memory)
        self.memory.observe(documents)
        self.login()
        old = self.client.get("/studio/api/sources/" + source["id"], params={"revision": source["revision"]}).json()
        self.assertTrue(old["historical"])
        self.assertEqual(old["original_url"], "")
        self.assertIn("第一版", old["text"])
        current = self.client.get("/studio/api/sources/" + source["id"]).json()
        self.assertTrue(current["original_url"])
        self.assertEqual(self.client.get(current["original_url"]).status_code, 200)

    def test_unsynchronized_local_edit_blocks_confirmation(self):
        self.inbox.mkdir()
        file = self.inbox / "讨论.md"
        file.write_text(self.document()["content"], encoding="utf-8")
        document = self.document()
        document["meta"].update(local_attachment=file.name, inbox_root="studio", source_sha256=hashlib.sha256(file.read_bytes()).hexdigest())
        self.memory.observe([document])
        unit = self.memory.offer()
        raw = json.dumps({"cards": [{"kind": "fact", "title": "归纳", "body": "采购方选择待确认。", "citations": [{"id": "S1", "quote": document["content"]}]}]})
        self.memory.commit_unit("fixture", unit, validate_cards(raw, unit["evidence"]), {})
        file.write_text("本地正文已经变化，尚未进行扫描。", encoding="utf-8")
        self.login()
        data = self.client.get("/studio/api/state").json()
        self.assertTrue(data["cards"][0]["stale"])
        self.assertEqual(self.client.post(f"/studio/api/cards/{data['cards'][0]['id']}/review", json={"decision": "accepted"}).status_code, 409)
        self.assertEqual(self.memory.cards()[0]["status"], "pending")

    def test_upload_is_queued_discussion_and_path_escape_is_rejected(self):
        self.login()
        response = self.client.post("/studio/api/inbox", json={"name": "聊天.md", "base64": base64.b64encode("甲：这个规则尚待确认，不应当直接作为验收。".encode()).decode()})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["scope"], "discussion")
        self.assertEqual(len(list(self.inbox.glob("*.md"))), 1)
        self.assertEqual(self.memory.sources(), [])
        with patch("workbench.bridge.parse_document") as model:
            documents, pending = collect_inbox(self.memory)
            model.assert_not_called()
        self.assertEqual(documents[0]["meta"]["inbox_root"], "studio")
        self.assertEqual(pending, [])
        for name in ("../escape.md", "C:\\escape.md", "unsafe.exe"):
            with self.assertRaises(ValueError):
                save_upload(self.memory, {"name": name, "base64": "YQ=="})

    def test_normal_empty_notes_do_not_interrupt_scanning(self):
        self.inbox.mkdir()
        (self.inbox / "未写完.md").write_text("\n  \n", encoding="utf-8")
        (self.inbox / "有内容.md").write_text("本次仅保存讨论，不当作正式批准。", encoding="utf-8")
        documents, pending = collect_inbox(self.memory)
        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0]["meta"]["title"], "有内容")
        self.assertEqual(pending, [])

    def test_run_returns_job_and_enforces_exclusive_worker(self):
        with TestClient(self.app, base_url="http://127.0.0.1:18966") as client:
            ticket = issue_ticket(self.memory)
            client.post("/studio/api/session", json={"ticket": ticket})
            response = client.post("/studio/api/runs", json={"kind": "learn", "max_units": 2})
            self.assertEqual(response.status_code, 202)
            self.assertIn("id", response.json())
        # Client shutdown waits for the isolated worker; no model or real sources are used.
        active = self.memory.start("scan")
        self.login()
        self.assertEqual(self.client.post("/studio/api/runs", json={"kind": "scan"}).status_code, 409)
        self.memory.progress(active, "completed", {})

    def test_changed_sources_take_priority_over_initial_backlog(self):
        a, b = self.document(), self.document("第一版实现资料，用于验证更新优先级。")
        b["id"] = "b"
        b["meta"] = dict(b["meta"], title="最后排序的资料", scope="implementation")
        self.memory.observe([a, b])
        self.assertEqual(self.memory.offer()["primary"]["id"], "fixture")
        b["content"] = "实现代码相关资料已经变化，先读它。"
        self.memory.observe([a, b])
        self.assertEqual(self.memory.offer()["primary"]["id"], "b")

    def test_browser_origin_cannot_call_model_gateway_or_cross_site_studio(self):
        from workbench.bridge import create_app
        client = TestClient(create_app(self.config), base_url="http://127.0.0.1:18966")
        self.addCleanup(client.close)
        self.assertEqual(client.post("/responses", headers={"Origin": "http://127.0.0.1:18966"}, json={}).status_code, 403)
        self.assertEqual(client.post("/studio/api/session", headers={"Origin": "https://other.example", "X-Studio-Client": "1"}, json={}).status_code, 403)
        self.assertEqual(client.post("/studio/api/session", json={}).status_code, 403)
        self.assertEqual(client.get("/studio/api/session", headers={"Host": "other.example"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
