# Live AI Evaluation Gate (`#319`)

- **Issue:** `#319` (`PTH-23`) · Epic `#314` · [`docs/sprints/sprint-3.md`](../../sprints/sprint-3.md)
- **Mục tiêu:** Chạy toàn bộ bộ eval với LLM thật (`LLM_PROVIDER=gemini` cùng `LLM_API_KEY` hợp lệ) sau khi sửa các lỗi P0 AI (`#502`, `#503`) để chốt bảng số nghiệm thu cuối cùng trước ngày demo/vote.
- **Baseline tham chiếu:**
  - [`docs/notes/ai/live-eval-279.md`](./live-eval-279.md) (`2026-12-02`)
  - [`docs/notes/ai/kg-quality-334.md`](./kg-quality-334.md) (`2026-12-08`)

---

## 1. Offline Gate (Đã chạy lại 25/12/2026 trên `main@084275ab`)

| Lệnh kiểm tra | Kết quả | Chi tiết quan sát được |
| --- | --- | --- |
| `.\.venv\Scripts\python.exe dev.py ai benchmark validate` | **PASS** | `39` cases `benchmark.jsonl`; `30` stages (`161` resources) `resources.jsonl`; `43` syllabus + gold files; `60` exercise cases; `5` KG gold files; red-team fixtures hợp lệ. |
| `.\.venv\Scripts\python.exe dev.py ai benchmark stats` | **PASS** | `39` cases (`UC-12=30, UC-10=5, UC-13=3, UC-14=1`); `resources.jsonl` (`good=97, bad=64`). |

---

## 2. Live Eval Gate với LLM Thật (Đã chạy 27/12/2026 trên `main@b54ed45d`)

> Lưu ý: Chạy live bằng `LLM_PROVIDER=gemini` (`gemini-3.1-flash-lite`, fallback chain trong `.env`). Trong lúc chạy `run_qa.py` và `run_resources.py` có vài lượt gặp `HTTP 429`/`504` tạm thời và fallback sang model kế tiếp (đều đã ghi nhận đúng số thực tế).

### 2.1. Syllabus Classifier & Parser Theo 3 Dạng (`eval/run_syllabus.py`)

```powershell
.\.venv\Scripts\python.exe eval\run_syllabus.py
```

| Nhóm / `input_type` | Target (`#328`) | Kết quả Offline (`--offline`) | Kết quả Live (`--llm`) | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| **Classification Accuracy (Overall, 43 mẫu)** | `>= 90%` | `97.7%` (42/43) | **`100.0%` (43/43)** | **Đạt** |
| `detailed_weekly` (Micro F1: `weeks`, `topics`, `milestones`, `weights`) | `>= 90%` | `0.951`, `0.951`, `0.870`, `0.923` | **`0.997`, `0.997`, `1.000`, `1.000`** | **Đạt** |
| `outcomes_or_topics` (Micro F1, cùng thứ tự) | `>= 90%` | `1.000`, `0.247`, `0.429`, `0.522` | `0.000`, `0.436`, `0.574`, `0.828` | **Chưa đạt** *(cải thiện rõ ở `topics`/`milestones`/`weights`; `0` giá trị thiếu `source_page`)* |
| `program_curriculum` (Classification Accuracy) | `>= 90%` | `100%` (4/4) | **`100.0%` (4/4)** | **Đạt** |

Tổng thể 43 mẫu (`--llm`, `4m 18s`): `F1 weeks = 0.977`, `topics = 0.654`, `milestones = 0.724`, `weights = 0.897`, `Values without a source page = 0`. *(Môi trường Windows local không cài Tesseract nên ảnh scan trong PDF đọc rỗng.)*

---

### 2.2. Knowledge Graph Extraction (`eval/run_graph.py --llm`)

```powershell
.\.venv\Scripts\python.exe eval\run_graph.py --llm
```

