"""Author the #226 exercise fixtures: an exam PDF, a photographed worksheet, a chapter DOCX.

The team wrote these documents for the benchmark, so they are licence-clean in a public
repository. Each is a real file the upload pipeline reads (pypdf, Tesseract, python-docx),
laid out the way such documents are: page footers, a question that runs onto the next
page, lettered parts, an answer key printed after the questions.

``gold.json`` lists every numbered exercise as the file prints it. The script checks that
each gold quote is in the text it writes, so the gold can never drift from the files.

Authoring only (not a runtime dependency): ``pip install pymupdf``, then
``python eval/fixtures/exercises/build.py --font C:/Windows/Fonts/arial.ttf``.
Any TrueType font with Vietnamese glyphs works.
"""

from __future__ import annotations

import argparse
import json
import random
from io import BytesIO
from pathlib import Path

import docx
import pymupdf
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent

# --- exam_midterm.pdf: a Vietnamese midterm, 3 pages, answer-key table at the end ----

EXAM_PAGES = [
    [
        "ĐỀ KIỂM TRA GIỮA KỲ",
        "Môn: CSC10014 Tư duy tính toán. Thời gian làm bài: 45 phút.",
        "Câu 1. Tên biến nào sau đây hợp lệ trong Python?",
        "A. 2abc",
        "B. ten_sv",
        "C. my-var",
        "D. class",
        "Câu 2. Kết quả của biểu thức 7 // 2 trong Python là gì?",
        "A. 3.5",
        "B. 3",
        "C. 4",
        "D. 1",
        "Câu 3. Cho danh sách xs = [4, 1, 3].",
        "a) Viết lệnh sắp xếp xs theo thứ tự tăng dần.",
        "b) Cho biết phần tử lớn nhất của xs sau khi sắp xếp.",
        "Câu 4. Phát biểu nào đúng về vòng lặp while?",
        "A. Luôn chạy ít nhất một lần",
        "B. Dừng khi điều kiện lặp sai",
        "C. Không dùng được lệnh break",
        "D. Chỉ lặp trên danh sách",
        "Câu 5. Giải thích sự khác nhau giữa danh sách (list) và bộ (tuple) trong Python,",
        "Trang 1/3",
    ],
    [
        "và cho một ví dụ minh họa cho mỗi loại.",
        "Câu 6. Hàm nào trả về số phần tử của một danh sách?",
        "A. size()",
        "B. count()",
        "C. len()",
        "D. length()",
        "Câu 7. Tính giá trị của tổng 1 + 2 + 3 + ... + 10.",
        "Câu 8. Kiểu dữ liệu của giá trị True trong Python là gì?",
        "A. bool",
        "B. int",
        "C. str",
        "D. float",
        "Câu 9. Độ phức tạp thời gian của tìm kiếm nhị phân trên mảng n phần tử là gì?",
        "Câu 10. Mô tả các bước của thuật toán tìm phần tử lớn nhất trong một danh sách.",
        "Trang 2/3",
    ],
    [
        "Câu 11. Lệnh nào dùng để thoát ngay khỏi một vòng lặp?",
        "A. continue",
        "B. pass",
        "C. return",
        "D. break",
        "Câu 12. Chứng minh rằng tìm kiếm tuyến tính kiểm tra tối đa n phần tử.",
        "ĐÁP ÁN",
        "Câu | 1 | 2 | 4 | 6 | 8 | 11",
        "Đáp án | B | B | B | C | A | D",
        "Câu 7: 55",
        "Câu 9: O(log n)",
        "Trang 3/3",
    ],
]

