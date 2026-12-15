"""Create clearly synthetic text, PDF and chat-image fixtures for a local smoke test."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from workbench.common import STATE

SAMPLES = STATE / "samples"


def create_samples():
    SAMPLES.mkdir(parents=True, exist_ok=True)
    pdf_directory = SAMPLES / "output/pdf"
    pdf_directory.mkdir(parents=True, exist_ok=True)
    text = ("# 合成体验资料：采购身份选择\n\n状态：合成演示，不是项目需求。\n\n"
            "本示例的供应商账号可关联两个采购方。登录后先选采购方，再选对应身份。\n"
            "示例验收码：DEMO-4826。真实项目规则必须回读 TAPD 原始需求。\n")
    (SAMPLES / "体验说明.md").write_text(text, encoding="utf-8")
    writer = PdfWriter()
    for page_number, lines in enumerate((
        ["SYNTHETIC DEMO ONLY", "Buyer selection: a demo account may choose among two buyers.", "Validation code: DEMO-4826."],
        ["SYNTHETIC DEMO ONLY", "A discussion is not an approved requirement.", "Acceptance must refer to the original requirement."],
    ), 1):
        page = writer.add_blank_page(width=595, height=842)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        drawing = "BT /F1 14 Tf 48 760 Td " + " ".join(f"({line}) Tj 0 -30 Td" for line in lines) + f" (Page {page_number}) Tj ET"
        stream = DecodedStreamObject()
        stream.set_data(drawing.encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with (pdf_directory / "demo-text.pdf").open("wb") as output:
        writer.write(output)
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    font = ImageFont.truetype(str(font_path), 29)
    small = ImageFont.truetype(str(font_path), 23)
    image = Image.new("RGB", (1000, 680), "#f3f5f4")
    draw = ImageDraw.Draw(image)
    draw.text((42, 28), "合成聊天截图 · 仅供体验", font=font, fill="#1a2822")
    draw.text((42, 85), "日期：2026-11-19  /  不是真实微信记录", font=small, fill="#59635e")
    draw.rounded_rectangle((40, 150, 960, 350), radius=18, fill="white")
    draw.text((66, 172), "产品演示员  10:30", font=small, fill="#59635e")
    draw.text((66, 220), "建议增加“记住上次采购方”的选项。", font=font, fill="#1a2822")
    draw.text((66, 272), "这是一条讨论建议，尚未确认。", font=font, fill="#1a2822")
    draw.rounded_rectangle((40, 380, 960, 580), radius=18, fill="#dff0e5")
    draw.text((66, 402), "测试演示员  10:31", font=small, fill="#59635e")
    draw.text((66, 450), "收到，验收仍按正式需求执行。", font=font, fill="#1a2822")
    draw.text((66, 502), "核对码：CHAT-7319", font=font, fill="#1a2822")
    image.save(SAMPLES / "合成聊天截图.png")
    image.save(pdf_directory / "demo-scanned.pdf", "PDF", resolution=110)
    pasted = "2026-11-19 10:32 [合成讨论]\n演示员：建议增加记住采购方选项。\n记录员：待产品确认，不能直接用于验收。\n"
    (SAMPLES / "可粘贴的合成聊天.txt").write_text(pasted, encoding="utf-8")
    return {"directory": str(SAMPLES), "files": [str(p.relative_to(SAMPLES)) for p in SAMPLES.rglob("*") if p.is_file()]}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(create_samples(), ensure_ascii=False, indent=2))
