---
description: Dựng lưới an toàn — viết characterization test và ghi golden trên bản gốc
argument-hint: "[repo] [php bản gốc]"
---

Dùng skill `laravel-upgrade` (đọc `references/CharacterizationTestCase.php`). Bước 3 — lưới an toàn.

Tham số: `$ARGUMENTS`. PHP bản gốc = `php_floor` từ survey nếu không có.

1. Kiểm tra repo: đang ở code gốc (chưa nâng cấp), `git status` sạch. Đề nghị tạo branch riêng (vd `safety-net`) trước khi thêm test — hỏi trước khi chạy lệnh git.
2. Nếu đã có thư mục characterization: đọc, hỏi người dùng muốn bổ sung hay chỉ ghi lại golden.
3. Giao subagent `characterization-writer` viết test (truyền: repo, đường dẫn TUYỆT ĐỐI tới `references/CharacterizationTestCase.php` trong thư mục skill `laravel-upgrade`, danh sách route, model/bảng chính, tài khoản seeder). Subagent chỉ được ghi trong `tests/Feature/Characterization/`.
4. Gọi tool `golden` (repo, php). Xử lý kết quả:
   - `stage` lỗi (composer/ghi golden) → đọc output, sửa test (không sửa code app), chạy lại.
   - `unstable_count > 0` → xem diff, sửa `normalize()` hoặc fixture, chạy lại tới khi 0.
   - Test nào lộ lỗi 500 / hành vi lạ của bản gốc → đó là bug có sẵn: GIỮ trong golden, ghi vào danh sách bug.
5. Trình bày: số test, số golden theo nhóm, độ phủ route, danh sách bug có sẵn (mã B1.., vị trí, hành vi). Hỏi người dùng xác nhận "giữ nguyên các bug này".
6. Sau khi người dùng đồng ý: đề nghị commit + tag (vd `safety-net-l8`) — chỉ chạy git khi được cho phép. Cập nhật `start_ref` trong plan nếu có, chạy `validate_plan`. Bước tiếp: `/tms-upgrade:run`.
