# Sprint 0 (3/12 – 5/12) · Khóa Nền, Contract & Fix Bug Cuối Kỳ

> Đọc cùng `AGENTS.md` và `docs/contracts/pathly-v1.md`.

1. Chốt xong `docs/contracts/pathly-v1.md` + Mock JSON để UI chạy song song từ S1.
2. Fix dứt điểm lỗi **"Cuối kỳ ở ngay đầu"** trên cả Backend & Frontend.
3. Chuẩn bị xong bộ syllabus chuẩn 3 dạng + khung IT/CS & THPT VN.

## Danh sách Ticket

- **`PTH-01` (`#315` · Đăng + đại diện 4 team):** Chốt `docs/contracts/pathly-v1.md`, mock `ui/src/demo-data/pathly-v1-mock.json`, `AGENTS.md` và **chốt xong văn bản `docs/adr/004-verified-catalog.md`** theo Phương án B (`ai_formative` có `source_page` + `quote`).
- **`PTH-02` (`#320` · Thắng):** Fix lỗi Cuối kỳ ở đầu ở Backend & Scheduler: thêm `.nulls_last()` vào `order_by(RoadmapNode.week)`, sửa `task_due_at`/`task_release_at` (`src/app/roadmap/nodes.py`), `builder.py`, `duration.py`, `graph.py` trả `resolved_week` hợp lệ.
- **`PTH-03` (`#335` · Đạt & Mân):** Fix lỗi Cuối kỳ ở đầu trên Frontend: bỏ `n.week ?? 1` ở `RoadmapTimeline.tsx`, `core.ts`, `graphState.ts`; sửa race `fallbackGraph` khóa Cuối kỳ ở cột Week 1 trong `GraphCanvas.tsx`.
- **`PTH-04` (`#316` · Đăng):** Chuẩn hóa bộ syllabus theo 3 dạng (`detailed_weekly`, `outcomes_or_topics`, `program_curriculum`) + khung domain IT/CS & THPT VN (`eval/syllabus/`, `data/catalog/`).
- **`PTH-25` (`#327` · Thịnh & Vĩnh):** Rà nhanh (1–2h) bước nào trong pipeline đang chạy LLM thật vs offline để mở đường cho `PTH-07`.

## Tiêu chí Done của Sprint 0

- `docs/contracts/pathly-v1.md` được UI, BE, AI xác nhận trên `#315`, và **team UI chốt xong 1 hướng giao diện duy nhất (Section 1–5 hoặc Section 6) trước tối 5/12** để S1 vào code ngay.
- Milestone có `due_week = null` hiển thị đúng tại `resolved_week` (suy từ `due_date` nếu có, hoặc `max(topic_week) + 1` khi không có `due_date`, hoặc unscheduled khi chưa có tuần học — tuyệt đối không mặc định Tuần 1) trên cả API, Timeline và Graph.
- `.\.venv\Scripts\python.exe dev.py qa test -k "roadmap or planner or today"` và `cd ui && pnpm test` đều xanh.
