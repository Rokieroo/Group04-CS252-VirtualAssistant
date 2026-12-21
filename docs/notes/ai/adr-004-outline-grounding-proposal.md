# Đề xuất: neo trích dẫn đề cương cho `ai_formative` (chờ nhóm duyệt)

- **Trạng thái**: Đề xuất, chờ nhóm duyệt (chưa thuộc [ADR 004](../../adr/004-verified-catalog.md) đã chấp nhận)
- **Ngày**: 2026-12-21
- **Liên quan**: `#579`, [ADR 004 mục 6](../../adr/004-verified-catalog.md#6-bài-tập-nguyên-văn-115--làn-đánh-giá-chặng-ai_formative-315--332)

## Nội dung đề xuất

**Môn chỉ có đề cương.** Khi chặng không có tài liệu học hay nguồn đã xác minh nào ngoài đề cương, `quote` là dòng đề cương nêu tên chủ đề. Trích dẫn này chỉ chứng minh câu hỏi **đúng chủ đề**, không chứng minh **đáp án**: đáp án là kiến thức của mô hình. Vì vậy:

- phần giải thích sau khi chấm phải nêu vì sao đáp án đúng; không hỏi về tuần, trọng số hay thông tin hành chính của đề cương;
- có tài liệu học thì luôn ưu tiên tài liệu, và đáp án phải tìm thấy trong đoạn trích;
- rủi ro chấp nhận: đáp án có thể sai mà trích dẫn không phát hiện được.
