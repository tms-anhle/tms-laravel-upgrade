"""Dự án trong Web UI: <home>/projects/<tên>.json + plan <home>/plans/<tên>.toml (chung với plugin)."""
from __future__ import annotations

import json
import re
import subprocess
import tomllib
from datetime import datetime
from pathlib import Path

from .. import launcher, paths
from ..runstate import _write_json, read_json
from .jobs import HARNESS_ROOT, Job, run_claude

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
PLUGIN = HARNESS_ROOT / "plugin"
CHAR_DIR = "tests/Feature/Characterization"


def projects_dir() -> Path:
    d = paths.home() / "projects"
    d.mkdir(parents=True, exist_ok=True)
    return d


def plan_path(name: str) -> Path:
    return paths.plans_dir() / f"{name}.toml"


def _plan_source(p: Path) -> str | None:
    try:
        return str(Path(tomllib.loads(p.read_text())["project"]["source"]).expanduser())
    except (OSError, tomllib.TOMLDecodeError, KeyError):
        return None


def list_projects() -> list[dict]:
    seen, out = set(), []
    for f in sorted(projects_dir().glob("*.json")):
        d = read_json(f)
        if d:
            seen.add(d["name"])
            out.append(d)
    # plan tạo từ plugin (chưa có hồ sơ dự án) → hiện luôn, hồ sơ tạo khi mở lần đầu
    if paths.plans_dir().exists():
        for p in sorted(paths.plans_dir().glob("*.toml")):
            if p.stem not in seen:
                out.append({"name": p.stem, "repo": _plan_source(p), "from_plan": True})
    runs = launcher.list_runs(200)
    for d in out:
        mine = [r for r in runs if r.get("project") == d["name"]]
        d["last_run"] = mine[0] if mine else None
        d["has_plan"] = plan_path(d["name"]).exists()
    return out


def get_project(name: str) -> dict:
    f = projects_dir() / f"{name}.json"
    d = read_json(f)
    if d:
        return d
    p = plan_path(name)
    if p.exists():  # nhận plan có sẵn (tạo từ plugin)
        try:
            pr = tomllib.loads(p.read_text())["project"]
        except (tomllib.TOMLDecodeError, KeyError) as e:
            raise ValueError(f"Plan {p} lỗi: {e}") from e
        d = {"name": name, "repo": _plan_source(p) or "", "start_ref": pr.get("start_ref", ""),
             "target_laravel": 13, "target_php": "8.5", "created": datetime.now().isoformat(timespec="seconds"),
             "imported_from_plan": True}
        save_project(d)
        return d
    raise FileNotFoundError(f"Không có dự án '{name}'")


def save_project(d: dict) -> dict:
    d["updated"] = datetime.now().isoformat(timespec="seconds")
    _write_json(projects_dir() / f"{d['name']}.json", d)
    return d


def create_project(body: dict) -> dict:
    name = str(body.get("name", "")).strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("Tên dự án: chữ thường, số, '-', '_' (tối đa 41 ký tự)")
    if (projects_dir() / f"{name}.json").exists() or plan_path(name).exists():
        raise ValueError(f"Dự án '{name}' đã tồn tại")
    repo = Path(str(body.get("repo", ""))).expanduser().resolve()
    det = detect(repo)
    d = {"name": name, "repo": str(repo), "start_ref": body.get("start_ref") or det["head"],
         "target_laravel": int(body.get("target_laravel") or 13), "target_php": str(body.get("target_php") or "8.5"),
         "smoke_login": body.get("smoke_login") or {}, "max_cost": float(body.get("max_cost") or 5),
         "max_steps": int(body.get("max_steps") or 40), "created": datetime.now().isoformat(timespec="seconds"),
         "detect": det, "decisions": {}}
    return save_project(d)


