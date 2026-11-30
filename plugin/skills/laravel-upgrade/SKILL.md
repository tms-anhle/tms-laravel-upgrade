---
name: laravel-upgrade
description: Quy trình và nguyên tắc nâng cấp hệ thống Laravel/PHP legacy bằng harness tms-upgrade (khảo sát, plan, characterization test/golden, chạy pipeline có gate, duyệt khác biệt, báo cáo cho khách). Dùng khi người dùng muốn nâng cấp Laravel hoặc PHP, viết/sửa plan nâng cấp, dựng lưới an toàn, theo dõi run, hoặc làm 影響調査レポート / テスト結果報告書.
---

# Nâng cấp Laravel legacy với tms-upgrade

Engine có tính quyết định chạy trong Docker; agent sửa lỗi (`claude -p`) chỉ được gọi khi gate đỏ; harness tự kiểm chứng lại trước khi commit. Vai trò của bạn trong phiên chat: điều phối, soạn plan, viết characterization test, giải thích kết quả, và **đưa mọi quyết định cho người dùng**.

## Luồng 5 bước (MCP server `tms-upgrade`)

| Bước | Lệnh | Tool | Điểm người duyệt |
|---|---|---|---|
| 0. Môi trường | — | `doctor` | Docker phải chạy |
| 1. Khảo sát | `/tms-upgrade:survey` | `survey` | Xác nhận PHP production nếu composer.json ≠ lock |
| 2. Kế hoạch | `/tms-upgrade:plan` | `validate_plan` | Duyệt lộ trình hop |
| 3. Lưới an toàn | `/tms-upgrade:safety-net` | `golden` | Duyệt golden + danh sách bug có sẵn, commit + tag |
| 4. Chạy | `/tms-upgrade:run` | `run_start`, `run_status`, `run_approve`, `run_resume`, `run_stop` | Duyệt từng khác biệt agent đề xuất |
| 5. Báo cáo | `/tms-upgrade:report` | `run_report` | Duyệt trước khi gửi khách |

## Nguyên tắc bắt buộc

1. **Giữ nguyên hành vi nghiệp vụ, kể cả bug có sẵn.** Characterization test ghi lại hành vi bản gốc. Bug phát hiện được ghi vào báo cáo, không sửa trong quá trình nâng cấp.
2. **Golden chỉ được ghi trên bản gốc** và chỉ qua tool `golden`. Không bao giờ tự sửa file trong `__golden__/` hay chạy `UPDATE_GOLDEN=1` (hook của plugin chặn).
3. **Không tự duyệt.** `run_approve` chỉ gọi sau khi người dùng chọn. Khác biệt chấp nhận chỉ dành cho thay đổi do framework/package không đổi nghiệp vụ; nghi ngờ → khuyên từ chối.
4. **Bảo mật:** không đề xuất hạ version để né advisory, không tắt `audit`/advisory blocking. Nếu một major bị Composer chặn vì advisory chưa vá, nhảy qua major đó (như L8 → L12 trong ví dụ). Harness tự làm việc này khi chạy: chặng bị chặn được đánh dấu `skipped_insecure` và gộp vào chặng kế tiếp — không cần người xử lý; chỉ dừng nếu đó là chặng cuối.
5. **Thay đổi tối thiểu:** giữ cấu trúc app cũ (Kernel, RouteServiceProvider…), không chuyển sang skeleton mới.
6. **Không sửa repo gốc khi chạy pipeline** — harness làm trên bản clone trong `runs/<run>/app`, mỗi hop một commit + tag `hop-<tên>`. Việc commit/tag trong repo của người dùng (bước 3) phải hỏi trước.

## Soạn plan (bước 2)

- Mẫu có chú thích: [references/plan-template.toml](references/plan-template.toml). Lưu ở `plans_dir` từ `doctor`.
- Hop đầu luôn là `baseline` (PHP = `php_floor` từ survey, gates = boot + characterization).
- Mỗi hop chọn PHP đủ cho framework và mọi package đích. Laravel cần PHP tối thiểu: 9→8.0, 10→8.1, 11→8.2, 12→8.2, 13→8.3.
- Package 🔵 (thay thế) → `remove` + `require` bản thay thế; 🟡 (lên major) → `require` bản đầu tiên hỗ trợ; 🔴 → báo người dùng trước khi soạn tiếp.
- `hints` ghi breaking change đã biết của từng package/major để agent sửa lỗi đỡ mò (Flysystem 3 ở L9, Carbon 3 ở L11+, UPGRADING.md của package…).
- Hop chỉ đổi PHP: `composer_update = true`, không `require`.
- Chạy `validate_plan`; sửa hết `errors`, giải thích `warnings` cho người dùng.

## Lưới an toàn (bước 3)

- Template base class: [references/CharacterizationTestCase.php](references/CharacterizationTestCase.php) — giữ nguyên cơ chế golden và hằng `ACCEPTED_DIFFS` (harness chèn vào đó khi người duyệt chấp nhận khác biệt).
- Bao phủ: mọi route GET (HTML/JSON), mọi luồng ghi dữ liệu (POST/PUT/DELETE) kèm `dbSnapshot()`, đăng nhập đúng/sai, validation lỗi.
- Ổn định: thời gian cố định (`FROZEN_NOW`), dữ liệu cố định (không factory/faker), chuẩn hoá token/UUID/hash asset trong `normalize()`.
- Dùng `golden` (ghi + chạy lại so sánh). `unstable_count > 0` → sửa `normalize()`/fixture rồi chạy lại cho tới khi 0.
- Bug phát hiện khi viết test: ghi danh sách (vị trí + hành vi hiện tại) để người dùng xác nhận "giữ nguyên".
- Xong: đề nghị người dùng commit và tạo tag (vd `safety-net-l8`) làm `start_ref`.

## Đọc trạng thái run (bước 4)

- `hops[].status`: `passed` (tự động xanh), `fixed_by_agent`, `skipped_insecure` (framework bị Composer chặn vì lỗ hổng chưa vá — đã tự gộp vào chặng sau, xem `note`), `needs_agent` (gate đỏ, chạy với agent none), `needs_human` (agent không sửa được hoặc hết ngân sách).
- `state`: `running`, `done`, `needs_human`, `needs_agent`, `stopped`, `error` (tiến trình chết).
- Gate đỏ: đọc `hops[].gates` + `log_tail`; chi tiết đầy đủ trong `run_report` → `report_json`.
- Người sửa tay trong `workspace` rồi `run_resume`: harness bỏ qua bước tự động của hop đang dở, chạy lại gate (và agent nếu vẫn đỏ).
