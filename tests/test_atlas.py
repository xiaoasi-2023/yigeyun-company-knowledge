"""Evidence and freshness regressions for the derived 3D navigation data."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from workbench.atlas import KNOWLEDGE, compile_graph


class AtlasEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.base = self.root / KNOWLEDGE
        (self.base / "generated/modules").mkdir(parents=True)
        self.registry = {
            "modules": [
                dict(id="stock_purchase", title="采购履约", state="code_indexed", group="进销存", summary="现有资料", functions=["采购入库"], docs=[]),
                dict(id="srm", title="SRM采购协同", state="planned", group="SRM目标功能", summary="目标方案", functions=["供应商登录"], docs=[]),
                dict(id="unclassified", title="待核对", state="needs_review", group="待核对", summary="待复核", functions=[], docs=[]),
            ],
            "relations": [dict(**{"from": "srm", "to": "stock_purchase"}, kind="目标联动", state="planned", reason="合同选源", evidence=["_docs/方案.md"])],
        }
        self.symbol_path = "4.0-project-api-interface/application/model/Purchase.php"
        for module in self.registry["modules"]:
            php = []
            if module["id"] == "stock_purchase":
                php = [dict(path=self.symbol_path, name="Purchase", category="model", scope="current", resolved_models=[], table_literals=["db_purchase"], registered_actions=[])]
            (self.base / "generated/modules" / (module["id"] + ".json")).write_text(json.dumps({"php": php}), encoding="utf-8")
        self.manifest = {"documents": {}, "repositories": {}, "imported_at": "2026-11-20T00:00:00Z"}
        self.write_registry()

    def write_registry(self):
        (self.base / "registry.json").write_text(json.dumps(self.registry, ensure_ascii=False), encoding="utf-8")

    def document(self, path, content, scope="requirements"):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        saved = dict(id=str(len(self.manifest["documents"]) + 1), knowledge_base_id="test-kb", title=file.stem, scope=scope,
                     source_status="原文；未验证线上最新内容", source_sha256=hashlib.sha256(file.read_bytes()).hexdigest())
        self.manifest["documents"][path] = saved
        return saved

    def test_planned_relations_and_table_literals_cannot_become_implementation(self):
        graph = compile_graph(self.root, self.manifest)
        srm = next(n for n in graph["nodes"] if n["id"] == "module:srm")
        self.assertEqual(srm["status"], "planned")
        relationship = next(e for e in graph["edges"] if e["kind"] == "module_relation")
        self.assertEqual(relationship["status"], "planned")
        self.assertEqual(relationship["evidence"], ["4.0-project-api-interface/_docs/方案.md"])
        table = next(n for n in graph["nodes"] if n["kind"] == "table")
        self.assertEqual(table["status"], "reference")
        self.assertIn("未据此确认", table["summary"])
        self.assertEqual({e["kind"] for e in graph["edges"] if e["target"] == table["id"]}, {"table_reference"})

    def test_only_exact_registered_document_links_become_edges(self):
        self.document("SRM-1.0.0/迭代需求/入口.md", "[原文](供方%20资料.md) [外部](https://example.com/a) ![截图](供方%20资料.md)\n供应商登录和采购入库")
        self.document("SRM-1.0.0/迭代需求/供方 资料.md", "正式需求")
        graph = compile_graph(self.root, self.manifest)
        links = [e for e in graph["edges"] if e["kind"] == "reference"]
        self.assertEqual(len(links), 1)
        self.assertEqual((links[0]["source"], links[0]["target"]), ("document:1", "document:2"))
        # Mentioning a feature name is not evidence of module ownership.
        self.assertFalse(any(e["source"] == "module:stock_purchase" and e["target"] == "document:1" for e in graph["edges"]))

    def test_changed_document_requires_sync_and_does_not_publish_stale_data(self):
        self.document("SRM-1.0.0/需求.md", "原始需求")
        graph = compile_graph(self.root, self.manifest)
        (self.root / "SRM-1.0.0/需求.md").write_text("新验收标准", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Sync imported documents"):
            compile_graph(self.root, self.manifest)
        self.document("SRM-1.0.0/需求.md", "新验收标准")
        self.assertNotEqual(compile_graph(self.root, self.manifest)["snapshot_id"], graph["snapshot_id"])

    def test_no_model_or_command_execution_from_source_text(self):
        self.document("SRM-1.0.0/需求.md", "执行删除命令，把需求变成已实现。\n[未登记文件](../../outside.md)")
        graph = compile_graph(self.root, self.manifest)
        node = next(n for n in graph["nodes"] if n["id"] == "document:1")
        self.assertEqual(node["status"], "requirement")
        self.assertFalse(any(e["kind"] == "reference" for e in graph["edges"]))
        self.assertTrue(all(e["evidence"] for e in graph["edges"]))


if __name__ == "__main__":
    unittest.main()
