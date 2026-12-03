---
description: Chạy plan nâng cấp ở nền, theo dõi tiến độ và duyệt khác biệt agent đề xuất
argument-hint: "[plan.toml | tên dự án] [--only hop1,hop2] [--from-ref ref] [--agent none]"
---

Dùng skill `laravel-upgrade`. Bước 4 — chạy nâng cấp.

Tham số: `$ARGUMENTS`. Tên dự án → `<plans_dir>/<tên>.toml` (gọi `doctor` lấy `plans_dir`). Không có tham số → plan duy nhất trong `plans_dir`, nhiều plan thì hỏi.

1. Gọi `validate_plan`. Có `errors` → dừng, giải thích, gợi ý cách sửa.
2. Nhắc ngắn: pipeline chạy nền trên bản clone, agent sửa lỗi dùng tài khoản Claude Code này, ngân sách mặc định 40 lượt / $5 quy đổi mỗi hop. Rồi gọi `run_start` (truyền `only`, `from_ref`, `agent` nếu người dùng chỉ định).
3. Chặng có `status: skipped_insecure` là harness đã tự bỏ qua (framework có lỗ hổng chưa vá) và gộp vào chặng sau — báo một dòng kèm `note`, không hỏi người dùng.
4. Vòng theo dõi: gọi `run_status` với `wait_seconds: 600`. Mỗi lần có thay đổi, báo MỘT dòng ngắn (hop, bước, gate xanh/đỏ, agent đang làm gì theo `log_tail`). Không lặp lại log dài.
5. Có `pending_approvals`: với từng yêu cầu, hỏi người dùng bằng AskUserQuestion. Câu hỏi phải tự đủ nghĩa: hop, lý do agent đưa ra, regex và chuỗi thay thế, và nhận định của bạn (khác biệt do framework hay có thể là đổi nghiệp vụ). Lựa chọn: Chấp nhận / Từ chối / Xem thêm (đọc file `.actual.txt` trong workspace rồi hỏi lại). Gọi `run_approve` đúng với lựa chọn, kèm `note` nếu người dùng có ghi chú. Agent chờ tối đa 14 phút, hết giờ tự từ chối.
6. Kết thúc:
   - `done` → tóm tắt từng hop (tự động / agent sửa, thời gian, chi phí, commit) và gợi ý `/tms-upgrade:report`.
   - `needs_human` / `needs_agent` → MỤC TIÊU LÀ NÂNG CẤP ĐƯỢC, không dừng ở đây. Nêu gate đỏ và nguyên nhân (đọc `run_report` nếu cần).
     Lấy phương án agent đã đề xuất trong `hops[].agent.options` (nếu trống: tự đọc workspace để đề xuất 2–4 phương án, mỗi phương án có rủi ro).
     Hỏi người dùng bằng AskUserQuestion, mỗi lựa chọn ghi rõ rủi ro: (a) phương án sửa → `run_decide` với `instruction`;
     (b) chấp nhận rủi ro, bỏ qua gate không đạt ở chặng này → `run_decide` với `waive` (bắt buộc có lý do; nêu rủi ro của từng gate);
     (c) cùng người dùng sửa trong `workspace` rồi `run_resume`; (d) dừng. Không sửa file golden/characterization.
   - `error` / `stopped` → nêu `message` và `log_tail`.
7. Người dùng muốn dừng → `run_stop`.
