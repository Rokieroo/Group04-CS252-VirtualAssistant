# Sprint 2 (11/12 – 15/12) · Vòng Lặp Gia Sư, Gating, Library, Insight & Mina

> Đọc cùng `AGENTS.md` và `docs/contracts/pathly-v1.md`.
> **Lưu ý:** Văn bản `docs/adr/004-verified-catalog.md` và phạm vi `tests/test_safeguards.py` (làn `src/app/assessments/` hoặc `src/app/formative/`) đã khóa từ S0 (`#315`); ở S2 chỉ kiểm chứng và mở rộng thêm test khớp với `PTH-13 (#332)` (và chạy QA thủ công đợt 1 từ **11/12** ngay sau khi S1 merge xong, **kiểm tra kỹ cô lập dữ liệu `user_id` giữa User A và User B**).

## Mục tiêu Sprint

1. Hoàn thiện vòng lặp **Học → Tự tick tay (không mở khóa chặng có gating) / Làm Test chặng (`>= 70%`) → Mở khóa chặng sau (chỉ qua `verified_passed` hoặc `placement known`) / Gợi ý nguồn `Basic`**.
2. Hoàn thiện **Tab `Library`**, **Tab `Schedule` (Progress + Insight học–test + To-do)** và **Companion `Mina`** tiếng Việt gọn nhẹ.

## Danh sách Ticket

- **Backend/DB (Thắng):**
  - `PTH-12` (`#323`): API tiến độ 2 chế độ (`self_marked` / `verified_passed`) & Gating Engine `>= 70%`; trả `status` & `mastery` thật; nối `attempts` cập nhật FSRS.
  - `PTH-15` (`#324`): Hợp nhất API nguồn học & dựng `GET /api/v1/library` (lọc theo môn/kind/level) + ghi nhận `material_opened_at`.
  - `PTH-16` (`#325`): Insight API (`GET /api/v1/courses/{id}/insights`) tính độ trễ học–test & điểm số; nối `context_snapshot` realtime và dữ liệu Insight vào `Mina` (tiếng Việt qua `src/app/companion/mina.py` và cổng 4 trạng thái `girlfriend_access_state()` trong `persona.py` đã có trên `main`; giữ **fail-closed:** nếu `birth_year` là `null`, `account_level = k12`, hoặc chưa `adult_verified` thì ẩn/chặn `girlfriend` mode).
- **AI Pipeline (Thịnh & Vĩnh):**
  - `PTH-13` (`#332`): Engine test chặng theo ADR-004 Phương án B (`ai_formative` bắt buộc có `source_page` + `quote` kiểm chứng được), chấm tự động, vượt qua `test_safeguards.py`.
  - `PTH-14` (`#333`): Adaptive Recommend theo trình độ (`basic | intermediate | advanced`) & tiến độ; bỏ hardcode `level_fit = 1.0`, bảo toàn bộ lọc K-12.
- **UI/UX (Đạt & Mân):**
  - `PTH-17` (`#339`): Luồng học trên chặng (nút tự tick tay, mở `Practice`, render MCQ trong `CitedHelp`, fix `👍 Helpful`, màn hình Pass/Review first gợi ý nguồn `Basic`).
  - `PTH-18` (`#340`): Tab `Library` & Tab `Schedule` (Progress các môn, Widget Insight, lịch tuần, thêm To-do; fix `TodayPage` & bỏ Login/Chat trùng trong `Workspace.tsx`).
  - `PTH-27` (`#341`): Làm lại UI `Mina` thành 1 nút nổi gọn ở góc không che 3 tab, hiển thị context trang hiện tại, ẩn `girlfriend` mode cho K-12/dưới 18.

## Tiêu chí Done của Sprint 2 (Feature Freeze cuối 15/12)

- Làm rớt test chặng (`< 70%`) → giữ khóa chặng sau (nếu chưa từng mở khóa; thi lại rớt vẫn giữ nguyên `verified_passed` và trạng thái đã mở khóa) & gợi ý nguồn `Basic`; pass (`>= 70%`) → mở khóa chặng sau & sáng node trên đồ thị.
- Cập nhật kịp `pathly-v1-mock.json` / `mockCore.ts` nếu có chỉnh sửa nhỏ ở API thật để không lệch field khi chạy E2E ở S3.
- `test_k12_safety.py`, `test_safeguards.py`, `dev.py qa test` và `cd ui && pnpm test && pnpm run build` đều xanh.
