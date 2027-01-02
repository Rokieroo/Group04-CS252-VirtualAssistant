# Kịch bản Demo `<= 10 phút` & Checklist Bug Bash Nghiệm thu (`#319`)

- **Issue:** `#319` (`PTH-23`) · Epic `#314` · [`docs/sprints/sprint-3.md`](../sprints/sprint-3.md)
- **Mục tiêu:** Đảm bảo buổi demo cuối kỳ chạy thông suốt **trọn vẹn trong `<= 10 phút`**, không lỗi phát sinh, đã diễn tập **2 lần liên tiếp thành công** sau khi toàn bộ CI & Live Eval Gate đạt chuẩn.

---

## 1. Cổng Bug Bash & Tiêu chí Chặn (`Go / No-Go`)

Tham chiếu kết quả Bug Bash / Lifecycle Lượt 2 ([`docs/qa/reports/lifecycle-round-2-2026-12-15.md`](./reports/lifecycle-round-2-2026-12-15.md)):

| Mức độ | Định nghĩa | Yêu cầu trước Demo (`#319`) | Issue theo dõi từ `2026-12-15` (cập nhật 25/12/2026, `main@084275ab`) |
| --- | --- | --- | --- |
| **P0 (Blocker)** | Gãy core loop, mất dữ liệu, hỏng luồng chính `Curriculum` / `Practice` / `Goal` / `Sources` / `Roadmap` | **0 bug P0 mở** | **CLOSED:** `#502` (`#511`), `#504` (`#510`), `#505` (`BUG-23`) — *chờ re-test* |
| **P1 (Major)** | Lỗi chức năng có ảnh hưởng UX/ngôn ngữ rõ rệt nhưng có đường vòng | **Đã sửa hoặc có hướng xử lý/ghi chú rõ** | **CLOSED:** `#502` (`BUG-04, 20`), `#503` (`#509`), `#505` (`BUG-10, 11, 12, 15, 17`), `#507` (`#508`), `#514` (`#515`) |
| **P2 (Minor)** | Polish hiển thị nhỏ, viết hoa, gợi ý UX | Ghi nhận backlog hoặc sửa kịp nếu không gây regression | **CLOSED:** `#506` (`BUG-02, 03, 05, 16, 19, 21, SUG-01/02`) |

---

## 2. Checklist Trước Giờ Demo (Pre-Flight)

Chạy kiểm tra trên `main` trước buổi demo ít nhất 2 giờ:

1. **CI Gate xanh 100%:**
   ```powershell
   .\.venv\Scripts\python.exe dev.py devops ci
   .\.venv\Scripts\python.exe dev.py ui e2e
   ```
2. **Dịch vụ chạy thật ổn định:**
   - `docker compose up -d` (PostgreSQL 17 khỏe mạnh)
   - `.\.venv\Scripts\python.exe -m uvicorn assistant.backend.main:app --app-dir src --port 8000`
   - `pnpm --dir ui dev` (truy cập UI với `VITE_BACKEND_MODE=api`)
   - Kiểm tra `LLM_API_KEY` còn quota (`LLM_PROVIDER=gemini`) trước giờ trình bày.
   - **Kiểm tra Vercel Daemon worker (`#700 §1`):** gói Hobby (420 GB-hours/tháng cho 1 GiB daemon) có thể dừng âm thầm sau ~17 ngày. Chạy:
     - `vercel daemons ls` (xác nhận `worker` đang chạy)
     - `vercel daemons scale worker --reset` (bật lại trước demo nếu đang dừng)
     - Kiểm tra bảng `jobs` với `kind = 'search_resources'` (`queued` vs `running` vs `failed` + `error`)
     - Sau buổi demo: `vercel daemons scale worker iad1=0` để tiết kiệm quota.
3. **Hai tài khoản demo sạch, cô lập (`sprint-3.md`):**
   - `demo_itcs` (`account_level = university`, `birth_year = 2004`) — dùng cho **Phần 1 (DSA qua Cổng 2)**.
   - `demo_k12` (`account_level = k12`, `birth_year = 2009`) — dùng cho **Phần 2 (THPT qua Cổng 1)**.
   - Không chứa dữ liệu thử nghiệm lộn xộn từ Alpha Tester hoặc E2E.
