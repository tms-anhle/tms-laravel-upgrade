---
description: Soạn báo cáo kết quả nâng cấp cho khách (テスト結果報告書, vi/ja)
argument-hint: "[run_id] [vi|ja]"
---

Dùng skill `laravel-upgrade`. Bước 5 — báo cáo.

Tham số: `$ARGUMENTS` (run mặc định là run mới nhất; ngôn ngữ mặc định `vi`, `ja` = tiếng Nhật trang trọng).

1. Gọi `run_report`. Run chưa `done` → nói rõ báo cáo chỉ là tạm thời.
2. Lấy thêm số liệu thật từ workspace: `git -C <workspace> diff --stat <start_ref>..HEAD -- . ':!composer.lock' ':!tests'` và danh sách tag `hop-*`. Không bịa số; thiếu số liệu thì để `[cần bổ sung]`.
3. Soạn báo cáo Markdown gồm:
   1. Tóm tắt: phiên bản trước → sau, kết quả characterization (số golden khớp), thời gian agent.
   2. Lộ trình thực tế từng hop (tự động / agent sửa / người sửa), lý do bỏ qua major nếu có.
   3. Thay đổi code: nguồn (Rector / agent / người), bảng file chính + lý do (lấy từ findings `decision` và diff).
   4. Kiểm chứng: 7 gate và ý nghĩa.
   5. Khác biệt đã chấp nhận (người duyệt) kèm lý do.
   6. Ảnh hưởng khi triển khai: findings `deploy` (biến .env mới, PHP production…).
   7. Bug có sẵn giữ nguyên (findings `bug` + danh sách từ bước lưới an toàn nếu có trong hội thoại).
   8. Rủi ro còn lại (findings `risk`) và so sánh giờ công (để trống phần thủ công cho team điền).
4. Ghi file `<run_dir>/customer-report-<lang>.md`, đưa đường dẫn. Nhắc người dùng đọc duyệt trước khi gửi khách.
