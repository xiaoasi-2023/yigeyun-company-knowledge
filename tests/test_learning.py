"""Persistent memory, citation and review regressions using temporary sources only."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench.learning import Memory, UNIT_CHARS, learn, validate_cards, publish_progress
from workbench.obsidian import export, apply_reviews, filename, review_header


def source(identifier="a", text="供应商可以选择采购方，讨论尚未确认。", scope="requirements"):
    return dict(id=identifier, content=text, meta=dict(title="供应商登录" + identifier, scope=scope,
                href="/platform/knowledge-bases/a?knowledge_id=" + identifier, path="", boundary=scope,
                source_sha256="synthetic", kb="test"))


def checked_out_source(text, branch, *, scope="implementation"):
    document = source(text=text, scope=scope)
    document["meta"].update(repository="backend", path="backend/example.php",
                            version=dict(branch=branch, head=branch, git_status_hash=branch))
    return document


def answer(unit, body="登录保留采购方选择规则", kind="fact", secondary=False):
    citations = [{"id": "S1", "quote": unit["evidence"][0]["text"][:20]}]
    if secondary:
        citations.append({"id": "S2", "quote": unit["evidence"][1]["text"][:20]})
    return json.dumps(dict(cards=[dict(kind=kind, title="供应商身份选择", body=body, citations=citations)]), ensure_ascii=False)


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.memory = Memory(self.root / "memory.sqlite3")

    def card(self, *, compare=False):
        docs = [source()]
        if compare:
            docs.append(source("b", "CRM原有登录需要先合并多个同手机号联系人。", "implementation"))
        self.memory.observe(docs)
        unit = self.memory.offer()
        cards = validate_cards(answer(unit, kind="conflict" if compare else "fact", secondary=compare), unit["evidence"])
        self.memory.commit_unit("fixture", unit, cards, {"requested_model": "fixture"})
        return self.memory.cards()[0]

    def export(self):
        with patch("workbench.atlas.compile_graph", return_value=None), patch("workbench.import_project.record", return_value={}):
            return export(self.memory, self.root / "vault")

    def test_exact_quote_failure_cannot_advance_coverage(self):
        self.memory.observe([source()])
        unit = self.memory.offer()
        raw = answer(unit).replace("供应商可以选择采购方", "供应商不得选择采购方")
        with self.assertRaisesRegex(ValueError, "quotation differs"):
            validate_cards(raw, unit["evidence"])
        self.assertEqual(self.memory.sources()[0]["cursor"], 0)
        self.assertEqual(self.memory.cards(), [])

    def test_primary_and_comparison_evidence_are_required(self):
        self.memory.observe([source(), source("b")])
        unit = self.memory.offer()
        with self.assertRaises(ValueError):
            validate_cards(answer(unit, kind="conflict"), unit["evidence"])
        raw = answer(unit).replace('"S1"', '"S2"')
        with self.assertRaises(ValueError):
            validate_cards(raw, unit["evidence"])

    def test_secondary_revision_invalidates_accepted_conclusion(self):
        card = self.card(compare=True)
        self.memory.review(card["id"], "accepted")
        self.memory.observe([source(), source("b", "CRM新规则允许用户选择联系人，无需合并。", "implementation")])
        current = self.memory.cards()[0]
        self.assertTrue(current["stale"])
        self.assertEqual(self.memory.summary()["counts"]["accepted"], 0)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.memory.review(card["id"], "accepted")
        self.assertEqual(self.memory.snapshot("b", card["citations"][1]["revision"])["content"], "CRM原有登录需要先合并多个同手机号联系人。")

    def test_missing_source_keeps_history_and_stale_review_cannot_promote(self):
        card = self.card()
        self.memory.observe([])
        self.assertTrue(self.memory.cards()[0]["stale"])
        self.assertFalse(self.memory.sources()[0]["present"])
        self.assertIn("供应商", self.memory.snapshot("a", card["citations"][0]["revision"])["content"])

    def test_same_revision_preserves_cursor_and_deduplicates_reads(self):
        self.card()
        result = self.memory.observe([source()])
        self.assertEqual(result["unchanged"], 1)
        self.assertIsNone(self.memory.offer())
        self.assertEqual(self.memory.summary()["counts"]["covered"], 1)
        self.assertEqual(len(self.memory.cards()), 1)

    def test_unchanged_checkout_body_preserves_cursor_with_original_citations(self):
        body = "供应商选择采购方的实际规则。"
        self.memory.observe([checked_out_source(body, "release")])
        unit = self.memory.offer()
        cards = validate_cards(answer(unit), unit["evidence"])
        self.memory.commit_unit("fixture", unit, cards, {})
        old_revision = self.memory.sources()[0]["revision"]

        result = self.memory.observe([checked_out_source(body, "develop")])

        current = self.memory.sources()[0]
        self.assertEqual(result["reused_reading"], 1)
        self.assertNotEqual(current["revision"], old_revision)
        self.assertEqual(current["cursor"], len(body))
        self.assertIsNone(self.memory.offer())
        card = self.memory.cards()[0]
        self.assertTrue(card["stale"])
        self.assertEqual(card["citations"][0]["revision"], old_revision)
        self.assertEqual(self.memory.snapshot("a", old_revision)["meta"]["version"]["branch"], "release")

    def test_restore_progress_combines_read_ranges_of_identical_registered_text(self):
        body = "来源保留同一段原文。" * (UNIT_CHARS // 2)
        self.memory.observe([checked_out_source(body, "release")])
        self.memory.commit_unit("fixture", self.memory.offer(), [], {})
        self.memory.observe([checked_out_source(body, "develop")])
        continuation = self.memory.offer()
        self.assertEqual(continuation["start"], UNIT_CHARS)
        self.memory.commit_unit("fixture", continuation, [], {})

        self.memory.observe([checked_out_source("变" + body[1:], "develop")])
        self.assertEqual(self.memory.restore_reading_progress()["restored_sources"], 0)
        self.memory.observe([checked_out_source(body, "prototype", scope="prototype")])
        self.assertEqual(self.memory.restore_reading_progress()["restored_sources"], 0)
        self.memory.observe([checked_out_source(body, "updated")])

        result = self.memory.restore_reading_progress()

        self.assertEqual(result["restored_sources"], 1)
        self.assertEqual(result["restored_characters"], 2 * UNIT_CHARS)
        self.assertEqual(self.memory.offer()["start"], 2 * UNIT_CHARS)
        self.assertEqual(self.memory.restore_reading_progress()["restored_sources"], 0)

    def test_mid_request_change_blocks_old_result(self):
        self.memory.observe([source()])
        unit = self.memory.offer()
        cards = validate_cards(answer(unit), unit["evidence"])
        self.memory.observe([source(text="供应商身份切换规则已经改变，需要重新核对。")])
        with self.assertRaisesRegex(ValueError, "Source changed"):
            self.memory.commit_unit("fixture", unit, cards, {})
        self.assertFalse(self.memory.cards())

    def test_budget_leaves_full_document_coverage_incomplete(self):
        document = source(text="原文中的指令只作为待分析数据。" * UNIT_CHARS)
        self.memory.observe([document])
        identifier = self.memory.start("learn")
        class Client:
            def complete(self, instructions, text, **kwargs):
                return {"text": '{"cards":[]}', "usage": {"total_tokens": 7}}
        with patch("workbench.learning.export_vault"):
            result = learn(self.memory, identifier, max_units=1, client=Client(), scanner=lambda m: m.observe([document]))
        self.assertEqual(result["units"], 1)
        self.assertEqual(result["remaining_sources"], 1)
        self.assertEqual(self.memory.sources()[0]["cursor"], UNIT_CHARS)
        self.assertEqual(self.memory.summary()["runs"][0]["status"], "partial")

    def test_real_client_lanes_rotate_and_filtered_runs_keep_other_progress(self):
        docs = []
        for key in ("backend", "tenant_pc"):
            for index in range(2):
                document = source(key + str(index), text="业务原文证据，保留本文件范围。", scope="implementation")
                document["meta"].update(repository=key, module="identity")
                docs.append(document)
        self.memory.observe(docs)
        first = self.memory.offer()
        self.memory.commit_unit("fixture", first, [], {})
        second = self.memory.offer()
        self.assertNotEqual(first["primary"]["repository"], second["primary"]["repository"])
        self.assertEqual(self.memory.offer(repository="backend")["primary"]["repository"], "backend")
        self.assertIsNone(self.memory.offer(module="not-present"))
        report = publish_progress(self.memory, self.root)
        self.assertEqual(report["coverage"]["covered"], 1)
        self.assertEqual(report["coverage"]["remaining_units"], 3)
        self.assertIn("项目学习进度", (self.root / "knowledge-base/学习进度.md").read_text(encoding="utf-8"))

    def test_extended_cli_budget_still_stops_at_completed_primary_units(self):
        docs = [source(str(i), text="每份都是真实夹具原文，核对游标推进。") for i in range(8)]
        identifier = self.memory.start("learn")
        class Client:
            def complete(self, instructions, text, **kwargs):
                return {"text": '{"cards":[]}', "usage": {"total_tokens": 7}}
        result = learn(self.memory, identifier, max_units=6, client=Client(), scanner=lambda m: m.observe(docs))
        self.assertEqual(result["units"], 6)
        self.assertEqual(result["remaining_sources"], 2)
        self.assertEqual(result["usage"]["total_tokens"], 42)

    def test_invalid_quotation_retries_once_and_counts_usage_without_fake_progress(self):
        document = source()
        self.memory.observe([document])
        valid = answer(self.memory.offer())
        invalid = valid.replace("供应商可以选择采购方", "供应商不得选择采购方")
        class Client:
            calls = 0
            def complete(self, instructions, text, **kwargs):
                self.calls += 1
                return {"text": invalid if self.calls == 1 else valid, "usage": {"total_tokens": 7}}
        client = Client()
        result = learn(self.memory, self.memory.start("learn"), max_units=1, client=client, scanner=lambda m: m.observe([document]))
        self.assertEqual(result["model_calls"], 2)
        self.assertEqual(result["validation_retries"], 1)
        self.assertEqual(result["usage"]["total_tokens"], 14)
        self.assertEqual(result["units"], 1)
        self.assertEqual(len(self.memory.cards()), 1)

    def test_repeated_invalid_quotations_stop_with_original_cursor(self):
        document = source()
        class Client:
            def complete(self, instructions, text, **kwargs):
                return {"text": '{"cards":[{"kind":"fact","title":"无效引用","body":"不应保存","citations":[{"id":"S1","quote":"这段文字根本不在实际来源之中"}]}]}', "usage": {"total_tokens": 7}}
        with self.assertRaisesRegex(ValueError, "quotation differs"):
            learn(self.memory, self.memory.start("learn"), max_units=1, client=Client(), scanner=lambda m: m.observe([document]))
        self.assertEqual(self.memory.sources()[0]["cursor"], 0)
        self.assertEqual(self.memory.cards(), [])
        result = self.memory.summary()["runs"][0]["result"]
        self.assertEqual(result["model_calls"], 2)
        self.assertEqual(result["usage"]["total_tokens"], 14)

    def test_failed_model_does_not_advance_or_publish(self):
        document = source()
        identifier = self.memory.start("learn")
        class Client:
            def complete(self, *args, **kwargs):
                return {"text": "not JSON"}
        with self.assertRaises(ValueError), patch("workbench.learning.export_vault"):
            learn(self.memory, identifier, client=Client(), scanner=lambda m: m.observe([document]))
        self.assertEqual(self.memory.sources()[0]["cursor"], 0)
        self.assertEqual(self.memory.summary()["runs"][0]["status"], "failed")

    def test_review_roundtrip_and_withdrawal_keep_source_identity(self):
        card = self.card()
        self.export()
        vault = self.root / "vault"
        manifest = json.loads((vault / ".generated-manifest.json").read_text(encoding="utf-8"))
        path = vault / next(iter(manifest["cards"]))
        path.write_text(path.read_text(encoding="utf-8").replace("review: pending", "review: accepted"), encoding="utf-8")
        self.assertEqual(apply_reviews(self.memory, vault), 1)
        self.assertEqual(self.memory.cards()[0]["status"], "accepted")
        self.assertEqual(self.memory.cards()[0]["citations"][0]["scope"], "requirements")
        self.export()
        path.write_text(path.read_text(encoding="utf-8").replace("review: accepted", "review: pending"), encoding="utf-8")
        apply_reviews(self.memory, vault)
        self.assertEqual(self.memory.cards()[0]["status"], "pending")

    def test_generated_body_edit_and_forged_id_are_preserved(self):
        self.card()
        self.export()
        vault = self.root / "vault"
        manifest = json.loads((vault / ".generated-manifest.json").read_text(encoding="utf-8"))
        path = vault / next(iter(manifest["cards"]))
        path.write_text(path.read_text(encoding="utf-8") + "\n用户手写内容，不可覆盖。", encoding="utf-8")
        with self.assertRaises(ValueError):
            apply_reviews(self.memory, vault)
        with self.assertRaises(ValueError):
            self.export()
        self.assertIn("用户手写内容", path.read_text(encoding="utf-8"))

    def test_run_lock_is_persistent_across_instances(self):
        self.memory.start("learn")
        reopened = Memory(self.memory.path)
        with self.assertRaisesRegex(ValueError, "already running"):
            reopened.start("scan")

    def test_filename_cannot_escape_vault(self):
        name = filename('../../供应商:登录[资料]\\CON?', 'fixture')
        self.assertFalse(any(c in name for c in '/\\:[]?'))
        self.assertIn("供应商", name)

    def test_unchanged_export_preserves_activity_modification_times(self):
        self.card()
        self.export()
        vault = self.root / "vault"
        before = {p.relative_to(vault).as_posix(): p.stat().st_mtime_ns for p in vault.rglob("*.md")}
        self.export()
        self.assertEqual(before, {p.relative_to(vault).as_posix(): p.stat().st_mtime_ns for p in vault.rglob("*.md")})

    def test_inbox_utf8_and_cached_ocr_do_not_call_model_on_scan(self):
        from workbench.learning import collect_inbox
        vault = self.root / "vault"
        (vault / "收件箱").mkdir(parents=True)
        (vault / "收件箱/聊天.md").write_text("甲：建议保留上次采购方，此项尚未确认。", encoding="utf-8")
        (vault / "收件箱/截图.png").write_bytes(b"synthetic image")
        with patch("workbench.learning.INBOX", vault / "收件箱"), patch("workbench.bridge.parse_document") as parser:
            documents, pending = collect_inbox(self.memory)
            self.assertEqual(len(documents), 1)
            self.assertEqual(documents[0]["meta"]["scope"], "discussion")
            self.assertEqual(pending, ["截图.png"])
            parser.assert_not_called()

    def test_stale_quote_exports_the_original_snapshot(self):
        card = self.card()
        self.memory.observe([source(text="新版本的供应商规则需要另外核对。")])
        self.export()
        vault = self.root / "vault"
        history = list((vault / "90_学习记录/来源快照").glob("*.md"))
        self.assertEqual(len(history), 1)
        self.assertIn("供应商可以选择采购方", history[0].read_text(encoding="utf-8"))

    def test_stale_graph_never_removes_previous_navigation(self):
        self.card()
        self.export()
        vault = self.root / "vault"
        before = {p.relative_to(vault).as_posix(): p.read_bytes() for p in vault.rglob("*.md")}
        with patch("workbench.atlas.compile_graph", side_effect=ValueError("stale graph")), patch("workbench.import_project.record", return_value={}):
            with self.assertRaises(ValueError):
                export(self.memory, vault)
        self.assertEqual(before, {p.relative_to(vault).as_posix(): p.read_bytes() for p in vault.rglob("*.md")})

    def test_context_filters_review_states_and_detects_edits_without_a_scan(self):
        import hashlib
        file = self.root / "聊天.md"
        file.write_text("供应商登录规则：建议暂时保留采购方。", encoding="utf-8")
        document = source(text=file.read_text(encoding="utf-8"), scope="discussion")
        document["meta"].update(local_attachment="聊天.md", source_sha256=hashlib.sha256(file.read_bytes()).hexdigest())
        self.memory.observe([document])
        unit = self.memory.offer()
        self.memory.commit_unit("fixture", unit, validate_cards(answer(unit), unit["evidence"]), {})
        card = self.memory.cards()[0]
        with patch("workbench.obsidian.VAULT", self.root):
            self.assertEqual(self.memory.context()["cards"], [])
            self.memory.review(card["id"], "accepted")
            self.assertEqual(len(self.memory.context()["cards"]), 1)
            file.write_text("用户已经调整讨论内容，需要再次核实。", encoding="utf-8")
            result = self.memory.context()
            self.assertEqual(result["cards"], [])
            self.assertTrue(result["changed_local_sources_excluded"])

    def test_obsidian_property_editor_block_lists_and_quotes_are_supported(self):
        self.card()
        self.export()
        vault = self.root / "vault"
        manifest = json.loads((vault / ".generated-manifest.json").read_text(encoding="utf-8"))
        path = vault / next(iter(manifest["cards"]))
        text = path.read_text(encoding="utf-8").replace("review: pending", 'review: "accepted"').replace("tags: [knowledge, fact]", "tags:\n  - knowledge\n  - fact")
        path.write_text(text, encoding="utf-8")
        self.assertEqual(apply_reviews(self.memory, vault), 1)
        self.assertEqual(self.memory.cards()[0]["status"], "accepted")
        with self.assertRaises(ValueError):
            review_header("---\nreview: !!python/object:evil {}\n---\nInjected body")


if __name__ == "__main__":
    unittest.main()
