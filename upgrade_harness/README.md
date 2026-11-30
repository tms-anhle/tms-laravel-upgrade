# upgrade_harness

> **Dùng qua Claude Code:** xem [plugin/README.md](../plugin/README.md) — plugin `tms-upgrade` (slash command + MCP server `tms-upgrade mcp`) gọi engine này, chạy nền và hỏi duyệt ngay trong chat. CLI: `tms-upgrade run|survey|validate|golden|status|resume|stop|ui`. Web UI: `tms-upgrade ui --open` (code ở `upgrade_harness/web/`).

Harness nâng cấp Laravel legacy: **pipeline có tính quyết định** điều phối, **agent Claude** chỉ được gọi khi một cửa kiểm tra (gate) đỏ, **harness tự kiểm chứng** trước khi commit. Phát triển từ `mini_harness.py` và các bài học trong `poc/reports/02-upgrade-result.md`.

## Chạy (CLI)
Cài đặt: xem [README ở thư mục gốc](../README.md) (`./install.sh`). Plan đặt ở `~/.tms-upgrade/plans/<tên>.toml`.
```bash
tms-upgrade doctor                                   # kiểm tra máy
tms-upgrade run ~/.tms-upgrade/plans/pharmacy.toml   # mặc định: agent = Claude Code đang đăng nhập, mỗi hop ≤ 40 lượt / $5 quy đổi
#   nhiều tài khoản Claude Code? đặt CLAUDE_CONFIG_DIR=<thư mục cấu hình> trước lệnh, hoặc --claude-config-dir
#   chọn model: --model opus | sonnet
ANTHROPIC_API_KEY=... tms-upgrade run <plan> --agent claude           # gọi thẳng Messages API (cần: uv tool install --editable '.[api]')
tms-upgrade run <plan> --agent none                                   # chỉ phần tự động, dừng ở gate đỏ đầu tiên
tms-upgrade run <plan> --from-ref upgraded-l12 --only laravel-13,php-8.5 --max-cost 3
tms-upgrade status [run] · tms-upgrade resume [run] · tms-upgrade stop [run]
```
Kết quả: `~/.tms-upgrade/runs/<plan>-<thời điểm>/` gồm `app/` (workspace git, mỗi hop một commit + tag `hop-<tên>`), `report.md`, `report.json`, `trajectory-<hop>.jsonl` (toàn bộ hội thoại agent).

## Luồng mỗi hop
```
docker build PHP X ─▶ composer remove/require/update ─▶ Rector ─▶ phpunit migrate
        │
        ▼
gate: boot → characterization → lint → deprecations → compile → smoke (server thật) → audit
        │ xanh ─────────────────────────────────────────────────────────▶ commit + tag
        │ đỏ
        ▼
agent (Claude Opus 5.5) sửa ─▶ gọi finish ─▶ harness tự chạy lại TOÀN BỘ gate
        │ xanh ─▶ commit          │ đỏ / hết ngân sách / refusal ─▶ dừng, "cần người"
```

## Guardrail
| Rủi ro | Cách chặn |
|---|---|
| Agent sửa golden/test để "cho xanh" | File trong `protected` không ghi được qua tool; sửa lén qua shell → harness khôi phục ngay và cảnh báo |
| Lách bảo mật (tắt advisory blocking, ignore advisory) | Denylist lệnh shell; system prompt cấm hạ version để né advisory |
| Che lỗi nghiệp vụ bằng "khác biệt chấp nhận" | `propose_accepted_diff` cần **người duyệt** (y/N); chạy không tương tác → tự từ chối |
| Agent tự báo xong khi chưa xong | `finish` chạy lại gate; pipeline chạy lại lần nữa (không dừng ở gate đỏ đầu) trước khi commit |
| Chi phí / vòng lặp vô hạn | `--max-steps`, `--max-cost` mỗi hop; dừng và để workspace cho người xem |
| Thoát khỏi dự án, sửa vendor/, git phá huỷ | Kiểm tra đường dẫn; chặn `vendor/`; harness tự quản lý git |

