---
description: Khảo sát repo Laravel trước khi nâng cấp (影響調査)
argument-hint: "[repo] [laravel đích=13] [php đích=8.5]"
---

Dùng skill `laravel-upgrade`. Bước 1 — khảo sát.

Tham số: `$ARGUMENTS` (repo mặc định là thư mục hiện tại; Laravel đích mặc định 13, PHP đích 8.5).

1. Gọi tool `doctor`. Docker không chạy → dừng, hướng dẫn người dùng bật Docker.
2. Xác định repo (đường dẫn tuyệt đối). Không có `composer.lock` → dừng và nói rõ.
3. Gọi `survey` (truyền `target_laravel`, `target_php`). Tool chỉ gửi tên package công khai lên Packagist.
4. Trình bày ngắn gọn bằng tiếng Việt:
   - Hiện trạng: Laravel, PHP khai báo vs PHP tối thiểu thực tế, quy mô, test có sẵn, DB.
   - Bảng package theo nhóm 🔴 / 🔵 / 🟡 (bỏ ⚪ 🟢 nếu dài), kèm hướng xử lý đề xuất.
   - Rủi ro chính và lộ trình đề xuất (nói rõ nếu nên nhảy qua major nào vì advisory).
5. Điểm cần người xác nhận: nếu `php_declared` khác `php_floor`, hỏi PHP đang chạy trên production (dùng AskUserQuestion). Package 🔴 không có bản thay thế → hỏi hướng xử lý.
6. Hỏi có muốn lưu báo cáo Markdown (tham số `save_to`, gợi ý `<plans_dir>/<tên>-00-survey.md`) không, rồi gợi ý bước tiếp: `/tms-upgrade:plan`.
