"""MCP server (stdio) cho plugin Claude Code `tms-upgrade`. Chỉ dùng thư viện chuẩn.

Tool đều có tính quyết định — phần suy luận do phiên Claude Code của người dùng (và agent sửa lỗi
`claude -p` bên trong pipeline) đảm nhận. Pipeline chạy ở tiến trình nền; tool `run_status` có thể
chờ tới khi có thay đổi để phiên chat không phải hỏi liên tục.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from . import launcher, paths
from .runstate import TERMINAL, answer_approval, effective_state, pending_approvals, read_json

SERVER_INFO = {"name": "tms-upgrade", "version": "0.2.0"}
_proto_out = sys.stdout
_lock = threading.Lock()


def _send(msg: dict) -> None:
    with _lock:
        _proto_out.write(json.dumps(msg, ensure_ascii=False) + "\n")
        _proto_out.flush()


def _tail(path: Path, n: int) -> str:
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


# ====================================================================== tool

def t_doctor(_a: dict) -> dict:
    def ok(cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=20).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    tools = paths.tools_dir()
    plugin_dir = Path(__file__).resolve().parent.parent / "plugin"
    claude = shutil.which("claude")
    auth = {}
    if claude:
        try:
            r = subprocess.run([claude, "auth", "status"], capture_output=True, text=True, timeout=30)
            auth = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            auth = {}
    return {
        "python_ok": sys.version_info >= (3, 11),
        "plugin_dir": str(plugin_dir) if (plugin_dir / ".claude-plugin/plugin.json").exists() else None,
        "claude_logged_in": bool(auth.get("loggedIn")),
        "claude_auth_method": auth.get("authMethod"),
        "claude_config_dir": auth.get("configDirectory") or os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude"),
        "docker_running": ok(["docker", "info"]),
        "git": bool(shutil.which("git")),
        "claude_cli": shutil.which("claude"),
        "python": sys.version.split()[0],
        "home": str(paths.home()), "plans_dir": str(paths.plans_dir()), "runs_dir": str(paths.runs_dir()),
        "rector_installed": paths.rector_installed(tools),
        "rector_configs": sorted(p.name for p in (tools / "rector").glob("rector-*.php")),
        "bundled_compose": str(paths.BUNDLED_COMPOSE),
    }


def t_survey(a: dict) -> dict:
    from .survey import survey
    md, data = survey(Path(a["repo"]), int(a.get("target_laravel", 13)), str(a.get("target_php", "8.5")))
    save = a.get("save_to")
    if save:
        Path(save).expanduser().write_text(md)
    return {"markdown": md, "data": data, "saved_to": save}


def t_validate_plan(a: dict) -> dict:
    from .plan_check import validate_plan
    return validate_plan(Path(a["plan"]))


def t_golden(a: dict) -> dict:
    from .golden import record_golden
    return record_golden(Path(a["repo"]), str(a["php"]), a.get("characterization_dir", "tests/Feature/Characterization"),
                         a.get("golden_dir"), verify_only=bool(a.get("verify_only", False)))


def t_run_start(a: dict) -> dict:
    from .plan_check import validate_plan
    v = validate_plan(Path(a["plan"]))
    if not v["ok"]:
        return {"started": False, "validation": v}
    r = launcher.start_run(a["plan"], agent=a.get("agent", "claude-code"), from_ref=a.get("from_ref"), only=a.get("only"),
                           model=a.get("model"), max_steps=a.get("max_steps"), max_cost=a.get("max_cost"))
    return {"started": True, **r, "warnings": v["warnings"],
            "next": "Gọi run_status với wait_seconds để theo dõi; có yêu cầu duyệt thì hỏi người rồi gọi run_approve."}


def _status(run_dir: Path, log_lines: int) -> dict:
    s = read_json(run_dir / "status.json") or {}
    hops = s.get("hops", [])
    cur = next((h for h in hops if h["name"] == s.get("current_hop")), {})
    return {
        "run_id": run_dir.name, "state": effective_state(s), "message": s.get("message", ""),
        "project": s.get("project"), "workspace": s.get("workspace"), "current_hop": s.get("current_hop"),
        "current_step": cur.get("step"),
        "hops": [{k: h.get(k) for k in ("name", "php", "status", "step", "seconds", "commit", "gates", "agent", "note") if h.get(k) is not None}
                 for h in hops],
        "plan_hops": s.get("plan_hops"),
        "pending_approvals": pending_approvals(run_dir),
        "log_tail": _tail(run_dir / "run.log", log_lines),
        "report": str(run_dir / "report.md") if (run_dir / "report.md").exists() else None,
        "updated": s.get("updated"),
    }


def _key(st: dict) -> tuple:
    return (st["state"], st["current_hop"], st["current_step"],
            tuple((h["name"], h.get("status"), h.get("step")) for h in st["hops"]),
            tuple(p["id"] for p in st["pending_approvals"]))


def t_run_status(a: dict) -> dict:
    run_dir = launcher.find_run(a.get("run"))
    lines = int(a.get("log_lines", 25))
    wait = max(0, min(int(a.get("wait_seconds", 0)), 900))
    st = _status(run_dir, lines)
    if wait and st["state"] not in TERMINAL and not st["pending_approvals"]:
        k0, deadline = _key(st), time.time() + wait
        while time.time() < deadline:
            time.sleep(3)
            st = _status(run_dir, lines)
            if _key(st) != k0 or st["state"] in TERMINAL:
                break
        st["waited_until_change"] = _key(st) != k0
    return st


def t_run_approve(a: dict) -> dict:
    run_dir = launcher.find_run(a.get("run"))
    res = answer_approval(run_dir, str(a["approval_id"]), bool(a["approve"]), a.get("note", ""))
    return {"answered": res, "remaining": pending_approvals(run_dir)}


def t_run_decide(a: dict) -> dict:
    from .web import advise
    run_dir = launcher.find_run(a.get("run"))
    d = advise.save_decision(run_dir, str(a["hop"]), a.get("waive") if "waive" in a else None,
                             a.get("instruction") if "instruction" in a else None)
    out = {"decisions": d}
    if a.get("resume", True):
        out["resume"] = launcher.resume_run(a.get("run"), agent=a.get("agent") or "claude-code", max_cost=a.get("max_cost"))
    return out


def t_run_resume(a: dict) -> dict:
    return launcher.resume_run(a.get("run"), agent=a.get("agent"), max_cost=a.get("max_cost"))


def t_run_stop(a: dict) -> dict:
    return launcher.stop_run(a.get("run"))


def t_run_report(a: dict) -> dict:
    run_dir = launcher.find_run(a.get("run"))
    md = run_dir / "report.md"
    return {"run_id": run_dir.name, "report_md": md.read_text() if md.exists() else None,
            "report_json": read_json(run_dir / "report.json"), "workspace": str(run_dir / "app"),
            "trajectories": sorted(str(p) for p in run_dir.glob("trajectory-*"))}


def t_runs_list(a: dict) -> dict:
    return {"runs": launcher.list_runs(int(a.get("limit", 20)))}


S = {"type": "string"}
TOOLS = [
    ("doctor", "Kiểm tra môi trường: Docker, git, claude CLI, thư mục plans/runs, Rector.", {}, [], t_doctor),
    ("survey", "Khảo sát repo Laravel (影響調査): phiên bản theo lock, PHP tối thiểu thực tế, tương thích từng package với "
               "Laravel đích (tra Packagist, chỉ gửi tên package), quy mô code/test. Trả Markdown + dữ liệu JSON.",
     {"repo": {**S, "description": "đường dẫn tuyệt đối tới repo Laravel"},
      "target_laravel": {"type": "integer", "default": 13}, "target_php": {**S, "default": "8.5"},
      "save_to": {**S, "description": "tuỳ chọn: ghi Markdown ra file này"}}, ["repo"], t_survey),
    ("validate_plan", "Kiểm tra file plan TOML: cấu trúc, ref, thư mục characterization/golden ở start_ref, gate, Rector.",
     {"plan": {**S, "description": "đường dẫn file plan .toml"}}, ["plan"], t_validate_plan),
    ("golden", "Lưới an toàn: chạy characterization test trên repo (bản gốc) trong Docker. Lần 1 UPDATE_GOLDEN=1 ghi golden, "
               "lần 2 so sánh để tìm snapshot KHÔNG ỔN ĐỊNH (thời gian, token, ID ngẫu nhiên). Có thể mất vài phút.",
     {"repo": S, "php": {**S, "description": "PHP của bản gốc, vd 8.1"},
      "characterization_dir": {**S, "default": "tests/Feature/Characterization"},
      "golden_dir": {**S, "description": "mặc định <characterization_dir>/__golden__"},
      "verify_only": {"type": "boolean", "default": False, "description": "chỉ so sánh, không ghi lại golden"}},
     ["repo", "php"], t_golden),
    ("run_start", "Bắt đầu chạy plan ở tiến trình nền (validate trước). Trả về run_id.",
     {"plan": S, "from_ref": S, "only": {"type": "array", "items": S},
      "agent": {"type": "string", "enum": ["claude-code", "claude", "none"], "default": "claude-code"},
      "model": S, "max_cost": {"type": "number", "description": "USD quy đổi mỗi hop, mặc định 5"},
      "max_steps": {"type": "integer", "description": "lượt agent mỗi hop, mặc định 40"}}, ["plan"], t_run_start),
    ("run_status", "Trạng thái run: hop, bước, gate, yêu cầu duyệt đang chờ, log cuối. wait_seconds>0: chờ tới khi có thay đổi "
                   "(hop/bước/trạng thái/yêu cầu duyệt mới) hoặc hết giờ.",
     {"run": {**S, "description": "run_id; bỏ trống = run mới nhất"},
      "wait_seconds": {"type": "integer", "default": 0, "maximum": 900}, "log_lines": {"type": "integer", "default": 25}},
     [], t_run_status),
    ("run_approve", "Trả lời yêu cầu duyệt khác biệt (propose-diff) của agent. CHỈ gọi sau khi NGƯỜI DÙNG đã quyết định.",
     {"run": S, "approval_id": S, "approve": {"type": "boolean"}, "note": {**S, "description": "lý do/ghi chú gửi lại agent"}},
     ["approval_id", "approve"], t_run_approve),
    ("run_decide", "Ghi quyết định của NGƯỜI DÙNG cho chặng đang dừng rồi chạy tiếp: `instruction` = chỉ dẫn giao cho agent (ưu tiên cao nhất); "
                   "`waive` = [{gate, reason}] bỏ qua bước kiểm tra không đạt ở chặng này (chấp nhận rủi ro, ghi vào báo cáo). "
                   "CHỈ gọi sau khi người dùng đã chọn.",
     {"run": S, "hop": S, "instruction": S,
      "waive": {"type": "array", "items": {"type": "object", "properties": {"gate": S, "reason": S}, "required": ["gate", "reason"]}},
      "max_cost": {"type": "number"}, "agent": {"type": "string", "enum": ["claude-code", "claude", "none"]},
      "resume": {"type": "boolean", "default": True}}, ["hop"], t_run_decide),
    ("run_resume", "Chạy tiếp run đã dừng (needs_human/needs_agent/error/stopped) trên workspace hiện tại — dùng sau khi người sửa tay.",
     {"run": S, "agent": {"type": "string", "enum": ["claude-code", "claude", "none"]}, "max_cost": {"type": "number"}},
     [], t_run_resume),
    ("run_stop", "Dừng run đang chạy (SIGTERM cả nhóm tiến trình; báo cáo vẫn được ghi).", {"run": S}, [], t_run_stop),
    ("run_report", "Báo cáo kỹ thuật của run (report.md + report.json) và đường dẫn workspace/trajectory.", {"run": S}, [], t_run_report),
    ("runs_list", "Danh sách run gần đây.", {"limit": {"type": "integer", "default": 20}}, [], t_runs_list),
]
_BY_NAME = {t[0]: t for t in TOOLS}


def _tool_defs() -> list[dict]:
    return [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": props, "required": req}}
            for n, d, props, req, _ in TOOLS]


def _call(req_id, params: dict) -> None:
    name, args = params.get("name"), params.get("arguments") or {}
    t = _BY_NAME.get(name)
    if not t:
        _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Tool không tồn tại: {name}"}})
        return
    try:
        out, is_error = t[4](args), False
    except Exception as e:  # noqa: BLE001 - trả lỗi cho model thay vì làm sập server
        out, is_error = {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc(limit=3)}, True
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=1, default=str)
    _send({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": text}], "isError": is_error}})


def serve() -> int:
    sys.stdout = sys.stderr  # mọi print của engine đi stderr, stdout chỉ dành cho giao thức
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        method, req_id = msg.get("method"), msg.get("id")
        if req_id is None:          # notification (initialized, cancelled...) — không trả lời
            continue
        if method == "initialize":
            ver = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
            _send({"jsonrpc": "2.0", "id": req_id, "result": {
                "protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO,
                "instructions": "Harness nâng cấp Laravel legacy. Luồng: doctor → survey → (viết plan) validate_plan → "
                                "golden → run_start → run_status(wait) / run_approve → run_report. "
                                "Không bao giờ tự gọi run_approve khi người dùng chưa quyết định."}})
        elif method == "ping":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": _tool_defs()}})
        elif method == "tools/call":
            threading.Thread(target=_call, args=(req_id, msg.get("params") or {}), daemon=True).start()
        else:
            _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
    return 0
