# tms-upgrade — plugin Claude Code

Nâng cấp hệ thống Laravel/PHP legacy ngay trong phiên chat Claude Code: khảo sát → plan → lưới an toàn (characterization test) → chạy pipeline có gate trong Docker (agent sửa lỗi khi gate đỏ) → báo cáo cho khách (vi/ja). Engine là package Python `upgrade_harness` trong repo này; plugin gọi nó qua MCP server `tms-upgrade mcp`.

## Cài đặt

Chạy `./install.sh` ở thư mục gốc repo — cài lệnh `tms-upgrade` và plugin này (xem [README gốc](../README.md)).
Thử nhanh không cài plugin: `claude --plugin-dir <thư-mục-repo>/plugin`.
Gỡ: `claude plugin uninstall tms-upgrade@tms` và `uv tool uninstall tms-upgrade`.

## Dùng

Mở Claude Code trong repo Laravel cần nâng cấp:

| Lệnh | Việc |
|---|---|
| `/tms-upgrade:survey [repo] [laravel] [php]` | Khảo sát, bảng tương thích package (影響調査) |
| `/tms-upgrade:plan` | Soạn plan (hop) vào `~/.tms-upgrade/plans/<tên>.toml`, kiểm tra |
| `/tms-upgrade:safety-net` | Viết characterization test, ghi golden trên bản gốc, kiểm tra ổn định |
| `/tms-upgrade:run [tên] [--only ...]` | Chạy nền, báo tiến độ, hỏi bạn duyệt từng khác biệt agent đề xuất |
| `/tms-upgrade:status [run]` | Trạng thái các run |
| `/tms-upgrade:report [run] [vi\|ja]` | Báo cáo cho khách |

Hoặc nói bằng lời ("nâng cấp repo này lên Laravel 13"), skill `laravel-upgrade` sẽ dẫn luồng.

## Web UI (phương án A)

```bash
tms-upgrade ui --open        # http://localhost:7420 — chỉ nghe 127.0.0.1
```

Cùng luồng 0–5 trên giao diện web: khai báo repo → khảo sát → plan (agent soạn hoặc sửa TOML) → lưới an toàn (agent viết test, ghi golden) → chạy (theo dõi gate, log agent, bấm Chấp nhận/Từ chối khác biệt, Dừng/Chạy tiếp) → báo cáo cho khách vi/ja.
Dùng chung `~/.tms-upgrade` với plugin: plan tạo bằng `/tms-upgrade:plan` hiện luôn trên UI, run chạy từ UI xem được bằng `/tms-upgrade:status` và ngược lại.
Các bước cần suy luận chạy `claude -p` ở nền bằng tài khoản Claude Code của terminal đã mở UI (soạn plan: chỉ đọc repo; viết test: chỉ ghi trong `tests/Feature/Characterization`, không chạy shell; báo cáo: chỉ đọc).

## Dữ liệu

`~/.tms-upgrade/` (đổi bằng `TMS_UPGRADE_HOME`): `plans/`, `runs/<run>/` (workspace git `app/` — mỗi hop một commit + tag `hop-*`, `status.json`, `run.log`, `report.md`, trajectory agent, `approvals/`), `tools/rector/`.
Repo gốc không bị sửa khi chạy pipeline. Bước lưới an toàn ghi test/golden vào repo gốc (Claude hỏi trước khi commit).

## Guardrail

- Hook của plugin chặn: sửa file trong `__golden__/`, chạy `UPDATE_GOLDEN`, lách advisory Composer, sửa `vendor/` trong workspace.
- Agent sửa lỗi (bên trong pipeline) có guardrail riêng: allowlist tool, chặn file bảo vệ/vendor/ngoài dự án, harness chạy lại toàn bộ gate trước khi commit.
- Khác biệt "chấp nhận được" chỉ vào `ACCEPTED_DIFFS` khi bạn chọn Chấp nhận; không ai trả lời trong 14 phút → tự từ chối.
- Agent dùng tài khoản Claude Code đang đăng nhập (subscription), ngân sách mặc định 40 lượt / $5 quy đổi mỗi hop.