def _git(repo: Path, *a: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def detect(repo: Path) -> dict:
    """Nhận diện nhanh, không gọi mạng."""
    repo = Path(repo).expanduser().resolve()
    if not repo.is_dir():
        raise ValueError(f"Không thấy thư mục {repo}")
    if not _git(repo, "rev-parse", "--git-dir"):
        raise ValueError(f"{repo} không phải repo git")
    checks = []
    lock_p, comp_p = repo / "composer.lock", repo / "composer.json"
    laravel = php_floor = php_declared = None
    if lock_p.exists() and comp_p.exists():
        lock = json.loads(lock_p.read_text())
        pk = {p["name"]: p for p in lock.get("packages", []) + lock.get("packages-dev", [])}
        laravel = pk.get("laravel/framework", {}).get("version")
        floors = []
        for p in pk.values():
            m = re.search(r">=\s*(\d+)\.(\d+)", p.get("require", {}).get("php", ""))
            if m:
                floors.append((int(m.group(1)), int(m.group(2))))
        if floors:
            php_floor = "%d.%d" % max(floors)
        php_declared = json.loads(comp_p.read_text()).get("require", {}).get("php")
        checks.append({"ok": True, "text": "Có composer.lock"})
    else:
        checks.append({"ok": False, "text": "Thiếu composer.json / composer.lock"})
    if not laravel:
        checks.append({"ok": False, "text": "Không thấy laravel/framework trong lock"})
    dirty = bool(_git(repo, "status", "--porcelain"))
    checks.append({"ok": not dirty, "warn": dirty, "text": "Repo sạch" if not dirty else "Repo có thay đổi chưa commit"})
    chars = sorted(str(p.relative_to(repo)) for p in repo.glob("tests/**/Characterization") if p.is_dir())
    checks.append({"ok": bool(chars), "warn": not chars,
                   "text": "Đã có characterization test" if chars else "Chưa có characterization test — làm ở bước Lưới an toàn"})
    env_ex = (repo / ".env.example").read_text(errors="replace") if (repo / ".env.example").exists() else ""
    db = (re.search(r"^DB_CONNECTION=(\S+)", env_ex, re.M) or [None, None])[1]
    refs = _git(repo, "for-each-ref", "--sort=-creatordate", "--format=%(refname:short)", "refs/tags", "refs/heads")
    return {"repo": str(repo), "laravel": laravel, "php_floor": php_floor, "php_declared": php_declared,
            "db_driver": db, "characterization_dirs": chars, "refs": refs.splitlines()[:40],
            "head": _git(repo, "rev-parse", "--abbrev-ref", "HEAD") or "HEAD", "dirty": dirty, "checks": checks}


# ====================================================================== việc cần agent

def _read(p: Path) -> str:
    try:
        return p.read_text()
    except OSError:
        return ""


def _need_plugin() -> None:
    """Prompt của agent nằm trong thư mục plugin/ của repo — chỉ có khi cài editable từ bản clone."""
    if not (PLUGIN / "skills/laravel-upgrade/SKILL.md").exists():
        raise RuntimeError(f"Không thấy {PLUGIN}. Cài tms-upgrade từ bản clone ở chế độ editable: "
                           "uv tool install --editable <thư-mục-repo> (hoặc chạy ./install.sh trong repo).")


def _strip_frontmatter(s: str) -> str:
    return re.sub(r"\A---\n.*?\n---\n", "", s, flags=re.S)


def extract_block(text: str, lang: str) -> str | None:
    blocks = re.findall(rf"```{lang}\s*\n(.*?)```", text, re.S)
    return max(blocks, key=len) if blocks else None


def _validation_note(target: Path) -> str:
    if not target.exists():
        return ""
    from ..plan_check import validate_plan
    v = validate_plan(target)
    if not v["errors"] and not v["warnings"]:
        return ""
    return "# Plan hiện có đang bị kiểm tra báo — sửa hết lỗi, xử lý cảnh báo nếu hợp lý:\n" + json.dumps(
        {"errors": v["errors"], "warnings": v["warnings"]}, ensure_ascii=False, indent=1)


def draft_plan_job(job: Job, proj: dict) -> dict:
    from ..plan_check import validate_plan
    _need_plugin()
    survey = proj.get("survey") or {}
    target = plan_path(proj["name"])
    existing = _read(target)
    prompt = f"""Bạn soạn plan nâng cấp cho harness tms-upgrade. KHÔNG sửa file nào — chỉ đọc repo để hiểu (routes, seeder, config).
Trả lời cuối cùng PHẢI chứa đúng MỘT khối ```toml chứa TOÀN BỘ plan (không lược bớt), sau đó 3–6 gạch đầu dòng giải thích lộ trình.

# Hướng dẫn nghiệp vụ
{_strip_frontmatter(_read(PLUGIN / 'skills/laravel-upgrade/SKILL.md'))}

# Mẫu plan có chú thích
```toml
{_read(PLUGIN / 'skills/laravel-upgrade/references/plan-template.toml')}
```

# Dự án
- name = "{proj['name']}"
- source = "{proj['repo']}" (dùng đúng đường dẫn tuyệt đối này)
- start_ref = "{proj.get('start_ref') or 'safety-net'}"
- Đích: Laravel {proj.get('target_laravel')} / PHP {proj.get('target_php')}
- Tài khoản smoke test: {json.dumps(proj.get('smoke_login') or 'tìm trong database/seeders', ensure_ascii=False)}
- Quyết định của người dùng: {json.dumps(proj.get('decisions') or {}, ensure_ascii=False)}
- Không ghi compose_file / tools_dir (dùng môi trường đóng gói kèm).
{"- NGƯỜI DÙNG ĐÃ BỎ QUA TEST ĐỐI CHIẾU: ghi `characterization = false` trong [project], KHÔNG đưa gate characterization vào hop nào; hop baseline chỉ có gate boot." if (proj.get("safety_net") or {}).get("skipped") else ""}

# Kết quả khảo sát
{survey.get('markdown') or '(chưa khảo sát — tự đọc composer.json/lock)'}

{_validation_note(target)}
{('# Plan hiện có (cải thiện, giữ phần người dùng đã chỉnh)' + chr(10) + '```toml' + chr(10) + existing + chr(10) + '```') if existing else ''}
"""
    last_err = None
    for attempt in range(2):
        if last_err:
            prompt += f"\n\n# Lần trước plan bị lỗi khi kiểm tra — sửa hết:\n{json.dumps(last_err, ensure_ascii=False, indent=1)}\n"
        res = run_claude(job, prompt, Path(proj["repo"]), ["Read", "Grep", "Glob"], max_budget_usd=2.0)
        toml_text = extract_block(res["text"], "toml")
        if not toml_text:
            raise RuntimeError("Agent không trả về khối ```toml")
        try:
            tomllib.loads(toml_text)
        except tomllib.TOMLDecodeError as e:
            last_err = {"errors": [f"TOML sai cú pháp: {e}"]}
            job.log(f"✗ TOML sai cú pháp, thử lại: {e}")
            continue
        paths.plans_dir().mkdir(parents=True, exist_ok=True)
        if existing and attempt == 0:
            (target.with_suffix(".toml.bak")).write_text(existing)
        target.write_text(toml_text)
        v = validate_plan(target)
        hard = [e for e in v["errors"] if "không có ở ref" not in e]  # lưới an toàn chưa làm: chấp nhận
        job.log(f"validate: {len(v['errors'])} lỗi, {len(v['warnings'])} cảnh báo")
        if (proj.get("safety_net") or {}).get("skipped"):
            set_plan_characterization(proj["name"], False)   # bảo đảm cờ đúng dù agent quên
            v = validate_plan(target)
            hard = [e for e in v["errors"] if "không có ở ref" not in e]
        if not hard:
            explain = res["text"].split("```", 2)[-1].strip()
            return {"plan": str(target), "validation": v, "explain": explain}
        last_err = v
    return {"plan": str(target), "validation": last_err, "explain": "Plan còn lỗi sau 2 lần — sửa tay trong ô soạn thảo."}


def _unstable_note(proj: dict) -> str:
    g = (proj.get("safety_net") or {}).get("golden") or {}
    if g.get("unstable"):
        diffs = "\n\n".join(f"### {u['name']}\n{u['diff']}" for u in g["unstable"][:8])
        return ("# Lần chụp kết quả mẫu trước có snapshot KHÔNG ỔN ĐỊNH (chạy 2 lần ra khác nhau) — ưu tiên sửa:\n"
                "chuẩn hoá phần thay đổi trong normalize() hoặc dùng dữ liệu/thời gian cố định (Carbon::setTestNow TRƯỚC parent::setUp()).\n"
                + diffs)
    if g.get("stage"):
        return f"# Lần chạy test trước lỗi ở bước {g['stage']} — sửa test cho chạy được:\n{(g.get('output') or '')[:4000]}"
    return ""


def write_tests_job(job: Job, proj: dict) -> dict:
    _need_plugin()
    repo = Path(proj["repo"])
    scope = repo / CHAR_DIR
    scope.mkdir(parents=True, exist_ok=True)
    prompt = f"""{_strip_frontmatter(_read(PLUGIN / 'agents/characterization-writer.md'))}

# Thông tin
- Repo: {repo} (thư mục hiện tại). Chỉ được ghi trong {scope}. Không chạy lệnh shell — harness sẽ tự chạy test.
- Tài khoản seeder/đăng nhập: {json.dumps(proj.get('smoke_login') or 'tìm trong database/seeders', ensure_ascii=False)}
- Nếu {CHAR_DIR}/CharacterizationTestCase.php đã có: đọc và bổ sung, không viết lại từ đầu.

# Base class mẫu (chép vào {CHAR_DIR}/CharacterizationTestCase.php rồi hoàn thiện các TODO)
```php
{_read(PLUGIN / 'skills/laravel-upgrade/references/CharacterizationTestCase.php')}
```

{_unstable_note(proj)}
Cuối cùng trả lời theo mục "Trả về". Phần bug nghi ngờ viết thành khối ```json dạng [{{"id":"B1","where":"...","what":"..."}}].
"""
    res = run_claude(job, prompt, repo, ["Read", "Grep", "Glob", "Write", "Edit", "MultiEdit"], scope_dir=scope,
                     max_budget_usd=float(proj.get("max_cost") or 5))
    bugs = []
    raw = extract_block(res["text"], "json")
    if raw:
        try:
            bugs = [b for b in json.loads(raw) if isinstance(b, dict)]
        except json.JSONDecodeError:
            pass
    proj = get_project(proj["name"])
    sn = proj.setdefault("safety_net", {})
    sn.update(bugs=bugs, writer_summary=res["text"][:6000], written=datetime.now().isoformat(timespec="seconds"))
    if sn.get("golden"):  # test vừa đổi → kết quả mẫu chụp trước đó không còn đại diện cho bộ test hiện tại
        sn["golden"].update(ok=False, stale=True)
    sn.setdefault("bug_ack", {})
    save_project(proj)
    return {"bugs": bugs, "summary": res["text"][:6000], "cost_usd": res["cost_usd"]}


def customer_report_job(job: Job, run_dir: Path, lang: str, proj: dict | None) -> dict:
    status = read_json(run_dir / "status.json") or {}
    rep_json = read_json(run_dir / "report.json") or {}
    ws = run_dir / "app"
    start = status.get("start_ref") or ""
    diffstat = _git(ws, "diff", "--stat", f"{start}..HEAD", "--", ".", ":!composer.lock", ":!tests") if start else ""
    tags = _git(ws, "tag", "--list", "hop-*")
    bugs = ((proj or {}).get("safety_net") or {}).get("bugs") or []
    lang_note = "tiếng Nhật trang trọng (です・ます), tiêu đề テスト結果報告書" if lang == "ja" else "tiếng Việt, tiêu đề Báo cáo kết quả nâng cấp"
    prompt = f"""Soạn báo cáo kết quả nâng cấp gửi khách bằng {lang_note}. Thư mục hiện tại là workspace sau nâng cấp — có thể đọc code/diff để hiểu thay đổi, KHÔNG sửa file.
Không bịa số liệu; thiếu thì ghi [cần bổ sung]. Trả lời cuối cùng: TOÀN BỘ báo cáo Markdown đặt giữa hai dòng <<<REPORT và REPORT>>> (báo cáo được phép chứa khối code).

Mục lục bắt buộc: 1) Tóm tắt (trước → sau, kết quả characterization, thời gian agent) 2) Lộ trình thực tế từng hop
3) Thay đổi code (nguồn: Rector / agent / người; file chính + lý do) 4) Kiểm chứng (7 gate và ý nghĩa)
5) Khác biệt đã chấp nhận (người duyệt) 6) Ảnh hưởng khi triển khai 7) Bug có sẵn giữ nguyên 8) Rủi ro còn lại, so sánh giờ công (để trống phần thủ công).

# report.md kỹ thuật
{_read(run_dir / 'report.md')}

# report.json (findings, accepted/rejected diffs)
{json.dumps({k: rep_json.get(k) for k in ('findings', 'accepted_diffs', 'rejected_diffs')}, ensure_ascii=False, indent=1)}

# git diff --stat {start}..HEAD (bỏ composer.lock, tests)
{diffstat or '(không có)'}

# Tag hop
{tags}

# Bug có sẵn đã được người dùng xác nhận giữ nguyên
{json.dumps(bugs, ensure_ascii=False, indent=1)}
"""
    res = run_claude(job, prompt, ws, ["Read", "Grep", "Glob"], max_budget_usd=2.0)
    m = re.search(r"<<<REPORT\s*\n(.*?)\n\s*REPORT>>>", res["text"], re.S)
    md = m.group(1) if m else res["text"]
    out = run_dir / f"customer-report-{lang}.md"
    out.write_text(md)
    return {"path": str(out), "cost_usd": res["cost_usd"]}


# ====================================================================== git của repo gốc (bước test đối chiếu)

def set_plan_characterization(name: str, enabled: bool) -> bool:
    """Đặt [project] characterization trong plan (nếu plan đã có). Trả về True nếu file thay đổi."""
    pp = plan_path(name)
    if not pp.exists():
        return False
    text = pp.read_text()
    line = f"characterization = {'true' if enabled else 'false'}   # false = bỏ qua test đối chiếu (đặt từ Web UI)"
    if re.search(r"^characterization\s*=.*$", text, re.M):
        new = re.sub(r"^characterization\s*=.*$", line, text, count=1, flags=re.M)
    else:
        new = re.sub(r"^(start_ref\s*=.*)$", lambda m: m.group(1) + "\n" + line, text, count=1, flags=re.M)
    if new != text:
        pp.with_suffix(".toml.bak").write_text(text)
        pp.write_text(new)
        return True
    return False


def git_info(proj: dict) -> dict:
    """Trạng thái git phục vụ hướng dẫn: thư mục test đã commit chưa, điểm bắt đầu có chứa bộ test không."""
    repo = Path(proj.get("repo") or "")
    if not (repo / ".git").exists():
        return {"ok": False}
    dirty = [ln[3:] for ln in _git(repo, "status", "--porcelain", "--untracked-files=all", "--", CHAR_DIR).splitlines() if ln.strip()]
    other_dirty = [ln[3:] for ln in _git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
                   if ln.strip() and not ln[3:].startswith(CHAR_DIR)]
    start = proj.get("start_ref") or ""
    start_exists = bool(start) and bool(_git(repo, "rev-parse", "--verify", "-q", f"{start}^{{commit}}"))
    start_has_tests = start_exists and subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{start}:{CHAR_DIR}/__golden__"], capture_output=True).returncode == 0
    head_has_tests = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"HEAD:{CHAR_DIR}/__golden__"],
                                    capture_output=True).returncode == 0
    head_sha = _git(repo, "rev-parse", "HEAD")
    head_is_start = start_exists and _git(repo, "rev-parse", f"{start}^{{commit}}") == head_sha
    return {
        "ok": True, "branch": _git(repo, "rev-parse", "--abbrev-ref", "HEAD"), "head_is_start": head_is_start,
        "head": _git(repo, "rev-parse", "--short", "HEAD"),
        "char_dirty": dirty[:200], "char_dirty_count": len(dirty), "other_dirty_count": len(other_dirty),
        "start_ref": start, "start_exists": start_exists, "start_has_tests": start_has_tests,
        "head_has_tests": head_has_tests, "tags": _git(repo, "tag", "--sort=-creatordate").splitlines()[:30],
        "tests_exist": (repo / CHAR_DIR).is_dir() and any((repo / CHAR_DIR).glob("*Test.php")),
    }


