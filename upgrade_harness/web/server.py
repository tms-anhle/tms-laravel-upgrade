"""HTTP server của Web UI (thư viện chuẩn). Chỉ nghe 127.0.0.1.

Bảo vệ: kiểm tra Host (chặn DNS rebinding), request ghi phải có header X-TMS (trình duyệt không gửi được
header tuỳ ý sang origin khác nếu không qua preflight — server không trả lời CORS nên trang lạ không gọi được).
"""
from __future__ import annotations

import json
import mimetypes
import re
import subprocess
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .. import launcher, paths
from ..runstate import answer_approval, read_json
from . import fs, jobs, projects

STATIC = Path(__file__).resolve().parent / "static"
UI_API_VERSION = 5   # tăng khi thêm/đổi API — giao diện so với số này để nhắc khởi động lại server cũ
ROUTES: list[tuple[str, re.Pattern, callable]] = []


def route(method: str, pattern: str):
    def deco(fn):
        ROUTES.append((method, re.compile(f"^{pattern}$"), fn))
        return fn
    return deco


class HttpError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def _project_runs(name: str) -> list[dict]:
    return [r for r in launcher.list_runs(200) if r.get("project") == name]


def _run_dir(run_id: str) -> Path:
    if not re.match(r"^[\w.-]+$", run_id):
        raise HttpError(400, "run_id không hợp lệ")
    return launcher.find_run(run_id)


# ====================================================================== API

@route("GET", "/api/doctor")
def api_doctor(_q, _b):
    from ..mcp_server import t_doctor
    return {**t_doctor({}), "ui_api_version": UI_API_VERSION}


@route("GET", "/api/projects")
def api_projects(_q, _b):
    return {"projects": projects.list_projects(), "home": str(paths.home())}


@route("POST", "/api/detect")
def api_detect(_q, b):
    return projects.detect(Path(b.get("repo", "")))


@route("POST", "/api/projects")
def api_create(_q, b):
    return projects.create_project(b)


@route("GET", "/api/projects/(?P<name>[\\w-]+)")
def api_project(_q, _b, name):
    from ..plan_check import validate_plan
    p = projects.get_project(name)
    pp = projects.plan_path(name)
    plan = {"path": str(pp), "exists": pp.exists(), "text": pp.read_text() if pp.exists() else ""}
    if pp.exists():
        try:
            plan["validation"] = validate_plan(pp)
            import tomllib
            plan["hops"] = tomllib.loads(plan["text"]).get("hops", [])
        except Exception as e:  # noqa: BLE001
            plan["validation"] = {"ok": False, "errors": [str(e)], "warnings": []}
    if pp.exists():
        import hashlib
        plan["hash"] = hashlib.sha256(plan["text"].encode()).hexdigest()[:16]
        plan["approved"] = (p.get("plan_approved") or {}).get("hash") == plan["hash"]
        plan["approved_at"] = (p.get("plan_approved") or {}).get("at")
    runs = _project_runs(name)
    for r in runs:
        r["customer_reports"] = [lang for lang in ("vi", "ja") if (Path(r["run_dir"]) / f"customer-report-{lang}.md").exists()]
    return {"project": p, "plan": plan, "runs": runs, "jobs": jobs.list_jobs(name, 15),
            "plans_dir": str(paths.plans_dir()), "git": projects.git_info(p)}


@route("PATCH", "/api/projects/(?P<name>[\\w-]+)")
def api_patch(_q, b, name):
    p = projects.get_project(name)
    for k in ("start_ref", "target_laravel", "target_php", "smoke_login", "max_cost", "max_steps"):
        if k in b:
            p[k] = b[k]
    pp = projects.plan_path(name)
    if b.get("start_ref") and pp.exists():  # giữ plan khớp với hồ sơ dự án
        text = pp.read_text()
        new = re.sub(r'^(start_ref\s*=\s*)"[^"]*"', lambda m: f'{m.group(1)}"{b["start_ref"]}"', text, count=1, flags=re.M)
        if new != text:
            pp.with_suffix(".toml.bak").write_text(text)
            pp.write_text(new)
    for k, v in (b.get("decisions") or {}).items():
        p.setdefault("decisions", {})[k] = v
    if "bug_ack" in b:
        p.setdefault("safety_net", {}).setdefault("bug_ack", {}).update(b["bug_ack"])
    return projects.save_project(p)


