---
description: Xem trạng thái các run nâng cấp (hoặc một run cụ thể)
argument-hint: "[run_id]"
---

Tham số: `$ARGUMENTS`.

- Không có run_id: gọi `runs_list`, trình bày bảng (run, dự án, trạng thái, hop hiện tại, cập nhật lúc).
- Có run_id (hoặc chỉ có một run đang chạy): gọi `run_status` (không chờ). Trình bày hop + gate, yêu cầu duyệt đang chờ (nếu có thì xử lý như bước 4 của `/tms-upgrade:run`), và vài dòng log cuối.
- Run đang chạy và người dùng muốn theo dõi tiếp → làm như vòng theo dõi trong `/tms-upgrade:run`.
