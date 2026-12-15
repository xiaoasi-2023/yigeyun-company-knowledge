"""Native shell integration boundaries; no running services or model calls."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from workbench.bridge import create_app
from workbench.common import PROJECT_URL, WEB_URL
from workbench.learning import Memory
from workbench.native_portal import patch_backend, patch_frontend
from workbench.studio import project_graph, register


class NativePortalTests(unittest.TestCase):
    def test_empty_company_graph_matches_the_frontend_schema(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            memory = Memory(directory / "memory.sqlite3")
            with patch("workbench.foundation.DIRECTORY", directory):
                graph = project_graph(memory)
            self.assertEqual(graph["schema_version"], 1)
            self.assertEqual(graph["nodes"], [])
            self.assertEqual(graph["edges"], [])
            self.assertEqual(graph["repositories"], {})

    def test_bridge_pages_return_to_original_native_product(self):
        app = create_app({"gateway_token":"fixture", "parser_token":"fixture"})
        with TestClient(app, base_url="http://127.0.0.1:18966", follow_redirects=False) as client:
            self.assertEqual(client.get("/").headers["location"], WEB_URL)
            response = client.get("/studio/")
            self.assertEqual(response.status_code, 307)
            self.assertEqual(response.headers["location"], PROJECT_URL)
            self.assertEqual(client.get("/studio/api/state").status_code, 401)

    def test_native_proxy_identity_is_required_and_never_a_provider_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = FastAPI()
            memory = Memory(Path(temporary) / "memory.sqlite3")
            config = {"gateway_token":"fixture-private", "parser_token":"fixture-parser"}
            register(app, config, memory=memory, graph_builder=lambda m: {"nodes":[]}, dist=Path(temporary) / "dist")
            with TestClient(app) as client:
                self.assertFalse(client.get("/studio/api/session").json()["authenticated"])
                self.assertEqual(client.get("/studio/api/state", headers={"X-Project-Proxy":"wrong"}).status_code, 401)
                result = client.get("/studio/api/state", headers={"X-Project-Proxy":"fixture-private"})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["counts"]["sources"], 0)

    def test_native_patches_are_idempotent_and_keep_chat_and_library_routes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "frontend/src/router/index.ts": '      path: "/platform",\n      children: [\n        {path:"creatChat"},\n        {path:"knowledge-bases"}\n      ]\n',
                "frontend/src/stores/menu.ts": "    { title: '3D 知识大脑', icon: 'zhishiku', path: 'atlas' },\n    { path: 'creatChat' },\n    { path: 'knowledge-bases' },\n",
                "frontend/src/components/menu.vue": "new Set(['creatChat', 'atlas', 'knowledge-bases'])\n    switch (itemPath) {\n    }\n",
                "internal/router/router.go": "\tr.Use(middleware.Auth(params.TenantService, params.UserService, params.TenantMemberService, params.TenantAPIKeyService, params.Config))",
                "internal/router/static.go": (
                    '\t\tc.Header("X-Frame-Options", "SAMEORIGIN")\n'
                    '\t\tc.Header("Content-Security-Policy", "frame-ancestors \'self\'")\n'
                    '\t\t\tsetFrontendCacheHeaders(c.Writer, path)\n'
                    '\t\tsetFrontendCacheHeaders(c.Writer, "/index.html")\n'
                ),
            }
            for name, text in files.items():
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(text, encoding="utf-8")
            patch_frontend(root / "frontend")
            patch_backend(root)
            first = {name:(root/name).read_bytes() for name in files}
            patch_frontend(root / "frontend")
            patch_backend(root)
            self.assertEqual(first, {name:(root/name).read_bytes() for name in files})
            router = (root / "frontend/src/router/index.ts").read_text(encoding="utf-8")
            self.assertIn('path:"creatChat"', router)
            self.assertIn('path:"knowledge-bases"', router)
            self.assertIn('name: "projectWorkspace"', router)
            backend = (root / "internal/router/router.go").read_text(encoding="utf-8")
            self.assertLess(backend.index("r.Use(middleware.Auth"), backend.index("serveProjectStudio"))
            static = (root / "internal/router/static.go").read_text(encoding="utf-8")
            self.assertIn('setProjectWorkspaceFramePolicy(c)\n\t\tsetFrontendCacheHeaders(c.Writer, "/index.html")', static)

    def test_legacy_launcher_opens_native_ui(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("fixture_native_launcher", root / "workbench.py")
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary)
            (state / "frontend/dist").mkdir(parents=True)
            (state / "frontend/dist/index.html").write_text("fixture", encoding="utf-8")
            binary = state / "fixture.exe"
            binary.touch()
            config = {"initialized":True, "agent_setup_version":3, "aes_key":"fixture", "jwt_secret":"fixture", "parser_token":"fixture", "gateway_token":"fixture-private", "email":"fixture@local"}
            with patch.multiple(launcher, STATE=state, SOURCE=state, BACKEND=binary, PYTHON=binary), patch.object(launcher, "local_config", return_value=config), patch.object(launcher, "read_processes", return_value={"bridge":{"pid":1}, "weknora":{"pid":2}}), patch.object(launcher, "owned", return_value=True), patch.object(launcher, "await_service"), patch.object(launcher.webbrowser, "open") as opened:
                result = launcher.start(open_browser=True)
                self.assertEqual(result["url"], WEB_URL)
                opened.assert_called_once_with(WEB_URL)
                environment = launcher.backend_environment(config)
                self.assertEqual(environment["WEKNORA_WEB_DIR"], str(state / "frontend/dist"))
                self.assertEqual(environment["FRONTEND_BASE_URL"], WEB_URL)
                self.assertEqual(environment["PROJECT_BRIDGE_TOKEN"], "fixture-private")