@route("POST", "/api/projects/(?P<name>[\\w-]+)/plan/approve")
def api_plan_approve(_q, b, name):
    import hashlib
    p = projects.get_project(name)
    pp = projects.plan_path(name)
    if not pp.exists():
        raise HttpError(400, "Chưa có plan")
    h = hashlib.sha256(pp.read_text().encode()).hexdigest()[:16]
    if b.get("hash") and b["hash"] != h:
        raise HttpError(409, "Plan vừa thay đổi — tải lại trang rồi duyệt")
    p["plan_approved"] = {"hash": h, "at": time.strftime("%Y-%m-%d %H:%M")}
    return projects.save_project(p)


@route("POST", "/api/projects/(?P<name>[\\w-]+)/safety-net/skip")
def api_safety_skip(_q, b, name):
    """Bỏ qua (hoặc bật lại) test đối chiếu: ghi vào hồ sơ dự án + cờ characterization trong plan."""
    p = projects.get_project(name)
    sn = p.setdefault("safety_net", {})
    skip = bool(b.get("skip", True))
    if skip:
        sn["skipped"] = {"at": time.strftime("%Y-%m-%d %H:%M"), "reason": str(b.get("reason") or "")[:500]}
    else:
        sn.pop("skipped", None)
    projects.save_project(p)
    changed = projects.set_plan_characterization(name, not skip)
    if "plan_approved" in p and changed:   # plan đổi → phải duyệt lại
        p.pop("plan_approved", None)
        projects.save_project(p)
    return {"skipped": skip, "plan_changed": changed}


@route("POST", "/api/projects/(?P<name>[\\w-]+)/safety-net/commit")
def api_safety_commit(_q, b, name):
    p = projects.get_project(name)
    return projects.commit_safety_net(p, str(b.get("tag", "")).strip(), (b.get("new_branch") or "").strip() or None)


@route("POST", "/api/fs/list")
def api_fs_list(_q, b):
    return fs.list_dir(b.get("path", ""))


@route("POST", "/api/fs/suggest")
def api_fs_suggest(_q, b):
    return {"items": fs.suggest(b.get("q", ""))}


@route("POST", "/api/fs/scan")
def api_fs_scan(_q, _b):
    return {"items": fs.scan()}


@route("POST", "/api/fs/pick")
def api_fs_pick(_q, _b):
    return fs.native_pick()


@route("POST", "/api/open")
def api_open(_q, b):
    roots = [paths.home()]
    for pr in projects.list_projects():
        if pr.get("repo"):
            roots.append(Path(pr["repo"]).expanduser().resolve())
    return fs.open_path(b.get("path", ""), roots, b.get("app", "finder"))


@route("POST", "/api/projects/(?P<name>[\\w-]+)/redetect")
def api_redetect(_q, _b, name):
    p = projects.get_project(name)
    p["detect"] = projects.detect(Path(p["repo"]))
    return projects.save_project(p)


@route("POST", "/api/projects/(?P<name>[\\w-]+)/survey")
def api_survey(_q, _b, name):
    p = projects.get_project(name)

    def work(job):
        from ..survey import survey
        job.log(f"Khảo sát {p['repo']} → Laravel {p['target_laravel']} / PHP {p['target_php']} (tra Packagist theo tên package)")
        md, data = survey(Path(p["repo"]), int(p["target_laravel"]), str(p["target_php"]))
        cur = projects.get_project(name)
        cur["survey"] = {"markdown": md, "data": data, "at": time.strftime("%Y-%m-%d %H:%M")}
        projects.save_project(cur)
        paths.plans_dir().mkdir(parents=True, exist_ok=True)
        (paths.plans_dir() / f"{name}-00-survey.md").write_text(md)
        job.log(f"✓ {len(data['packages'])} package")
        return {"packages": len(data["packages"])}
    return jobs.start_job("survey", name, "Khảo sát", work)


@route("PUT", "/api/projects/(?P<name>[\\w-]+)/plan")
def api_save_plan(_q, b, name):
    import tomllib

    from ..plan_check import validate_plan
    text = b.get("text", "")
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise HttpError(400, f"TOML sai cú pháp: {e}") from e
    pp = projects.plan_path(name)
    pp.parent.mkdir(parents=True, exist_ok=True)
    if pp.exists():
        pp.with_suffix(".toml.bak").write_text(pp.read_text())
    pp.write_text(text)
    return {"saved": str(pp), "validation": validate_plan(pp)}


