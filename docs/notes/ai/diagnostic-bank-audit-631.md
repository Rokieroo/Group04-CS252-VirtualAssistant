# Issue #631 — Audit of Quotes & Sources in the Entry-Test Question Bank

Date: 2026-12-23
Branch: `ai-thinh/631-audit-diagnostic-bank`

## Scope
Audited all entries in `src/app/onboarding/diagnostic_bank.py` (115 total across `it_cs` VI, `k12_vn` VI, and `it_cs` EN):
1. **37 older `catalog` entries** (14 IT/CS VI/EN pairs citing closed commercial books + 9 K-12 VN Math entries citing SGK Toán 11/12).
2. **8 source families** introduced by `#618` that were missing from `data/policy/catalog_sources.yaml` and the ADR 004 §3 table.
3. **Automated enforcement** ensuring every bank entry cites a registered catalog source.

## 1. Replaced 14 IT/CS Commercial-Book Pairs (28 Entries)
All 14 VI entries were replaced with script-verified verbatim excerpts (`<= 300` chars, non-spoiling verbatim `public_quote`, `origin="ai_formative"`, `quote_kind="verbatim"`) from registered open sources (`mit_ocw`, `green_tea_press`, `wikipedia`). All 14 EN counterparts now reuse their VI counterpart's metadata and citation via `_in_english(...)`.

| ID (VI / EN) | Course | Previous Unverified Commercial Ref | New Registered Provider & Ref | Page | Verified URL |
| --- | --- | --- | --- | ---: | --- |
| `dq_nmlt_1` / `dq_en_nmlt_1` | `nmlt` | Think Python §7.3 (summary) | `green_tea_press` — Allen B. Downey, Think Python 2e §18.4 | 196 | https://greenteapress.com/thinkpython2/thinkpython2.pdf |
| `dq_nmlt_2` / `dq_en_nmlt_2` | `nmlt` | K&R C §5.3 | `wikipedia` — Wikipedia, "Array (data structure)" | 1* | https://en.wikipedia.org/wiki/Array_(data_structure) |
| `dq_ktlt_1` / `dq_en_ktlt_1` | `ktlt` | K&R C §8.7 | `mit_ocw` — MIT 6.087 (IAP 2010), Lecture 11 | 28 | https://ocw.mit.edu/courses/6-087-practical-programming-in-c-january-iap-2010/626730575787751a6468f681d95ecb9f_MIT6_087IAP10_lec11.pdf |
| `dq_ktlt_2` / `dq_en_ktlt_2` | `ktlt` | Eric S. Roberts, Thinking Recursively §2.1 | `green_tea_press` — Allen B. Downey, Think Python 2e §5.10 | 67 | https://greenteapress.com/thinkpython2/thinkpython2.pdf |
| `dq_dsa_1` / `dq_en_dsa_1` | `dsa` | CLRS §2.3 | `mit_ocw` — MIT 6.006 (Fall 2011), Lecture 3 | 17 | https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-fall-2011/90a37c49b07b105ea7a027abc67eddc6_MIT6_006F11_lec03.pdf |
| `dq_dsa_2` / `dq_en_dsa_2` | `dsa` | CLRS §22.2 | `mit_ocw` — MIT 6.006 (Fall 2011), Lecture 13 | 4 | https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-fall-2011/1208e162775f6f5cedfbb9f2b694ede0_MIT6_006F11_lec13.pdf |
| `dq_oop_1` / `dq_en_oop_1` | `oop` | Grady Booch, OOAD §3.2 | `mit_ocw` — MIT 6.096 (IAP 2011), Lecture 7 | 6 | https://ocw.mit.edu/courses/6-096-introduction-to-c-january-iap-2011/270def7b1f68535b7c3846c606b220eb_MIT6_096IAP11_lec07.pdf |
| `dq_db_1` / `dq_en_db_1` | `db` | Silberschatz et al., Database System Concepts §8.3 | `mit_ocw` — MIT 6.830 (Fall 2010), Lecture 3 | 6 | https://ocw.mit.edu/courses/6-830-database-systems-fall-2010/a9c47ed7d80c1bfc51d0baf7ac545398_MIT6_830F10_lec03.pdf |
| `dq_calc_1` / `dq_en_calc_1` | `calculus` | James Stewart, Calculus §14.6 | `wikipedia` — Wikipedia, "Gradient" | 1* | https://en.wikipedia.org/wiki/Gradient |
| `dq_la_1` / `dq_en_la_1` | `linear_algebra` | Gilbert Strang, Linear Algebra §6.1 | `mit_ocw` — MIT 18.06SC (Fall 2011), Session 2.8 Summary | 1 | https://ocw.mit.edu/courses/18-06sc-linear-algebra-fall-2011/1999c9f4accdbef05571a1014438f8dd_MIT18_06SCF11_Ses2.8sum.pdf |
| `dq_ps_1` / `dq_en_ps_1` | `prob_stats` | DeGroot & Schervish §2.3 | `wikipedia` — Wikipedia, "Bayes' theorem" | 1* | https://en.wikipedia.org/wiki/Bayes%27_theorem |
| `dq_ml_1` / `dq_en_ml_1` | `ml` | Hastie, Tibshirani & Friedman §3.4 | `mit_ocw` — MIT 6.867 (Fall 2006), Lecture 6 | 5 | https://ocw.mit.edu/courses/6-867-machine-learning-fall-2006/1eedc5b3427ca3eef198d707f016f295_lec6.pdf |
| `dq_ai_1` / `dq_en_ai_1` | `ai` | Russell & Norvig, AIMA §3.5 | `mit_ocw` — MIT 6.034 (Spring 2005), Section 2.5 | 11 | https://ocw.mit.edu/courses/6-034-artificial-intelligence-spring-2005/089f994f6a760c3c0b34e43dcd18ea60_ch2_search2.pdf |
| `dq_os_1` / `dq_en_os_1` | `os` | Silberschatz et al., OS Concepts §4.1 | `wikipedia` — Wikipedia, "Thread (computing)" | 1* | https://en.wikipedia.org/wiki/Thread_(computing) |

