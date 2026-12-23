# Quy trình Alpha Test Người dùng Thật & Tổng hợp Feedback (`#319`)

- **Issue:** `#319` (`PTH-23`) · Epic `#314` · [`docs/sprints/sprint-3.md`](../sprints/sprint-3.md)
- **Mục tiêu:** Đánh giá khả năng tự sử dụng Pathly (`<= 10 phút` cho core loop không cần hướng dẫn ngoài app) với người dùng thật trước ngày nghiệm thu, đồng thời ghi nhận phản hồi của giảng viên thành issue theo đúng team.

---

## 1. Điều kiện Tiên quyết & Cô lập Môi trường

1. Toàn bộ lỗi **P0** từ [Lượt 2 Lifecycle QA](./reports/lifecycle-round-2-2026-12-15.md) đã được sửa (`#502`, `#504` đã merge; còn `#505` và `#514`) và xác nhận re-test trước khi mời Alpha Tester.
2. **Tách biệt tài khoản hoàn toàn (theo `sprint-3.md`):**
   - Mỗi Alpha Tester dùng một tài khoản riêng (`alpha_itcs_01..`, `alpha_k12_01..`), tuyệt đối **không** dùng chung `demo_itcs`, `demo_k12` hay fixture tài khoản E2E.
   - Tài khoản THPT (`< 18` tuổi, kể cả người tròn 18 tuổi trong năm nay) bắt buộc bật `account_level = k12`, nhập đúng `birth_year` và tick xác nhận **có sự đồng ý của phụ huynh**.

---

## 2. Đối tượng Tham gia Tối thiểu (`#319`)

| Nhóm đối tượng | Số lượng tối thiểu | Điều kiện bắt buộc |
| --- | ---: | --- |
| **Sinh viên IT/CS** (`university`) | `>= 3` người | Chưa từng tự thao tác Pathly trước đó (không tính thành viên nhóm phát triển). |
| **Học sinh THPT** (`k12`) | `>= 1` người | Học sinh cấp 3 tại Việt Nam, **có xác nhận đồng ý của phụ huynh** trước khi tham gia test. |

### Quy tắc An toàn & Bảo mật cho Người thử nghiệm K-12

- Không thu thập tên thật, số điện thoại, email cá nhân hoặc dữ liệu nhạy cảm của học sinh THPT vào repository (`eval/`, `docs/`). Ghi nhận bằng mã ẩn danh (`Tester K12-01`).
- Kiểm tra ngay bước đầu: giao diện hiển thị tiếng Việt phù hợp THPT, mode `girlfriend` của Mina **ẩn hoàn toàn**, nguồn học được lọc qua safe-fetch & K-12 filter.

---

## 3. Quy trình Phiên Test (15–20 phút / người)

### Chuẩn bị cho Tester

- Cấp trình duyệt sạch (Incognito / profile mới) trỏ tới bản build chạy thật (`VITE_BACKEND_MODE=api`, PostgreSQL + backend API).
- Chuẩn bị sẵn tệp mẫu nếu tester thử Cổng 2 (ví dụ [`eval/syllabus/03_cs201_data_structures.txt`](../../eval/syllabus/03_cs201_data_structures.txt) cho IT/CS hoặc [`eval/syllabus/33_k12_toan_11_teacher_plan.txt`](../../eval/syllabus/33_k12_toan_11_teacher_plan.txt) cho THPT), hoặc để tester nhập mục tiêu tự do ở Cổng 1.

### Kịch bản Giao việc (Không gợi ý)

1. **Nhiệm vụ Cổng 1 (Tự học):** *"Hãy tạo tài khoản, nhập mục tiêu bạn muốn học, làm bài kiểm tra đầu vào ngắn và mở bản đồ lộ trình học."*
2. **Nhiệm vụ Cổng 2 & Vòng lặp học:** *"Hãy tải đề cương môn học lên, xác nhận thông tin, mở một chặng học, làm thử bài kiểm tra chặng, xem lại ở Library/Schedule và hỏi Mina xem bạn đang học đến đâu."*
3. **Nguyên tắc Facilitator:**
   - Không chỉ chuột, không giải thích trước thuật ngữ UI.
   - Bấm giờ từ lúc bắt đầu đến khi hoàn thành từng cổng.
   - Nếu người dùng khựng quá **2 phút** hoặc hỏi trực tiếp *"bấm vào đâu?"*, hỗ trợ 1 gợi ý ngắn và đánh dấu `+1 Assist` kèm vị trí bị kẹt.

---

## 4. Bảng Ghi nhận Kết quả Alpha Tester

> Tiêu chí đạt mục tiêu Sprint 3: Hoàn thành core loop `<= 10 phút`, không lỗi crash/500, mỗi điểm khựng/khó hiểu phải được mở issue cho đúng team.

| Mã Tester | Nhóm (`IT/CS` / `K-12`) | Đồng ý PH (nếu K-12) | Cổng sử dụng (`Gate 1` / `Gate 2`) | Thời gian hoàn thành (phút) | Số lần `Assist` | Điểm khựng / Khó hiểu chính | Issue đã mở |
| --- | --- | --- | --- | ---: | ---: | --- | --- |
| `Alpha-CS-01` | `IT/CS` | — | | | | | |
| `Alpha-CS-02` | `IT/CS` | — | | | | | |
| `Alpha-CS-03` | `IT/CS` | — | | | | | |
| `Alpha-K12-01` | `K-12` | `[ ] Đã xác nhận` | | | | | |

### Tóm tắt Khó khăn Phổ biến & Hành động Khắc phục

- **Tỷ lệ hoàn thành `<= 10 phút` không cần hướng dẫn:** `_ / 4`
- **Top 3 điểm UX/AI gây lúng túng nhất:**
  1. *(Chưa ghi nhận — điền sau phiên test)*
  2. *(Chưa ghi nhận)*
  3. *(Chưa ghi nhận)*

---

## 5. Tổng hợp Phản hồi của Giảng viên (`Build Review`)

> Gửi bản build ổn định (sau khi chốt P0) cho giảng viên đánh giá; mọi góp ý được phân loại team và chuyển thành GitHub issue trước ngày demo/vote.

- **Ngày gửi bản build:** `YYYY-MM-DD`
- **Phiên bản / Commit gửi review:** `<branch / commit SHA>`

| STT | Nội dung góp ý của Giảng viên | Phân loại (`AI` / `BE` / `UI/UX` / `QA` / `Docs`) | Mức độ (`P0` / `P1` / `P2`) | Hành động xử lý | GitHub Issue |
| ---: | --- | --- | --- | --- | --- |
| 1 | | | | | |
| 2 | | | | | |
| 3 | | | | | |
