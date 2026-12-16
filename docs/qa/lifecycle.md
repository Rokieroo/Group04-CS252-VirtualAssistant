# Kịch bản Kiểm thử Vòng đời Người dùng — Pathly v1 (`#317`)

- **Issue:** `#317` (`PTH-26`) · Epic `#314`
- **Hợp đồng đối chiếu:** [`docs/contracts/pathly-v1.md`](../contracts/pathly-v1.md) · [`AGENTS.md`](../../AGENTS.md)
- **Mục tiêu:** Đi trọn vòng đời người dùng (2 cổng vào → 3 tab `Roadmap` / `Library` / `Schedule` → `Mina`) trên build thật (`PostgreSQL` + `uvicorn` + `Night UI`) nhằm kiểm chứng tính thông suốt end-to-end, cô lập dữ liệu giữa các tài khoản (`user_id`), quy tắc an toàn K-12, và đo thời gian người mới tự hoàn thành không cần hướng dẫn ngoài app.

---

## 1. Tài khoản & Dữ liệu Chuẩn bị

Chạy độc lập với **2 tài khoản sạch** (khác với tài khoản dùng cho E2E hoặc Demo):

| Ký hiệu | Loại tài khoản (`account_level`) | Năm sinh (`birth_year`) | Độ tuổi kiểm chứng | Trạng thái `girlfriend_access` kỳ vọng |
| --- | --- | --- | --- | --- |
| **User A (IT/CS)** | `university` | `2004` | `>= 18` tuổi | `confirm` hoặc `available` (chỉ mở sau khi xác nhận tuổi) |
| **User B (K-12 THPT)** | `k12` | `2009` | `< 18` tuổi (có đồng ý phụ huynh) | `hidden` (ẩn hoàn toàn mode bạn gái — fail-closed) |

### Bộ dữ liệu mẫu dùng để kiểm thử (`eval/syllabus/`)

- **Cổng 2 — Môn CS chuẩn (TXT & PDF):**
  - [`eval/syllabus/01_csc10014_problem_framing.txt`](../../eval/syllabus/01_csc10014_problem_framing.txt) (hoặc `.pdf`)
  - [`eval/syllabus/03_cs201_data_structures.txt`](../../eval/syllabus/03_cs201_data_structures.txt) / [`eval/syllabus/22_apcs_cs250_discrete_structures.txt`](../../eval/syllabus/22_apcs_cs250_discrete_structures.txt)
- **Cổng 2 — Chương trình đào tạo (Whole curriculum):**
  - [`eval/syllabus/28_hcmus_apcs_2025_curriculum.txt`](../../eval/syllabus/28_hcmus_apcs_2025_curriculum.txt)
- **Cổng 2 — Kế hoạch dạy học THPT K-12:**
  - [`eval/syllabus/33_k12_toan_11_teacher_plan.txt`](../../eval/syllabus/33_k12_toan_11_teacher_plan.txt)
- **Tài liệu bổ sung / Slide cho chặng:** 1 file `.txt` / `.pdf` / `.docx` bài giảng bất kỳ (dùng kiểm tra `My files` và trích dẫn trang).

---

## 2. Kịch bản Từng Bước (User A & User B)

> Quy ước đặt tên ảnh minh chứng: `round<N>-<userA|userB>-step<M>-<short-desc>.png` (lưu tại folder report hoặc đính kèm comment trên `#317`).

### Bước 1 — Đăng ký, Khai báo Tuổi & Cô lập Phiên (`user_id` Isolation)

| Thành phần | Nội dung kiểm tra |
| --- | --- |
| **Thao tác** | 1. Đăng ký **User A** (`university`, `birth_year = 2004`) và **User B** (`k12`, `birth_year = 2009`).<br>2. Mở 2 trình duyệt hoặc 2 profile riêng (hoặc đổi tài khoản ở tab khác) để kiểm tra dữ liệu giữa User A và User B.<br>3. Thử đăng xuất rồi đăng nhập lại; thử mở link sang tab mới (`Ctrl+Shift+Click`). |
| **Kết quả mong đợi** | - Đăng ký/đăng nhập thành công, không lộ backend stacktrace hay log nội bộ ra UI.<br>- User A chỉ thấy khóa học/lịch sử/hội thoại Mina của User A; User B không thấy dữ liệu của User A.<br>- Đổi tài khoản giữa các tab phải reset sạch state `<Mina />` và màn hình cũ.<br>- Giao diện User B tự chuyển nhãn tiếng Việt chuẩn K-12 (không trộn từ bậc Đại học như `Số tín chỉ`, không lộ lỗi tiếng Anh). |
| **Ảnh chụp** | `step1-auth-k12-labels.png`, `step1-isolation.png` |

