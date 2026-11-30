# 影響調査レポート — laravel/laravel

Ngày khảo sát: 2026-11-26 · Đích: **Laravel 13 / PHP 8.5**

## 1. Hiện trạng
- Laravel đang chạy (theo lock): **v8.83.27**
- PHP khai báo trong composer.json: `^7.3|^8.0|^8.1`
- PHP tối thiểu THỰC TẾ theo composer.lock: **8.1** (do `symfony/yaml`)
- Quy mô: 136 file PHP (kể cả 41 blade), 2 file test

## 2. Lộ trình bắt buộc
| Bước | Laravel | PHP tối thiểu |
|---|---|---|
| 1 | 8 → 9 | 8.0 |
| 2 | 9 → 10 | 8.1 |
| 3 | 10 → 11 | 8.2 |
| 4 | 11 → 12 | 8.2 |
| 5 | 12 → 13 | 8.3 |
| 6 | PHP → 8.5 | — |

## 3. Tương thích package trực tiếp (đích Laravel 13)
| Package | Đang dùng | Mới nhất | Bản đầu tiên hỗ trợ L13 | Đánh giá |
|---|---|---|---|---|
| `fruitcake/laravel-cors` | v2.2.0 | v3.0.0 (2022-02-23) | - | 🔵 thay bằng: bỏ — CORS có sẵn từ Laravel 9 (Illuminate\Http\Middleware\HandleCors) |
| `fx3costa/laravelchartjs` | 2.9.0 | 3.0.0 (2023-02-23) | - | 🔵 thay bằng: icehouse-ventures/laravel-chartjs (fork đang bảo trì) |
| `facade/ignition` | 2.17.7 | 2.17.7 (2023-01-26) | - | 🔵 thay bằng: spatie/laravel-ignition |
| `laravel/sanctum` | v2.15.1 | v4.5.0 (2026-11-11) | v4.3.1 | 🟡 phải lên major v4.3.1 |
| `laravel/tinker` | v2.8.1 | v3.2.0 (2026-11-11) | v3.0.0 | 🟡 phải lên major v3.0.0 |
| `spatie/laravel-backup` | 6.16.5 | 10.5.0 (2026-11-18) | 10.0.1 | 🟡 phải lên major 10.0.1 |
| `spatie/laravel-permission` | 5.10.1 | 8.5.0 (2026-11-06) | 6.25.0 | 🟡 phải lên major 6.25.0 |
| `yajra/laravel-datatables` | v1.5.0 | v13.0.0 (2026-03-25) | - | 🟡 meta-package — kiểm tra package con |
| `barryvdh/laravel-debugbar` | v3.7.0 | v4.4.5 (2026-10-28) | v4.0.10 | 🟡 phải lên major v4.0.10 |
| `qcod/laravel-app-settings` | 1.6.0 | 1.7.2 (2026-08-17) | 1.7.2 | 🟢 OK |
| `laravel/sail` | v1.23.0 | v1.71.0 (2026-11-11) | v1.53.0 | 🟢 OK |
| `doctrine/dbal` | 3.6.4 | 4.6.0 (2026-11-14) | - | ⚪ không phụ thuộc Laravel |
| `guzzlehttp/guzzle` | 7.7.0 | 8.6.0 (2026-11-22) | - | ⚪ không phụ thuộc Laravel |
| `fakerphp/faker` | v1.23.0 | v1.24.1 (2024-11-21) | - | ⚪ không phụ thuộc Laravel |
| `mockery/mockery` | 1.6.2 | 1.6.15 (2026-08-19) | - | ⚪ không phụ thuộc Laravel |
| `nunomaduro/collision` | v5.11.0 | v8.9.6 (2026-11-10) | - | ⚪ không phụ thuộc Laravel |
| `phpunit/phpunit` | 9.6.9 | 13.4.8 (2026-11-19) | - | ⚪ không phụ thuộc Laravel |

## 4. Rủi ro chính
- 0 package chặn (🔴) chưa có hướng xử lý, 3 package cần thay thế (🔵), 6 package phải lên major hoặc kiểm tra thêm (🟡).
- **Gần như không có test** → bắt buộc dựng characterization test trước khi nâng cấp.
