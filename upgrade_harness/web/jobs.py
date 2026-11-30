"""Job nền của Web UI: khảo sát, ghi golden, việc cần agent (soạn plan, viết test, viết báo cáo).

Mỗi job chạy trong một thread của server, trạng thái ghi ra <home>/jobs/<id>/ để giao diện đọc lại.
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
from datetime import datetime
from pathlib import Path
from typing import Callable

from .. import paths
from ..runstate import _write_json, read_json

HARNESS_ROOT = Path(__file__).resolve().parent.parent.parent
_lock = threading.Lock()
_procs: dict[str, subprocess.Popen] = {}


def jobs_dir() -> Path:
    d = paths.home() / "jobs"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Job:
    def __init__(self, job_id: str):
        self.id = job_id
        self.dir = jobs_dir() / job_id
        self.status_path = self.dir / "status.json"
        self.log_path = self.dir / "log.txt"

    def update(self, **kw) -> None:
        with _lock:
            d = read_json(self.status_path) or {}
            d.update(kw, updated=datetime.now().isoformat(timespec="seconds"))
            _write_json(self.status_path, d)

    def log(self, line: str) -> None:
        with _lock, open(self.log_path, "a") as f:
            f.write(line.rstrip("\n") + "\n")

    def read(self, tail: int = 80) -> dict:
        d = read_json(self.status_path) or {}
        try:
            lines = self.log_path.read_text(errors="replace").splitlines()
        except OSError:
            lines = []
        return {**d, "log": "\n".join(lines[-tail:])}


def start_job(kind: str, project: str, title: str, fn: Callable[[Job], dict | None]) -> dict:
    job_id = f"{datetime.now():%Y%m%d-%H%M%S}-{kind}-{os.urandom(2).hex()}"
    job = Job(job_id)
    job.dir.mkdir(parents=True)
    job.update(id=job_id, kind=kind, project=project, title=title, state="running",
               started=datetime.now().isoformat(timespec="seconds"))

    def runner():
        try:
            result = fn(job)
            job.update(state="done", result=result, finished=datetime.now().isoformat(timespec="seconds"))
        except Exception as e:  # noqa: BLE001 - báo lỗi lên giao diện
            job.log(traceback.format_exc())
            job.update(state="error", error=f"{type(e).__name__}: {e}", finished=datetime.now().isoformat(timespec="seconds"))
        finally:
            _procs.pop(job_id, None)

    threading.Thread(target=runner, daemon=True, name=f"job-{job_id}").start()
    return job.read()


def list_jobs(project: str | None = None, limit: int = 30) -> list[dict]:
    out = []
    for d in sorted(jobs_dir().iterdir(), reverse=True):
        s = read_json(d / "status.json")
        if s and (not project or s.get("project") == project):
            if s.get("state") == "running" and d.name not in _procs and not any(
                    t.name == f"job-{d.name}" for t in threading.enumerate()):
                s["state"] = "error"          # server khởi động lại khi job đang chạy
                s["error"] = s.get("error") or "Job bị gián đoạn (server đã khởi động lại)"
            out.append(s)
        if len(out) >= limit:
            break
    return out


def cancel_job(job_id: str) -> bool:
    p = _procs.get(job_id)
    if p and p.poll() is None:
        p.terminate()
        return True
    return False


# ====================================================================== agent (claude -p)

def run_claude(job: Job, prompt: str, cwd: Path, allowed_tools: list[str], *, scope_dir: Path | None = None,
               max_budget_usd: float = 3.0, timeout_s: int = 3600) -> dict:
    """Chạy Claude Code headless bằng tài khoản đang đăng nhập. scope_dir: chỉ được ghi trong thư mục này."""
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("Không tìm thấy lệnh `claude` trong PATH")
    py = sys.executable
    # Không cho gọi subagent (Agent/Task): subagent nằm ngoài giới hạn tool của job và tốn hạn mức
    settings: dict = {"permissions": {"allow": allowed_tools, "deny": ["WebFetch", "WebSearch", "Agent", "Task", "Bash"]}}
    if scope_dir is not None:
        settings["hooks"] = {"PreToolUse": [{"matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit", "hooks": [{
            "type": "command",
            "command": f"PYTHONPATH='{HARNESS_ROOT}' '{py}' -m upgrade_harness scope-hook '{scope_dir}'"}]}]}
    settings_file = job.dir / "settings.json"
    settings_file.write_text(json.dumps(settings, indent=1))
    cmd = [claude, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "dontAsk",
           "--settings", str(settings_file), "--setting-sources", "project", "--strict-mcp-config",
           "--no-session-persistence", "--max-budget-usd", str(max_budget_usd)]
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ANTHROPIC_API_KEY")}
    job.log(f"$ claude -p (cwd={cwd})")
    t0, turns, result = time.time(), 0, None
    with open(job.dir / "trajectory.jsonl", "w") as traj:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        _procs[job.id] = proc
        proc.stdin.write(prompt)
        proc.stdin.close()
        for line in proc.stdout:
            traj.write(line)
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "assistant":
                turns += 1
                for b in ev.get("message", {}).get("content", []):
                    if b.get("type") == "text" and b.get("text", "").strip():
                        job.log("🤖 " + b["text"].strip().splitlines()[0][:300])
                    elif b.get("type") == "tool_use":
                        inp = b.get("input", {})
                        brief = inp.get("file_path") or inp.get("command") or inp.get("pattern") or ""
                        job.log(f"🔧 {b['name']} {str(brief)[:200]}")
                job.update(turns=turns)
            elif ev.get("type") == "result":
                result = ev
            if time.time() - t0 > timeout_s:
                proc.terminate()
                job.log(f"⛔ quá thời gian {timeout_s}s")
                break
        proc.wait(timeout=60)
        err = proc.stderr.read() if proc.stderr else ""
    if not result:
        raise RuntimeError(f"Claude Code thoát mã {proc.returncode} không có kết quả. {err[-1500:]}")
    cost = float(result.get("total_cost_usd") or 0.0)
    job.update(cost_usd=round(cost, 3), turns=turns)
    if result.get("subtype") != "success" or result.get("is_error"):
        raise RuntimeError(f"Claude Code dừng: {result.get('subtype')} {str(result.get('result') or '')[:800]}")
    job.log(f"✓ xong: {turns} lượt, ~${cost:.2f} quy đổi, {time.time() - t0:.0f}s")
    return {"text": result.get("result") or "", "cost_usd": round(cost, 3), "turns": turns}


def scope_hook_main(scope_dir: str) -> int:
    """Hook PreToolUse cho job agent: chỉ cho ghi trong scope_dir (trừ __golden__), không cho chạy shell."""
    ev = json.load(sys.stdin)
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input") or {}
    if tool == "Bash":
        print("BỊ CHẶN: job này không được chạy lệnh shell. Harness sẽ tự chạy test.", file=sys.stderr)
        return 2
    path = Path(inp.get("file_path") or inp.get("notebook_path") or "").expanduser()
    if not path.is_absolute():
        path = Path(ev.get("cwd") or os.getcwd()) / path
    path = path.resolve()
    scope = Path(scope_dir).resolve()
    if path != scope and scope not in path.parents:
        print(f"BỊ CHẶN: chỉ được ghi trong {scope}", file=sys.stderr)
        return 2
    if "__golden__" in path.parts:
        print("BỊ CHẶN: golden chỉ được ghi bởi harness (chạy test trên bản gốc)", file=sys.stderr)
        return 2
    return 0