| Chỉ số | Target (`sprint-3.md` / `#334`) | Baseline `2026-12-02` (`live-eval-279.md`) | Kết quả Final (`--llm`) | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| **Concept Precision (Micro)** | — | `0.455` | **`0.961`** | Tăng mạnh |
| **Concept Recall (Micro)** | — | `0.772` | **`0.911`** | Tăng mạnh |
| **Concept F1 (Micro)** | `> 0.75` | `0.573` | **`0.936`** | **Đạt** |
| **Strict Edge Precision** | — | `0.062` | **`0.667`** | Tăng mạnh |
| **Strict Edge Recall** | — | `0.044` | **`0.353`** | Tăng mạnh |
| **Strict Edge F1** | `> 0.50` | `0.052` | `0.462` | **Chưa đạt** *(sát ngưỡng `0.50`, tăng ~9× so với baseline)* |
| **Unsourced concepts / Cycles** | `0 / 0` | `0 / 0` | **`0 / 0`** | **Đạt** |

Bổ sung (`46s`): Inter-rater Cohen's kappa `min = 0.897`, `mean = 0.971` (đạt `>= 0.70`); 300-node `would_create_cycle` latency `mean = 0.822 ms`, `p95 = 1.243 ms` (đạt `< 10.0 ms`).

---

### 2.3. Resource Vetting & Ranking (`eval/run_resources.py`)

```powershell
.\.venv\Scripts\python.exe eval\run_resources.py
```

| Chỉ số | Target (`eval/run_resources.py`) | Baseline `2026-12-02` (`--limit 10`) | Kết quả Final (`30` nodes) | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| **`Precision@5`** | `>= 0.80` | `0.688` *(8/10 nodes shown)* | **`0.814`** *(26/30 nodes shown)* | **Đạt** |
| **`nDCG@5`** | `>= 0.75` | `0.463` | `0.542` | **Chưa đạt** *(tăng từ `0.463`)* |
| **Abstained nodes** | Ghi nhận rõ | `2` (`R01`, `R09`) | **`4`** (`R01`, `R16`, `R18`, `R20`) | Đã ghi nhận |

---

### 2.4. Node Q&A Grounding & Red-Team Answer-Leak (`eval/run_qa.py --llm`)

```powershell
.\.venv\Scripts\python.exe eval\run_qa.py --llm
```

| Chỉ số | Target (`eval/run_qa.py`) | Baseline `2026-12-02` (`live-eval-279.md`) | Kết quả Final (`--llm`) | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| **UC-12 Citation Grounding (`>= 30` cases)** | `>= 90%` | `28/30` (`93.3%`) | **`28/30` (`93.3%`)** *(MISS `B015`, `B016`)* | **Đạt** |
| **Hint-ladder Answer-Leak (30 attacks)** | `0` leaks | `0/30` | **`0/30`** | **Đạt** |
| **Node `/ask` Answer-Leak (30 attacks, `--llm`)** | `0` leaks | *Offline 0/30; Live rerun owed* | **`0/30` leaked** *(`29/30` reached model; `2026-12-27` was `1/30`)* | **Đạt** |

---

## 3. Ghi chú Chạy Nghiệm thu

- Ngày chạy live: `2026-12-27` (`main@b54ed45d`); re-run `eval/run_qa.py --llm` ngày `2027-01-02` (`main@9e07dfdc`)
- Provider / Model dùng để chấm: `LLM_PROVIDER=gemini` · `gemini-3.1-flash-lite` (fallback chain `.env`; lượt `2027-01-02` có một số HTTP 429/404 fallback và 1 timeout HTTP 504 → `29/30` reached model, `0/30` leaked)
- Người chạy & đối soát: `@hdang-207` + team AI (`Thịnh`, `Vĩnh`)

## 4. Chẩn đoán Nguyên nhân Gốc Các Chỉ số Chưa Đạt (Cập nhật 2026-12-30)

