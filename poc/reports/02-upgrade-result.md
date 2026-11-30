# Kết quả nâng cấp — Pharmacy Management System

Ngày: 2026-11-26 · **Laravel 8.83.27 / PHP 8.1 → Laravel 13.44.1 / PHP 8.5.13**

## 1. Lộ trình thực tế (phương án B: không cài bản có lỗ hổng)
| Bước | Commit / tag | Thời gian agent* | Kết quả |
|---|---|---|---|
| Thử L8 → L9 | — | — | ❌ Composer chặn mọi bản L9.x (advisory chưa vá). Đổi phương án |
| L8 → L12 (nhảy thẳng), PHP 8.1 → 8.3 | `680d70f` / `upgraded-l12` | ~11 phút | ✅ 97/97 snapshot |
| L12 → L13, PHP 8.3 → 8.4 | `ee9098d` / `upgraded-l13` | ~5 phút | ✅ xanh ngay lần đầu |
| PHP 8.4 → 8.5 | `b367c57` / `upgraded-php85` | ~6 phút | ✅ 0 deprecation |

\* Thời gian thực (wall-clock) của agent trong phiên làm việc, chưa gồm bước 0–1 (khảo sát + dựng lưới an toàn). **Chưa có số liệu đối chứng** với cách làm thủ công — cần team ước lượng độc lập để so sánh.

## 2. Thay đổi code
17 file, +112 / −92 dòng (không tính `composer.lock` và test).

| Nguồn thay đổi | File | Nội dung |
|---|---|---|
| **Rector** (tự động) | 8 | Kernel `$routeMiddleware`→`$middlewareAliases`, factory dùng `fake()`, `$casts`→`casts()`, `VerifyCsrfToken`→`PreventRequestForgery` |
| **Thủ công / agent** | 9 | Xem bảng dưới |

| Thay đổi thủ công | Lý do |
|---|---|
| composer: thay 3 package, bỏ 1, lên major 8 package | fruitcake/laravel-cors (có sẵn từ L9), facade/ignition → spatie/laravel-ignition, fx3costa/laravelchartjs → icehouse-ventures/laravel-chartjs, bỏ doctrine/dbal (không dùng) |
| `BackupController` | Flysystem 1 → 3 (`Adapter\Local`, `getDriver()->getAdapter()`, `getPathPrefix()`) |
| `backup.blade.php` | Carbon 3 bỏ `formatLocalized()` → `translatedFormat()` cùng định dạng hiển thị |
| Migration permission + `config/permission.php` | spatie/permission v6 bỏ `PermissionRegistrar::$pivotRole/$pivotPermission`; thêm config key mới. **Schema không đổi** |
| `.env.example` `MAIL_FROM_ADDRESS` | laravel-backup v10 kiểm tra config lúc boot — thiếu biến này app **không khởi động được** |
| `config/database.php` | `PDO::MYSQL_ATTR_SSL_CA` deprecated ở PHP 8.5 |
| `phpunit.xml` | PHPUnit 9 → 11 (`--migrate-configuration`) |

## 3. Kiểm chứng
| Cửa kiểm tra | Kết quả |
|---|---|
| Characterization test: 10 test / 97 snapshot (HTML, JSON, DB) | ✅ khớp, chạy 2 lần liên tiếp |
| `php -l` toàn bộ code app trên PHP 8.5 | ✅ |
| PHPUnit `--display-deprecations` | ✅ 0 deprecation |
| `route:cache`, `view:cache` (compile mọi view), `migrate:fresh --seed` | ✅ |
| Smoke test server thật (session file, debugbar bật, login có CSRF, 9 trang + ajax) | ✅ |
| `composer audit` | ✅ không còn advisory (bản gốc L8 dính 1 critical + 1 high) |
| Test có sẵn của dự án | 11/12 — `ExampleTest` fail **giống baseline** (F2) |

## 4. Khác biệt đã chấp nhận (không phải thay đổi nghiệp vụ)
Ghi trong `CharacterizationTestCase::ACCEPTED_DIFFS`, áp cho cả golden và kết quả mới khi so sánh:
1. `@csrf` sinh thêm `autocomplete="off"` (L10+).
2. JSON DataTables có thêm `"disableOrdering"` (yajra v10+).
3. Trang lỗi 5xx mặc định của framework đổi giao diện — chỉ so status code.
4. JS khởi tạo chart đổi theo package mới — **dữ liệu chart (labels, datasets) vẫn được so**. Bản mới còn sửa lỗi HTML cũ (`<script>` nằm trong `<canvas>`).

## 5. Lưu ý triển khai cho khách
- Production phải có PHP 8.5 (tối thiểu 8.4) và **`MAIL_FROM_ADDRESS` trong `.env`**.
- Không cần migrate DB (không có thay đổi schema).
- Xoá `bootstrap/cache/*.php` sau khi deploy (debugbar v4 đổi namespace; cache cũ làm app không boot).
- `config:cache` vẫn không dùng được — lỗi có sẵn (B7), không phát sinh do nâng cấp.
- Môi trường dev: từ L9, `artisan serve` không truyền biến môi trường của container sang tiến trình con → DB_* phải nằm trong `.env`.

## 6. Bài học cho việc tự động hoá harness
- **Rector chỉ xử lý ~half số file** và toàn phần cơ học. Phần cần suy luận: chọn package thay thế, Flysystem, Carbon, spatie v6, lỗi boot do config.
- **Lưới an toàn bắt đúng mọi chỗ vỡ** trong phạm vi nó phủ; nhảy L8 → L12 một lần vẫn khoanh vùng được nhờ snapshot chi tiết.
- **Lưới an toàn có điểm mù về môi trường**: smoke test server thật là cửa kiểm tra bắt buộc (đã bắt được vấn đề `artisan serve` mà test không thấy).
- Cần tri thức nghiệp vụ dạng dữ liệu: bảng package thay thế, danh sách advisory, "khác biệt chấp nhận được" theo từng version — đây là tài sản tích luỹ qua từng dự án.
- Bước cần con người quyết định: chính sách bảo mật (cài bản có lỗ hổng tạm thời hay không), mức độ thay đổi (bộ Rector có/không attribute), chấp nhận khác biệt.
