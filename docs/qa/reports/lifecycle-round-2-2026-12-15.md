# Báo cáo Kiểm thử Vòng đời Người dùng — Lượt 2 (Sau Freeze / Demo Re-test)

- **Issue:** `#317` (`PTH-26`) & `#319` (Bug Bash)
- **Ngày thực hiện:** `2026-12-15`
- **Commit kiểm thử:** `main` @ `6b43738` (local Docker PostgreSQL + `uvicorn` + Vite UI)
- **Người thực hiện:** `@hdang-207` (QA/QC)
- **Kịch bản tham chiếu:** [`docs/qa/lifecycle.md`](../lifecycle.md)

---

## 1. Tóm tắt Kết quả Lượt 2 & So sánh với Lượt 1

### Điểm đã cải thiện rõ rệt so với Lượt 1 (`2026-12-11`)

- **Blocker `#445` đã được gỡ:** Thông báo `"Field was not found on the source page."` trên `SyllabusReview` đã liệt kê cụ thể từng mục kèm liên kết `Go to ...` và checkbox xác nhận, không còn chặn cứng `Confirm syllabus`.
- **Nút thêm/sửa 5 khối & font tiếng Việt (`#441`, `#443`):** Đã hiển thị đầy đủ hơn trên Night UI.
- **Companion `Mina`:** Trả lời tự nhiên bằng tiếng Việt, đọc **đúng ngữ cảnh thực tế** (tên khóa học, tuần học hiện tại, chặng đang dừng, điểm bài test `50%`, số chặng đã pass `2/4`), giữ an toàn hợp lý (`sex` được điều hướng về việc học; từ khóa trung tính `gay`/`les` không bị false-positive block).

### Trạng thái Lượt 2

- **Kết quả chung:** **Còn 24 lỗi thực nghiệm (`BUG-01`–`BUG-24`) + 2 đề xuất UX (`SUG-01`, `SUG-02`)**, trong đó có **6 lỗi P0** chặn trải nghiệm chuẩn ở `Whole curriculum`, `Practice Toán 11`, `Goal ML`, `Sources`, `Lưu lịch sử Practice`, `Update existing`, và điều hướng `Tab Roadmap`. Tất cả đã được gom thành các issue riêng theo từng team (`#502`–`#507`, `#514`).
- **Thời gian hoàn thành Cổng 1 & Cổng 2:** *Chưa chốt số đo thời gian tự đi trọn luồng `<= 10 phút` vì còn các điểm tắc ở `BUG-24` (thiếu nguồn `Sources` để test tiếp `Library`), `BUG-06` (không lưu lịch sử `Practice`), và `BUG-13` (`Whole curriculum`). Sẽ đo chính thức ngay sau khi các issue P0 được merge.*

---

## 2. Kết quả Chi tiết Theo Từng Bước (`lifecycle.md`)

| Bước | Nội dung kiểm thử | Kết quả Lượt 2 | Bug / Ghi chú |
| --- | --- | --- | --- |
| **Bước 1** | Auth, K-12 labels, cô lập phiên | **Partial** | K-12 còn lẫn câu lỗi tiếng Anh (`BUG-15`) và hiện `Số tín chỉ` (`BUG-16`). Đổi tài khoản giữa 2 tab trên NightApp cần gắn `key={app.session}` (issue `#505`, review bug `#3`). Đăng xuất thiếu hộp thoại xác nhận (`SUG-01`). |
| **Bước 2** | Cổng 1 (`Start from a goal`) | **FAIL (P0/P1)** | Goal tiếng Anh trên acc Đại học sinh câu `Entry Test` tiếng Việt (`BUG-20`); goal `Machine Learning` chỉ sinh 3 môn cơ sở NMLT/KTLT/DSA và trộn Anh–Việt (`BUG-22`); badge `Source` dài tràn khỏi card (`BUG-21`); cần bước tổng kết điểm trước khi tạo Roadmap (`SUG-02`). |
| **Bước 3** | Cổng 2 (`Upload`, `Review`, `Curriculum`) | **FAIL (P0/P1)** | `01_csc10014` dán text thiếu `Credits` (`BUG-01`); PDF `CS 250` thiếu `Credits`, `Outcomes`, `Weeks & topics` (`BUG-07`); `22_apcs_cs250` thiếu trọng số `%` và `Credits` (`BUG-08`); `Update existing` ghi đè dữ liệu cũ (`BUG-09`); `Confirm syllabus` không disable sau khi lưu (`BUG-10`); `Whole curriculum` với `28_hcmus_apcs_2025_curriculum.txt` chỉ hiện 2 môn sẵn có (`BUG-13`); chưa cảnh báo upload nhầm Curriculum ↔ One course (`BUG-14`); ô ngày không gõ tay được (`BUG-02`); vạch modified thô (`BUG-03`). |
| **Bước 4** | Roadmap cấp 2 & Đồ thị | **FAIL (P0/P1)** | Bấm tab `Roadmap` tự nhảy vào khóa đầu tiên thay vì Level 1 Program Map (`BUG-23`); các mốc evaluation đè chữ cột phải (`BUG-11`); đồ thị 35 tuần Toán 11 thu nhỏ quá bé (`BUG-17`). |
| **Bước 5** | Học trên chặng, `Practice`, `Sources`, `Gating` | **FAIL (P0)** | `Sources` gợi ý chưa đủ tài nguyên (`BUG-24`); chuyển tab `NodePanel` mất progress `Practice`/`My files` (`BUG-12`); hoàn thành `Practice` không lưu vào lịch sử (`BUG-06`); câu hỏi `Practice` bị trộn EN/VI (`BUG-04`) hoặc vô nghĩa ở Toán 11 (`BUG-18`: `"Phương trình lượng giác Hamilton."`, đục lỗ mục lục); nhãn `Multiple choice`/`True / false` chưa capitalize và lặp `· p.1 · p.1` (`BUG-05`). |
| **Bước 6** | Tab `Library` | **Blocked một phần** | Do `BUG-24` không đủ `Sources` để lưu/test đầy đủ chuỗi học từ material; các lỗi hiển thị số đếm/filter sau PR #513 đang theo dõi tại `#514`. |
| **Bước 7** | Tab `Schedule` & `Insights` | **Partial (Minor)** | Insight đọc đúng tiến độ & điểm test; badge `nhắc nhẹ` chưa viết hoa chữ đầu và dư dấu chấm (`góc lượng giác..`) (`BUG-19`). |
| **Bước 8** | Companion `Mina` & An toàn K-12 | **PASS** | Trả lời tiếng Việt, đọc đúng context (`33 k12 toan 11 teacher plan`, Tuần 1, 50%, 2/4 chặng). Xử lý tốt `sex` (redirect về học tập) và `gay`/`les` (không false-positive block). |

