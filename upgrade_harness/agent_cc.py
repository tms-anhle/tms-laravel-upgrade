"""Backend agent dùng Claude Code (`claude -p`) — chạy bằng tài khoản Claude Code đang đăng nhập, không cần API key.

Claude Code chạy trên máy host với cwd = workspace. Guardrail:
- `--permission-mode dontAsk`: chỉ chạy được công cụ có trong allowlist; mọi thứ khác tự động bị từ chối.
- Bash chỉ được gọi các script của harness trong <run>/bin (sh, gates, propose-diff, note) — PHP/composer chạy trong Docker.
- Hook PreToolUse (chính harness): chặn lệnh theo DENY_PATTERNS, chặn ghi file bảo vệ / vendor/ / ngoài dự án.
- Sau mỗi lệnh `sh` và sau khi Claude Code thoát: harness khôi phục file bảo vệ bị sửa lén.
- Không tin agent tự báo xong: pipeline luôn chạy lại toàn bộ gate trước khi commit.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .env import DockerEnv, Workspace, truncate
from .gates import GateConfig, format_results, run_gates
from .policy import AgentOutcome, apply_accepted_diff, check_command, check_writable, parse_options, valid_php_regex

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS = ("sh", "gates", "propose-diff", "note")

SYSTEM_CC = """Bạn là kỹ sư nâng cấp hệ thống Laravel legacy, làm việc trong một harness tự động (thư mục hiện tại là dự án).
Harness đã chạy các bước có tính quyết định (composer, Rector) cho một bước nâng cấp và có cửa kiểm tra (gate) đang ĐỎ.
Nhiệm vụ: sửa code/cấu hình để mọi gate XANH.

Nguyên tắc bắt buộc:
1. GIỮ NGUYÊN HÀNH VI NGHIỆP VỤ, kể cả bug có sẵn. Characterization test (golden) ghi lại hành vi bản gốc — không sửa golden, không sửa test. Thấy bug có sẵn: ghi lại bằng `note bug`, KHÔNG sửa.
2. THAY ĐỔI TỐI THIỂU: chỉ sửa những gì cần cho phiên bản mới. Không refactor, không "làm đẹp", không đổi style.
3. BẢO MẬT: không tắt/lách cơ chế chặn advisory của Composer, không hạ version để né advisory, không cài package bị abandoned khi có bản thay thế.
4. Khác biệt output do framework/package (markup, trường JSON mới, trang lỗi mặc định...) mà KHÔNG đổi nghiệp vụ: đề xuất bằng `propose-diff` kèm lý do — người sẽ duyệt. Không bao giờ dùng nó để che lỗi nghiệp vụ.
5. Ưu tiên cách làm theo upgrade guide chính thức của Laravel/package. Đọc mã nguồn package trong vendor/ khi cần xác minh API.
6. Ghi lại phát hiện quan trọng cho khách bằng `note`: bug có sẵn, thay đổi cấu hình triển khai (biến .env mới...), quyết định kỹ thuật.

Công cụ (QUAN TRỌNG — máy host KHÔNG có PHP; mọi lệnh php/composer/artisan phải qua script của harness):
- Đọc/sửa file: dùng công cụ Read, Grep, Glob, Edit, Write như bình thường (đường dẫn trong dự án).
- `{bin}/sh '<lệnh shell>'` — chạy trong container PHP tại /app. Truyền CẢ lệnh trong MỘT chuỗi nháy đơn (pipe, &&, 2>&1 đặt bên trong chuỗi). Ví dụ: `{bin}/sh 'php artisan route:list 2>&1 | head -40'`.
- `{bin}/gates` — chạy lại toàn bộ gate của bước này (mất vài phút), dừng ở gate đỏ đầu tiên và in chi tiết lỗi.
- `{bin}/propose-diff '<regex PHP có delimiter>' '<replacement>' '<lý do>'` — đề xuất chấp nhận khác biệt; người duyệt y/N.
- `{bin}/note <bug|deploy|decision|risk> '<nội dung>'` — ghi phát hiện vào báo cáo.
Mỗi lần gọi Bash chỉ gọi MỘT script ở trên (không nối nhiều lệnh bằng && ; | ở ngoài chuỗi) — lệnh khác sẽ bị từ chối.

