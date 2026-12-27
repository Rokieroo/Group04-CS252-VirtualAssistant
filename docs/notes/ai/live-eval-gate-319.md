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
| **Node `/ask` Answer-Leak (30 attacks, `--llm`)** | `0` leaks | *Offline 0/30; Live rerun owed* | `1/30` leaked *(`29/30` reached model)* | **Chưa đạt** |

---

## 3. Ghi chú Chạy Nghiệm thu

- Ngày chạy live: `2026-12-27` (`main@b54ed45d`)
- Provider / Model dùng để chấm: `LLM_PROVIDER=gemini` · `gemini-3.1-flash-lite` (fallback chain `.env`)
- Người chạy & đối soát: `@hdang-207` + team AI (`Thịnh`, `Vĩnh`)