4. **File sẵn sàng trên Desktop/thư mục mở nhanh:**
   - Syllabus DSA chuẩn: [`eval/syllabus/03_cs201_data_structures.txt`](../../eval/syllabus/03_cs201_data_structures.txt) (hoặc bản syllabus DSA vàng có đủ 5 khối).
   - Slide phụ/tài liệu ngắn để kéo thả nhanh nếu minh họa `My files`.

---

## 3. Kịch bản Demo Chi tiết (`Tổng thời lượng mục tiêu: 9 phút 30 giây`)

| Mốc thời gian | Phân đoạn | Thao tác trực tiếp trên màn hình | Điểm nhấn cần nói cho hội đồng |
| --- | --- | --- | --- |
| **0:00 – 0:30** *(30s)* | **Mở đầu & Kiến trúc 2 Cổng** | Hiển thị màn hình `Start` trên Night UI với tài khoản `demo_itcs`. | Pathly giải quyết 2 nhu cầu thật: người học **có đề cương trường** (Cổng 2) và người **tự học từ mục tiêu** (Cổng 1), quy về 3 tab thống nhất (`Roadmap`, `Library`, `Schedule`) + trợ lý `Mina`. |
| **0:30 – 2:30** *(2m)* | **Phần 1A · Cổng 2: Import Đề cương DSA** | Chọn **Upload syllabus** → chọn `One course` → upload [`03_cs201_data_structures.txt`](../../eval/syllabus/03_cs201_data_structures.txt). Mở **Syllabus Review**, lướt qua **5 khối** (`Course Info`, `Outcomes`, `Content`, `Assessment`, `Textbook`), chỉ mục `resolved_week` đặt Midterm/Final đúng tuần, bấm **Confirm syllabus**. | Nhấn mạnh **trích dẫn trang thật (`source_page`)** khi cảnh báo thiếu mục (không bịa dữ liệu) và quy tắc chống đặt nhầm Final Exam về Tuần 1. |
| **2:30 – 4:00** *(1m30s)* | **Phần 1B · Roadmap 2 Cấp & Đồ thị** | Mở **Level 1 Program Map** (nếu đã seed 1 môn tiên quyết như NMLT/KTLT sẽ thấy cạnh nối liên môn) → bấm vào DSA xem **Level 2 Weekly Roadmap** & bật **Graph**. | Tách bạch **Topic syllabus gốc** với **Topic tự thêm**, kết nối tiên quyết DAG không chu trình. |
| **4:00 – 5:45** *(1m45s)* | **Phần 1C · Học trên Chặng & Gating 80%** | Mở 1 chặng `available`:<br>1. Tab **Sources** (nguồn vetted, lọc an toàn, không link lậu).<br>2. Chỉ nút **Mark as studied** đang **bị khóa** cho tới khi đạt Stage Check (`>= 80%`, xem `PASS_THRESHOLD_PCT = 80` trong `src/app/roadmap/gating.py`).<br>3. Bấm **Practice**: câu hỏi ghi `source_page`; trả lời & nộp bài → mỗi câu hiện đầy đủ **`quote` + `source_page`** (ADR-004 Phương án B). Đạt **`>= 80%`** → mở khóa **Mark as studied** và chặng sau phụ thuộc (`Comparison Sorts`...). *(Lưu ý: trên `CS201`, Tuần 2 có thể đã `Available` sẵn vì không bị chặn trực tiếp bởi Tuần 1, còn Tuần 3 khóa sau Tuần 2).* | Nhấn mạnh **Gating 80%** chống học vẹt (`Mark as studied` không thể bỏ qua bài kiểm tra) và câu hỏi formative luôn bám trích dẫn nguồn kiểm chứng được. |
| **5:45 – 6:45** *(1m)* | **Phần 1D · Library, Schedule & Mina** | Chuyển nhanh tab **Library** (nguồn đã lưu/tài liệu) → tab **Schedule** (task hôm nay + Insight học–test) → bấm nút nổi **Mina** hỏi tiếng Việt: *"Tôi đã học đến đâu rồi và hôm nay nên ôn gì?"* | Mina đọc **live progress + điểm test + lịch trình thật** bằng tiếng Việt, giao diện gọn không che 3 tab. |
| **6:45 – 9:15** *(2m30s)* | **Phần 2 · Cổng 1: Luồng THPT K-12 (`demo_k12`)** | Chuyển sang profile trình duyệt đã đăng nhập `demo_k12`:<br>1. Chỉ toàn bộ nhãn đã Việt hóa thuần THPT (không có tín chỉ Đại học).<br>2. Chọn **Start from a goal** → nhập mục tiêu Toán 11 (ví dụ: *"Ôn tập Lượng giác và Dãy số lớp 11"*), chọn `Basic`.<br>3. Trả lời nhanh 2–3 câu **Entry Test** (có `Not sure`) → sinh **Program Map**. mở cài đặt Mina xác nhận **mode `girlfriend` bị ẩn hoàn toàn** ở tài khoản `< 18`. | Chứng minh cùng 1 engine nhưng thích ứng cả Đại học IT/CS lẫn THPT Việt Nam (`account_level = k12`) với cơ chế bảo vệ lứa tuổi fail-closed. |
| **9:15 – 9:30** *(15s)* | **Chốt kết quả** | Quay về màn Program Map tổng quan. | Tóm tắt số liệu Eval & Test coverage của nhóm; sẵn sàng cho Q&A. |

