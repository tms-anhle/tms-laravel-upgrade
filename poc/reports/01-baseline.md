# Baseline & lưới an toàn — Pharmacy Management System

Ngày: 2026-11-26

## Môi trường baseline
- Image Docker `upgrade-harness-php:8.1` + MySQL 8.0
- **PHP 8.1.34 + Laravel 8.83.27** (cài đúng theo `composer.lock` gốc)
- Tag git: `baseline-l8` (code gốc), `safety-net-l8` (code gốc + characterization test)

## Phát hiện khi dựng baseline
| # | Phát hiện | Ảnh hưởng |
|---|---|---|
| F1 | `composer.lock` yêu cầu PHP ≥ 8.1 (symfony/yaml 6.3, symfony/deprecation-contracts 3.3), dù composer.json ghi `^7.3\|^8.0` | Không cài được trên PHP 8.0 như mô tả. Cần xác nhận với khách PHP thực tế trên production |
| F2 | Test có sẵn: 2 test, 1 fail (`ExampleTest` mặc định kỳ vọng `/` trả 200 nhưng thực tế redirect) | Test hiện có không có giá trị bảo vệ |

## Bug có sẵn (phát hiện nhờ characterization test, KHÔNG sửa trong quá trình nâng cấp)
| # | Vị trí | Hành vi hiện tại |
|---|---|---|
| B1 | `ProductController@store` | Không nhập discount → lỗi 500 (validation cho `nullable` nhưng cột DB `NOT NULL`) |
| B2 | `ProductController@update` | Cùng lỗi như B1 |
| B3 | `ProductController@store` | Có discount > 0 → `price = discount × price` (nhân lên thay vì giảm giá) |
| B4 | `SaleController@update` | Ghi đè tồn kho bằng quantity cũ của sale; total_price không được tính lại |
| B5 | `ResetPasswordController@index` | `compact()` với biến `$token` không tồn tại → lỗi 500, trang reset password không dùng được |
| B6 | `BackupController@download/destroy` | Gọi `Request::input()` dạng static trên `Illuminate\Http\Request` (không phải facade) → luôn lỗi 500, không tải/xoá được backup |
| B7 | `config/app_settings.php` | `setting_group` là closure → `php artisan config:cache` không chạy được (production không cache được config) |

## Lưới an toàn (characterization test)
`tests/Feature/Characterization/` — 10 test, **97 golden snapshot** (thêm trang backup có file + download trước khi nâng cấp):

| Nhóm | Số snapshot | Nội dung |
|---|---|---|
| Trang admin (HTML) | 30 | Mọi route GET khi đăng nhập super-admin |
| DataTables ajax (JSON) | 20 | 10 endpoint × 2 vai trò (admin, sales-person — kiểm tra nút theo quyền) |
| Trang guest / sales-person | 10 | Login, register, redirect khi chưa đăng nhập, phân quyền |
| Luồng ghi dữ liệu | 35 | Response + flash + **trạng thái DB sau thao tác**: auth, CRUD, bán hàng, cảnh báo tồn kho, báo cáo, user/role/permission |

Đặc điểm:
- Thời gian đóng băng `2026-01-15 10:00`, fixture viết tay, `DatabaseMigrations` → kết quả xác định (đã chạy 2 lần liên tiếp, khớp 100%).
- Không dùng dataProvider/annotation/attribute → chạy được PHPUnit 9 → 12 qua mọi bước nâng cấp.
- Khi khác golden: ghi `<tên>.actual.txt` cạnh file golden để `diff` và để agent đọc.

Chạy: `PHP_VERSION=8.1 docker compose run --rm -T php php artisan test tests/Feature/Characterization`