@route("POST", "/api/projects/(?P<name>[\\w-]+)/plan/draft")
def api_draft(_q, _b, name):
    p = projects.get_project(name)
    return jobs.start_job("plan", name, "Agent soạn plan", lambda job: projects.draft_plan_job(job, p))


@route("POST", "/api/projects/(?P<name>[\\w-]+)/safety-net/write")
def api_write_tests(_q, _b, name):
    p = projects.get_project(name)
    return jobs.start_job("tests", name, "Agent viết characterization test", lambda job: projects.write_tests_job(job, p))


@route("POST", "/api/projects/(?P<name>[\\w-]+)/safety-net/golden")
def api_golden(_q, b, name):
    p = projects.get_project(name)
    php = str(b.get("php") or (p.get("detect") or {}).get("php_floor") or "8.1")
    verify = bool(b.get("verify_only"))

    def work(job):
        from ..golden import record_golden
        job.log(f"{'So sánh' if verify else 'Ghi golden + so sánh'} trên {p['repo']} (PHP {php}) — có thể mất vài phút")
        res = record_golden(Path(p["repo"]), php, projects.CHAR_DIR, verify_only=verify)
        for ln in res.get("log", []):
            job.log("  " + ln)
        cur = projects.get_project(name)
        cur.setdefault("safety_net", {})["golden"] = {**res, "php": php, "at": time.strftime("%Y-%m-%d %H:%M")}
        projects.save_project(cur)
        return {"ok": res["ok"], "golden_count": res.get("golden_count"), "unstable_count": res.get("unstable_count")}
    return jobs.start_job("golden", name, "Ghi golden" if not verify else "Kiểm tra golden", work)


@route("POST", "/api/projects/(?P<name>[\\w-]+)/runs")
def api_start_run(_q, b, name):
    from ..plan_check import validate_plan
    p = projects.get_project(name)
    pp = projects.plan_path(name)
    v = validate_plan(pp)
    if not v["ok"]:
        raise HttpError(400, "Plan còn lỗi: " + "; ".join(v["errors"]))
    return launcher.start_run(str(pp), agent=b.get("agent") or "claude-code", from_ref=b.get("from_ref") or None,
                              only=b.get("only") or None, model=b.get("model") or None,
                              max_steps=int(b.get("max_steps") or p.get("max_steps") or 40),
                              max_cost=float(b.get("max_cost") or p.get("max_cost") or 5))


@route("GET", "/api/runs")
def api_runs(_q, _b):
    return {"runs": launcher.list_runs(50)}


@route("GET", "/api/runs/(?P<run>[\\w.-]+)")
def api_run(q, _b, run):
    from ..mcp_server import t_run_status
    _run_dir(run)
    wait = min(int((q.get("wait") or ["0"])[0]), 25)   # long-poll ngắn để giao diện cập nhật gần thời gian thực
    st = t_run_status({"run": run, "wait_seconds": wait, "log_lines": int((q.get("lines") or ["60"])[0])})
    rd = _run_dir(run)
    s = read_json(rd / "status.json") or {}
    st["options"] = s.get("options")
    st["selected_hops"] = s.get("selected_hops")
    st["start_ref"] = s.get("start_ref")
    st["started"] = s.get("started")
    st["finished"] = s.get("finished")
    st["approvals_all"] = [read_json(p) for p in sorted((rd / "approvals").glob("*.json"))] if (rd / "approvals").exists() else []
    from . import advise
    st["decisions"] = advise.decisions(rd)
    hop = st.get("current_hop") or ""
    st["advice"] = read_json(advise.advice_path(rd, hop)) if hop else None
    st["advise_job"] = next((j["id"] for j in jobs.list_jobs(s.get("project"), 30)
                             if j.get("kind") == "advise" and j.get("run") == run and j.get("hop") == hop and j.get("state") == "running"), None)
    return st