---

## 4. Phương án Dự phòng (Fallback Plan)

- **Nếu Gemini API chạm rate-limit (`429`) hoặc mạng hội trường chậm giữa chừng:**
  - Với các bước đọc/extract syllabus đã chuẩn bị, sẵn sàng fallback dùng file `.txt` sạch (`03_cs201_data_structures.txt`) hoặc chuyển bản demo dự phòng chạy cấu hình đã cache / `LLM_PROVIDER=fake` trên cổng phụ để trình bày luồng UI & logic gating không bị gián đoạn.
- **Nếu tạo Roadmap mất `> 10s`:** Tận dụng 10 giây đó để giải thích nguyên lý DAG tiên quyết & ADR-004 Phương án B trên slide/màn hình chờ thay vì bấm gửi trùng request.

---

## 5. Nhật ký Diễn tập (`Yêu cầu #319: 2 lần liên tiếp <= 10 phút, không lỗi`)

| Lần diễn tập | Ngày / Giờ | Commit / Môi trường | Tổng thời gian | Lỗi / Trục trặc gặp phải | Kết quả (`PASS` / `FAIL`) |
| ---: | --- | --- | ---: | --- | --- |
| **Lần 1** | `2026-12-26 10:02–10:12` *(UTC+7)* | Vercel prod (`pathly-cs252` + `cs252-virtual-assistant`) @ `15d68550` | `10m 41s` | 0 lỗi console; 9/9 bước chạy được. Chậm ở `parse` (22.8s), `confirm` (26.4s), `Mina` (12.4s), `K-12 map` (8.9s). `Sources` treo >40s (`0` nguồn) và 4 lỗi UI nhỏ — đã tạo `#700`. | `FAIL` *(vượt 10m + `#700`)* |
| **Lần 2** | `2026-12-27 13:24–13:31` *(UTC+7)* | Vercel prod (`pathly-cs252` + `cs252-virtual-assistant`) @ `b54ed45d` | `6m 37s` | 0 lỗi console; 9/9 bước pass; toàn bộ fix `#702`/`#703` verify live (`LaTeX`, `1016x722`, K-12 copy, `GoalGate`, SGK tr. 26/49). `Sources` kết thúc gọn (~15s). Bắt gặp 1 lỗi z-index nhỏ Mina đè dialog Sign out (đã fix ở `#715`). | **`PASS`** |
| **Lần 3** | `2027-01-02 17:27–17:33` *(UTC+7)* | Vercel prod (`pathly-cs252` + `cs252-virtual-assistant`) @ `9e07dfdc` | `6m 21s` | 0 lỗi console, 0 HTTP 4xx/5xx; WebP Mina sạch (`#644`), z-index dialog Sign out đè đúng lên Mina (`#715`), 5 khối + W6/W9/W10 đúng, `Sources` kết thúc gọn (`insufficient`), Stage Check 100% + `quote`/`source_page` không lộ LaTeX thô, Mina trả lời tiếng Việt theo tiến độ thật (`23.3s`), K-12 tiếng Việt + ẩn `girlfriend`. Lưu ý nhỏ: dashboard `#courses` chờ skeleton ~15s trước khi chuyển `#start`. | **`PASS`** *(đủ 2 lần liên tiếp `<= 10m`)* |
