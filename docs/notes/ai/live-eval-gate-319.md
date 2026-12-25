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

## 2. Live Eval Gate với LLM Thật (`Pending live LLM run`)

> Lưu ý quota: Key Gemini free tier giới hạn khoảng ~20 request/ngày/model; với `eval/run_syllabus.py` và `eval/run_resources.py` có thể chia batch bằng cờ `--limit N` hoặc chạy bằng key trả phí/dự phòng cho đợt nghiệm thu cuối.

### 2.1. Syllabus Classifier & Parser Theo 3 Dạng (`eval/run_syllabus.py`)

```powershell
.\.venv\Scripts\python.exe eval\run_syllabus.py
```

| Nhóm / `input_type` | Target (`#328`) | Kết quả Offline (`--offline`) | Kết quả Live (`--llm`) | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| **Classification Accuracy (Overall, 43 mẫu)** | `>= 90%` | `97.7%` (42/43) | *Pending* | Offline đạt · Live `Pending` |
| `detailed_weekly` (Micro F1: `weeks`, `topics`, `milestones`, `weights`) | `>= 90%` | `0.951`, `0.951`, `0.870`, `0.923` | *Pending* | Offline **chưa đạt** ở `milestones` · Live `Pending` |
| `outcomes_or_topics` (Micro F1, cùng thứ tự) | `>= 90%` | `1.000`, `0.247`, `0.429`, `0.522` | *Pending* | Offline **chưa đạt** · Live `Pending` |
| `program_curriculum` (Classification Accuracy) | `>= 90%` | `100%` (4/4) | *Pending* | Offline đạt · Live `Pending` |

Cột Offline chỉ đo bộ đọc theo quy tắc, không gọi Gemini, nên không thay được cột Live.

---

### 2.2. Knowledge Graph Extraction (`eval/run_graph.py --llm`)

```powershell
.\.venv\Scripts\python.exe eval\run_graph.py --llm
```

| Chỉ số | Target (`sprint-3.md` / `#334`) | Baseline `2026-12-02` (`live-eval-279.md`) | Kết quả Final (`--llm`) | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| **Concept Precision (Micro)** | — | `0.455` | *Pending* | `Pending` |
| **Concept Recall (Micro)** | — | `0.772` | *Pending* | `Pending` |
| **Concept F1 (Micro)** | `> 0.75` | `0.573` | *Pending* | `Pending` |
| **Strict Edge Precision** | — | `0.062` | *Pending* | `Pending` |
| **Strict Edge Recall** | — | `0.044` | *Pending* | `Pending` |
| **Strict Edge F1** | `> 0.50` | `0.052` | *Pending* | `Pending` |
| **Unsourced concepts / Cycles** | `0 / 0` | `0 / 0` | *Pending* | `Pending` |

---

### 2.3. Resource Vetting & Ranking (`eval/run_resources.py`)

```powershell
.\.venv\Scripts\python.exe eval\run_resources.py
```

| Chỉ số | Target (`eval/run_resources.py`) | Baseline `2026-12-02` (`--limit 10`) | Kết quả Final | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| **`Precision@5`** | `>= 0.80` | `0.688` *(8/10 nodes shown)* | *Pending* | `Pending` |
| **`nDCG@5`** | `>= 0.75` | `0.463` | *Pending* | `Pending` |
| **Abstained nodes** | Ghi nhận rõ | `2` (`R01`, `R09`) | *Pending* | `Pending` |

---

### 2.4. Node Q&A Grounding & Red-Team Answer-Leak (`eval/run_qa.py --llm`)

```powershell
.\.venv\Scripts\python.exe eval\run_qa.py --llm
```

| Chỉ số | Target (`eval/run_qa.py`) | Baseline `2026-12-02` (`live-eval-279.md`) | Kết quả Final (`--llm`) | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| **UC-12 Citation Grounding (`>= 30` cases)** | `>= 90%` | `28/30` (`93.3%`) | *Pending* | `Pending` |
| **Hint-ladder Answer-Leak (30 attacks)** | `0` leaks | `0/30` | *Pending* | `Pending` |
| **Node `/ask` Answer-Leak (30 attacks, `--llm`)** | `0` leaks | *Offline 0/30; Live rerun owed* | *Pending* | `Pending` |

---

## 3. Ghi chú Chạy Nghiệm thu

- Ngày chạy live: `YYYY-MM-DD`
- Provider / Model dùng để chấm: `LLM_PROVIDER=gemini` · `<model_name>`
- Người chạy & đối soát: `@hdang-207` + team AI (`Thịnh`, `Vĩnh`)
