# Sprint 1 (6/12 – 10/12) · 2 Cổng Vào, Schema 5 Khối & Roadmap 2 Cấp

> Đọc cùng `AGENTS.md` và `docs/contracts/pathly-v1.md`.
> **Lưu ý UI:** Phương án giao diện cho Roadmap (`Figma Section 1–5 Light Mode` vs `Section 6 Dark Mode Living Graph`) **chưa chốt cứng** — team UI chọn 1 hướng thống nhất trước khi code chi tiết, nhưng đều dùng chung JSON contract ở `docs/contracts/pathly-v1.md`.

## Mục tiêu Sprint

1. Người dùng đi qua **1 trong 2 cổng vào** (Goal + Test đầu vào, hoặc Import Syllabus) trước khi thấy Roadmap.
2. Hiển thị **Roadmap 2 cấp** (Cấp 1: Tiered Course Map có tiến độ thật; Cấp 2: Đường thẳng tuần + 5 khối chuẩn + tách Topic gốc/tự thêm).

## Danh sách Ticket

- **Backend/DB (Thắng):**
  - `PTH-05` (`#321` — **Ưu tiên merge PR schema trong 2 ngày đầu 6/12–7/12**): Migration 5 khối (`course_info`, `course_textbooks`), `syllabi.input_type`, `roadmap_nodes.origin`, `resources.proficiency_level`, bảng `course_prereqs`; chặn `concepts:propose` ghi đè từ slide ngoài. Sync `db/schema.sql` & `docs/openapi.json`. *(Lưu ý: `users.account_level` và `users.birth_year` đã có sẵn trong `db/schema.sql`, không cần tạo mới).*
  - `PTH-10-BE` (`#322`): API `GET /api/v1/program-map`, `GET /api/v1/courses/{id}/workspace`, và **endpoint lưu kết quả Cổng vào 1 (`POST /api/v1/onboarding/diagnostic:start` & `:submit`)** nối với engine `PTH-08` của AI để ghi `ProgramMap` vào DB *(ưu tiên làm xong luồng lưu & trả `ProgramMap` từ DB/seed trước để UI không bị chờ nếu `PTH-08` chưa xong kịp)*.
- **AI Pipeline (Minh & Thịnh):**
  - `PTH-06` (`#328`): Syllabus Classifier 3 dạng + hỗ trợ GDPT THPT + gỡ blocking `unverified_estimate` + fix PDF lỗi (`01_csc10014.pdf`).
  - `PTH-07` (`#329`): Strict extraction giữ nguyên topic gốc, nối `builder.py` + `syllabus_concepts.py` vào API thật, và tự liên kết liên môn (`course_prereqs`).
  - `PTH-08` (`#330`): Engine Cổng vào 1 (Goal → Trình độ → Diagnostic Test → Sơ đồ các môn IT/CS & THPT).
  - `PTH-24` (`#331`): AI đề xuất chỉnh khung tuần trong 1 môn (`roadmap:propose` / `:accept`, mỗi thay đổi có `reason`).
- **UI/UX (Đạt & Mân):**
  - `PTH-09` (`#336`): Đại tu IA về 3 Tab (`Roadmap`, `Library`, `Schedule`) + 2 Cổng vào; bỏ 3 uploader trùng, `CoursesPage`, `TutorialCourses`, nhãn `S4/S5/S6`; tự đổi nhãn tiếng Việt cho `k12`.
  - `PTH-10` (`#337`): Cấp 1 Tiered Course Map (phân tầng cột, tiến độ thật, bấm mở môn + nút `Graph` xem sáng node).
  - `PTH-11` (`#338`): Cấp 2 Đường thẳng tuần + 5 khối + UI tách `[Syllabus gốc]` vs `[Tự thêm]` (bỏ textarea cắt dấu `,`) + chấp nhận đề xuất AI (`PTH-24`).

## Tiêu chí Done của Sprint 1 (Mọi PR chốt merge trước tối 10/12)

- Chạy mượt cả 2 cổng vào (trên mock hoặc API thật) cho IT/CS và THPT VN (`k12`), kịp bàn giao môi trường sạch cho QA đợt 1 sáng 11/12.
- `test_schema_sync.py`, `test_openapi.py`, `test_layers.py` và `cd ui && pnpm run build` đều xanh.
