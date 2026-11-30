# Ví dụ: Pharmacy Management System (Laravel 8 → 13, PHP 8.1 → 8.5)

Dự án mẫu dùng trong PoC: [MusheAbdulHakim/Pharmacy-management-system](https://github.com/MusheAbdulHakim/Pharmacy-management-system) (MIT).
Dùng để thử harness mà không cần dự án thật.

```bash
examples/pharmacy/setup.sh                 # dựng vào ~/tms-examples/pharmacy (mất ~5–10 phút lần đầu)
tms-upgrade ui --open                      # → dự án "pharmacy" → bước Nâng cấp
```

| File | Nội dung |
|---|---|
| `patches/` | 2 commit thêm characterization test: 10 test, 97 kết quả mẫu (trang HTML, JSON datatable, trạng thái DB sau mỗi luồng ghi) |
| `plan.toml` | 4 chặng: baseline → Laravel 12 (bỏ qua L9–L11 vì Composer chặn bản có lỗ hổng chưa vá) → Laravel 13 → PHP 8.5 |
| `setup.sh` | Clone repo gốc, áp patch, chụp lại kết quả mẫu trên máy bạn, tag `safety-net-l8`, ghi plan vào `~/.tms-upgrade/plans` |

Điều đã biết khi chạy:
- Chặng `laravel-12` dừng ở bước "Khởi động app" vì `spatie/laravel-backup` v10 đòi `MAIL_FROM_ADDRESS` — agent sửa được.
- Chặng `php-8.5` có 1 deprecation (`PDO::MYSQL_ATTR_SSL_CA`) — agent sửa 1 dòng `config/database.php`.
- Bản gốc có 7 bug (B1–B7, xem `poc/reports/01-baseline.md`) — được giữ nguyên, không sửa khi nâng cấp.