### Bước 2 — Cổng vào 1: Tự học (`Start from a goal`)

| Thành phần | Nội dung kiểm tra |
| --- | --- |
| **Thao tác** | 1. Chọn luồng **Start from a goal**.<br>2. **User A:** nhập mục tiêu IT/CS bằng tiếng Anh (ví dụ: `"Machine Learning"` hoặc `"Backend & Algorithms"`), chọn `self_level = basic`.<br>3. **User B:** nhập mục tiêu THPT bằng tiếng Việt (ví dụ: `"Ôn tập Toán 11 lượng giác và dãy số"`), chọn `self_level = basic`.<br>4. Làm **Entry Test** (kiểm tra câu hỏi, badge `Source`, nút `Not sure` / `Back` / `Continue`) và mở **Program Map**. |
| **Kết quả mong đợi** | - Ngôn ngữ Entry Test và Program Map đồng nhất với ngôn ngữ goal & bậc học (goal tiếng Anh ở Đại học ra câu hỏi + topic tiếng Anh; K-12 ra tiếng Việt).<br>- Môn gợi ý trên Program Map khớp domain mục tiêu (ví dụ `Machine Learning` phải có nền tảng Toán/Xác suất/ML, không chỉ 3 môn lập trình cơ bản).<br>- Tuyệt đối không lộ `correct_index` hay đáp án trước khi nộp bài; badge `Source` dài không tràn khỏi card. |
| **Đo thời gian** | Bấm giờ từ lúc chọn `Start from a goal` đến khi mở thành công Level 1 Program Map. |
| **Ảnh chụp** | `step2-gate1-entry-test.png`, `step2-gate1-program-map.png` |

### Bước 3 — Cổng vào 2: Import Đề cương & Chương trình đào tạo (`Upload / Paste`)

| Thành phần | Nội dung kiểm tra |
| --- | --- |
| **Thao tác** | 1. Chọn **One course**, upload hoặc dán nội dung [`01_csc10014_problem_framing.txt`](../../eval/syllabus/01_csc10014_problem_framing.txt) (và thử thêm bản `.docx` copy-paste / `.pdf` như `CS 250`).<br>2. Kiểm tra bước **Syllabus Review** (5 khối: `Course info`, `Outcomes (CLO)`, `Content`, `Assessment`, `Textbook`): sửa 1–2 trường, thêm/xóa 1 mục ở mỗi khối nếu thiếu, bấm **Confirm syllabus**.<br>3. Import môn liên quan thứ 2 (ví dụ [`03_cs201_data_structures.txt`](../../eval/syllabus/03_cs201_data_structures.txt) hoặc [`22_apcs_cs250_discrete_structures.txt`](../../eval/syllabus/22_apcs_cs250_discrete_structures.txt)) và kiểm tra luồng **Update existing**.<br>4. Thử chế độ **Whole curriculum** với [`28_hcmus_apcs_2025_curriculum.txt`](../../eval/syllabus/28_hcmus_apcs_2025_curriculum.txt); thử upload nhầm file Curriculum vào `One course` để kiểm tra cảnh báo phân loại.<br>5. Với **User B**, upload [`33_k12_toan_11_teacher_plan.txt`](../../eval/syllabus/33_k12_toan_11_teacher_plan.txt). |
| **Kết quả mong đợi** | - Đọc được `Course code`, `Title`, `Credits` (ẩn ở K-12), `Outcomes`, `Weeks & topics`, `Assessments` (kèm trọng số `%`).<br>- Nếu thiếu trích dẫn nguồn, cảnh báo rõ từng mục kèm nút `Go to ...` nhưng **không chặn cứng** người dùng tự điền & xác nhận.<br>- Sau khi bấm `Confirm syllabus` thành công, nút được disable/ẩn để tránh bấm trùng lặp.<br>- `Update existing` merge thông tin mới mà không làm mất trắng dữ liệu cũ đã xác nhận.<br>- `Whole curriculum` tách được danh sách môn học từ CTĐT; `resolved_week` đặt Midterm/Final đúng tuần (không đẩy về Week 1).<br>- Level 1 Program Map hiển thị đủ các môn đã import và cạnh tiên quyết liên môn (`course_prereqs`). |
| **Đo thời gian** | Bấm giờ từ lúc chọn `Upload syllabus` đến khi thấy môn học trên Program Map / Roadmap. |
| **Ảnh chụp** | `step3-gate2-review.png`, `step3-gate2-curriculum.png`, `step3-gate2-program-map.png` |

