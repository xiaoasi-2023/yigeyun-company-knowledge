"""Extract searchable text with coordinates that can be opened in the original."""

import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePath


EXTENSIONS = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain",
    ".md": "text/plain",
}
MAX_PAGES = 120
MAX_SCAN_PAGES = 12
MAX_CELLS = 100_000
MAX_UNCOMPRESSED_XLSX = 80 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_EXTRACTED_CHARS = 500_000


class Unreadable(ValueError):
    """Stable, user-facing extraction error code."""


@dataclass(frozen=True)
class Part:
    locator: str
    text: str
    page: int | None = None


class Extractor:
    def __init__(self):
        self._recognizer = None

    def recognize(self, image):
        import numpy as np
        from rapidocr_onnxruntime import RapidOCR

        if self._recognizer is None:
            self._recognizer = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        results, _ = self._recognizer(np.array(image.convert("RGB"))[:, :, ::-1])
        return "\n".join(row[1] for row in (results or []))

    def pdf(self, data):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise Unreadable("encrypted")
        if len(reader.pages) > MAX_PAGES:
            raise Unreadable("page_limit")
        scans = []
        for index, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            if text and (len(text) >= 20 or not page.images):
                yield Part(str(index), text, index)
            else:
                scans.append((index, text))
        if scans:
            import pypdfium2 as pdfium

            with pdfium.PdfDocument(data) as rendered:
                for index, fallback in scans[:MAX_SCAN_PAGES]:
                    page = rendered[index - 1]
                    try:
                        width, height = page.get_size()
                        scale = min(2.2, 2200 / max(width, height, 1))
                        bitmap = page.render(scale=scale)
                        try:
                            text = self.recognize(bitmap.to_pil()) or fallback
                        finally:
                            bitmap.close()
                    finally:
                        page.close()
                    yield Part(str(index), text, index)
            for index, fallback in scans[MAX_SCAN_PAGES:]:
                yield Part(str(index), fallback, index)

    def image(self, data, suffix):
        from PIL import Image, ImageOps

        formats = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
        with Image.open(io.BytesIO(data)) as image:
            if image.format != formats[suffix]:
                raise Unreadable("invalid_format")
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise Unreadable("image_limit")
            fitted = ImageOps.exif_transpose(image)
            fitted.thumbnail((2400, 2400))
            yield Part("OCR", self.recognize(fitted))

    def extract(self, filename, data):
        suffix = PurePath(filename).suffix.lower()
        if suffix == ".pdf":
            source = self.pdf(data)
        elif suffix == ".xlsx":
            source = spreadsheet(data)
        elif suffix in {".txt", ".md"}:
            source = (Part(str(number), paragraph) for number, paragraph in
                      enumerate(re.split(r"\n\s*\n", data.decode("utf-8-sig")), 1))
        else:
            source = self.image(data, suffix)

        parts, unread = [], []
        remaining = MAX_EXTRACTED_CHARS
        for part in source:
            text = re.sub(r"[^\S\n]+", " ", part.text.replace("\x00", "")).strip()
            if not text:
                if part.page is not None:
                    unread.append(part.locator)
                continue
            for start in range(0, min(len(text), remaining), 1200):
                excerpt = text[start:min(start + 1400, remaining)]
                parts.append(Part(part.locator, excerpt, part.page))
            remaining -= len(text)
            if remaining < 0:
                unread.append("text_limit")
                break
        if not parts:
            raise Unreadable("no_text")
        return parts, unread


def spreadsheet(data):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_UNCOMPRESSED_XLSX:
            raise Unreadable("workbook_limit")
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    scanned = 0
    try:
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            header = ""
            sheet.reset_dimensions()
            for count, cells in enumerate(sheet.iter_rows(values_only=True), 1):
                scanned += max(1, len(cells))
                if scanned > MAX_CELLS:
                    raise Unreadable("workbook_limit")
                values = [(column, str(value).strip()[:650]) for column, value in enumerate(cells, 1)
                          if value is not None and str(value).strip()]
                if values:
                    row = "  ".join(f"{get_column_letter(column)}{count} {value}" for column, value in values)
                    locator = f"{sheet.title}!{get_column_letter(values[0][0])}{count}:{get_column_letter(values[-1][0])}{count}"
                    yield Part(locator, f"{sheet.title}\n{header}\n{row}")
                    if not header:
                        header = row[:650]
    finally:
        book.close()
