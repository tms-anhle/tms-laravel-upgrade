---
description: Soạn và kiểm tra plan nâng cấp (danh sách hop) từ kết quả khảo sát
argument-hint: "[repo] [tên dự án]"
---

Dùng skill `laravel-upgrade` (đọc `references/plan-template.toml` trước khi viết). Bước 2 — kế hoạch.

Tham số: `$ARGUMENTS`.

1. Cần kết quả khảo sát: dùng kết quả `survey` trong hội thoại này, nếu chưa có thì gọi `survey`.
2. Gọi `doctor` lấy `plans_dir`. File plan: `<plans_dir>/<tên>.toml`. Nếu file đã tồn tại: đọc, chỉ sửa phần cần, không ghi đè khi chưa hỏi.
3. Thông tin đầu vào chưa rõ thì hỏi gọn trong MỘT lần AskUserQuestion (bỏ câu đã biết):
   - `start_ref`: tag/branch có characterization test (nếu chưa có lưới an toàn → ghi tạm `safety-net` và nói rõ phải làm bước 3 trước).
   - Tài khoản đăng nhập cho smoke test (lấy từ seeder nếu tìm thấy — đọc `database/seeders`).
   - Biến `.env` đặc biệt.
4. Soạn plan theo nguyên tắc trong skill: hop `baseline` → các hop framework (gộp major khi có lý do) → hop PHP cuối. Lấy `smoke_pages` từ `routes/web.php` (GET, không tham số, cần đăng nhập). Viết `hints` cụ thể cho từng hop.
5. Gọi `validate_plan`. Sửa đến khi `errors` rỗng (trừ lỗi "không có ở ref" khi lưới an toàn chưa làm — giải thích).
6. Trình bày lộ trình dạng bảng (hop, PHP, package đổi, rủi ro, lý do) và đường dẫn file. Hỏi người dùng duyệt hoặc chỉnh. Bước tiếp: `/tms-upgrade:safety-net` (nếu chưa có) hoặc `/tms-upgrade:run`.
