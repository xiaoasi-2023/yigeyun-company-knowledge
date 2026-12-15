"""Fresh source boundary tests; all mutations are confined to temporary fixtures."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from knowledge import Knowledge, write_json
from workbench.foundation import Catalog, digest, protected_inventory, protected_verification, source_graph
from workbench.learning import Memory, scan


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        self.owner = self.workspace / "knowledge"
        self.owner.mkdir()
        self.policy = dict(schema_version=1, project_id="fixture", business_roots_read_only=True,
            repositories={"backend": dict(directory="backend", title="API", include=["application"], entries=[]),
                          "tenant_pc": dict(directory="shop", title="店铺", include=["src"], entries=[])},
            offline_requirements="knowledge/inputs/tapd", existing_records="backend/_docs",
            excluded_previous_knowledge=["backend/_docs/knowledge"],
            modules=[dict(id="srm", title="SRM", group="SRM", patterns=["srm"]),
                     *[dict(id=k, title=k, group="系统", patterns=[k]) for k in
                       ("finance", "mes", "stock_purchase", "stock_sales", "crm", "identity", "quote", "platform", "stock_inventory")],
                     dict(id="shared", title="公共", group="系统", patterns=[])])
        self.write("backend/application/v4_0_1/model/CrmGuest.php", "<?php\nnamespace app\\v4_0_1\\model;\nclass CrmGuest { public function read() { return Db::name('crm_contact'); } }\n")
        self.write("backend/application/v4_0_1/shop_api/controller/CrmGuest.php", "<?php\nuse app\\v4_0_1\\model\\CrmGuest;\nclass Guest { public function detail() { return new \\app\\v4_0_1\\model\\CrmGuest(); } }\n")
        self.write("backend/application/v4_0_0/model/Old.php", "<?php // old version\n")
        self.write("backend/_docs/modules/crm/current.md", "# 旧记录\n正确性尚未核对。\n")
        self.write("backend/_docs/knowledge/registry.json", '{"old_knowledge":"should never be imported"}')
        self.write("backend/_docs/tools/must-not-run.py", "raise RuntimeError('business source must not execute')\n")
        self.write("shop/src/views/srm/index.vue", "<template>SRM原型</template>\n")
        self.write("shop/src/api/crm.js", "export function detail() { return request({url:'/CrmGuest/detail'}) }\n")
        self.write("knowledge/inputs/tapd/stories/srm/123.md", "# 供应商需求\n供应商选择采购方。\n")
        write_json(self.owner / "sources.json", self.policy)
        self.git = patch("workbench.foundation.git_metadata", return_value=dict(branch="fixture", head="a"*40, dirty=False, git_status_hash="clean"))
        self.git.start()
        self.addCleanup(self.git.stop)
        self.catalog = Catalog(self.owner / "sources.json", workspace=self.workspace)

    def write(self, relative, text):
        path = self.workspace / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_fresh_scan_never_writes_business_records_or_imports_old_knowledge(self):
        before = protected_inventory(self.workspace, self.policy)
        report = self.catalog.refresh()
        self.assertEqual(before, protected_inventory(self.workspace, self.policy))
        self.assertFalse(any("/knowledge/registry" in e["path"] for e in report["entries"]))
        self.assertTrue((self.owner / "knowledge-base/README.md").is_file())
        self.assertIn("旧AI结论不参与本轮学习", (self.owner / "knowledge-base/README.md").read_text(encoding="utf-8"))

    def test_source_statuses_and_exact_static_locators_are_not_promoted(self):
        report = self.catalog.scan()
        entries = {e["path"]: e for e in report["entries"]}
        self.assertEqual(entries["backend/_docs/modules/crm/current.md"]["lifecycle"], "existing_record_unverified")
        self.assertEqual(entries["shop/src/views/srm/index.vue"]["lifecycle"], "prototype_or_ui_unverified")
        self.assertEqual(entries["backend/application/v4_0_0/model/Old.php"]["scope"], "historical")
        self.assertEqual(entries["knowledge/inputs/tapd/stories/srm/123.md"]["lifecycle"], "requirements_export_offline")
        self.assertEqual(self.catalog.classify("backend/application/srm/controller/Order.php", "source")["lifecycle"], "implementation_source")
        self.catalog.config["modules"].append(dict(id="integration", title="外部集成", group="系统", patterns=["erp"]))
        self.assertEqual(self.catalog.classify("backend/application/common/Erp.php", "source")["module"], "integration")
        graph = source_graph(report)
        imports = [e for e in graph["edges"] if e["kind"] == "import"]
        self.assertTrue(imports)
        for edge in imports:
            self.assertEqual(edge["status"], "reference")
            self.assertIn("#L2@", edge["evidence"][0])
        table = next(n for n in graph["nodes"] if n["kind"] == "table")
        self.assertEqual(table["label"], "crm_contact")
        self.assertEqual(table["status"], "reference")

    def test_credentials_and_legacy_vault_are_not_model_inputs(self):
        self.write("shop/src/bad.js", "const api_key = 'sk-this_is_a_fixture_secret_12345678';")
        self.write("knowledge/obsidian-vault/收件箱/old.md", "旧知识不得悄悄恢复。")
        result = self.catalog.scan(include_content=True)
        self.assertTrue(any(e["reason"] == "credential_like_content" for e in result["omitted"]))
        self.assertFalse(any("bad.js" in d["meta"]["path"] for d in self.catalog.documents()))
        memory = Memory(self.owner / "state/memory.sqlite3")
        with patch("workbench.foundation.Catalog", return_value=self.catalog), patch("workbench.learning.INBOX", self.owner / "收件箱"), \
             patch("workbench.learning.subprocess.run", side_effect=AssertionError("legacy command executed")), \
             patch("workbench.verify.LocalAPI", side_effect=AssertionError("legacy import used")):
            scan(memory)
        self.assertFalse(any("old.md" in s["title"] for s in memory.sources()))
        self.assertEqual(memory.cards(), [])

    def test_output_escape_and_write_policy_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "inside"):
            Catalog(self.owner / "sources.json", workspace=self.workspace, output=self.workspace / "backend/new")
        self.policy["business_roots_read_only"] = False
        write_json(self.owner / "sources.json", self.policy)
        with self.assertRaisesRegex(ValueError, "read-only"):
            Catalog(self.owner / "sources.json", workspace=self.workspace)

    def test_code_only_policy_withdraws_documents_and_keeps_code_available(self):
        memory = Memory(self.owner / "state/memory.sqlite3")
        memory.observe(self.catalog.documents())
        self.write("backend/application/README.md", "# 目录说明，不进入代码学习\n")
        self.write("knowledge/inputs/schema/old.md", "# 旧结构观察\n")
        self.policy["code_only"] = True
        self.policy.pop("offline_requirements")
        self.policy.pop("existing_records")
        write_json(self.owner / "sources.json", self.policy)
        catalog = Catalog(self.owner / "sources.json", workspace=self.workspace)
        original = Path.read_bytes

        def read_code_only(path):
            if "/inputs/" in path.as_posix() or "/_docs/" in path.as_posix() or path.suffix == ".md":
                raise AssertionError("Non-code learning source was opened")
            return original(path)

        with patch.object(Path, "read_bytes", read_code_only), \
             patch("workbench.foundation.Catalog", return_value=catalog), \
             patch("workbench.learning.collect_inbox", side_effect=AssertionError("Document inbox was read")):
            result = scan(memory, synchronize=False)

        active = [source for source in memory.sources() if source["present"]]
        self.assertGreater(result["missing"], 0)
        self.assertTrue(active)
        self.assertTrue(all(source["path"].endswith((".php", ".js", ".vue")) for source in active))
        self.assertTrue(any(source["path"].endswith("/model/CrmGuest.php") for source in active))
        self.assertFalse(any(source["scope"] in {"requirements", "records", "schema", "discussion"} for source in active))

    def test_business_exports_are_not_read_indexed_or_offered_as_learning_context(self):
        exports=['backend/_docs/repair_data.json','backend/_docs/repair_fixtures.json',
                 'backend/application/index/controller/Maintenance.php']
        for path in exports:self.write(path,'{"business_export_marker":"PRIVATEEXPORTONLYZXQ947362"}\n')
        self.write('backend/_docs/schema_current.json','{"schema_marker":"column-metadata"}\n')
        self.policy['excluded_business_exports']=exports
        write_json(self.owner/'sources.json',self.policy)
        catalog=Catalog(self.owner/'sources.json',workspace=self.workspace)
        original=Path.read_bytes
        excluded={(self.workspace/path).resolve() for path in exports}
        def guarded_read(path):
            if path.resolve() in excluded:raise AssertionError('Excluded business export was opened')
            return original(path)
        before=protected_inventory(self.workspace,self.policy)
        with patch.object(Path,'read_bytes',guarded_read):
            documents=catalog.documents()
            self.assertFalse(any(item['meta']['path'] in exports for item in documents))
            self.assertTrue(any(item['meta']['path'].endswith('/schema_current.json') for item in documents))
            memory=Memory(self.owner/'state/memory.sqlite3')
            with patch('workbench.foundation.Catalog',return_value=catalog),patch('workbench.learning.INBOX',self.owner/'收件箱'):
                scan(memory)
                config=self.owner/'config.json'
                write_json(self.owner/'inputs/online-sources.json',{'sources':[]})
                write_json(config,dict(workspace='..',project_id='fixture',backend='backend',knowledge='knowledge/knowledge-base',
                    source_mode='readonly_foundation',requirements='knowledge/inputs/tapd',
                    source_catalog='knowledge/inputs/online-sources.json',max_file_bytes=4000000,chunk_lines=70,chunk_overlap=10))
                knowledge=Knowledge(config)
                with patch('knowledge.git_state',return_value=dict(branch='fixture',head='a'*40,dirty=False,git_status_hash='clean')):
                    knowledge.build()
                    self.assertEqual(knowledge.search('PRIVATEEXPORTONLYZXQ947362')['items'],[])
            self.assertFalse(any(source['path'] in exports for source in memory.sources() if source['present']))
        self.assertEqual(before,protected_inventory(self.workspace,self.policy))

    def test_same_bytes_on_new_branch_produce_a_new_learning_revision(self):
        memory = Memory(self.owner / "memory.sqlite3")
        memory.observe(self.catalog.documents())
        old = {s["id"]: s["revision"] for s in memory.sources()}
        with patch("workbench.foundation.git_metadata", return_value=dict(branch="other", head="b"*40, dirty=False, git_status_hash="clean")):
            memory.observe(self.catalog.documents())
        for source in memory.sources():
            if source["repository"]:
                self.assertNotEqual(source["revision"], old[source["id"]])

    def test_new_cli_build_search_read_and_freshness_use_only_rebuilt_sources(self):
        write_json(self.owner / "inputs/online-sources.json", {"sources": []})
        config = self.owner / "config.json"
        write_json(config, dict(workspace="..", project_id="fixture", backend="backend",
            knowledge="knowledge/knowledge-base", source_mode="readonly_foundation",
            requirements="knowledge/inputs/tapd", source_catalog="knowledge/inputs/online-sources.json",
            max_file_bytes=4000000, chunk_lines=70, chunk_overlap=10))
        before = protected_inventory(self.workspace, self.policy)
        self.catalog.refresh()
        k = Knowledge(config)
        baseline = dict(branch="fixture", head="a"*40, dirty=False, git_status_hash="clean")
        with patch("knowledge.git_state", return_value=baseline):
            build = k.build()
            self.assertGreater(build["file_count"], 0)
            requirement = k.search("供应商选择采购方")["items"][0]
            self.assertEqual(requirement["lifecycle"], "requirements_export_offline")
            self.assertEqual(requirement["source_id"], "tapd:project-fixture")
            evidence = k.search("crm_contact")["items"][0]["evidence_id"]
            self.assertIn("crm_contact", k.read(evidence)["item"]["text"])
            self.assertEqual(k.search("should never be imported")["items"], [])
            self.assertTrue(k.compare(k.active()[1])["fresh"])
            self.assertEqual(before, protected_inventory(self.workspace, self.policy))
            self.write("backend/application/v4_0_1/model/CrmGuest.php", "<?php // same commit, changed content\n")
            self.assertFalse(k.compare(k.active()[1])["fresh"])

    def test_authorized_legacy_removal_cannot_hide_changes_to_other_records(self):
        before = protected_inventory(self.workspace, self.policy)
        write_json(self.catalog.output / "protected-baseline.json", {"files": before})
        path = "backend/_docs/knowledge/registry.json"
        (self.workspace / path).unlink()
        write_json(self.catalog.output / "authorized-removals.json", dict(status="deleted", files={path: before[path]}))
        result = protected_verification(self.catalog)
        self.assertTrue(result["unchanged"])
        self.assertEqual(result["authorized_removed_files"], 1)
        self.write("backend/_docs/modules/crm/current.md", "不能被旧目录删除例外掩盖。")
        self.assertEqual(protected_verification(self.catalog)["changed"], ["backend/_docs/modules/crm/current.md"])
        outside = "backend/_docs/modules/crm/current.md"
        write_json(self.catalog.output / "authorized-removals.json", dict(status="deleted", files={outside: before[outside]}))
        with self.assertRaisesRegex(ValueError, "escaped"):
            protected_verification(self.catalog)


if __name__ == "__main__":
    unittest.main()
