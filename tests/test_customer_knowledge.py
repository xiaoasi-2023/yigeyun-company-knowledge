import base64
import io
import tempfile
import time
import unittest
from importlib.util import find_spec
from pathlib import Path

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from workbench.customer_knowledge.api import create_app


class CustomerKnowledgeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.token = "LocalFixtureKnowledgeToken123456789"
        self.app = create_app(Path(folder.name) / "documents.sqlite3", token=self.token, start_worker=False)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.admin = {"enterprise_id": 1, "member_id": 11, "role": "admin"}
        self.employee = {"enterprise_id": 1, "member_id": 12, "role": "member"}
        self.other = {"enterprise_id": 2, "member_id": 21, "role": "admin"}

    def command(self, action, payload=None, actor=None, status=200):
        response = self.client.post("/v1/knowledge", headers={"Authorization": "Bearer " + self.token},
                                    json={"action": action, "actor": actor or self.admin, "payload": payload or {}})
        self.assertEqual(response.status_code, status, response.text[:400])
        self.assertEqual(response.json()["code"], status)
        return response.json()["data"]

    def upload(self, content, name="manual.txt"):
        return self.command("upload", {"file": base64.b64encode(content).decode(), "name": name}, status=202)

    def search(self, query, actor=None, conversation=None):
        payload = {"scope": "auto", "query": query}
        if conversation:
            payload["conversation"] = conversation
        return self.command("search", payload, actor)["sources"]

    def test_company_permissions_preview_and_archive(self):
        denied = self.client.post("/v1/knowledge", json={"action": "list", "actor": self.admin, "payload": {}})
        self.assertEqual(denied.status_code, 401)
        self.command("upload", {"name": "manual.txt", "text": "private test"}, self.employee, status=403)
        row = self.upload("报价审批需要销售主管。".encode())
        self.assertEqual(row["status"], "queued")
        self.assertIsNone(row["version_id"])
        self.assertTrue(self.app.state.library.process())
        sources = self.search("报价审批", self.employee)
        self.assertEqual(len(sources), 1)
        self.assertIn("销售主管", sources[0]["excerpt"])
        source = {"id": sources[0]["source_id"]}
        self.assertEqual(self.command("preview", source, self.employee)["locator"], "1")
        self.assertIn("销售主管", base64.b64decode(self.command("original", source)["file"]).decode())
        self.assertEqual(self.search("报价审批", self.other), [])
        self.assertEqual(self.command("list", {}, self.other)["documents"], [])
        self.command("preview", source, self.other, status=404)
        self.command("original", source, self.other, status=404)
        self.command("archive", {"id": row["id"]}, self.employee, status=403)
        self.command("archive", {"id": row["id"]})
        self.assertEqual(self.search("报价审批"), [])
        self.command("preview", source, status=404)

    def test_replace_publishes_atomically_and_retry_keeps_previous(self):
        row = self.upload(b"quoted price: 32")
        duplicate = self.upload(b"quoted price: 32")
        self.assertEqual(row["id"], duplicate["id"])
        self.app.state.library.process()
        original = self.search("price")[0]
        replacement = self.command("replace", {"id": row["id"], "name": "manual.txt", "text": "quoted price: 75",
                                                "expected_version_id": row["latest_version_id"]}, status=202)
        self.assertEqual(self.search("price")[0]["source_id"], original["source_id"])
        self.command("replace", {"id": row["id"], "name": "manual.txt", "text": "quoted price: 80",
                                  "expected_version_id": row["latest_version_id"]}, status=409)
        self.app.state.library.process()
        self.assertIn("75", self.search("price")[0]["excerpt"])
        self.assertIn("32", self.command("preview", {"id": original["source_id"]})["excerpt"])
        failed = self.command("replace", {"id": row["id"], "name": "broken.pdf", "text": "bad pdf",
                                           "expected_version_id": replacement["latest_version_id"]}, status=202)
        self.app.state.library.process()
        self.assertIn("75", self.search("price")[0]["excerpt"])
        self.assertEqual(self.command("list")["documents"][0]["status"], "failed")
        retried = self.command("retry", {"id": row["id"]}, status=202)
        self.assertEqual(retried["latest_version_id"], failed["latest_version_id"])
        self.assertEqual(retried["status"], "queued")
        self.assertNotEqual(retried["latest_version_id"], retried["version_id"])

    def test_conversation_copy_requires_same_member_conversation_and_admin(self):
        self.command("attachment", {"conversation": "room-a", "name": "note.txt", "text": "temporary valve"} )
        self.assertEqual(self.command("list")["documents"], [])
        self.assertEqual(self.search("valve", self.employee, "room-a"), [])
        self.assertEqual(self.search("valve", self.admin, "room-b"), [])
        source = self.search("valve", self.admin, "room-a")[0]
        self.assertEqual(source["scope"], "attachment")
        self.command("preview", {"id": source["source_id"]}, status=404)
        self.command("promote", {"id": source["source_id"], "conversation": "room-a"}, self.employee, status=403)
        self.command("promote", {"id": source["source_id"], "conversation": "room-b"}, status=404)
        self.command("promote", {"id": source["source_id"], "conversation": "room-a"}, status=202)
        self.app.state.library.process()
        self.assertEqual(self.search("valve", self.employee)[0]["scope"], "enterprise")

    def test_pdf_text_returns_real_page_number(self):
        writer = PdfWriter()
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        for text in (b"Order details and delivery on the first page", b"Warranty applies for sixty months"):
            page = writer.add_blank_page(width=300, height=100)
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): writer._add_object(font),
            })})
            contents = DecodedStreamObject()
            contents.set_data(b"BT /F1 14 Tf 5 40 Td (" + text + b") Tj ET")
            page[NameObject("/Contents")] = writer._add_object(contents)
        buffer = io.BytesIO()
        writer.write(buffer)
        self.upload(buffer.getvalue(), "guide.pdf")
        self.app.state.library.process()
        hit = self.search("warranty")[0]
        self.assertEqual(hit["page"], 2)
        self.assertIn("sixty months", hit["excerpt"])

    @unittest.skipUnless(find_spec("openpyxl"), "install the customer knowledge XLSX dependency")
    def test_spreadsheet_citations_include_sheet_and_cell(self):
        from openpyxl import Workbook

        book = Workbook()
        book.active.title = "通用配置"
        book.active.append(["型号", "规格"])
        book.create_sheet("报价系数").append(["文章", "系数"])
        book["报价系数"].append(["光伏电缆", "1.15"])
        output = io.BytesIO()
        book.save(output)
        self.upload(output.getvalue(), "报价手册.xlsx")
        self.app.state.library.process()
        source = self.search("光伏电缆")[0]
        self.assertEqual(source["locator"], "报价系数!A2:B2")
        self.assertIn("1.15", source["excerpt"])

    @unittest.skipUnless(find_spec("rapidocr_onnxruntime"), "install the customer knowledge OCR dependency")
    def test_image_and_scanned_pdf_use_real_ocr(self):
        from PIL import Image, ImageDraw, ImageFont
        from rapidocr_onnxruntime import RapidOCR

        font_path = Path("C:/Windows/Fonts/arial.ttf")
        if not font_path.exists():
            font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
        if not font_path.exists():
            self.skipTest("OCR fixture font unavailable")
        font = ImageFont.truetype(str(font_path), 48)
        image = Image.new("RGB", (900, 200), "white")
        ImageDraw.Draw(image).text((40, 55), "Safety procedure 318", font=font, fill="black")
        self.app.state.library.extractor._recognizer = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        for fmt, name, page in (("PNG", "safety.png", None), ("PDF", "safety.pdf", 1)):
            buf = io.BytesIO()
            image.save(buf, format=fmt)
            row = self.upload(buf.getvalue(), name)
            self.app.state.library.process()
            sources = self.search("procedure")
            found = next(source for source in sources if source["document_id"] == row["id"])
            self.assertEqual(found["page"], page)
            self.assertIn("318", found["excerpt"])

    def test_worker_processes_accepted_upload(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(Path(folder) / "queue.sqlite3", token=self.token)
            with TestClient(app) as client:
                response = client.post("/v1/knowledge", headers={"Authorization": "Bearer " + self.token},
                                       json={"action": "upload", "actor": self.admin,
                                             "payload": {"name": "queue.txt", "text": "background ready"}})
                self.assertEqual(response.status_code, 202)
                for _ in range(40):
                    if app.state.library.documents(type("Actor", (), {"enterprise": 1, "role": "admin"})(),
                                                       {})["documents"][0]["status"] == "ready":
                        break
                    time.sleep(0.05)
                else:
                    self.fail("worker did not finish an accepted upload")
