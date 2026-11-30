"""Trạng thái một lần chạy, đọc/ghi qua file trong thư mục run.

- status.json : tiến độ (pipeline ghi, MCP server / người đọc)
- approvals/  : đề xuất chờ người duyệt (tool propose-diff ghi, MCP server trả lời)
- run.log     : stdout của pipeline khi chạy nền
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

TERMINAL = {"done", "failed", "needs_human", "needs_agent", "stopped", "error"}


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str))
    os.replace(tmp, path)  # ghi nguyên tử: người đọc không bao giờ thấy file dở


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


class RunStatus:
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.path = run_dir / "status.json"
        self.d = read_json(self.path) or {}

    def update(self, **kw) -> None:
        self.d.update(kw)
        self.d["updated"] = datetime.now().isoformat(timespec="seconds")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        _write_json(self.path, self.d)

    def set_hop(self, name: str, **kw) -> None:
        hops = self.d.setdefault("hops", [])
        for h in hops:
            if h["name"] == name:
                h.update(kw)
                break
        else:
            hops.append({"name": name, **kw})
        self.update(current_hop=name)


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def effective_state(d: dict) -> str:
    """'running' trong file nhưng tiến trình đã chết → 'error' (bị kill, máy tắt...)."""
    st = d.get("state", "unknown")
    if st == "running" and not pid_alive(d.get("pid")):
        return "error"
    return st


# ---------------------------------------------------------------- duyệt khác biệt qua file

def approvals_dir(run_dir: Path) -> Path:
    d = run_dir / "approvals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def request_approval(run_dir: Path, item: dict, hop: str, timeout_s: int = 840, poll_s: float = 2.0) -> tuple[bool, str]:
    """Ghi yêu cầu, chờ người trả lời (qua MCP `run_approve`). Hết giờ = từ chối."""
    d = approvals_dir(run_dir)
    n = len(list(d.glob("*.json"))) + 1
    path = d / f"{n:03d}.json"
    _write_json(path, {"id": f"{n:03d}", "hop": hop, "status": "pending", "requested": datetime.now().isoformat(timespec="seconds"),
                       **item})
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        cur = read_json(path) or {}
        if cur.get("status") in ("approved", "rejected"):
            return cur["status"] == "approved", cur.get("note", "")
        time.sleep(poll_s)
    cur = read_json(path) or {}
    cur.update(status="expired")
    _write_json(path, cur)
    return False, f"không có người trả lời trong {timeout_s // 60} phút"


def pending_approvals(run_dir: Path) -> list[dict]:
    d = run_dir / "approvals"
    if not d.exists():
        return []
    return [a for a in (read_json(p) for p in sorted(d.glob("*.json"))) if a and a.get("status") == "pending"]


def answer_approval(run_dir: Path, approval_id: str, approve: bool, note: str = "") -> dict:
    path = run_dir / "approvals" / f"{approval_id}.json"
    cur = read_json(path)
    if not cur:
        raise ValueError(f"Không có yêu cầu duyệt {approval_id}")
    if cur.get("status") != "pending":
        raise ValueError(f"Yêu cầu {approval_id} đã ở trạng thái {cur.get('status')}")
    cur.update(status="approved" if approve else "rejected", note=note, answered=datetime.now().isoformat(timespec="seconds"))
    _write_json(path, cur)
    return cur