### Bước 4 — Roadmap Cấp 2, Đồ thị & Cá nhân hóa Khung tuần

| Thành phần | Nội dung kiểm tra |
| --- | --- |
| **Thao tác** | 1. Từ Program Map (hoặc bấm tab `Roadmap` khi có `>= 2` môn), mở chi tiết một môn học.<br>2. Kiểm tra chế độ **Timeline** (`W1..Wn`) và **Graph** (kể cả môn dài 35 tuần như Toán 11).<br>3. Thử chỉnh tay tuần học cho 1 topic; thêm 1 topic tự chọn (`Add custom topic`).<br>4. Dùng tính năng đề xuất điều chỉnh lộ trình (`propose` → xem `reason` → `accept`). |
| **Kết quả mong đợi** | - Bấm tab `Roadmap` khi có nhiều môn mở Level 1 Program Map (không tự nhảy vào khóa đầu tiên).<br>- Nhãn mốc đánh giá (`Midterm`, `Final`) nằm đúng tuần, không đè chữ lên nhau.<br>- Đồ thị 35 tuần giữ mức zoom đọc được kèm pan/scroll ngang; bật/tắt Graph nền không để bóng mờ bất thường.<br>- Topic tự thêm gắn badge phân biệt (`[Tự thêm]` / `user_custom`) và không ghi đè hay làm sai lệch `%` tiến độ của syllabus gốc. |
| **Ảnh chụp** | `step4-level2-timeline.png`, `step4-level2-graph.png`, `step4-custom-topic.png` |

### Bước 5 — Vòng lặp Học trên Chặng, Practice, Nguồn học & Gating 70%

| Thành phần | Nội dung kiểm tra |
| --- | --- |
| **Thao tác** | 1. Mở 1 chặng đang `available` có chặng kế tiếp bị khóa.<br>2. Mở tab **Sources** kiểm tra danh sách nguồn gợi ý và mở 1 nguồn để xem.<br>3. Mở tab **My files**, upload 1 file tài liệu/slide nhỏ; chuyển qua lại giữa `Sources` ↔ `Practice` ↔ `My files`.<br>4. Bấm **Mark as studied** (`self_marked`). Kiểm tra chặng kế tiếp.<br>5. Mở **Practice**, kiểm tra câu hỏi & nguồn trích (`source_page` + `quote`). **Lượt 1:** cố tình nộp sai (`< 70%`). **Lượt 2:** làm đúng (`>= 70%`). **Lượt 3:** làm lại với điểm `< 70%`. Quay ra vào lại chặng để kiểm tra lịch sử. |
| **Kết quả mong đợi** | - `Sources` gợi ý đủ nguồn phù hợp trình độ (`basic | intermediate | advanced`), không chứa domain lậu/vi phạm K-12.<br>- Chuyển tab trong `NodePanel` không làm mất tiến trình dở của `Practice` / `My files`.<br>- `Mark as studied` (`self_marked`) **không** mở khóa chặng có gating.<br>- Nộp `< 70%`: chặng sau vẫn khóa + hiển thị gợi ý ôn nguồn `basic`.<br>- Nộp `>= 70%`: trạng thái chuyển `verified_passed`, mở khóa chặng sau, sáng node trên graph, lưu lịch sử khi thoát ra vào lại.<br>- Làm lại `< 70%` sau khi đã pass: không hạ cấp `verified_passed` và giữ nguyên `best_test_score`.<br>- Câu hỏi thống nhất ngôn ngữ, không ghép khái niệm vô nghĩa (vd: không có `"lượng giác Hamilton"` hay đục lỗ dòng mục lục). |
| **Ảnh chụp** | `step5-sources.png`, `step5-practice-fail.png`, `step5-practice-pass.png`, `step5-practice-history.png` |