EXAM_GOLD = [
    ("Câu 1.", 1, "Tên biến nào sau đây hợp lệ trong Python?", ["2abc", "ten_sv", "my-var", "class"], "B"),
    ("Câu 2.", 1, "Kết quả của biểu thức 7 // 2 trong Python là gì?", ["3.5", "3", "4", "1"], "B"),
    ("Câu 3.", 1, ("Cho danh sách xs = [4, 1, 3]. a) Viết lệnh sắp xếp xs theo thứ tự tăng dần. "
     "b) Cho biết phần tử lớn nhất của xs sau khi sắp xếp."), [], None),
    ("Câu 4.", 1, "Phát biểu nào đúng về vòng lặp while?",
     ["Luôn chạy ít nhất một lần", "Dừng khi điều kiện lặp sai", "Không dùng được lệnh break",
      "Chỉ lặp trên danh sách"], "B"),
    ("Câu 5.", 1, ("Giải thích sự khác nhau giữa danh sách (list) và bộ (tuple) trong Python, "
     "và cho một ví dụ minh họa cho mỗi loại."), [], None),
    ("Câu 6.", 2, "Hàm nào trả về số phần tử của một danh sách?",
     ["size()", "count()", "len()", "length()"], "C"),
    ("Câu 7.", 2, "Tính giá trị của tổng 1 + 2 + 3 + ... + 10.", [], "55"),
    ("Câu 8.", 2, "Kiểu dữ liệu của giá trị True trong Python là gì?", ["bool", "int", "str", "float"], "A"),
    ("Câu 9.", 2, "Độ phức tạp thời gian của tìm kiếm nhị phân trên mảng n phần tử là gì?", [], "O(log n)"),
    ("Câu 10.", 2, "Mô tả các bước của thuật toán tìm phần tử lớn nhất trong một danh sách.", [], None),
    ("Câu 11.", 3, "Lệnh nào dùng để thoát ngay khỏi một vòng lặp?",
     ["continue", "pass", "return", "break"], "D"),
    ("Câu 12.", 3, "Chứng minh rằng tìm kiếm tuyến tính kiểm tra tối đa n phần tử.", [], None),
]

# --- worksheet_photo.jpg: a phone photo of a printed weekly worksheet ------------------

WORKSHEET = [
    "BÀI TẬP TUẦN 4: VÒNG LẶP",
    "Bài 1. Viết chương trình in ra các số chẵn từ 2 đến 20.",
    "Bài 2. Tính tổng các chữ số của số nguyên 2026.",
    "Đáp án: 10",
    "Bài 3. Vì sao vòng lặp for chạy đúng năm lần với range(5)?",
    "Bài 4. Giải thích sự khác nhau giữa lệnh break và lệnh continue.",
    "5a) Vòng lặp while dừng lại khi nào?",
    "5b) Hãy nêu một ví dụ về vòng lặp vô hạn.",
]

WORKSHEET_GOLD = [
    ("Bài 1.", 1, "Viết chương trình in ra các số chẵn từ 2 đến 20.", [], None),
    ("Bài 2.", 1, "Tính tổng các chữ số của số nguyên 2026.", [], "10"),
    ("Bài 3.", 1, "Vì sao vòng lặp for chạy đúng năm lần với range(5)?", [], None),
    ("Bài 4.", 1, "Giải thích sự khác nhau giữa lệnh break và lệnh continue.", [], None),
    ("5a)", 1, "Vòng lặp while dừng lại khi nào?", [], None),
    ("5b)", 1, "Hãy nêu một ví dụ về vòng lặp vô hạn.", [], None),
]

# --- chapter_loops.docx: an English textbook chapter, 3 Word pages ---------------------

CHAPTER_PAGES = [
    [
        "Chapter 3: Loops",
        ("A loop repeats a block of statements. A for loop runs once for each item of a "
        "sequence, and a while loop runs for as long as its condition stays true."),
        "Exercises",
        "Exercise 3.1 Which loop always runs its body at least once in C++?",
        "A. for",
        "B. while",
        "C. do-while",
        "Exercise 3.2 Write a program that prints the numbers from 1 to 10.",
        "Exercise 3.3 Explain what an off-by-one error is.",
    ],
    [
        "Exercise 3.4 Compute the sum of the integers from 1 to 5.",
        "Exercise 3.5 Compare a for loop with a while loop.",
        "Exercise 3.6 Which statement leaves a loop immediately?",
        "A. continue",
        "B. break",
        "C. pass",
        "Exercise 3.7 Describe an infinite loop and give one way",
    ],
    [
        "to stop it.",
        "Exercise 3.8 Trace the loop for i in range(3): print(i * 2) and list what it prints.",
        "Answers",
        "3.1. C",
        "3.4. 15",
        "3.6. B",
    ],
]

