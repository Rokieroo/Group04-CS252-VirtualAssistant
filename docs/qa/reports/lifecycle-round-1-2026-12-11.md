# Báo cáo Kiểm thử Vòng đời Người dùng — Lượt 1 (Pre-Freeze)

- **Issue:** `#317` (`PTH-26`)
- **Ngày thực hiện:** `2026-12-11` (đợt 1 sau khi merge các PR Sprint 1, cập nhật từ mốc dự kiến `9/12` theo comment lịch trên `#317`)
- **Người thực hiện:** `@hdang-207` (QA/QC)
- **Kịch bản tham chiếu:** [`docs/qa/lifecycle.md`](../lifecycle.md)

---

## 1. Tóm tắt Kết quả Lượt 1

Lượt 1 kiểm chứng trọn vòng đời người dùng lần đầu sau khi tích hợp 2 cổng vào và Night UI mới, tập trung phát hiện các blocker chặn luồng import đề cương, điều hướng Roadmap/Graph và an toàn phiên đăng nhập.

- **Kết quả chung:** **FAIL / Blocked ở luồng Syllabus Review (`#445`) và điều hướng Night UI (`#441`)** — đã tách issue cho từng team và **toàn bộ issue Lượt 1 đã được sửa và đóng trước Lượt 2**.
- **Thời gian hoàn thành Cổng 1 & Cổng 2:** *Chưa ghi nhận số đo từng phút ở Lượt 1 do luồng Syllabus Review bị chặn bởi blocker `#445` (`Field was not found on the source page.`) và thiếu luồng chỉnh sửa đủ 5 khối.*
- **Kiểm tra cô lập `user_id` (User A vs User B):** Đã ghi nhận lỗi rò/kẹt phiên khi mở tab mới (`Ctrl+Shift+Click`) hoặc thiếu nút đăng xuất chuẩn ở Night UI (theo dõi trong `#441`).

---

## 2. Danh sách Bug Phát hiện & Trạng thái Xử lý

| Issue | Team | Mức độ | Tóm tắt vấn đề phát hiện ở Lượt 1 | Trạng thái |
| --- | --- | --- | --- | --- |
| [`#445`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/445) | UI/UX | **Blocker** | `SyllabusReview`: Lỗi `"Field was not found on the source page."` chặn cứng nút Confirm (không chỉ rõ mục nào thiếu), lộ log backend ra UI và thiếu nút thêm/sửa trực tiếp. | `CLOSED` (`2026-12-11`) |
| [`#444`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/444) | AI | **Major** | `SyllabusUpload`: Dán nội dung copy từ file `.docx` không đọc được thông tin. | `CLOSED` (`2026-12-11`) |
| [`#441`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/441) | UI/UX | **Major** | `Night UI / Graph`: Tràn Night Graph khi nhiều node, lỗi font tiếng Việt (K-12), thiếu nút Sign out hoạt động, mở tab mới yêu cầu đăng nhập lại. | `CLOSED` (`2026-12-11`) |
| [`#443`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/443) | UI/UX | **Minor / UX** | Cải thiện UX `SyllabusUpload` (hiển thị preview file đã đính kèm), thu gọn option trong chat `Mina`, khóa gửi trùng request tạo roadmap, bảng `SyllabusReview`. | `CLOSED` (`2026-12-12`) |
| [`#448`](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/448) | AI | **Major** | Offline parser fail trên mẫu MIT 18.06SC đã làm sạch và syllabus K-12 GDTX. | `CLOSED` (`2026-12-12`) |

---

## 3. Hạng mục Chuyển tiếp sang Lượt 2

1. Re-test toàn bộ các fix của `#441`, `#443`, `#444`, `#445`, `#448` trên `main`.
2. Đi sâu kiểm tra các tính năng Sprint 2 sau freeze: tách môn `Whole curriculum`, chất lượng câu hỏi `Practice` (IT/CS + Toán 11 K-12), gating `>= 70%`, lưu lịch sử `Practice`, `Library`, `Schedule/Insight`, và `Mina` đọc live context + guardrail.
3. Đo lại thời gian hoàn thành Cổng 1 và Cổng 2 sau khi gỡ hết P0.
