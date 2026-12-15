"""Network tests use a loopback fixture and synthetic keys, never real providers."""
from contextlib import closing, redirect_stdout
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import model_api


SECRET = "synthetic-test-key-not-a-real-credential"


def completed(text="fixture answer"):
    return {"status": "completed", "model": "fixture-model", "output": [
        {"type": "message", "content": [{"type": "output_text", "text": text}]}],
        "usage": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.server.received.append({"path": self.path, "auth": self.headers.get("Authorization"),
                                     "payload": json.loads(self.rfile.read(int(self.headers["Content-Length"])) )})
        status, content_type, body = self.server.reply
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if status == 302:
            self.send_header("Location", "/redirect-destination")
        self.end_headers()
        self.wfile.write(body)


class ResponsesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.profile = Path(self.tmp.name) / "fixture.local.json"
        self.config = {"schema_version": 1, "protocol": "openai_responses", "model": "fixture-model",
                       "base_url": f"http://127.0.0.1:{self.server.server_port}/vendor/v1",
                       "reasoning_effort": "high", "timeout_seconds": 10,
                       "credential": {"kind": "environment", "variable": "KNOWLEDGE_FIXTURE_KEY"}}
        model_api.write_json(self.profile, self.config)
        env = patch.dict("os.environ", {"KNOWLEDGE_FIXTURE_KEY": SECRET})
        env.start()
        self.addCleanup(env.stop)
        self.server.received = []
        self.reply_json(completed())

    def reply_json(self, value, status=200):
        self.server.reply = (status, "application/json", json.dumps(value).encode())

    def reply_stream(self, *events):
        body = "".join("data: " + json.dumps(e) + "\r\n\r\n" for e in events).encode()
        self.server.reply = (200, "text/event-stream; charset=utf-8", body)

    def call(self):
        return model_api.ResponsesClient(self.profile).complete("Synthetic instructions", "Synthetic question", max_output_tokens=256)

    def test_stream_auth_prefix_store_and_completed_usage(self):
        self.reply_stream({"type": "response.output_text.delta", "delta": "fixture "},
                          {"type": "response.completed", "response": completed()})
        result = self.call()
        self.assertEqual(result["text"], "fixture answer")
        self.assertEqual(result["usage"]["total_tokens"], 15)
        self.assertEqual(len(self.server.received), 1)
        request = self.server.received[0]
        self.assertEqual(request["path"], "/vendor/v1/responses")
        self.assertEqual(request["auth"], "Bearer " + SECRET)
        self.assertIs(request["payload"]["store"], False)
        self.assertIs(request["payload"]["stream"], True)
        self.assertNotIn(SECRET, json.dumps(request["payload"]))
        self.assertNotIn("tools", request["payload"])

    def test_truncated_or_incomplete_stream_is_not_an_answer(self):
        for terminal in (None, {"type": "response.incomplete", "response": {"status": "incomplete"}},
                         {"type": "response.failed", "error": {"message": SECRET}}):
            with self.subTest(terminal=terminal):
                events = [{"type": "response.output_text.delta", "delta": "apparently valid answer"}]
                self.reply_stream(*events, *([terminal] if terminal else []))
                with self.assertRaises(model_api.ModelError) as error:
                    self.call()
                self.assertNotIn(SECRET, str(error.exception))

    def test_redirect_and_error_body_never_leak_or_forward_key(self):
        for status in (302, 401, 429, 500):
            with self.subTest(status=status):
                self.server.received = []
                self.reply_json({"error": SECRET}, status)
                with self.assertRaises(model_api.ModelError) as error:
                    self.call()
                self.assertIn(str(status), str(error.exception))
                self.assertNotIn(SECRET, str(error.exception))
                self.assertEqual(len(self.server.received), 1)

    def test_json_response_and_unexpected_key_echo_is_redacted(self):
        self.reply_json(completed("answer " + SECRET))
        result = self.call()
        self.assertEqual(result["text"], "answer [REDACTED]")

    def test_structured_output_schema_uses_responses_format_without_tools(self):
        schema = {"type":"object","properties":{"claims":{"type":"array","items":{"type":"string"}}},
                  "required":["claims"],"additionalProperties":False}
        model_api.ResponsesClient(self.profile).complete("Return structured evidence", "Synthetic question",
                                                       max_output_tokens=256, output_schema=schema)
        request = self.server.received[0]["payload"]
        self.assertEqual(request["text"]["format"]["schema"],schema)
        self.assertTrue(request["text"]["format"]["strict"])
        self.assertNotIn("tools",request)

    def test_invalid_json_tool_output_and_byte_budget_are_rejected(self):
        self.server.reply = (200, "text/event-stream", b"data: invalid-json\n\n")
        with self.assertRaises(model_api.ModelError):
            self.call()
        self.reply_json({"status": "completed", "output": [{"type": "function_call", "name": "execute"}]})
        with self.assertRaisesRegex(model_api.ModelError, "tool/action"):
            self.call()
        self.reply_stream({"type": "response.completed", "response": completed("x" * 300)})
        with patch.object(model_api, "MAX_RESPONSE_BYTES", 100):
            with self.assertRaisesRegex(model_api.ModelError, "budget"):
                self.call()

    def test_endpoint_validation(self):
        self.assertEqual(model_api.endpoint("https://example.test")[3], "/responses")
        self.assertEqual(model_api.endpoint("https://example.test/v1/responses")[3], "/v1/responses")
        for url in ("http://example.test", "https://key@example.test", "https://example.test?key=secret",
                    "https://example.test#fragment", "file:///private"):
            with self.subTest(url=url), self.assertRaises(model_api.ModelError):
                model_api.endpoint(url)


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.database = self.root / "cc-switch.db"
        self.profile = self.root / "model.local.json"
        self.settings = {"auth": {"OPENAI_API_KEY": SECRET, "tokens": {"ignored": "never-used"}},
                         "config": 'model_provider = "custom"\nmodel = "fixture-model"\n'
                                   'model_reasoning_effort = "high"\n[model_providers.custom]\n'
                                   'base_url = "https://fixture.test"\nwire_api = "responses"\n'}
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("CREATE TABLE providers (id TEXT, name TEXT, app_type TEXT, settings_config TEXT)")
            db.execute("INSERT INTO providers VALUES (?,?,?,?)", ("selected", "Sub2API copy", "codex", json.dumps(self.settings)))
            db.execute("INSERT INTO providers VALUES (?,?,?,?)", ("other", "unselected", "codex", "not valid JSON"))

    def test_scoped_import_keeps_database_unchanged_and_does_not_copy_key(self):
        before = hashlib.sha256(self.database.read_bytes()).digest()
        output = io.StringIO()
        with redirect_stdout(output):
            config = model_api.configure_ccswitch("sub2api copy", self.database, self.profile)
        self.assertEqual(model_api.credentials(config), SECRET)
        self.assertEqual(hashlib.sha256(self.database.read_bytes()).digest(), before)
        self.assertNotIn(SECRET, self.profile.read_text(encoding="utf-8") + output.getvalue())
        self.assertEqual(config["credential"]["provider_id"], "selected")

    def test_endpoint_change_requires_reconfigure_and_key_rotation_works(self):
        config = model_api.configure_ccswitch("Sub2API copy", self.database, self.profile)
        self.settings["auth"]["OPENAI_API_KEY"] = "rotated-synthetic-key"
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE providers SET settings_config=? WHERE id='selected'", (json.dumps(self.settings),))
        self.assertEqual(model_api.credentials(config), "rotated-synthetic-key")
        self.settings["config"] = self.settings["config"].replace("fixture.test", "changed.test")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE providers SET settings_config=? WHERE id='selected'", (json.dumps(self.settings),))
        with self.assertRaisesRegex(model_api.ModelError, "changed"):
            model_api.credentials(config)

    def test_oauth_only_or_proxy_managed_credentials_are_not_used(self):
        for key in (None, "PROXY_MANAGED"):
            settings = {**self.settings, "auth": {"tokens": {"access_token": "ignored"}, "OPENAI_API_KEY": key}}
            with self.subTest(key=key), self.assertRaises(model_api.ModelError):
                model_api.provider_settings({"settings_config": json.dumps(settings)})


if __name__ == "__main__":
    unittest.main()