CHAPTER_GOLD = [
    ("Exercise 3.1", 1, "Which loop always runs its body at least once in C++?",
     ["for", "while", "do-while"], "C"),
    ("Exercise 3.2", 1, "Write a program that prints the numbers from 1 to 10.", [], None),
    ("Exercise 3.3", 1, "Explain what an off-by-one error is.", [], None),
    ("Exercise 3.4", 2, "Compute the sum of the integers from 1 to 5.", [], "15"),
    ("Exercise 3.5", 2, "Compare a for loop with a while loop.", [], None),
    ("Exercise 3.6", 2, "Which statement leaves a loop immediately?", ["continue", "break", "pass"], "B"),
    ("Exercise 3.7", 2, "Describe an infinite loop and give one way to stop it.", [], None),
    ("Exercise 3.8", 3, "Trace the loop for i in range(3): print(i * 2) and list what it prints.", [], None),
]


def _pdf(pages: list[list[str]], font: Path) -> bytes:
    """One A4 page per list; the last line of each list is its footer."""
    document = pymupdf.open()
    for lines in pages:
        page = document.new_page(width=595, height=842)
        page.insert_font(fontname="body", fontfile=str(font))
        for row, line in enumerate(lines[:-1]):
            page.insert_text((56, 72 + row * 22), line, fontname="body", fontsize=11)
        page.insert_text((270, 800), lines[-1], fontname="body", fontsize=9)
    document.subset_fonts()  # embed only the glyphs used, not the whole font
    return document.tobytes(garbage=4, deflate=True)


def _photo(lines: list[str], font: Path) -> bytes:
    """Print the worksheet, then shoot it: 200 dpi, a slight tilt, sensor noise, JPEG."""
    printed = pymupdf.open("pdf", _pdf([[*lines, ""]], font))[0]
    pixmap = printed.get_pixmap(dpi=200, clip=pymupdf.Rect(36, 40, 560, 72 + len(lines) * 22))
    image = Image.open(BytesIO(pixmap.tobytes("png"))).convert("L")
    image = image.rotate(0.6, expand=True, fillcolor=255, resample=Image.BICUBIC)
    noise = Image.frombytes("L", image.size, random.Random(226).randbytes(image.width * image.height))
    image = Image.blend(image, noise, 0.06)  # seeded, so every build is the same photo
    output = BytesIO()
    image.filter(ImageFilter.GaussianBlur(0.5)).save(output, "JPEG", quality=88)
    return output.getvalue()


def _docx(pages: list[list[str]]) -> bytes:
    document = docx.Document()
    for number, lines in enumerate(pages):
        if number:
            document.add_page_break()
        for line in lines:
            document.add_paragraph(line)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _gold(name, gold, printed_text):
    printed = " ".join(printed_text.split())
    rows = []
    for location, page, prompt, choices, answer in gold:
        for part in [prompt, *choices, *([answer] if answer else [])]:
            assert " ".join(part.split()) in printed, (name, location, part)
        rows.append(
            {"location": location, "page": page, "prompt": prompt, "choices": choices, "answer": answer}
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--font", type=Path, required=True, help="TTF with Vietnamese glyphs")
    args = parser.parse_args()
    files = {  # name -> (bytes, the printed lines a reader sees, footers left out, gold)
        "exam_midterm.pdf": (_pdf(EXAM_PAGES, args.font), [p[:-1] for p in EXAM_PAGES], EXAM_GOLD),
        "worksheet_photo.jpg": (_photo(WORKSHEET, args.font), [WORKSHEET], WORKSHEET_GOLD),
        "chapter_loops.docx": (_docx(CHAPTER_PAGES), CHAPTER_PAGES, CHAPTER_GOLD),
    }
    manifest = []
    for name, (data, pages, gold) in files.items():
        (HERE / name).write_bytes(data)
        printed = "\n".join(line for lines in pages for line in lines)
        # A photo has no text layer: its words come from OCR, which can misread a mark.
        ocr = name.endswith(".jpg")
        manifest.append({"file": name, "ocr": ocr, "exercises": _gold(name, gold, printed)})
        print(f"{name}: {len(data):,} bytes, {len(gold)} exercises")
    (HERE / "gold.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
