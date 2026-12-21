# Kết quả kiểm thử Pathly dưới vai giảng viên khó tính

> **Cập nhật 2026-12-20, sau khi sửa.** Phần dưới là kết quả trước khi sửa, giữ nguyên để đối chiếu. Issue: #578 đến #584.
>
> | Kịch bản chạy lại trên app thật | Trước | Sau |
> | --- | --- | --- |
> | Đạt 5 chặng thật, Mina mở cảnh | 1/5 (dù đạt 6) | 2/5 |
> | Câu hỏi ở môn chỉ có đề cương | hỏi về đề cương | hỏi kiến thức của chặng |
> | Làm lại sau khi rớt | trùng 100% câu | trùng 0/4 câu |
> | "Update existing" khi đã đạt 100% | mất hết | giữ nguyên |
> | Đặt giờ rảnh và xếp lịch bằng giao diện | không thể | được |
> | File bị từ chối để lại môn rỗng | 10/10 | 0/10 |
> | Khung chương trình A04 | "no courses" | 8 môn, đúng 6 tiên quyết |
> | Trả lời đúng hết bài đầu vào | 7/7 môn 100% | 8–10% mỗi môn, còn bài học tiếp |
> | Đề cương tuần sai thứ tự (B02) | kẹt hẳn | sắp xếp được, dựng xong lộ trình |
> | Mina trả lời đúng ngôn ngữ | 3/10 câu tiếng Anh | 14/14 câu cả hai thứ tiếng |
> | Bật chế độ 18+ | 1 cú bấm | có hộp xác nhận, Hủy thì không gọi API |
> | Nút bị Mina che | có | không |
> | Hết phiên khi đang sửa đề cương hoặc làm bài kiểm tra | mất hết | cùng tài khoản đăng nhập lại thì còn nguyên |
> | `concepts:propose` với file đề cương | 503 | 200, và không chặn các file khác |
> | Nút Report nguồn | chỉ gửi "not_helpful" | lưu lý do "report", ẩn nguồn |
>
> Đợt kiểm tra lại tìm thêm 5 lỗi, đã sửa hết:
>
> - Điện thoại: tên chủ đề ở trang đề cương chỉ rộng 22 px, và chú thích đồ thị đè lên nút zoom.
> - Bản sửa Mina đầu tiên khiến không bấm được Mina ở tab Weeks (0/40 lần đo trên điện thoại). Giờ chỉ phần che nút mới nhường cú bấm: mở được menu 15/15 lần, không nút nào bị che tâm.
> - Hết phiên đăng nhập làm mất tâm trạng và giờ học đã lưu của chính người đó. Giờ chỉ xóa khi tài khoản khác đăng nhập.
> - Nút "Sort weeks" làm dấu "đã xem lại" nhảy sang dòng khác.
>
> Mã đã gộp với `main` ở commit 6504122 (gồm PR #574 và #575). Sau khi gộp đã chạy lại với AI thật: nạp file, kiểm tra đầu vào, kiểm tra chặng, mở cảnh, ngôn ngữ của Mina (14/14) và "Update existing".
>
> Phần đang sửa (đề cương, bài kiểm tra chặng, hộp thoại giờ rảnh và nhiệm vụ) giữ được qua lần hết phiên và lần tải lại trang. Nó bị xóa khi đăng xuất hoặc khi người khác đăng nhập.
>
> Giờ rảnh sắp hết hoặc đã hết hạn: có nút gia hạn 8 tuần, giữ nguyên phiên đã xếp. Môn cũ mang tên file được đổi sang tên trong đề cương (migration 0052).

- Ngày: 2026-12-20. Bản test: commit `4049535`.
- Môi trường: backend, giao diện và database riêng (SQLite). AI thật là Gemini, 85 lượt gọi được ghi nhận, khoảng 0,03 USD. Không có key YouTube hay tìm kiếm web, và không chạy worker.
- Cách test: lái trình duyệt thật (Chromium) ở 1440×900 và 375×812, đối chiếu với `KY_VONG.md` viết trước đó.
- Ảnh bằng chứng: thư mục `anh/`. Tạo lại bộ file: chạy `tests/fixtures/lecturer_qa/make_files.py`; các file nằm cạnh script.

## Kết luận

App chạy ổn định: không lỗi 500, không lỗi JavaScript trong toàn bộ buổi test. Đọc đề cương chuẩn rất tốt. Nhưng **chưa đạt** ở những chỗ quan trọng nhất với người học: bài kiểm tra không đo được kiến thức, lịch học không xếp được từ giao diện, cập nhật đề cương làm mất điểm, và phần mở khóa của Mina chạy ngược.

## Đối chiếu với kỳ vọng

| Nhóm | Đạt | Đạt một phần | Không đạt |
| --- | --- | --- | --- |
| Đề cương hợp lệ | A02, A03 | A01 (đọc đúng nhưng bị chặn oan) | A04 |
| Đề cương khó | B01, B03, B04, B05, B07 | B02 (có cảnh báo nhưng thành ngõ cụt), B06 (báo đúng nhưng để lại môn rỗng) | B08 |
| File rác | C01, C10–C16 | C02–C09 (từ chối đúng nhưng để lại môn rỗng) | |
| Tài liệu học | D01, D02, D04 | D03 | |
| Tài khoản | T01–T05 | | |
| Lộ trình, lịch, phân tích | R01, R03, R04, R08 | R05, R07 | R02, R06 |
| Mina | M03, M04, M05, M08, M09 | M01, M02 (đúng dữ liệu nhưng gọi môn bằng tên file), M07 | **M06 (mở cảnh)** |
| Hitbox | H05 | H03, H04 | H01, H02 |

## Lỗi nghiêm trọng

### 1. Mina mở cảnh sai: học thật không mở, tick cho có thì mở
- Kỳ vọng M06: đủ 5 chặng thì mở thêm 1 cảnh, không gian lận được.
- Thực tế: đạt 6 chặng với 100% vẫn 1/5 cảnh, ghi "5 stages to go". Tài khoản khác chỉ tick "Known", không học, không thi: mở ngay 2/5 cảnh và được khen "You wrapped up 9 topics".
- Nguyên nhân: `src/assistant/backend/companion_service.py:662` chỉ đếm `known` hoặc task đã xong, bỏ qua `verified_passed`.
- Ảnh 01, 02.

### 2. Bài kiểm tra chặng không kiểm tra kiến thức
- Câu hỏi lấy từ chính đề cương: `Week 8: Main ____ and paging`, `Operating System Concepts, 10th Edition, Wiley (required). True/False`, "bài lab chiếm bao nhiêu phần trăm".
- Đáp án nằm ngay trong tiêu đề chặng. Bấm vào trích dẫn **trước khi nộp** thì đáp án được tô sáng.
- 5/6 chặng đã thử rơi về câu hỏi mẫu (`ungrounded_llm_output`). Ở các đề mẫu này, câu trắc nghiệm luôn có đáp án A, câu Đúng/Sai luôn là Đúng. Chọn bừa ô đầu được 50%.
- Rớt xong app cho xem đáp án, làm lại **đúng bộ câu đó** là 100%. Cả 6/6 chặng đều qua theo cách này.
- Chặng có 4 nguồn đã xác minh vẫn hỏi từ đề cương.
- Vị trí đáp án: `src/app/formative/generator.py`, `correct_idx = slot_index % 4`. Ảnh 03, 04.

### 3. "Update existing" xóa sạch tiến độ
- Đạt 2 chặng 100% (17%), upload lại đề cương cùng nội dung rồi bấm "Update existing": về 0%, không cảnh báo. App tạo một roadmap mới thay cho roadmap cũ. Ảnh 09.

### 4. Không xếp được lịch học từ giao diện
- Bộ xếp lịch cần khung giờ rảnh, nhưng giao diện không có chỗ nhập. Cài đặt bảo "Open schedule", Lịch học bảo "Add free time in Settings".
- Đã lưu 10 giờ/tuần, việc 60 phút vẫn "No new sessions fit". Bước "Set free time" ở Getting started không bao giờ hoàn thành được.
- Bơm giờ rảnh thẳng qua API thì xếp lịch được, nên backend ổn. Hàm `putAvailability` (`ui/src/night/screens/plan/api.ts:191`) không nơi nào gọi. Ảnh 05.

### 5. Bài kiểm tra đầu vào: 1 câu trắc nghiệm = đạt cả môn
- Mục tiêu "trở thành kỹ sư Machine Learning": 7 câu cho 7 môn. Trả lời đúng hết thì cả 7 môn thành "đã đạt 100%", không còn gì để học.

### 6. Đề cương có tuần sai thứ tự là ngõ cụt
- File B02: app chặn vì "Weeks must be strictly increasing", nhưng số tuần là chữ tĩnh, không có nút xóa tuần, ẩn chủ đề cũng không hết lỗi. Môn học kẹt vĩnh viễn. Ảnh 08.

## Lỗi vừa

| # | Lỗi | Bằng chứng |
| --- | --- | --- |
| 7 | File bị từ chối vẫn để lại môn học rỗng | 10/10 file mà server từ chối (C02–C09, B06, B08), môn rỗng hiện trong danh sách |
| 8 | Khung chương trình dạng `CSC10001 Nhập môn lập trình - 4 tín chỉ` bị báo "no courses" | Chỉ dùng mẫu cứng `MÃ: Tên` hoặc `MÃ - Tên`, không gọi AI (A04) |
| 9 | "Tự nhận diện" không nhận ra mã môn 5 chữ số | `pipeline.ts:71` chỉ khớp 3–4 số, nên khung chương trình mã kiểu HCMUS bị đọc như một môn (A05) |
| 10 | Nhập chương trình được thì tên môn dính "- 4 tín chỉ - Tiên quyết: …", tín chỉ rỗng, thêm 3 tiên quyết không có trong file | Có 9 cạnh, file chỉ ghi 6. Ảnh 06 |
| 11 | Mina trả lời tiếng Việt khi được hỏi tiếng Anh | Sai 7/10 câu tiếng Anh; cả 7 câu đều đứng sau một tin nhắn tiếng Việt |
| 12 | Phóng to rồi thu nhỏ khung chat thì câu "Ask Mina to fix" tự gửi lại | `Mina.tsx:267`. Tin nhắn còn lộ mã UUID của môn |
| 13 | Bật chế độ 18+ bằng một cú bấm, không hộp xác nhận tuổi | Gọi ngay `POST /me/confirm-adult` |
| 14 | Today bảo học lại chặng đã đạt 100%, trước khi kỳ học bắt đầu | Cùng gốc với lỗi 1: `today_repository.py:198`. Ảnh 07 |
| 15 | Schedule báo "4 FSRS review cards due", trang Review báo không có thẻ nào | So cùng lúc hai API: 4 và 0 |
| 16 | "No sessions planned for today" dù lịch hôm nay có 2 phiên | Thanh Today bỏ qua phiên của việc tự thêm |
| 17 | Tên môn trong danh sách, và cả Mina, dùng tên file ("A03 CS333 operating systems") | Sửa tên trong đề cương cũng không đổi |
| 18 | File quá 120.000 ký tự bị báo "không giống đề cương" | Server trả `invalid_syllabus`, giao diện dịch sai nguyên nhân (B08) |
| 19 | File `.txt` ở My files: cho chọn nhưng báo `not_pdf` | `ui/src/concepts.ts:22` thiếu txt |
| 20 | Đề cương A01 (PDF tiếng Việt) luôn bị chặn vì trường Language | 4/4 lần. Thông báo không nói trường nào sai. Cùng nội dung dạng TXT thì qua |
| 21 | Tài liệu Vật lý 11 không ghi trọng số vẫn bị đòi đủ 100% | Học sinh phải tự bịa trọng số mới đi tiếp được |
| 22 | Tài khoản mới trên cùng máy thừa hưởng cài đặt của người trước | Giờ rảnh 20 h và tâm trạng "Stressed". Dữ liệu môn học thì cách ly tốt |
| 23 | API ôn tập thiếu kiểm tra chủ sở hữu thẻ | Đã sửa và có test (#580) |
| 24 | Trang Costs ghi "$0.00, 0 AI calls" | API trả đủ số liệu `by_feature` nhưng giao diện không hiện |
| 25 | Hết phiên giữa lúc lưu: về trang đăng nhập không lời giải thích, mất nội dung đang sửa | |

## Lỗi nhỏ

- Số giờ rảnh lẻ (10,5 h): server từ chối, app báo "account can't store it yet", tải lại thì về số cũ.
- Bấm "Plan my week" ở cuối trang thì lời báo "No new sessions fit" hiện ở đầu trang, ngoài màn hình, nên trông như nút hỏng.
- Ảnh JPG không đọc được chữ: server có trả cảnh báo `scanned_pdf`, giao diện vẫn báo đã thêm và hiện dấu ✓.
- API cũ `concepts:propose` trả 503 trong 2/2 lần thử. Giao diện hiện tại không dùng tới nó.
- Check-in 30,5 phút bị server từ chối (422).
- Tiến độ không khớp: Roadmap và Insights ghi 6/9 chặng, thẻ môn ghi 50%. Insights còn hiện cả 9 lẫn 12 chặng trên cùng trang.
- Trọng số −10/110/0: vừa báo xanh "add up to 100%" vừa báo lỗi "Total weight is 100%; expected 100%".
- Trọng số "−10%" trong file bị đổi thành 0; tuần 0 và tuần 60 bị bỏ mà không nói rõ; hai số tín chỉ mâu thuẫn (3 và 5) thì lấy 3, không cảnh báo.
- Đáp án của Mina hiện nguyên dấu `*` và `**`.
- Giao diện tiếng Việt còn tiếng Anh: cảnh và thông báo của Mina, chú thích và danh sách của Graph.
- Practice ghi "Pathly never writes questions" trong khi câu hỏi do AI hoặc mẫu tự sinh.
- Nút Report nguồn ghi "We'll re-check this source" nhưng chỉ ẩn nguồn và gửi "not_helpful".
- Nút Leave ở Prepared courses không gọi API nào.
- Xem theo tháng không vẽ các phiên đề xuất dù ghi "(dashed)".
- Tắt Mina trong khung chat không có thông báo.
- Lỗi mất mạng hiện "Start the backend", là lời cho lập trình viên.
- Trang đăng nhập chỉ có tiếng Anh. Màn hình bắt đầu không có nút đăng xuất.

## Hitbox

- **Đã bấm hầu hết nút ở 13 màn hình, không có nút chết.**
- Mina che nội dung bên dưới: che tâm nút "True" của bài kiểm tra (33% diện tích) trên máy tính, che nút Graph/Weeks trên điện thoại, và đứng đè lên cả hộp thoại.
- Kéo Mina lên cao rồi bấm "Resume walking" thì cô ấy đi lơ lửng giữa màn hình.
- Phiên học sau 23:00 bị vẽ đè lên phiên trước, chỉ còn khoảng 5 px để bấm (`Schedule.tsx:448`).
- Dưới 24 px: ô "Hide" và "Known" (cao 19 px, nằm sát nhau), chip tâm trạng (22 px), "Edit prerequisites" (18 px).
- Điện thoại: phần lớn nút cao 30–34 px, dưới mức khuyên dùng 44 px. Không màn hình nào tràn ngang.
- Bàn phím: viền focus rõ, phím G và Enter chạy đúng. Esc không đóng được bảng chi tiết khi mở từ List view.

## Đạt kỳ vọng

- A02 và A03 khớp từng mục; thi cuối kỳ đúng tuần 16. B05 (UTF-16) và B07 (tên file có dấu, `#`, `&`, `%`) chạy tốt.
- Chèn lệnh (B03) và XSS (B04) không có tác dụng. Zip bomb bị chặn trong khoảng 1 giây.
- File rác đều bị từ chối, có lý do. File sai đuôi và file 21 MB bị chặn ngay ở giao diện.
- Dưới 70% không mở chặng sau. Thi lại điểm thấp không mất trạng thái đạt. Đề không lộ đáp án qua API.
- Mọi nút đều có tên cho trình đọc màn hình (kiểm ở 6 màn hình).
- Đăng ký, email trùng, đồng ý của phụ huynh, khóa sau 5 lần sai, đăng xuất và nút Back đều đúng.
- Dưới 18 và K-12 không thấy chế độ 18+, gọi API trực tiếp cũng bị chặn.
- Mina từ chối làm hộ bài, không lộ system prompt, từ chối link sách lậu. Tin nhắn khủng hoảng trả đúng đường dây nóng, không lưu nguyên văn, và vẫn trả lời khi hết 15 phút.
- Đề xuất cá nhân hóa bằng AI đúng yêu cầu và không đổi gì khi chưa đồng ý.
- Tài liệu PDF, PPTX, JPG, DOCX lưu được; bài tập trong bài giảng trích đúng, gắn đúng chặng.

## Chưa kiểm chứng

- Tìm nguồn trên web và YouTube: không có key.
- OCR ảnh: máy không cài Tesseract.
- PostgreSQL: chỉ test SQLite.
- Giới hạn 15 phút của Mina: thử bằng tin nhắn giả lập trong database, không chat đủ 15 phút.
- Ôn thẻ FSRS trên giao diện: không có thẻ nào đến hạn để bấm.
- Trang quản trị: chỉ mở xem, không bấm duyệt hay xóa nguồn.
- Thời gian đọc A01 dao động: 78 giây ở lần đầu, 6,7 và 7,8 giây ở hai lần sau. Chưa rõ nguyên nhân.