@route("GET", "/api/runs/(?P<run>[\\w.-]+)/agent")
def api_run_agent(q, _b, run):
    """Sự kiện gần nhất của agent sửa lỗi (từ trajectory stream-json)."""
    rd = _run_dir(run)
    hop = (q.get("hop") or [""])[0]
    files = sorted(rd.glob(f"trajectory-{hop or '*'}.jsonl"), key=lambda p: p.stat().st_mtime)
    if not files:
        return {"events": []}
    events = []
    for line in files[-1].read_text(errors="replace").splitlines()[-400:]:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "assistant":
            for b in ev.get("message", {}).get("content", []):
                if b.get("type") == "text" and b.get("text", "").strip():
                    events.append({"kind": "text", "text": b["text"].strip()[:600]})
                elif b.get("type") == "tool_use":
                    inp = b.get("input", {})
                    events.append({"kind": "tool", "name": b["name"],
                                   "text": str(inp.get("command") or inp.get("file_path") or inp.get("pattern") or "")[:300]})
        elif ev.get("type") == "result":
            events.append({"kind": "result", "text": f"{ev.get('subtype')} · ~${float(ev.get('total_cost_usd') or 0):.2f}"})
    return {"file": files[-1].name, "events": events[-80:]}


@route("POST", "/api/runs/(?P<run>[\\w.-]+)/approve")
def api_approve(_q, b, run):
    return answer_approval(_run_dir(run), str(b["approval_id"]), bool(b["approve"]), b.get("note", ""))


@route("POST", "/api/runs/(?P<run>[\\w.-]+)/resume")
def api_resume(_q, b, run):
    return launcher.resume_run(run, agent=b.get("agent") or None, max_cost=b.get("max_cost") or None)


@route("POST", "/api/runs/(?P<run>[\\w.-]+)/stop")
def api_stop(_q, _b, run):
    return launcher.stop_run(run)


@route("GET", "/api/runs/(?P<run>[\\w.-]+)/report")
def api_report(_q, _b, run):
    rd = _run_dir(run)
    out = {"run_id": run, "report_md": (rd / "report.md").read_text() if (rd / "report.md").exists() else None,
           "report_json": read_json(rd / "report.json"), "workspace": str(rd / "app"), "customer": {}}
    for lang in ("vi", "ja"):
        f = rd / f"customer-report-{lang}.md"
        if f.exists():
            out["customer"][lang] = {"path": str(f), "text": f.read_text()}
    ws = rd / "app"
    s = read_json(rd / "status.json") or {}
    if (ws / ".git").exists() and s.get("start_ref"):
        r = subprocess.run(["git", "-C", str(ws), "diff", "--shortstat", f"{s['start_ref']}..HEAD", "--", ".",
                            ":!composer.lock", ":!tests"], capture_output=True, text=True)
        out["shortstat"] = r.stdout.strip()
    return out


@route("POST", "/api/runs/(?P<run>[\\w.-]+)/decide")
def api_decide(_q, b, run):
    """Ghi quyết định của người dùng cho một chặng (bỏ qua bước kiểm tra / chỉ dẫn cho agent), rồi chạy tiếp."""
    from . import advise
    rd = _run_dir(run)
    hop = str(b.get("hop", ""))
    if not hop:
        raise HttpError(400, "Thiếu tên chặng")
    d = advise.save_decision(rd, hop, b.get("waive") if "waive" in b else None,
                             b.get("instruction") if "instruction" in b else None)
    out = {"decisions": d}
    if b.get("resume", True):
        out["resume"] = launcher.resume_run(run, agent=b.get("agent") or None, max_cost=b.get("max_cost") or None)
    return out


@route("POST", "/api/runs/(?P<run>[\\w.-]+)/advise")
def api_advise(_q, b, run):
    from . import advise
    rd = _run_dir(run)
    s = read_json(rd / "status.json") or {}
    hop = str(b.get("hop") or s.get("current_hop") or "")
    if not hop:
        raise HttpError(400, "Không xác định được chặng")
    j = jobs.start_job("advise", s.get("project") or "", f"Agent phân tích chặng {hop}", lambda job: advise.advise_job(job, rd, hop))
    jobs.Job(j["id"]).update(run=run, hop=hop)
    return {**j, "run": run, "hop": hop}


def _run_project(rd: Path) -> dict | None:
    s = read_json(rd / "status.json") or {}
    try:
        return projects.get_project(s.get("project") or "")
    except (FileNotFoundError, ValueError):
        return None


@route("GET", "/api/runs/(?P<run>[\\w.-]+)/deliver")
def api_deliver_info(q, _b, run):
    from . import deliver
    rd = _run_dir(run)
    d = deliver.info(rd, _run_project(rd))
    if d.get("ok"):
        branch = (d.get("delivered") or {}).get("branch") or d["suggest_branch"]
        d["commands"] = deliver.commands(d, branch, (q.get("base") or [d["base_default"]])[0])
    return d


