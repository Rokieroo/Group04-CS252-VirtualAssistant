# Sprint 3 (16/12 – 20/12) · Đóng Băng Tính Năng, E2E & Alpha Test Người Dùng Thật

> Đọc cùng `AGENTS.md` và `docs/contracts/pathly-v1.md`.
> **Nguyên tắc:** Không thêm tính năng mới; tập trung tích hợp, E2E, Alpha Test với 5–10 người dùng thật và hotfix lỗi chặn đường.

## Mục tiêu Sprint

1. Chạy xanh toàn bộ E2E Playwright (5 projects) + `@axe-core/playwright` + `dev.py devops ci`.
2. Mở **Alpha Test** cho người dùng thật (SV IT/CS + học sinh THPT VN), đo thời gian hoàn thành core loop (`<= 10 phút`) và tổng hợp kết quả cho buổi demo/vote.

## Danh sách Ticket

- **QA/Data (Đăng):**
  - `PTH-26` (`#317`): QA thủ công trọn vòng đời người dùng (**đợt 1 dời sang 11/12 đầu S2** sau khi S1 merge; ngày 9/12 chỉ nghiệm thu trước Data/Mock; đợt 2 ở S3).
  - `PTH-22` (`#318`): E2E Playwright + integration cho 2 cổng vào, 3 dạng syllabus, gating, custom topic, Insight học–test, K-12 safety và accessibility *(chạy với deterministic stub/cache `LLM_PROVIDER=fake` và khóa cố định fixture `it_cs` / `k12` để tránh flaky trên 5 Playwright projects)*.
  - `PTH-23` (`#319`): Bug bash, live eval gate (`dev.py devops ci`, `dev.py ai benchmark validate`), Alpha test người dùng thật & diễn tập demo `<= 10 phút` *(tách riêng 2 tài khoản sạch `demo_itcs` và `demo_k12`, cô lập hoàn toàn với dữ liệu Alpha Tester và E2E)*.
- **AI / BE / UI (Làm song song khi không vướng hotfix Alpha):**
  - `PTH-19` (`#334` · Thịnh & Vĩnh): Nâng chất lượng Live KG (`eval/run_graph.py --llm`: Concept F1 `> 0.75`, Strict Edge F1 `> 0.50`).
  - `PTH-20` (`#326` · Thắng): **Chốt hoãn sau Alpha** (chỉ xử lý nếu có bảng cũ gây lỗi `test_schema_sync.py` hoặc xung đột migration).
  - `PTH-21` (`#342` · Đạt & Mân): Dọn CSS xung đột (`!important`, `orientation: portrait`), responsive desktop/laptop, đồng bộ `mockCore.ts` với API thật.

## Tiêu chí Done trước ngày Vote

- `.\.venv\Scripts\python.exe dev.py devops ci` xanh 100%.
- Có báo cáo Alpha Test từ người dùng thật & kịch bản demo `<= 10 phút` chạy không lỗi.