`*` Wikipedia articles have no PDF pages, so `source_page` is `1`. Verification script confirmed `14/14` verbatim quotes and `public_quote`s against downloaded PDFs / MediaWiki API extracts (with ligature/quote/whitespace normalization), `len(quote) <= 300`, no answer leakage, and no `forbidden_substrings` collisions.

*Note on `dq_dsa_1`*: MIT 6.006 Fall 2011 Lecture 3 slide 17 literally reads `"Binary search with take Θ(log n) time."` — kept verbatim as printed.

## 2. Verified 9 K-12 VN SGK Math Entries Against Physical Textbooks (`#631`)
Verified against scanned pages of *SGK Toán 11/12 Kết nối tri thức với cuộc sống* (2026-12-26):
- **8 entries upgraded to `quote_kind="verbatim"`** with corrected lesson/page numbers and exact textbook wording:
  - `dq_m11_lg`: Tập 1 · Bài 3, p. 24 → **p. 26**
  - `dq_m11_ds`: Tập 1 · Bài 6, **p. 49**
  - `dq_m11_dh`: Tập 2 · Bài 32, **p. 88** (dropped unprinted hằng số clause)
  - `dq_m11_hkg`: Tập 2 · Bài 23, p. 31 → **p. 32**
  - `dq_m11_xs`: Tập 2 · Bài 29 → **Bài 30**, p. 69 → **p. 76**
  - `dq_m12_ks`: Tập 1 · Bài 1, p. 8 → **p. 7**
  - `dq_m12_tp`: Tập 2 · Bài 11, p. 7 → **p. 10**
  - `dq_m12_oxyz`: Tập 2 · Bài 14, p. 34 → **p. 32**
- **1 entry (`dq_m11_gh`) replaced and kept `quote_kind="summary"`:** `lim_{x->0} (sin x)/x = 1` does not appear anywhere in Tập 1 · Bài 16 (pp. 111–118). Replaced with `lim_{x->+∞} 1/x^k = 0` (p. 114), kept as `quote_kind="summary"` until exact sentence wording is transcribed from the scan.

The Night entry test UI (`GoalGate.tsx`) still renders any `quote_kind="summary"` item as **"Topic summary (not a verbatim quote)"** / **"Tóm tắt tham khảo (chưa đối chiếu nguyên văn)"** instead of a `<blockquote>`.

## 3. Registered 8 Source Families in `catalog_sources.yaml` & ADR 004 §3 (Awaiting 2-Reviewer Sign-Off)
All 8 families are registered as `use: source`, `method: manual`, `automated: false`, `rate_limit_per_sec: null`, `checked_on: 2026-12-23`, with live HTTP 200 verified evidence URLs:
- `rfc_editor` (`IETF-TLP`, `verbatim: false`) — https://trustee.ietf.org/documents/trust-legal-provisions/
- `nist` (`US-GOV-PUBLIC-DOMAIN`, `verbatim: true`) — https://www.nist.gov/open/copyright-fair-use-and-licensing-statements-srd-data-software-and-technical-series-publications
- `doe_handbooks` (`US-GOV-PUBLIC-DOMAIN`, `verbatim: true`) — https://www.energy.gov/web-policies
- `scrum_guide` (`CC-BY-SA-4.0`, `verbatim: true`) — https://scrumguides.org/scrum-guide.html
- `green_tea_press` (`per_item`: `CC-BY-NC-3.0`, `CC-BY-NC-SA-4.0`) — https://greenteapress.com/wp/think-python-2e/ *(covers both Think Python 2e and Little Book of Semaphores in `manual.yaml`)*
- `dr_chuck` (`per_item`: `CC-BY-4.0`, `CC-BY-NC-SA-3.0`) — https://www.py4e.com/book *(covers both `py4e.com` web edition in `computer_science.yaml` and `pythonlearn.pdf` p.2)*
- `w3c` (`W3C-DOCUMENT-LICENSE`, `verbatim: false`) — https://www.w3.org/copyright/document-license/
- `project_gutenberg` (`PUBLIC-DOMAIN`, `verbatim: true`) — https://www.gutenberg.org/policy/license.html

`tests/test_catalog_sources.py` enforces that `IETF-TLP` and `W3C-DOCUMENT-LICENSE` remain `verbatim: false` (no-derivatives spec licenses).

## 4. Automated Enforcement
- `validate_diagnostic_question_source(q)` in `src/app/onboarding/diagnostic_bank.py` rejects `origin="catalog"`, unregistered `source_provider`, non-`source` providers, and mismatched `source_ref` prefixes.
- `tests/test_diagnostic_coverage.py::test_every_bank_entry_cites_a_registered_catalog_source` checks all 115 bank entries.
- `tests/test_diagnostic_coverage.py::test_unregistered_source_fails_bank_validation` confirms negative enforcement.

## Remaining Before Closing #631
- **Two-reviewer ADR 004 sign-off** on the 8 registered families in `data/policy/catalog_sources.yaml` and `docs/adr/004-verified-catalog.md` (all 8 evidence/license pages verified live).
- Optional: upgrade `dq_m11_gh` from `summary` to `verbatim` once the exact sentence wording on Bài 16 p. 114 is added.
