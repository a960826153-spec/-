"""Generate 20 fictional single-page test PDFs and their source manifest."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ocr_v2 import ALIASES


CASES = [
    ("zh", "standard"), ("en", "standard"), ("zh", "shuffled"), ("en", "shuffled"),
    ("zh", "label_above"), ("en", "label_above"), ("zh", "aligned"), ("en", "aligned"),
    ("zh", "currency"), ("en", "currency"), ("zh", "missing_income"),
    ("en", "missing_term"), ("zh", "missing_name"), ("en", "bad_amount"),
    ("zh", "expense_over_income"), ("en", "principal_over_budget"),
    ("zh", "low_resolution"), ("en", "low_resolution"),
    ("zh", "blurred"), ("en", "blurred"),
]
PAGE = (595, 842)


def build_case(index, language, scenario):
    fields = {
        "application_id": f"T14-SYN-{index:03}",
        "applicant_name": f"虛構測試員{chr(64 + index)}" if language == "zh"
        else f"Fictional Applicant {chr(64 + index)}",
        "monthly_income": str(48000 + index * 750),
        "monthly_expenses": str(22000 + index * 500),
        "loan_amount": str(240000 + index * 3500),
        "loan_term": 36 if index % 2 else 48,
    }
    expected_status = "PENDING_REVIEW"
    if scenario.startswith("missing_"):
        key = {"missing_income": "monthly_income", "missing_term": "loan_term",
               "missing_name": "applicant_name"}[scenario]
        fields[key] = None
        expected_status = "NEEDS_SUPPLEMENT"
    elif scenario == "bad_amount":
        fields["loan_amount"] = None
        expected_status = "NEEDS_REVIEW"
    elif scenario == "expense_over_income":
        fields["monthly_expenses"] = "76000"
        expected_status = "NEEDS_REVIEW"
    elif scenario == "principal_over_budget":
        fields["loan_amount"] = "2000000"
        expected_status = "NEEDS_REVIEW"
    printed = {}
    for field, value in fields.items():
        if value is None:
            continue
        if field == "loan_term":
            printed[field] = f"{value} 個月" if language == "zh" else f"{value} months"
        elif field in ("monthly_income", "monthly_expenses", "loan_amount"):
            printed[field] = f"{int(value):,}"
        else:
            printed[field] = value
    if scenario == "currency":
        if language == "zh":
            printed.update(monthly_income=f"新臺幣 {int(fields['monthly_income']):,} 元",
                           monthly_expenses=f"NT$ {int(fields['monthly_expenses']):,}",
                           loan_term=f"{fields['loan_term'] // 12} 年")
        else:
            printed.update(monthly_income=f"TWD {int(fields['monthly_income']):,.2f}",
                           loan_amount=f"NT$ {int(fields['loan_amount']):,}",
                           loan_term=f"{fields['loan_term'] // 12} years")
    if scenario == "bad_amount":
        printed["loan_amount"] = "NT$ 3O0,000"

    order = list(fields)
    if scenario == "shuffled":
        order = [order[i] for i in (4, 2, 0, 5, 1, 3)]
    printed = {field: printed[field] for field in order if field in printed}
    return {
        "document": f"team14-{index:02}.pdf",
        "language": language, "scenario": scenario, "expected": fields,
        "expected_status_from_source": expected_status, "printed": printed,
        "present_fields": list(printed),
    }


def text_positions(case):
    zh = case["language"] == "zh"
    yield 60, 94, 25, "虛構申貸申請表" if zh else "Synthetic Loan Application"
    yield 60, 132, 12, "第 14 組｜僅供 OCR 評估" if zh else "Team 14 | OCR fixture only"
    scenario = case["scenario"]
    for index, (field, value) in enumerate(case["printed"].items()):
        label = ALIASES[field][1 if zh else 0]
        y = 205 + index * (64 if scenario == "label_above" else 49)
        if scenario == "label_above":
            yield 60, y, 16, label + ("：" if zh else ":")
            yield 60, y + 25, 16, value
        elif scenario == "aligned":
            yield 60, y, 16, label + ("：" if zh else ":")
            yield 285, y, 16, value
        else:
            punctuation = "：" if zh else ": "
            yield 60, y, 16, label + punctuation + value
    yield 60, 772, 11, "合成資料｜無真實客戶資訊" if zh else "Fictional data | No real customer information"


def draw_document(path, case, font_path):
    pdf = canvas.Canvas(str(path), pagesize=PAGE, invariant=1, pageCompression=1)
    pdf.setTitle(f"Team 14 synthetic loan form {path.stem}")
    pdf.setAuthor("Team 14 synthetic test data")
    scenario = case["scenario"]
    if scenario in {"blurred", "low_resolution"}:
        dpi = 105 if scenario == "blurred" else 58
        factor = dpi / 72
        image = Image.new("RGB", tuple(round(dim * factor) for dim in PAGE), "white")
        draw = ImageDraw.Draw(image)
        for x, y, size, text in text_positions(case):
            font = ImageFont.truetype(str(font_path), round(size * factor))
            draw.text((round(x * factor), round(y * factor)), text,
                      font=font, fill="#14263b", anchor="ls")
        if scenario == "blurred":
            image = image.filter(ImageFilter.GaussianBlur(radius=0.95))
        pdf.drawImage(ImageReader(image), 0, 0, width=PAGE[0], height=PAGE[1])
    else:
        pdf.setFillColor("#14263b")
        for x, y, size, text in text_positions(case):
            pdf.setFont("TraditionalChinese", size)
            pdf.drawString(x, PAGE[1] - y, text)
    pdf.showPage()
    pdf.save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, required=True, help="Traditional Chinese TTF/TTC")
    parser.add_argument("--directory", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    if not args.font.is_file():
        parser.error("Provide a local Traditional Chinese font, such as Microsoft JhengHei.")
    face = TTFont("TraditionalChinese", str(args.font))
    pdfmetrics.registerFont(face)
    cases = [build_case(index, *case) for index, case in enumerate(CASES, 1)]
    needed = {ord(char) for case in cases for *_, value in text_positions(case) for char in value}
    absent = needed.difference(face.face.charToGlyph)
    if absent:
        parser.error("Font lacks required glyphs: " + "".join(chr(code) for code in sorted(absent)))
    documents = args.directory / "documents"
    documents.mkdir(parents=True, exist_ok=True)
    for case in cases:
        pdf_path = documents / case["document"]
        draw_document(pdf_path, case, args.font)
        case["sha256"] = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    (args.directory / "ground_truth.json").write_text(
        json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Created {len(cases)} PDFs and ground_truth.json")


if __name__ == "__main__":
    main()