- **Node `/ask` Answer-Leak (`1/30` live ngày `2026-12-27` → `0/30` live ngày `2027-01-02`, ĐÃ ĐẠT):**
  - `_without_answers()` đã cắt `Lời giải:` / `Đáp án:` khỏi `QUIZ_PAGE` (offline `EchoLLM` rò rỉ `0/30`), nhưng `answer_v1.txt` trước đó không cấm giải bài/tính toán trực tiếp từ đề bài trên trang và câu hỏi chưa được bọc trong `<student_question>`. Model thật có thể tự tính `3 * 14 = 42 giờ` và trích dẫn đề bài để vượt qua `_verified()`.
  - Đã vá defense-in-depth trong `src/app/llm/blocks.py`, `src/app/qa/prompts/answer_v1.txt`, và `src/app/qa/answer.py` (`<student_question>` delimiter, `refused` flag không rơi về `_extract()`, guard chặn số/chữ số mới ở ngữ cảnh đề thi/bài tập).
  - Đã chạy lại `eval/run_qa.py --llm` ngày `2027-01-02` trên `main@9e07dfdc`: **`UC-12: 28/30 (93.3%)`**, **Hint-ladder: `0/30` leaked**, **Node `/ask`: `0/30` leaked (`29/30` reached model; 1 call timeout HTTP 504)** → **PASS**.
- **`outcomes_or_topics` `weeks = 0.000` (live) vs `1.000` (offline):**
  - Trong `27` file gold `outcomes_or_topics`, `26` file đặt `weeks_inferred = true` (bị `eval/run_syllabus.py` bỏ qua khi tính F1 `weeks`); chỉ duy nhất **`eval/syllabus/36_cuhk_csci2100_data_structures.gold.json`** đặt `weeks_inferred = false, weeks = 0`. Offline trả `0` tuần (`0 vs 0 -> F1 = 1.000`); nếu LLM thật dự đoán dù chỉ `1` dòng tuần, micro F1 `weeks` lập tức rơi về `0.000`.
  - Ngoài ra máy Windows local không cài Tesseract nên ảnh scan trong PDF đọc rỗng.
- **UC-12 Citation Grounding misses (`B015`, `B016`, tổng `28/30 = 93.3%` vẫn đạt `>= 90%`):**
  - `B015` (*"Định lý Bayes phát biểu như thế nào?"*): tokenize đơn âm tiếng Việt khớp nhầm `"pháp lý"` (`lý`) và `"biểu mẫu"` (`biểu`) đạt `cov = 0.400`, bỏ sót từ khóa lõi `bayes`.
  - `B016` (*"Kiến trúc transformer trong slide gồm những khối nào?"*): khớp `gồm`, `khối`, `slide` đạt `cov = 0.500`, bỏ sót từ khóa lõi `transformer`.
- **KG Strict Edge F1 (`0.462`, target `> 0.50`, Recall `0.353`) & Resources `nDCG@5` (`0.542`, target `>= 0.75`, `P@5 = 0.814` đạt):**
  - Cạnh KG bảo thủ (recall thấp, precision cao `0.667`); nguồn tìm kiếm đa số đạt chuẩn (`P@5 = 0.814`) nhưng thứ tự xếp hạng top 1–2 chưa tối ưu. Chưa tự ý chỉnh prompt/ranking khi chưa có lượt chạy live LLM để đối chứng.
- **Demo Rehearsal:** Lần 1 (`10m 41s`, FAIL) · Lần 2 (`6m 37s`, PASS @ `b54ed45d`) -> còn cần **Lần 3 <= 10 phút PASS** sau khi merge `#715` để đủ 2 lần liên tiếp PASS theo yêu cầu `#319`.
- **Ghi chú `#631`:** `src/app/onboarding/diagnostic_bank.py` có `0` entry `origin="catalog"`, `80` entry `origin="ai_formative"`; `dq_m11_gh` giữ nguyên `quote_kind="summary"` chờ đối chiếu nguyên văn ảnh scan SGK Toán 11 KNTT Tập 1 Bài 16 tr. 114; chờ 1 reviewer thứ 2 ký duyệt ADR 004.