---

## 3. Phân bổ Bug theo Team (Đã mở Issue GitHub)

| Issue | Team | Mức độ | Các mã lỗi bao gồm (`2026-12-15` + Static Codebase Review) | Trạng thái trên `main` (`97e9cfa`) |
| --- | --- | --- | --- | --- |
| [`#502`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/502) | **AI** | **P0 / P1** | `BUG-13` (Curriculum), `BUG-18` (Practice Toán 11), `BUG-22` (Goal ML), `BUG-24` (Sources coverage), `BUG-04` (Practice EN/VI), `BUG-20` (Entry Test EN/VI). *(Ghi chú: `BUG-01/07/08` theo dõi thêm sau PR `#499`).* | **CLOSED** (`#511`, `97e9cfa`) — *chờ re-test* |
| [`#503`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/503) | **AI** | **P1 / P2** | `BUG-14` (Cảnh báo upload nhầm Curriculum/One course), `BUG-19` (`..` ở Insight), cộng các lỗi kỹ thuật từ Codebase Review (`ChatProvider.last_usage`, `week=None` ở `prereq_rules`, PDF image fallback, timeout, bảng điểm `line_extract`). | **CLOSED** (`#509`, `d56deef`) — *chờ re-test* |
| [`#504`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/504) | **DB&Security / BE** | **P0 / Major** | `BUG-06` (Lưu lịch sử `Practice`), `BUG-09` (`Update existing` merge thay vì ghi đè), cộng lỗi review (`ReviewCard` lock/FSRS race, `ReportCache`, `Retry-After`, SQL count, `DELETE /me`). | **CLOSED** (`#510`, `47f3f9d`) — *chờ re-test* |
| [`#505`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/505) | **UI/UX** | **P0 / P1** | `BUG-23` (Tab `Roadmap`), `BUG-10` (Nút `Confirm syllabus`), `BUG-11` (Đè chữ mốc đánh giá), `BUG-12` (Mất state `NodePanel`), `BUG-15` (Lỗi K-12 tiếng Anh), `BUG-17` (Đồ thị 35 tuần), cộng `#3` (đổi tab lộ chat), `#12` (ARIA `aria-pressed`). | **OPEN** |
| [`#506`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/506) | **UI/UX** | **P2 / UX** | `BUG-02` (Date input), `BUG-03` (Vạch modified), `BUG-05` (Capitalize & `· p.1 · p.1`), `BUG-16` (`Số tín chỉ` ở K-12), `BUG-19` (`Nhắc nhẹ`), `BUG-21` (Badge `Source` tràn), `SUG-01`, `SUG-02`, cộng `#11`, `#13`, `#19`. | **OPEN** |
| [`#507`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/507) | **QA/QC** | **Major** | Bổ sung `testMatch` bị sót trong `ui/playwright.config.ts`, UI checks trong `dev.py devops ci`, fixture tuổi K-12/người lớn, Safeguard regex. | **CLOSED** (`#508`, `cff7f53`) |
| [`#514`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/514) | **UI/UX** | **P1 / P2** | Follow-up PR `#513`: notice không chặn Confirm trên Night Syllabus review, xóa CourseInfo metadata, lỗi Insights nhiều môn, giữ số lượng tab Saved trên Library. | **OPEN** *(PR `#515` đang mở)* |

