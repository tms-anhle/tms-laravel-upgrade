"""Chạy pipeline ở tiến trình nền (cho MCP server / plugin): start, resume, stop, tìm run."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import paths
from .pipeline import Plan
from .runstate import RunStatus, effective_state, read_json

HARNESS_ROOT = Path(__file__).resolve().parent.parent


def find_run(run: str | None) -> Path:
    """Run theo id (tên thư mục) hoặc đường dẫn; None = run mới nhất."""
    if run:
        p = Path(run).expanduser()
        if p.is_dir() and (p / "status.json").exists():
            return p.resolve()
        p = paths.runs_dir() / run
        if p.is_dir():
            return p
        raise FileNotFoundError(f"Không tìm thấy run '{run}' trong {paths.runs_dir()}")
    runs = list_runs(limit=1)
    if not runs:
        raise FileNotFoundError("Chưa có run nào")
    return Path(runs[0]["run_dir"])


def list_runs(limit: int = 20) -> list[dict]:
    d = paths.runs_dir()
    if not d.exists():
        return []
    out = []
    for r in sorted((p for p in d.iterdir() if (p / "status.json").exists()),
                    key=lambda p: (p / "status.json").stat().st_mtime, reverse=True)[:limit]:
        s = read_json(r / "status.json") or {}
        out.append({"run_id": r.name, "run_dir": str(r), "project": s.get("project"), "state": effective_state(s),
                    "current_hop": s.get("current_hop"), "updated": s.get("updated")})
    return out


def _spawn(run_dir: Path, args: list[str]) -> int:
    run_dir.mkdir(parents=True, exist_ok=True)
    log = open(run_dir / "run.log", "a")  # noqa: SIM115 - tiến trình con giữ file
    log.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} {' '.join(args)}\n")
    log.flush()
    env = {**os.environ, "HARNESS_APPROVAL": "file", "PYTHONUNBUFFERED": "1",
           "PYTHONPATH": os.pathsep.join(filter(None, [str(HARNESS_ROOT), os.environ.get("PYTHONPATH")]))}
    proc = subprocess.Popen([sys.executable, "-m", "upgrade_harness", *args], stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=env, start_new_session=True, cwd=str(run_dir))
    RunStatus(run_dir).update(pid=proc.pid, state="running", log=str(run_dir / "run.log"))
    return proc.pid


def _agent_args(agent: str, model: str | None, config_dir: str | None, max_steps: int | None,
                max_cost: float | None, effort: str | None) -> list[str]:
    a = ["--agent", agent]
    if model:
        a += ["--model", model]
    if config_dir:
        a += ["--claude-config-dir", config_dir]
    if max_steps:
        a += ["--max-steps", str(max_steps)]
    if max_cost:
        a += ["--max-cost", str(max_cost)]
    if effort:
        a += ["--effort", effort]
    return a


def start_run(plan_path: str, agent: str = "claude-code", from_ref: str | None = None, only: list[str] | None = None,
              model: str | None = None, config_dir: str | None = None, max_steps: int | None = None,
              max_cost: float | None = None, effort: str | None = None) -> dict:
    plan = Plan.load(Path(plan_path))
    run_dir = paths.runs_dir() / f"{plan.name}-{datetime.now():%Y%m%d-%H%M%S}"
    if run_dir.exists():
        raise FileExistsError(f"{run_dir} đã tồn tại — thử lại sau 1 giây")
    RunStatus(run_dir).update(run_id=run_dir.name, plan=str(plan.path), project=plan.name, state="starting",
                              started=datetime.now().isoformat(timespec="seconds"),
                              options={"agent": agent, "from_ref": from_ref, "only": only, "model": model,
                                       "max_steps": max_steps, "max_cost": max_cost, "config_dir": config_dir})
    args = ["run", str(plan.path), "--run-dir", str(run_dir), *_agent_args(agent, model, config_dir, max_steps, max_cost, effort)]
    if from_ref:
        args += ["--from-ref", from_ref]
    if only:
        args += ["--only", ",".join(only)]
    pid = _spawn(run_dir, args)
    return {"run_id": run_dir.name, "run_dir": str(run_dir), "pid": pid, "log": str(run_dir / "run.log")}


def resume_run(run: str | None, agent: str | None = None, max_cost: float | None = None) -> dict:
    run_dir = find_run(run)
    s = read_json(run_dir / "status.json") or {}
    state = effective_state(s)
    if state in ("running", "starting"):
        raise RuntimeError(f"Run {run_dir.name} đang chạy (pid {s.get('pid')})")
    if state == "done":
        raise RuntimeError(f"Run {run_dir.name} đã xong, không có gì để chạy tiếp")
    if not (run_dir / "app/.git").exists():
        raise RuntimeError(f"Run {run_dir.name} chưa có workspace (lỗi lúc setup) — hãy chạy run mới")
    o = s.get("options", {})
    args = ["run", s["plan"], "--run-dir", str(run_dir), "--resume",
            *_agent_args(agent or o.get("agent") or "claude-code", o.get("model"), o.get("config_dir"),
                         o.get("max_steps"), max_cost or o.get("max_cost"), None)]
    if o.get("only"):
        args += ["--only", ",".join(o["only"])]
    if o.get("from_ref"):  # giữ đúng mốc bắt đầu (báo cáo + git diff dựa vào start_ref)
        args += ["--from-ref", o["from_ref"]]
    RunStatus(run_dir).update(state="starting", resumed_at=datetime.now().isoformat(timespec="seconds"), message="")
    pid = _spawn(run_dir, args)
    return {"run_id": run_dir.name, "run_dir": str(run_dir), "pid": pid}


def stop_run(run: str | None) -> dict:
    run_dir = find_run(run)
    s = read_json(run_dir / "status.json") or {}
    pid = s.get("pid")
    if effective_state(s) not in ("running", "starting") or not pid:
        return {"run_id": run_dir.name, "stopped": False, "message": "Run không chạy"}
    try:
        os.killpg(pid, signal.SIGTERM)  # cả nhóm: pipeline + claude -p + docker compose run
    except ProcessLookupError:
        pass
    return {"run_id": run_dir.name, "stopped": True, "message": f"Đã gửi SIGTERM tới nhóm tiến trình {pid}"}