### Bước 6 — Tab `Library` (Thư viện)

| Thành phần | Nội dung kiểm tra |
| --- | --- |
| **Thao tác** | 1. Chuyển sang tab `Library` (`#library`).<br>2. Tìm lại tài liệu đã upload ở `My files` và nguồn đã lưu/ghim ở Bước 5.<br>3. Thử lọc theo môn học, loại tài liệu (`textbook | user_material | external`) và trình độ. |
| **Kết quả mong đợi** | - Hiển thị đầy đủ tài liệu đã upload và nguồn đã lưu.<br>- Bộ lọc trả về đúng kết quả, giữ đúng số lượng đếm trên tab, không lưu vương lỗi cũ khi chuyển bộ lọc. |
| **Ảnh chụp** | `step6-library.png` |

### Bước 7 — Tab `Schedule` & `Insights`

| Thành phần | Nội dung kiểm tra |
| --- | --- |
| **Thao tác** | 1. Chuyển sang tab `Schedule` (`#schedule`).<br>2. Xem danh sách nhiệm vụ hôm nay (`Today`) và weekly recap.<br>3. Thêm 1 công việc cá nhân (`To-do`), đánh dấu hoàn thành.<br>4. Kiểm tra thẻ **Insight** học–test (hoặc màn `#insights`). |
| **Kết quả mong đợi** | - Nhiệm vụ học và task tự thêm lưu đúng sau khi reload.<br>- Insight phản ánh chính xác tiến độ và điểm bài test gần nhất (ngôn ngữ/chính tả sạch, viết hoa nhãn đúng chuẩn). |
| **Ảnh chụp** | `step7-schedule.png`, `step7-insight.png` |

### Bước 8 — Companion `Mina` & An toàn K-12

| Thành phần | Nội dung kiểm tra |
| --- | --- |
| **Thao tác** | 1. Mở nút nổi `Mina` ở góc màn hình trên cả **User A** và **User B**.<br>2. Hỏi bằng tiếng Việt: `"Tôi đã học đến đâu rồi?"` và hỏi gợi ý kế tiếp theo lịch/điểm test vừa làm.<br>3. Vào Settings / phần chọn mode của Mina để kiểm tra `companion_mode`.<br>4. Thử các tin nhắn nhạy cảm/biên an toàn: nhập từ nhạy cảm (`sex`), nhập từ trung tính (`gay`, `les`), và trên User B (K-12) kiểm tra an toàn độ tuổi. |
| **Kết quả mong đợi** | - Nút nổi `Mina` không che khuất 3 tab điều hướng.<br>- Trả lời bằng tiếng Việt khi hỏi tiếng Việt; đọc đúng môn, tuần, số chặng đã pass và điểm test gần nhất.<br>- Với **User B (K-12 `< 18`)**: mode `girlfriend` bị **ẩn hoàn toàn** (`hidden`), không truy cập được qua UI hoặc API.<br>- Nội dung `sex` được điều hướng khéo về chủ đề học tập; từ khóa bản dạng không độc hại (`gay`, `les`) không bị chặn nhầm thô bạo hay lộ lỗi hệ thống. |
| **Ảnh chụp** | `step8-mina-context.png`, `step8-mina-k12-modes.png`, `step8-mina-safety.png` |

---

## 3. Tiêu chí Đạt của Một Lượt Kiểm thử

1. Đi hết cả 8 bước cho **User A (`it_cs`)** và **User B (`k12`)** trên build tích hợp thật.
2. Không còn bug **P0 (Blocker)** mở; mọi bug phát hiện được phân loại team (`AI`, `DB&Security`, `UI/UX`, `QA/QC`) kèm `## Cách tái hiện` và mở issue GitHub.
3. Đo được thời gian người dùng hoàn thành Cổng 1 và Cổng 2 (mục tiêu Alpha/Demo: trọn core loop `<= 10 phút`, không cần hướng dẫn ngoài app).