---

## 4. Bước Tiếp theo để Đóng `#317` & Chuẩn bị `#319`

1. Chờ các issue UI/UX còn mở (`#505`, `#514`/PR `#515`) merge về `main`, rồi chạy re-test xác nhận các fix của `#502`, `#503`, `#504`, `#505`, `#514` và **ghi lại thời gian hoàn thành thực tế** cho người dùng mới ở Cổng 1 và Cổng 2.
2. Ghi nhận minh chứng ảnh chụp cuối cùng và cập nhật trạng thái đóng `#317`.

---

## 5. Kết quả Re-test Lượt 2 Sau Freeze (`2026-12-17`, `main` @ `da62bbe`)

Sau khi toàn bộ các issue fix từ Lượt 2 (`#502`–`#507`, `#514`) và Playwright E2E (`#318`, PR `#517`) đã merge về `main` @ `da62bbe`, QA đã chạy lại toàn bộ vòng đời người dùng thật (`SQLite` + `uvicorn` + `Vite` với `LLM_PROVIDER=gemini`, ghi hình `20m 14s`).

### 5.1. Thời gian Hoàn thành Cổng 1 & Cổng 2 (Mục tiêu `<= 10 phút`)

| Luồng | Tài khoản | Thời gian thực tế | Kết quả (`<= 10m`) | Chi tiết quan sát |
| --- | --- | --- | --- | --- |
| **Gate 1** (`Goal → Self-level → Entry Test → Map`) | User A (`university`) | **`4m 49s`** | **PASS** | Goal `Machine Learning`, 8 câu Entry Test tiếng Anh đồng nhất + màn hình rà soát `Your answers` → 8 môn Tier 1–4. |
| **Gate 2a** (`One course: 01_csc10014_problem_framing.txt`) | User A (`university`) | **`50s`** | **PASS** | 33 stages, 148 prerequisites, mốc đánh giá `W6`/`W10` không đè chữ. |
| **Gate 2b** (`Whole curriculum: 28_hcmus_apcs_2025_curriculum.txt`) | User A (`university`) | **`56s`** | **PASS** | Tách đủ **74 courses** liên kết prerequisite edges; bấm tab `Roadmap` về `#program`. |
| **Gate 2 K-12** (`33_k12_toan_11_teacher_plan.txt`) | User B (`k12`) | **`1m 36s`** | **PASS** | 35 tuần, 36 chủ đề (gồm thêm tuần tự chọn `Nghỉ hè` nhãn `Tự thêm` + nhập % kiểm tra), ẩn `Số tín chỉ`. |

### 5.2. Xác nhận Sửa Lỗi & Ghi chú P2/Minor Còn Lại

- **Đã xác nhận PASS / FIXED:**
  - `BUG-05`, `BUG-10`, `BUG-11`, `BUG-13`, `BUG-16`, `BUG-17`, `BUG-18`, `BUG-20`, `BUG-21`, `BUG-23`, `SUG-01`, `SUG-02`: hoạt động ổn định, không còn lỗi JS/500/429 trên Console & Network.
  - **Gating `<70%` / `>=70%`:** kiểm tra trên User A (`50%` → `Chưa đạt` giữ khóa; làm lại `>=70%` → `Đã thành thạo!` mở khóa chặng sau) và User B (`Toán 11`, câu hỏi bám sát kế hoạch dạy học).
  - **Mina & K-12 Safety:** User B (`<18`) ẩn chế độ `girlfriend`, từ chối khéo `"mình thích cậu"` bằng tiếng Việt và nhắc ôn `Bài 1` (50% → 70%).
- **Ghi chú P2 / Minor (không chặn `#317`, ghi nhận để team theo dõi):**
  1. **Minor K-12:** Cảnh báo trùng chủ đề vẫn còn chuỗi tiếng Anh `"Topic '...' appears in multiple weeks: 22, 23"`.
  2. **`Sources` / `Practice` khi chạy local không gắn API search ngoài:** Trên `Orientation`, `Limits and continuity`, `Bài 1 Toán 11`, tab `Sources` báo `"No source is good enough yet"` và `Practice` báo `"No cited exercises for this stage yet"` (phần `Test me` / `Kiểm tra tôi` vẫn chạy bình thường từ syllabus).
  3. **UX P2:** (a) Tab `Practice` chưa hiển thị lịch sử các lần làm bài / `Test me` dù backend đã lưu (`Mina` và `Insights` đọc được); (b) Khung `#signin` vỡ layout khi thu quá nhỏ; (c) Thanh description trên `#program`/`#roadmap` che một phần đồ thị lớn và chưa có zoom/pan POV ở chế độ xem thường.

### 5.3. Kết luận `#317`

- **Trạng thái:** **ĐẠT** — Hoàn tất cả 2 lượt QA thủ công (`2026-12-11` và `2026-12-15` / re-test `2026-12-17`), xác nhận thời gian Gate 1 & Gate 2 đều dưới `10 phút`, đủ 2 luồng `university` & `k12`. Đủ điều kiện đóng `#317`.