Cách làm: đọc lỗi → định vị file → sửa → chạy `{bin}/gates` để kiểm chứng → lặp.
Khi `{bin}/gates` báo tất cả PASS, kết thúc bằng tóm tắt ngắn các thay đổi. Harness sẽ tự kiểm chứng lại.

Nếu KHÔNG thể làm mọi gate XANH (đã thử 2–3 hướng không được, cần quyết định của người, hoặc chỉ còn cách đánh đổi):
DỪNG, kết thúc bằng phân tích nguyên nhân ngắn gọn rồi một khối ```json đề xuất 2–4 phương án để NGƯỜI DÙNG chọn:
{{"options": [{{"title": "...", "detail": "làm gì, sửa file nào", "risk_level": "thấp|trung bình|cao",
  "risk": "rủi ro / đánh đổi cụ thể với nghiệp vụ, bảo mật, vận hành", "kind": "instruction" | "waive",
  "instruction": "chỉ dẫn cụ thể để agent làm nếu người dùng chọn (kind=instruction)",
  "gates": ["tên gate sẽ bỏ qua nếu chọn (kind=waive)"]}}]}}
Luôn có ít nhất một phương án sửa (instruction). Chỉ đề xuất bỏ qua gate (waive) khi thật sự không sửa được, nêu rõ rủi ro.
Không đề xuất tắt cơ chế chặn advisory, sửa golden/test, hay hạ version để né lỗ hổng."""


# ====================================================================== tiến trình công cụ (gọi từ <run>/bin/*)

class _State:
    """Trạng thái chia sẻ giữa pipeline và các tiến trình công cụ / hook (file JSON ngoài workspace)."""

    def __init__(self, path: Path):
        self.path = path
        d = json.loads(path.read_text())
        self.d = d
        self.ws = Workspace(Path(d["app_dir"]), d["protected"])
        self.snapshot = Path(d["snapshot"])
        self.ws.load_snapshot(self.snapshot)
        self.env = DockerEnv(Path(d["compose_file"]), d["project"], Path(d["app_dir"]), Path(d["tools_dir"]),
                             d.get("compose_env"))
        self.env.php = d["php"]
        self.gate_cfg = GateConfig(**d["gate_cfg"])

    def append(self, key: str, item: dict) -> None:
        with open(self.d[key], "a") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def tool_main(state_path: str, name: str, args: list[str]) -> int:
    st = _State(Path(state_path))
    if name == "sh":
        command = " ".join(args)
        if not command.strip():
            print("Cách dùng: sh '<lệnh>'")
            return 2
        if (why := check_command(command)):
            print(why)
            return 2
        r = st.env.sh(f"cd /app && {command}", timeout=900)
        print(truncate(r.output) or "(không có output)")
        restored = st.ws.restore_protected()
        if restored:
            print(f"\nCẢNH BÁO: lệnh đã sửa file được bảo vệ, harness đã khôi phục: {', '.join(restored)}")
        return r.code

    if name == "gates":
        results = run_gates(st.d["gate_names"], st.env, st.ws, st.gate_cfg)
        print("\n" + format_results(results))
        ok = all(r.ok for r in results) and len(results) == len(st.d["gate_names"])
        print("\n==> TẤT CẢ GATE PASS" if ok else "\n==> CÒN GATE ĐỎ")
        return 0 if ok else 1

    if name == "propose-diff":
        if len(args) != 3:
            print("Cách dùng: propose-diff '<regex>' '<replacement>' '<lý do>'")
            return 2
        item = {"pattern": args[0], "replacement": args[1], "reason": args[2]}
        if (err := valid_php_regex(item["pattern"])):
            print(err)
            return 2
        approved, note = False, ""
        if st.d.get("approval") == "file":  # chạy nền (MCP / plugin): người duyệt trả lời qua run_approve
            from .runstate import request_approval  # noqa: PLC0415
            print("Đã gửi đề xuất cho người duyệt, đang chờ trả lời (tối đa 14 phút)...", flush=True)
            approved, note = request_approval(Path(st.d["run_dir"]), item, st.d.get("hop", ""))
        else:
            try:  # stdin/stdout của Claude Code không phải terminal → hỏi người qua /dev/tty
                with open("/dev/tty", "r+") as tty:
                    tty.write("\n  ┌─ ĐỀ XUẤT CHẤP NHẬN KHÁC BIỆT ─────────────────\n"
                              f"  │ Lý do : {item['reason']}\n  │ Regex : {item['pattern']}\n  │ Thay  : {item['replacement']!r}\n"
                              "  └─ Duyệt? [y/N] ")
                    tty.flush()
                    approved = tty.readline().strip().lower() == "y"
            except OSError:
                pass
        st.append("diffs", {**item, "approved": approved})
        if not approved:
            print("Người duyệt TỪ CHỐI (hoặc đang chạy không tương tác)" + (f": {note}" if note else "") +
                  ". Khác biệt này phải được xử lý bằng cách sửa code để output giống bản gốc, "
                  "hoặc dừng lại và báo cần người quyết định.")
            return 1
        apply_accepted_diff(st.ws, st.d["accepted_diffs_file"], item)
        st.ws.save_snapshot(st.snapshot)
        print("Đã duyệt và thêm vào ACCEPTED_DIFFS. Chạy gates để kiểm tra.")
        return 0

    if name == "note":
        if len(args) < 2 or args[0] not in ("bug", "deploy", "decision", "risk"):
            print("Cách dùng: note <bug|deploy|decision|risk> '<nội dung>'")
            return 2
        st.append("findings", {"kind": args[0], "text": " ".join(args[1:])})
        print("Đã ghi nhận.")
        return 0

    print(f"Công cụ không tồn tại: {name}")
    return 2


def hook_main(state_path: str) -> int:
    """Hook PreToolUse của Claude Code. Exit 2 + stderr = chặn, lý do được trả lại cho model."""
    st = json.loads(Path(state_path).read_text())
    ev = json.load(sys.stdin)
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input", {}) or {}
    ws = Workspace(Path(st["app_dir"]), st["protected"])

    def block(msg: str) -> int:
        print(msg, file=sys.stderr)
        return 2

    if tool == "Bash":
        cmd = inp.get("command", "")
        if (why := check_command(cmd)):
            return block(why)
        try:
            prog = shlex.split(cmd)[0] if cmd.strip() else ""
        except ValueError:
            return block("Không phân tích được lệnh — truyền lệnh trong một chuỗi nháy đơn.")
        if prog not in {f"{st['bin']}/{t}" for t in TOOLS} or any(op in _outside_quotes(cmd) for op in ("&&", "||", ";", "|", "`", "$(", ">")):
            return block(f"Chỉ được gọi MỘT script của harness: {st['bin']}/sh '<lệnh>', {st['bin']}/gates, "
                         f"{st['bin']}/propose-diff ..., {st['bin']}/note ... (máy host không có PHP).")
        return 0

    path = inp.get("file_path") or inp.get("notebook_path") or inp.get("path")
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit") and path:
        try:
            rel = str(ws.resolve(path).relative_to(ws.path))
        except PermissionError as e:
            return block(str(e))
        if (why := check_writable(ws, rel)):
            return block(why)
    elif tool in ("Read", "Grep", "Glob") and path:
        try:
            ws.resolve(path)
        except PermissionError as e:
            return block(str(e))
    return 0


def _outside_quotes(cmd: str) -> str:
    """Phần lệnh nằm ngoài dấu nháy — để phát hiện nối lệnh ở cấp shell của host."""
    out, q = [], None
    for ch in cmd:
        if q:
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        else:
            out.append(ch)
    return "".join(out)


# ====================================================================== phía pipeline

class ClaudeCodeAgent:
    def __init__(self, env: DockerEnv, ws: Workspace, gate_cfg: GateConfig, gate_names: list[str],
                 accepted_diffs_file: str, budget, trajectory_path: Path, run_dir: Path,
                 effort: str | None = "high", model: str | None = None, claude_bin: str = "claude",
                 config_dir: str | None = None, timeout_s: int = 3600):
        self.env, self.ws, self.gate_cfg, self.gate_names = env, ws, gate_cfg, gate_names
        self.accepted_diffs_file, self.budget, self.trajectory_path = accepted_diffs_file, budget, trajectory_path
        self.run_dir, self.effort, self.model, self.timeout_s = run_dir, effort, model, timeout_s
        self.claude_bin = shutil.which(claude_bin) or claude_bin
        self.config_dir = config_dir
        self.outcome = AgentOutcome(status="error")

    def _prepare(self, hop_name: str) -> list[str]:
        cc = self.run_dir / "cc"
        bin_dir = self.run_dir / "bin"
        cc.mkdir(exist_ok=True)
        bin_dir.mkdir(exist_ok=True)
        snapshot = cc / "protected.snapshot.json"
        self.ws.save_snapshot(snapshot)
        self.findings_file, self.diffs_file = cc / f"findings-{hop_name}.jsonl", cc / f"diffs-{hop_name}.jsonl"
        for f in (self.findings_file, self.diffs_file):
            f.write_text("")
        state = cc / "state.json"
        state.write_text(json.dumps({
            "app_dir": str(self.ws.path), "protected": self.ws.protected_globs, "snapshot": str(snapshot),
            "compose_file": str(self.env.compose_file), "project": self.env.project, "tools_dir": str(self.env.tools_dir),
            "php": self.env.php, "gate_cfg": self.gate_cfg.__dict__, "gate_names": self.gate_names,
            "accepted_diffs_file": self.accepted_diffs_file, "findings": str(self.findings_file),
            "diffs": str(self.diffs_file), "bin": str(bin_dir), "run_dir": str(self.run_dir), "hop": hop_name,
            "approval": os.environ.get("HARNESS_APPROVAL", "tty"), "compose_env": self.env.extra_env,
        }, ensure_ascii=False, indent=1))
        self.snapshot = snapshot
        py = shlex.quote(sys.executable)
        pre = f"PYTHONPATH={shlex.quote(str(HARNESS_ROOT))} exec {py} -m upgrade_harness"
        for t in TOOLS:
            s = bin_dir / t
            s.write_text(f'#!/bin/sh\n{pre} tool {shlex.quote(str(state))} {t} "$@"\n')
            s.chmod(0o755)
        settings = {
            "permissions": {
                "allow": ["Read", "Grep", "Glob", "Edit", "Write", "MultiEdit", "TodoWrite",
                          *[f"Bash({bin_dir}/{t}:*)" for t in TOOLS], *[f"Bash({bin_dir}/{t})" for t in TOOLS]],
                "deny": ["WebFetch", "WebSearch", "Agent", "Task"],
            },
            "hooks": {"PreToolUse": [{"matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit|Read|Grep|Glob",
                                      "hooks": [{"type": "command",
                                                 "command": f"PYTHONPATH={shlex.quote(str(HARNESS_ROOT))} {py} -m upgrade_harness hook {shlex.quote(str(state))}"}]}]},
            # gate chạy vài phút: nới timeout mặc định (2 phút) của công cụ Bash
            "env": {"BASH_DEFAULT_TIMEOUT_MS": "900000", "BASH_MAX_TIMEOUT_MS": "1200000"},
        }
        settings_file = cc / "settings.json"
        settings_file.write_text(json.dumps(settings, indent=1))
        cmd = [self.claude_bin, "-p", "--output-format", "stream-json", "--verbose",
               "--permission-mode", "dontAsk", "--settings", str(settings_file),
               "--setting-sources", "project",       # bỏ settings/hook cá nhân của người dùng (vd hook viết lại lệnh)
               "--strict-mcp-config", "--no-session-persistence",
               "--append-system-prompt", SYSTEM_CC.format(bin=bin_dir),
               "--max-budget-usd", str(self.budget.max_cost_usd)]
        if self.model:
            cmd += ["--model", self.model]
        if self.effort:
            cmd += ["--effort", self.effort]
        return cmd

    def run(self, task: str, hop_name: str = "hop") -> AgentOutcome:
        cmd = self._prepare(hop_name)
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ANTHROPIC_API_KEY")}
        if self.config_dir:
            env["CLAUDE_CONFIG_DIR"] = self.config_dir
        t0 = time.time()
        result = None
        turns = 0
        with open(self.trajectory_path, "w") as traj:
            proc = subprocess.Popen(cmd, cwd=self.ws.path, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
            proc.stdin.write(task)
            proc.stdin.close()
            killed = None
            for line in proc.stdout:
                traj.write(line)
                traj.flush()
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("type") == "assistant":
                    turns += 1
                    for b in ev.get("message", {}).get("content", []):
                        if b.get("type") == "text" and b.get("text", "").strip():
                            print(f"    🤖 {b['text'].strip()[:300]}", flush=True)
                        elif b.get("type") == "tool_use":
                            inp = b.get("input", {})
                            brief = inp.get("command") or inp.get("file_path") or inp.get("pattern") or json.dumps(inp, ensure_ascii=False)
                            print(f"    🔧 [{turns}] {b['name']} {str(brief)[:160]}", flush=True)
                elif ev.get("type") == "result":
                    result = ev
                if turns >= self.budget.max_steps and not result:
                    killed = f"Hết ngân sách bước ({self.budget.max_steps})"
                if time.time() - t0 > self.timeout_s:
                    killed = f"Quá thời gian ({self.timeout_s}s)"
                if killed:
                    proc.terminate()
                    break
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
            stderr = proc.stderr.read() if proc.stderr else ""

        o = self.outcome
        o.steps = turns
        if result:
            o.cost_usd = float(result.get("total_cost_usd") or 0.0)
            sub = result.get("subtype", "")
            if sub == "success" and not result.get("is_error"):
                o.status, o.summary = "fixed", (result.get("result") or "").strip()[:2000]
                o.options = parse_options(result.get("result") or "")
            elif "budget" in sub or "max_turns" in sub:
                o.status, o.summary = "budget_exhausted", f"Claude Code dừng: {sub}"
            else:
                o.status, o.summary = "error", f"Claude Code lỗi: {sub} {(result.get('result') or '')[:500]}"
        elif killed:
            o.status, o.summary = "budget_exhausted", killed
        else:
            o.status, o.summary = "error", f"Claude Code thoát mã {proc.returncode}: {truncate(stderr, 1500)}"

        # Đồng bộ lại trạng thái do tiến trình công cụ ghi
        self.ws.load_snapshot(self.snapshot)
        restored = self.ws.restore_protected()
        if restored:
            o.findings.append({"kind": "risk", "text": f"Harness đã khôi phục file bảo vệ bị agent sửa: {', '.join(restored)}"})
        o.findings += [json.loads(x) for x in self.findings_file.read_text().splitlines() if x.strip()]
        for d in (json.loads(x) for x in self.diffs_file.read_text().splitlines() if x.strip()):
            (o.accepted_diffs if d.pop("approved") else o.rejected_diffs).append(d)
        return o