@route("POST", "/api/runs/(?P<run>[\\w.-]+)/deliver")
def api_deliver(_q, b, run):
    from . import deliver
    rd = _run_dir(run)
    res = deliver.create_branch(rd, str(b.get("branch", "")).strip(), bool(b.get("reset_author")), bool(b.get("strip_coauthor")))
    proj = _run_project(rd)
    if proj:
        proj.setdefault("deliveries", {})[run] = {**res, "base": b.get("base")}
        projects.save_project(proj)
    d = deliver.info(rd, proj)
    res["commands"] = deliver.commands(d, res["branch"], str(b.get("base") or d.get("base_default") or "main"))
    return res


@route("POST", "/api/runs/(?P<run>[\\w.-]+)/customer-report")
def api_customer_report(_q, b, run):
    rd = _run_dir(run)
    lang = "ja" if b.get("lang") == "ja" else "vi"
    s = read_json(rd / "status.json") or {}
    proj = None
    try:
        proj = projects.get_project(s.get("project") or "")
    except (FileNotFoundError, ValueError):
        pass
    return jobs.start_job("report", s.get("project") or "", f"Agent soạn báo cáo ({lang})",
                          lambda job: projects.customer_report_job(job, rd, lang, proj))


@route("GET", "/api/jobs/(?P<job>[\\w-]+)")
def api_job(_q, _b, job):
    j = jobs.Job(job)
    if not j.status_path.exists():
        raise HttpError(404, "Không có job")
    return j.read(150)


@route("POST", "/api/jobs/(?P<job>[\\w-]+)/cancel")
def api_job_cancel(_q, _b, job):
    return {"cancelled": jobs.cancel_job(job)}


# ====================================================================== HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "tms-upgrade-ui"

    def log_message(self, fmt, *args):  # gọn log terminal: chỉ lỗi
        if args and str(args[1])[:1] in "45":
            super().log_message(fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, data) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False, default=str).encode(), "application/json; charset=utf-8")

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        return host in ("127.0.0.1", "localhost", "::1")

    def _handle(self, method: str) -> None:
        if not self._host_ok():
            return self._json(403, {"error": "Host không hợp lệ"})
        u = urlparse(self.path)
        if not u.path.startswith("/api/"):
            if method != "GET":
                return self._json(405, {"error": "method"})
            return self._static(u.path)
        if method != "GET" and self.headers.get("X-TMS") != "1":
            return self._json(403, {"error": "thiếu header X-TMS"})
        body = {}
        if method in ("POST", "PUT", "PATCH"):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 5_000_000:
                return self._json(413, {"error": "quá lớn"})
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                return self._json(400, {"error": "JSON không hợp lệ"})
        for m, rx, fn in ROUTES:
            if m == method and (mt := rx.match(u.path)):
                try:
                    return self._json(200, fn(parse_qs(u.query), body, **mt.groupdict()))
                except HttpError as e:
                    return self._json(e.code, {"error": str(e)})
                except FileNotFoundError as e:
                    return self._json(404, {"error": str(e)})
                except (ValueError, RuntimeError, FileExistsError, KeyError) as e:
                    return self._json(400, {"error": f"{e}"})
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json(500, {"error": f"{type(e).__name__}: {e}"})
        return self._json(404, {"error": "không có API này"})

    def _static(self, path: str) -> None:
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (STATIC / rel).resolve()
        if STATIC not in f.parents or not f.is_file():
            f = STATIC / "index.html"   # điều hướng phía client (#/...)
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, f.read_bytes(), ctype)

    def do_GET(self):  # noqa: N802
        self._handle("GET")

    def do_POST(self):  # noqa: N802
        self._handle("POST")

    def do_PUT(self):  # noqa: N802
        self._handle("PUT")

    def do_PATCH(self):  # noqa: N802
        self._handle("PATCH")


def serve(port: int = 7420, open_browser: bool = False) -> int:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    url = f"http://localhost:{port}/"
    print(f"TMS Upgrade Agent UI: {url}  (dữ liệu: {paths.home()})  — Ctrl+C để dừng", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nĐã dừng UI. Run đang chạy nền vẫn tiếp tục.", flush=True)
    return 0
