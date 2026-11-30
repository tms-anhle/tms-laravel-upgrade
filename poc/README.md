# PoC: Upgrade Harness — Laravel 8 → 13 / PHP 8.5

> Tài liệu PoC (đã chạy xong). `poc/app/` và `poc/tools/rector/vendor/` không nằm trong git — dựng lại dự án mẫu bằng [`examples/pharmacy/setup.sh`](../examples/pharmacy/setup.sh). Cách dùng harness hiện tại: [README gốc](../README.md).

Thử nghiệm quy trình nâng cấp hệ thống Laravel legacy có AI hỗ trợ, đo giờ công để so với cách làm truyền thống.
Dự án mẫu: [MusheAbdulHakim/Pharmacy-management-system](https://github.com/MusheAbdulHakim/Pharmacy-management-system) (MIT).

## Cấu trúc
```
poc/
├── app/                  # dự án đích (git: baseline-l8, safety-net-l8, nhánh upgrade/poc)
├── docker/Dockerfile     # 1 image PHP cho mọi version: PHP_VERSION=8.0..8.5
├── docker-compose.yml    # php + mysql 8.0 (tmpfs, sạch mỗi lần chạy)
├── scripts/survey.py     # Bước 0: khảo sát → 影響調査レポート
├── tools/rector/         # Rector + rector-laravel (tách khỏi dependency của app), config L12, L13
└── reports/              # 00-survey.md, 01-baseline.md, ...
```

## Quy trình
| Bước | Nội dung | Trạng thái |
|---|---|---|
| 0 | Khảo sát package, lộ trình, rủi ro | ✅ `reports/00-survey.md` |
| 1 | Baseline chạy được + characterization test (97 golden) | ✅ `reports/01-baseline.md` |
| 2 | L8 → L12 → L13 (bỏ qua L9–L11 vì có advisory chưa vá): composer + Rector → test → sửa → commit | ✅ `reports/02-upgrade-result.md` |
| 3 | PHP 8.5 + kiểm chứng (lint, deprecation, smoke test server thật) | ✅ |
| 4 | Tự động hoá vòng lặp thành harness; xuất テスト結果報告書 | ⏳ |

## Lệnh thường dùng
```bash
cd poc
PHP_VERSION=8.1 docker compose build php                     # build image theo version
PHP_VERSION=8.1 docker compose run --rm -T php composer install
PHP_VERSION=8.5 docker compose run --rm -T php php artisan test tests/Feature/Characterization
UPDATE_GOLDEN=1 ...                                           # ghi lại golden (chỉ trên baseline!)
python3 scripts/survey.py app --target-laravel 13 --target-php 8.5 > reports/00-survey.md
```

## Nhật ký giờ công
| Hạng mục | Thời gian |
|---|---|
| Bước 0–1 (khảo sát, môi trường, lưới an toàn) | chưa đo |
| L8 → L12 | ~11 phút (agent) |
| L12 → L13 | ~5 phút (agent) |
| PHP 8.4 → 8.5 + kiểm chứng | ~6 phút (agent) |
| Đối chứng thủ công | _cần team ước lượng_ |
