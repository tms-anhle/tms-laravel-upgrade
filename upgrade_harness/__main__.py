"""CLI: tms-upgrade <run|survey|validate|golden|status|resume|stop|mcp|ui> ...  (hoặc python -m upgrade_harness)"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from datetime import datetime
from pathlib import Path


def _sigterm(_signo, _frame):  # dừng có kiểm soát: pipeline vẫn ghi báo cáo + docker compose down
    raise KeyboardInterrupt("SIGTERM")


def main() -> int:
    # Tiến trình công cụ / hook do backend Claude Code gọi (không qua argparse để khởi động nhanh)
    if len(sys.argv) >= 4 and sys.argv[1] == "tool":
        from .agent_cc import tool_main
        return tool_main(sys.argv[2], sys.argv[3], sys.argv[4:])
    if len(sys.argv) == 3 and sys.argv[1] == "hook":
        from .agent_cc import hook_main
        return hook_main(sys.argv[2])
    if len(sys.argv) >= 2 and sys.argv[1] == "mcp":
        from .mcp_server import serve
        return serve()
    if len(sys.argv) == 3 and sys.argv[1] == "scope-hook":   # hook của job agent trong Web UI
        from .web.jobs import scope_hook_main
        return scope_hook_main(sys.argv[2])

    ap = argparse.ArgumentParser(prog="tms-upgrade", description="Harness nâng cấp Laravel legacy có AI hỗ trợ")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="chạy kế hoạch nâng cấp (tiền cảnh)")
    r.add_argument("plan", type=Path)
    r.add_argument("--agent", choices=["claude-code", "claude", "none"], default="claude-code",
                   help="claude-code: dùng Claude Code đang đăng nhập (không cần API key); "
                        "claude: gọi Messages API (cần ANTHROPIC_API_KEY); none: chỉ chạy phần tự động")
    r.add_argument("--model", help="(claude-code) model, vd opus / sonnet; mặc định theo tài khoản")
    r.add_argument("--claude-config-dir", default=os.environ.get("CLAUDE_CONFIG_DIR"),
                   help="(claude-code) thư mục cấu hình Claude Code (tài khoản đăng nhập); mặc định $CLAUDE_CONFIG_DIR")
    r.add_argument("--claude-bin", default="claude", help="(claude-code) đường dẫn binary claude")
    r.add_argument("--from-ref", help="bắt đầu từ git ref khác start_ref trong plan")
    r.add_argument("--only", help="chỉ chạy các hop này (phân tách bằng dấu phẩy)")
    r.add_argument("--max-steps", type=int, default=40, help="số lượt gọi model tối đa cho mỗi hop")
    r.add_argument("--max-cost", type=float, default=5.0, help="chi phí tối đa (USD, quy đổi giá API) cho mỗi hop")
    r.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    r.add_argument("--runs-dir", type=Path, default=None, help="thư mục chứa run (mặc định ~/.tms-upgrade/runs)")
    r.add_argument("--run-dir", type=Path, help="thư mục run cụ thể (launcher dùng)")
    r.add_argument("--resume", action="store_true", help="chạy tiếp trên workspace của --run-dir (sau khi người sửa tay)")

    s = sub.add_parser("survey", help="khảo sát repo Laravel (影響調査)")
    s.add_argument("app", type=Path)
    s.add_argument("--target-laravel", type=int, default=13)
    s.add_argument("--target-php", default="8.5")
    s.add_argument("--json", action="store_true")

    v = sub.add_parser("validate", help="kiểm tra plan")
    v.add_argument("plan", type=Path)

    g = sub.add_parser("golden", help="ghi golden trên bản gốc + kiểm tra ổn định")
    g.add_argument("repo", type=Path)
    g.add_argument("--php", required=True)
    g.add_argument("--dir", default="tests/Feature/Characterization")
    g.add_argument("--verify-only", action="store_true")

    st = sub.add_parser("status", help="danh sách run / trạng thái một run")
    st.add_argument("run", nargs="?")
    rs = sub.add_parser("resume", help="chạy tiếp một run (nền)")
    rs.add_argument("run", nargs="?")
    sp = sub.add_parser("stop", help="dừng một run đang chạy nền")
    sp.add_argument("run", nargs="?")

    sub.add_parser("doctor", help="kiểm tra máy đã sẵn sàng chưa (Python, Docker, Claude Code, plugin)")

    u = sub.add_parser("ui", help="mở Web UI chạy local (phương án A)")
    u.add_argument("--port", type=int, default=7420)
    u.add_argument("--open", action="store_true", help="mở trình duyệt")

    a = ap.parse_args()

    if a.cmd == "doctor":
        return doctor_main()
    if a.cmd == "ui":
        from .web.server import serve as serve_ui
        return serve_ui(a.port, a.open)

    if a.cmd == "survey":
        from .survey import main as survey_main
        survey_main([str(a.app), "--target-laravel", str(a.target_laravel), "--target-php", a.target_php]
                    + (["--json"] if a.json else []))
        return 0
    if a.cmd == "validate":
        from .plan_check import validate_plan
        res = validate_plan(a.plan)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1
    if a.cmd == "golden":
        from .golden import record_golden
        res = record_golden(a.repo, a.php, a.dir, verify_only=a.verify_only)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1
    if a.cmd in ("status", "resume", "stop"):
        from . import launcher
        from .runstate import read_json
        if a.cmd == "resume":
            print(json.dumps(launcher.resume_run(a.run), ensure_ascii=False, indent=1))
        elif a.cmd == "stop":
            print(json.dumps(launcher.stop_run(a.run), ensure_ascii=False, indent=1))
        elif a.run:
            print(json.dumps(read_json(launcher.find_run(a.run) / "status.json"), ensure_ascii=False, indent=1))
        else:
            print(json.dumps(launcher.list_runs(), ensure_ascii=False, indent=1))
        return 0

    from .agent_budget import Budget  # noqa: PLC0415 - tách để chế độ none không import SDK
    from .pipeline import Pipeline, Plan
    signal.signal(signal.SIGTERM, _sigterm)
    plan = Plan.load(a.plan)
    if a.resume and not a.run_dir:
        ap.error("--resume cần --run-dir")
    from . import paths
    runs_dir = a.runs_dir or paths.runs_dir()
    run_dir = (a.run_dir or runs_dir / f"{plan.name}-{datetime.now():%Y%m%d-%H%M%S}").resolve()
    opts = {"model": a.model, "config_dir": a.claude_config_dir, "claude_bin": a.claude_bin} if a.agent == "claude-code" else {}
    pipe = Pipeline(plan, run_dir, a.agent, Budget(a.max_steps, a.max_cost), a.effort, a.from_ref, opts)
    try:
        ok = pipe.run(only=a.only.split(",") if a.only else None, resume=a.resume)
    except KeyboardInterrupt:
        print("\n⛔ Đã dừng theo yêu cầu.", flush=True)
        return 130
    return 0 if ok else 1


def doctor_main() -> int:
    from .mcp_server import t_doctor
    d = t_doctor({})
    rows = [
        (d["python_ok"], f"Python {d['python']} (cần ≥ 3.11)", "Cài Python 3.11+ rồi cài lại: ./install.sh"),
        (d["docker_running"], "Docker đang chạy", "Mở Docker Desktop (hoặc khởi động dịch vụ docker)"),
        (bool(d["claude_cli"]), f"Claude Code CLI: {d['claude_cli'] or 'không thấy'}", "Cài Claude Code: https://docs.claude.com/claude-code"),
        (d["claude_logged_in"], f"Claude Code đã đăng nhập ({d['claude_auth_method'] or '?'}) — cấu hình: {d['claude_config_dir']}",
         "Chạy `claude` rồi /login (agent dùng tài khoản này, không cần API key)"),
        (bool(d["plugin_dir"]), f"Thư mục plugin: {d['plugin_dir'] or 'không thấy'}",
         "Cài từ repo clone ở chế độ editable: uv tool install --editable <repo>"),
    ]
    bad = 0
    for good, text, fix in rows:
        print(f"{'✓' if good else '✗'} {text}")
        if not good:
            bad += 1
            print(f"    → {fix}")
    print(f"  Dữ liệu: {d['home']}  (đổi bằng biến TMS_UPGRADE_HOME)")
    print("Sẵn sàng." if not bad else f"Còn {bad} mục cần xử lý.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
