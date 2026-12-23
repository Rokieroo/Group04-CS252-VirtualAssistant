# Exercise extraction fixtures (#226)

Three files of the kinds a learner uploads, used by `eval/run_exercise_recall.py` to
measure how many numbered exercises the upload pipeline quotes, and how faithfully.

| File | Kind | Read by | What it exercises |
|---|---|---|---|
| `exam_midterm.pdf` | Vietnamese midterm, 3 pages | pypdf text layer | `Câu 1.`, lettered parts `a)`/`b)` kept in their question, a question running from page 1 onto page 2, `Trang 1/3` footers, an answer-key table (`Câu \| 1 \| 2` over `Đáp án \| B \| B`) plus `Câu 7: 55` entries |
| `worksheet_photo.jpg` | phone photo of a printed worksheet | Tesseract OCR (`vie`) | `Bài 1.`, `5a)`/`5b)`, an inline `Đáp án:`; a slight tilt, blur and sensor noise |
| `chapter_loops.docx` | English textbook chapter, 3 Word pages | python-docx page breaks | `Exercise 3.1`, options `A.`–`C.`, a question split by a page break, an `Answers` section |
| `mcq_inline.txt` | Vietnamese inline MCQ sheet | plain text (`TextFormat`) | One-line choices (`A. ... B. ... C. ... D. ...`), `A)` markers, choices on the question's own line, inline `Đáp án: B` on the last choice line, compact `1-B 2-C 3-B` answer key |
| `mcq_two_per_line.txt` | Vietnamese two-column MCQ sheet | plain text (`TextFormat`) | Two choices per line (`A. ... B. ...` newline `C. ... D. ...`), `A)` markers, `Đáp án` key |
| `tight_vietnamese.txt` | Vietnamese worksheet without spaces after marks | plain text (`TextFormat`) | `Câu 1:Tính`, `Bài 2.Tìm`, `Câu 3)`, `Bài 4/`, tight answer key (`Câu 1:B`, `Câu 3:O(n)`) |
| `slash_numbering.txt` | Vietnamese slash-numbered worksheet | plain text (`TextFormat`) | `1/ ` and `2/` numbering under `Bài tập`, date/fraction distractors (`1/9/2026`, `1/2 cốc nước`) ignored, `1/ ...` key entries |
| `q_numbering.txt` | English Q-numbered practice quiz | plain text (`TextFormat`) | `Q1.`, `Q2:`, `Q.3`, `Q 4)` labels and matching `Q1: B` / `Q.3:` key entries |
| `vietnamese_nfd.txt` | Vietnamese exam stored in Unicode NFD | plain text (`TextFormat`) | Decomposed Vietnamese diacritics (NFD on disk): `ĐỀ KIỂM TRA`, `Câu 1.`, `Bài 2.`, inline `Đáp án:`, and `ĐÁP ÁN` key |
| `mcq_tight_mixed.txt` | Vietnamese exam in two parts | plain text (`TextFormat`) | `A.x` without a space, options separated by tabs, `a) b) c) d)` and `(A) (B)` options, long options that wrap, `PHẦN II` and `HẾT` lines, compact key `1B 2B 3B` |

`gold.json` lists every numbered exercise as printed: number, start page, prompt,
options and answer. `ocr: true` marks a file whose words come from OCR.

## Provenance

The team wrote these documents for this benchmark; they are not copies of any course's
exams, so they can live in a public repository. They are real files, laid out the way
such documents are, and go through the same `app.ingest` readers as an upload. They are
still team-authored, so the run says how the pipeline handles these layouts, not how it
does on every exam a learner will bring.

`build.py` writes all four files from one place and checks that each gold quote is in
the text it writes. Rebuild (authoring only; PyMuPDF is not a runtime dependency):

```
pip install pymupdf
python eval/fixtures/exercises/build.py --font C:/Windows/Fonts/arial.ttf
```

## Running

```
python eval/run_exercise_recall.py
```

The photo needs `tesseract` with Vietnamese data on `PATH` (Debian/Ubuntu:
`apt-get install tesseract-ocr tesseract-ocr-vie`; the Docker image and CI install it).

The bar: recall >= 90 % and every exercise on the right page, in every file; 0 altered
words in files with a text layer. OCR can misread a Vietnamese mark, so altered words in
a photo are reported as OCR misreads instead of failing the run. They are why the
learner reviews the quoted exercises of their material before practising them.

Result on 2026-11-28 (Tesseract 5.4, `vie` from tessdata): 26/26 found, all on the right
page; 0 altered in the PDF and the DOCX; 1 OCR misread in the photo ("lần" read as "lằn").