def commit_safety_net(proj: dict, tag: str, new_branch: str | None = None) -> dict:
    """Commit CHỈ thư mục test đối chiếu + tạo tag làm điểm bắt đầu. Không đụng thay đổi khác của người dùng."""
    repo = Path(proj["repo"])
    if not re.match(r"^[A-Za-z0-9._/-]{1,80}$", tag or "") or tag.startswith(("-", "/")):
        raise ValueError("Tên tag không hợp lệ (chữ, số, . _ - /)")
    if _git(repo, "rev-parse", "--verify", "-q", f"refs/tags/{tag}"):
        raise ValueError(f"Tag '{tag}' đã tồn tại — đặt tên khác")
    steps = []

    def git(*a: str) -> str:
        r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
        steps.append(f"$ git {' '.join(a)}" + (f"\n{(r.stdout + r.stderr).strip()}" if (r.stdout + r.stderr).strip() else ""))
        if r.returncode != 0:
            raise RuntimeError(f"git {' '.join(a)} lỗi: {(r.stderr or r.stdout).strip()[:500]}")
        return r.stdout

    if new_branch:
        if not re.match(r"^[A-Za-z0-9._/-]{1,80}$", new_branch) or new_branch.startswith(("-", "/")):
            raise ValueError("Tên branch không hợp lệ")
        git("checkout", "-b", new_branch)
    changed = [ln for ln in _git(repo, "status", "--porcelain", "--untracked-files=all", "--", CHAR_DIR).splitlines() if ln.strip()]
    if changed:
        git("add", "--", CHAR_DIR)
        git("commit", "-m", "Thêm test đối chiếu (characterization) trước khi nâng cấp\n\nTạo bởi tms-upgrade.", "--", CHAR_DIR)
    elif subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"HEAD:{CHAR_DIR}"], capture_output=True).returncode != 0:
        raise ValueError(f"Chưa có {CHAR_DIR} để lưu — làm các việc phía trên trước")
    git("tag", tag)
    proj = get_project(proj["name"])
    proj["start_ref"] = tag
    save_project(proj)
    pp = plan_path(proj["name"])
    if pp.exists():
        text = pp.read_text()
        new = re.sub(r'^(start_ref\s*=\s*)"[^"]*"', lambda m: f'{m.group(1)}"{tag}"', text, count=1, flags=re.M)
        if new != text:
            pp.with_suffix(".toml.bak").write_text(text)
            pp.write_text(new)
    return {"tag": tag, "commit": _git(repo, "rev-parse", "--short", "HEAD"), "files": len(changed), "steps": steps}
