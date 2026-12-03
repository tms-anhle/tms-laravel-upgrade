# tms-laravel-upgrade

**Nâng cấp hệ thống Laravel/PHP legacy một cách có kiểm chứng, với agent AI sửa lỗi và con người giữ quyền quyết định.**

`tms-laravel-upgrade` đưa một dự án Laravel cũ (ví dụ Laravel 8 / PHP 8.1) lên phiên bản mới (Laravel 13 / PHP 8.5) theo từng chặng nhỏ. Mỗi chặng đều phải vượt qua cùng một bộ kiểm tra tự động trước khi được commit. Hành vi nghiệp vụ của bản gốc được ghi lại trước khi đụng vào code và được so sánh lại sau mỗi chặng.

> Phạm vi: dự án **Laravel** (PHP + Composer), cơ sở dữ liệu MySQL. Repo tên `tms-laravel-upgrade`; công cụ cài ra lệnh `tms-upgrade` và plugin Claude Code `/tms-upgrade:*`.

---

## Mục lục

- [Cách hoạt động](#cách-hoạt-động)
- [Tính năng](#tính-năng)
- [Yêu cầu](#yêu-cầu)
- [Cài đặt](#cài-đặt)
- [Bắt đầu nhanh](#bắt-đầu-nhanh)
- [Quy trình nâng cấp](#quy-trình-nâng-cấp)
- [Cấu hình](#cấu-hình)
- [Tham chiếu lệnh](#tham-chiếu-lệnh)
- [Kiến trúc](#kiến-trúc)
- [Bảo mật và dữ liệu](#bảo-mật-và-dữ-liệu)
- [Giới hạn hiện tại](#giới-hạn-hiện-tại)
- [Xử lý sự cố](#xử-lý-sự-cố)
- [Cập nhật và gỡ cài đặt](#cập-nhật-và-gỡ-cài-đặt)

---

## Cách hoạt động

```
 Repo gốc ──clone──▶ Bản sao làm việc (git)
                           │
          ┌────────────────┴─────────────────┐
          │  Với mỗi chặng (vd L8 → L12):      │
          │                                   │
          │  1. Bước tự động (Docker)         │   composer remove/require/update,
          │                                   │   Rector, migrate cấu hình PHPUnit
          │  2. 7 bước kiểm tra ──── đạt ─────┼──▶ commit + tag hop-<chặng>
          │          │                        │
          │       không đạt                   │
          │          ▼                        │
          │  3. Agent Claude sửa code         │   trong giới hạn lượt / chi phí,
          │          │                        │   bị chặn sửa test và kết quả mẫu
          │          ▼                        │
          │  4. Harness kiểm tra lại TOÀN BỘ ─┼──▶ đạt: commit  ·  không đạt: dừng, chờ người
          └───────────────────────────────────┘
```

Hai nguyên tắc thiết kế:

- **Không tin agent tự báo "đã xong".** Sau khi agent sửa, harness tự chạy lại đầy đủ các bước kiểm tra trước khi commit.
- **Không đổi nghiệp vụ.** Bộ *test đối chiếu* (characterization test) chụp lại kết quả của từng trang và từng luồng nghiệp vụ trên bản gốc, kể cả các lỗi sẵn có. Sau mỗi chặng, kết quả phải khớp. Mọi khác biệt được chấp nhận đều phải qua người duyệt.

### 7 bước kiểm tra

| Bước | Kiểm tra |
|---|---|
| Khởi động app | App khởi động được, không lỗi cấu hình hay package |
| So với bản gốc | Từng trang, từng luồng nghiệp vụ cho kết quả giống kết quả mẫu của bản gốc |
| Cú pháp PHP | Không có file PHP lỗi cú pháp |
| Hàm sắp bị bỏ | Code của app không dùng hàm/hằng số PHP hoặc Laravel đã bị đánh dấu deprecated |
| Cache route/view | `route:cache`, `view:cache` chạy được (điều kiện để chạy production) |
| Mở thử trên server thật | Khởi động server thật, đăng nhập, mở các trang chính và nhận HTTP 200 |
| Bảo mật package | `composer audit` không còn lỗ hổng đã công bố |

---

## Tính năng

- **Khảo sát tự động:** đối chiếu từng package trực tiếp với phiên bản Laravel đích trên Packagist, phân loại thành giữ nguyên, nâng major hoặc thay thế, và xác định PHP tối thiểu thực tế theo `composer.lock`.
- **Test đối chiếu do agent viết:** agent đọc route, controller và seeder rồi viết test. Harness chạy test 2 lần trên bản gốc để loại các kết quả không ổn định (thời gian, token, ID ngẫu nhiên).
- **Kế hoạch theo chặng:** agent đề xuất lộ trình, các package cần đổi và gợi ý xử lý. Người dùng duyệt kế hoạch trước khi chạy.
- **Tự bỏ qua bản có lỗ hổng chưa vá:** nếu Composer từ chối cài một phiên bản framework vì lỗ hổng chưa được vá (ví dụ toàn bộ Laravel 9.x), chặng đó được bỏ qua và gộp vào chặng kế tiếp. Không cần người can thiệp, và không bao giờ cài bản có lỗ hổng.
- **Chạy nền, chạy tiếp được:** đóng trình duyệt hay terminal không làm dừng việc. Khi cần, người dùng sửa tay trong bản sao rồi bấm *Chạy tiếp*; harness bỏ qua phần đã làm.
- **Duyệt khác biệt:** khi agent muốn chấp nhận một khác biệt so với bản gốc (ví dụ markup do framework mới sinh ra), pipeline tạm dừng chờ người chọn *Chấp nhận* hoặc *Từ chối*.
- **Báo cáo cho khách:** từ kết quả kỹ thuật, agent soạn báo cáo bằng tiếng Việt hoặc tiếng Nhật (テスト結果報告書). Số liệu lấy từ kết quả chạy thật.
- **Hai giao diện, một dữ liệu:** Web UI chạy local và plugin Claude Code dùng chung engine và chung thư mục dữ liệu.

---

## Yêu cầu

| Thành phần | Ghi chú |
|---|---|
| macOS hoặc Linux | Windows: dùng WSL2 |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | Tự cài Python ≥ 3.11 nếu máy chưa có |
| [Docker](https://docs.docker.com/get-docker/) | Mọi lệnh PHP và Composer chạy trong container; máy không cần cài PHP |
| [Claude Code](https://docs.claude.com/claude-code) | Đã đăng nhập (`claude` → `/login`). Agent dùng tài khoản này, **không cần API key** |
| git | |

---

## Cài đặt

```bash
git clone https://github.com/tms-anhle/tms-laravel-upgrade.git
cd tms-laravel-upgrade
./install.sh
```

`install.sh` làm các việc sau:
1. Kiểm tra các công cụ cần thiết.
2. Cài lệnh `tms-upgrade` ở chế độ *editable*: sau này chỉ cần `git pull` là có bản mới.
3. Hỏi trước khi cài plugin vào Claude Code.
4. Chạy `tms-upgrade doctor` để xác nhận máy đã sẵn sàng.

| Tuỳ chọn | Tác dụng |
|---|---|
| `./install.sh -y` | Không hỏi, cài luôn plugin |
| `./install.sh --no-plugin` | Chỉ cài lệnh `tms-upgrade`, không đụng cấu hình Claude Code |

Nếu bạn dùng nhiều tài khoản Claude Code (nhiều thư mục cấu hình), đặt `CLAUDE_CONFIG_DIR=<thư mục>` trước khi chạy `./install.sh` và `tms-upgrade ui`.

---

## Bắt đầu nhanh

### Web UI

```bash
tms-upgrade ui --open        # http://localhost:7420, chỉ nghe trên máy này
```

Chọn **Thêm dự án**, chọn thư mục repo Laravel (bằng hộp thoại chọn thư mục, gợi ý đường dẫn khi gõ, hoặc danh sách dự án tìm thấy trên máy), rồi làm theo khung **Việc tiếp theo** ở đầu mỗi trang.

### Claude Code

Mở Claude Code trong repo Laravel cần nâng cấp rồi gọi lần lượt:

```
/tms-upgrade:survey  →  /tms-upgrade:safety-net  →  /tms-upgrade:plan  →  /tms-upgrade:run  →  /tms-upgrade:report
```

Có thể gọi bằng lời, ví dụ "nâng cấp repo này lên Laravel 13". Skill `laravel-upgrade` sẽ dẫn luồng.

### Dự án mẫu

Muốn thử trước mà chưa cần dự án thật:

```bash
examples/pharmacy/setup.sh   # dựng Pharmacy Management System (Laravel 8, MIT) + bộ test đối chiếu sẵn có
tms-upgrade ui --open        # → dự án "pharmacy" → bước Nâng cấp
```

Xem [examples/pharmacy](examples/pharmacy/README.md).

---

## Quy trình nâng cấp

| Bước | Việc chính | Người dùng quyết định |
|---|---|---|
| **1. Khảo sát** | Đọc `composer.lock`, tra Packagist, xác định package phải đổi | PHP đang chạy trên production (khi `composer.json` và `composer.lock` không khớp) |
| **2. Test đối chiếu** | Agent viết test → chụp kết quả mẫu trên bản gốc → kiểm tra ổn định → commit + tag mốc bắt đầu | Xác nhận các lỗi sẵn có sẽ được giữ nguyên; cho phép commit vào repo |
| **3. Kế hoạch** | Agent soạn các chặng, harness kiểm tra tính hợp lệ | Duyệt kế hoạch |
| **4. Nâng cấp** | Chạy từng chặng trên bản sao, agent sửa khi có bước kiểm tra không đạt | Duyệt từng khác biệt agent đề xuất chấp nhận; xử lý khi agent không sửa được |
| **5. Báo cáo** | Agent soạn báo cáo cho khách từ kết quả thật | Đọc duyệt trước khi gửi |
| **6. Đưa kết quả về repo** | Tạo nhánh `upgrade/...` trong repo của bạn từ bản sao làm việc (tuỳ chọn đổi tác giả commit), dựng sẵn lệnh push / tạo Pull Request | Tự push và mở Pull Request — harness **không bao giờ tự push** |

### Kết quả thực tế trên dự án mẫu

Đo trên Pharmacy Management System (136 file PHP, 97 kết quả mẫu), Laravel 8.83 / PHP 8.1 → Laravel 13.44 / PHP 8.5:

| Chặng | Kết quả |
|---|---|
| Laravel 9–11 | Composer chặn vì lỗ hổng chưa vá → nhảy thẳng sang L12 |
| → Laravel 12 | ~11 phút; 97/97 kết quả khớp bản gốc |
| → Laravel 13 | ~5 phút; đạt ngay lần đầu, không cần agent |
| → PHP 8.5 | Agent sửa 1 dòng `config/database.php` (hằng số deprecated): 8 lượt, ~$0.22 giá API quy đổi |

17 file thay đổi (+112 / −92 dòng, không tính `composer.lock` và test); 7 lỗi sẵn có của bản gốc được giữ nguyên và ghi vào báo cáo. Chi tiết ở [poc/reports](poc/reports/02-upgrade-result.md).

---

## Cấu hình

### Kế hoạch (`~/.tms-upgrade/plans/<dự án>.toml`)

Thường do agent soạn ở bước Kế hoạch; có thể sửa trực tiếp trong Web UI. Mẫu có chú thích đầy đủ: [plan-template.toml](plugin/skills/laravel-upgrade/references/plan-template.toml).

```toml
[project]
name = "shop"
source = "/path/to/repo"
start_ref = "tms-baseline"                          # tag chứa bộ test đối chiếu
protected = ["tests/Feature/Characterization/*"]    # agent không được sửa
skip_insecure_framework = true                      # mặc định: tự bỏ qua bản framework có lỗ hổng chưa vá

[[hops]]
name = "laravel-12"
php = "8.3"
require = { "laravel/framework" = "^12.0" }
rector = "rector-l12.php"
hints = "Gợi ý cho agent khi gặp lỗi: breaking change đã biết, package thay thế…"
```

### Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `TMS_UPGRADE_HOME` | `~/.tms-upgrade` | Thư mục dữ liệu: kế hoạch, dự án, các lần chạy, công cụ |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | Tài khoản Claude Code mà agent sử dụng |

### Giới hạn agent

Mỗi chặng mặc định tối đa **40 lượt** và **$5 giá API quy đổi**. Có thể chỉnh theo dự án trong Web UI, hoặc khi chạy (`--max-steps`, `--max-cost`). Với tài khoản Claude Code (gói Pro/Max), mức này trừ vào hạn mức gói, không phát sinh hoá đơn riêng.

---

## Tham chiếu lệnh

| Lệnh | Mô tả |
|---|---|
| `tms-upgrade doctor` | Kiểm tra Python, Docker, Claude Code (đã đăng nhập chưa, dùng tài khoản nào), plugin |
| `tms-upgrade ui [--port 7420] [--open]` | Chạy Web UI |
| `tms-upgrade survey <repo> [--target-laravel 13] [--target-php 8.5] [--json]` | Khảo sát repo |
| `tms-upgrade validate <plan.toml>` | Kiểm tra kế hoạch |
| `tms-upgrade golden <repo> --php <ver> [--verify-only]` | Chụp / kiểm tra kết quả mẫu trên bản gốc |
| `tms-upgrade run <plan.toml> [--only a,b] [--from-ref ref] [--agent claude-code\|none] [--max-cost N]` | Chạy nâng cấp (tiền cảnh) |
| `tms-upgrade status [run]` · `resume [run]` · `stop [run]` | Theo dõi, chạy tiếp, dừng các lần chạy nền |
| `tms-upgrade mcp` | MCP server (plugin Claude Code tự gọi) |

---

## Kiến trúc

```
tms-laravel-upgrade/
├── upgrade_harness/          Engine (Python, thư viện chuẩn; backend API tuỳ chọn cần gói anthropic)
│   ├── pipeline.py           Điều phối chặng: bước tự động → kiểm tra → agent → kiểm chứng → commit
│   ├── gates.py              7 bước kiểm tra
│   ├── agent_cc.py           Agent sửa lỗi qua Claude Code (`claude -p`) + guardrail
│   ├── policy.py             Lệnh bị cấm, file được bảo vệ, khác biệt được duyệt
│   ├── survey.py · golden.py · plan_check.py
│   ├── launcher.py · runstate.py   Chạy nền, trạng thái, hàng đợi duyệt
│   ├── mcp_server.py         MCP server cho plugin
│   ├── web/                  Web UI (HTTP server thư viện chuẩn + JS thuần, không cần build)
│   └── assets/               Dockerfile PHP 8.0–8.5, docker-compose (PHP + MySQL), cấu hình Rector
├── plugin/                   Plugin Claude Code: slash command, skill, subagent viết test, hook bảo vệ
├── examples/pharmacy/        Dự án mẫu dựng lại được (plan + patch bộ test + script)
├── poc/                      Tài liệu PoC: khảo sát, baseline, kết quả
└── install.sh
```

Tài liệu chi tiết: [engine](upgrade_harness/README.md) · [plugin](plugin/README.md).

---

## Bảo mật và dữ liệu

- **Repo gốc không bị sửa khi nâng cấp.** Harness làm trên một bản sao trong `~/.tms-upgrade/runs/`, mỗi chặng một commit và một tag. Chỉ bước Test đối chiếu ghi vào repo gốc (thư mục `tests/Feature/Characterization`), và chỉ commit khi người dùng bấm.
- **Agent bị giới hạn chặt:** chỉ đọc và sửa code trong bản sao, chạy lệnh PHP trong Docker qua script của harness. Agent bị chặn sửa test và kết quả mẫu, sửa `vendor/`, ra khỏi thư mục dự án, thao tác git, và tắt cơ chế chặn lỗ hổng của Composer. File được bảo vệ mà bị thay đổi sẽ được khôi phục ngay.
- **Không bao giờ cài bản có lỗ hổng** để vượt qua bước kiểm tra. Khác biệt so với bản gốc chỉ được chấp nhận khi có người duyệt.
- **Web UI** chỉ nghe trên `127.0.0.1`, từ chối request có Host lạ, và yêu cầu header riêng cho mọi thao tác ghi.
- **Mã nguồn dự án được gửi tới Claude** qua tài khoản Claude Code của người dùng. Với dự án của khách hàng, hãy kiểm tra quy định của công ty, hợp đồng với khách, và thiết lập chia sẻ dữ liệu của tài khoản trước khi dùng.
- Khảo sát chỉ gửi **tên package công khai** lên Packagist, không gửi mã nguồn.

---

## Giới hạn hiện tại

- Chỉ hỗ trợ Laravel (PHP + Composer); cơ sở dữ liệu MySQL.
- Bộ Rector đi kèm: `rector-l12.php` (gộp quy tắc L9 → L12) và `rector-l13.php`.
- Bước "mở thử trên server thật" giả định form đăng nhập mặc định của Laravel (`/login`, trường `_token`).
- Chưa hỗ trợ Windows trực tiếp (dùng WSL2).

---

## Xử lý sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| `tms-upgrade: command not found` | Chạy `uv tool update-shell` rồi mở terminal mới |
| Web UI báo "Server UI đang chạy bản cũ" | Ctrl+C ở terminal đang chạy UI, chạy lại `tms-upgrade ui --open` |
| Không thấy lệnh `/tms-upgrade:*` trong Claude Code | Mở lại Claude Code; kiểm tra bằng `claude plugin list` |
| Agent báo chưa đăng nhập hoặc dùng sai tài khoản | Chạy `tms-upgrade doctor` để xem thư mục cấu hình đang dùng; đặt `CLAUDE_CONFIG_DIR` |
| Lần chạy đầu đứng lâu ở bước Docker | Đang build image PHP (vài phút mỗi phiên bản); các lần sau dùng cache |
| Kết quả mẫu "không ổn định" | Bấm *Cho agent bổ sung / sửa test*; agent nhận các khác biệt và sửa phần chuẩn hoá |

---

## Cập nhật và gỡ cài đặt

```bash
# Cập nhật
git pull                      # sau đó khởi động lại Web UI và mở lại Claude Code

# Gỡ cài đặt
claude plugin uninstall tms-upgrade@tms
claude plugin marketplace remove tms
uv tool uninstall tms-upgrade
rm -rf ~/.tms-upgrade         # xoá dữ liệu (kế hoạch, các lần chạy) nếu không cần giữ
```