## Hai backend agent
| | `--agent claude-code` (mặc định) | `--agent claude` |
|---|---|---|
| Xác thực | tài khoản Claude Code đang đăng nhập (subscription) | `ANTHROPIC_API_KEY` |
| Vòng lặp | Claude Code (`claude -p`, stream-json) | tự viết trên Messages API |
| Chạy lệnh PHP | script `runs/<run>/bin/{sh,gates,propose-diff,note}` → Docker | tool `bash` → Docker |
| Guardrail | `--permission-mode dontAsk` + allowlist; hook PreToolUse của harness chặn DENY_PATTERNS, file bảo vệ, vendor/, ngoài dự án, nối lệnh ở host; bỏ settings/hook cá nhân (`--setting-sources project`) | kiểm tra trong từng tool |
| Người duyệt khác biệt | `propose-diff` hỏi qua `/dev/tty` | `input()` |
| Ngân sách | `--max-budget-usd`, đếm lượt, timeout 60 phút | đếm lượt + tính chi phí từ usage |
| Trajectory | `trajectory-<hop>.jsonl` (sự kiện stream-json) | `trajectory-<hop>.json` |

Lưu ý: backend `claude-code` phù hợp dùng nội bộ (dev chạy trên máy mình). Nếu đóng gói thành sản phẩm/dịch vụ cho khách, dùng `--agent claude` với API key (hoặc Bedrock/Vertex). Chi phí `claude-code` báo theo giá API quy đổi, thực tế trừ vào hạn mức subscription.

Backend API: Messages API, vòng lặp tự viết (cần cổng người duyệt và kiểm chứng giữa chừng), streaming, adaptive thinking, effort `high`, fallback phía server khi refusal, history chỉ append (giữ nguyên thinking block), tự validate input tool (do `eager_input_streaming`).

## Plan
`~/.tms-upgrade/plans/<dự án>.toml`: nguồn + ref bắt đầu, file bảo vệ, cấu hình gate (trang smoke test, lệnh compile), danh sách hop (PHP, composer, Rector, gate, gợi ý cho agent). Ví dụ: [`examples/pharmacy/plan.toml`](../examples/pharmacy/plan.toml); mẫu có chú thích: `plugin/skills/laravel-upgrade/references/plan-template.toml`.

## Đã kiểm thử (không gọi API)
- `--agent none` từ bản gốc: baseline ✅ → laravel-12 chạy hết 8 bước tự động, dừng ở gate `boot` (laravel-backup v10 thiếu `MAIL_FROM_ADDRESS`) — đúng lỗi PoC gặp.
- `--agent none` từ `upgraded-l12`: laravel-13 ✅ **tự động hoàn toàn** (7/7 gate); php-8.5 dừng ở gate `deprecations` (`PDO::MYSQL_ATTR_SSL_CA`) — đúng chỗ PoC sửa tay.
- Guardrail backend `claude-code`: 20/20 kịch bản (hook chặn lệnh/ghi file/đọc ngoài dự án/nối lệnh, script công cụ, khôi phục file bảo vệ qua Docker, từ chối đề xuất khi không có người).
- Guardrail backend API: 14/14 kịch bản (chặn lệnh, khôi phục file bảo vệ, validate input, từ chối đề xuất khi không có người duyệt, `finish` khi gate đỏ, request hợp lệ với SDK).

- **Chạy thật `--agent claude-code`** (`--from-ref upgraded-l13 --only php-8.5`): gate `deprecations` đỏ → agent đọc lỗi, đối chiếu config mặc định của Laravel 13 trong vendor/, sửa 1 dòng `config/database.php` (`\Pdo\Mysql::ATTR_SSL_CA`) — **giống hệt cách PoC sửa tay**, tự ghi `note decision` → harness kiểm chứng lại 7/7 gate → commit. 8 lượt, ~$0.22 quy đổi, 231 giây cả hop; không lệnh nào bị chặn.

**Chưa kiểm thử:** backend `--agent claude` chạy thật với API (máy chưa có key); hop lớn laravel-12 với agent.
