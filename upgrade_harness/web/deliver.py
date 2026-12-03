"""Đưa kết quả của một lần chạy về repo làm việc của người dùng: tạo nhánh `upgrade/...`, KHÔNG push.

Bản sao làm việc (runs/<run>/app) là clone của repo nguồn — có thể qua bản trung gian (~/.tms-upgrade/sources/...).
Lần theo `origin` tới repo đầu tiên có remote thật (GitHub/GitLab…) — đó là repo làm việc của người dùng.
Không đụng thư mục làm việc / nhánh hiện tại của repo đó: lấy commit bằng `git fetch`, sửa commit trong worktree tạm.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from .. import paths
from ..runstate import read_json

BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,100}(?<![./])$")


def _git(repo: Path, *a: str, check: bool = False) -> str:
    r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(a)}: {(r.stderr or r.stdout).strip()[:500]}")
    return r.stdout.strip() if r.returncode == 0 else ""


def _mask(url: str) -> str:
    return re.sub(r"(https?://)[^/@]+@", r"\1", url or "")


def _local_dir(url: str) -> Path | None:
    if not url:
        return None
    p = Path(url[7:] if url.startswith("file://") else url).expanduser()
    if not p.is_absolute():
        return None
    if (p / ".git").exists() or (p.is_dir() and (p / "HEAD").is_file() and (p / "objects").is_dir()):   # repo thường hoặc bare
        return p.resolve()
    return None


def resolve_target(ws: Path) -> tuple[Path | None, list[str]]:
    """Lần theo origin từ bản sao làm việc tới repo đầu tiên có remote thật."""
    chain, cur = [], ws
    for _ in range(6):
        nxt = _local_dir(_git(cur, "remote", "get-url", "origin"))
        if not nxt:
            break
        chain.append(str(nxt))
        cur = nxt
        if not _local_dir(_git(cur, "remote", "get-url", "origin")):
            return cur, chain          # origin của repo này là remote thật (hoặc không có) → repo làm việc
    return (cur if cur != ws else None), chain


def _github_compare(remote: str, base: str, branch: str) -> str | None:
    m = re.match(r"^(?:git@github\.com:|https://(?:[^@/]+@)?github\.com/)([^/]+)/(.+?)(?:\.git)?$", remote or "")
    return f"https://github.com/{m.group(1)}/{m.group(2)}/compare/{base}...{branch}?expand=1" if m else None


def _suggest_branch(hops: list[dict]) -> str:
    names = [h["name"] for h in hops if h.get("commit") and h["name"] != "baseline"]
    fw = [n for n in names if n.startswith("laravel")][-1:] + [n for n in names if n.startswith("php")][-1:]
    return "upgrade/" + ("-".join(fw) or (names[-1] if names else "result"))


def info(run_dir: Path, project: dict | None) -> dict:
    ws = run_dir / "app"
    st = read_json(run_dir / "status.json") or {}
    rep = read_json(run_dir / "report.json") or {}
    if not (ws / ".git").exists():
        return {"ok": False, "error": "Lần chạy này không có bản sao làm việc"}
    target, chain = resolve_target(ws)
    ws_branch = _git(ws, "branch", "--show-current")
    start_sha = _git(ws, "rev-parse", f"{st.get('start_ref') or 'HEAD'}^{{commit}}")
    harness = [dict(zip(("sha", "author", "subject"), ln.split("\x1f"))) for ln in
               _git(ws, "log", "--reverse", "--format=%h\x1f%an <%ae>\x1f%s", f"{start_sha}..HEAD").splitlines() if ln]
    out = {
        "ok": True, "run_state": st.get("state"), "start_ref": st.get("start_ref"), "workspace": str(ws), "ws_branch": ws_branch,
        "chain": chain, "harness_commits": harness, "shortstat": _git(ws, "diff", "--shortstat", f"{start_sha}..HEAD", "--", ".",
                                                                       ":!composer.lock", ":!tests"),
        "suggest_branch": _suggest_branch(rep.get("hops", [])),
        "deploy_findings": [f["text"] for f in rep.get("findings", []) if f.get("kind") == "deploy"],
        "accepted_diffs": len(rep.get("accepted_diffs", [])),
        "customer_reports": {lang: str(run_dir / f"customer-report-{lang}.md") for lang in ("vi", "ja")
                             if (run_dir / f"customer-report-{lang}.md").exists()},
        "delivered": ((project or {}).get("deliveries") or {}).get(run_dir.name),
    }
    if not target:
        out.update(ok=False, error="Không tìm được repo làm việc (bản sao không có origin là repo trên máy)")
        return out
    remote = _mask(_git(target, "remote", "get-url", "origin"))
    base_default = (_git(target, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD") or "").removeprefix("origin/")
    remote_branches = [b.strip().removeprefix("origin/") for b in _git(target, "branch", "-r", "--format=%(refname:short)").splitlines()
                       if b.strip() and not b.strip().endswith("/HEAD")]
    # Commit của bộ test đối chiếu (trước mốc bắt đầu) mà repo làm việc / remote chưa có → sẽ đi kèm khi push
    extra, base_on_remote = [], False
    for ln in _git(ws, "log", "--format=%H\x1f%h\x1f%an\x1f%s", "-n", "300", start_sha).splitlines():
        full, short, an, subj = ln.split("\x1f")
        if subprocess.run(["git", "-C", str(target), "cat-file", "-e", f"{full}^{{commit}}"], capture_output=True).returncode == 0:
            base_on_remote = bool(_git(target, "branch", "-r", "--contains", full))
            break
        extra.append({"sha": short, "author": an, "subject": subj})
    out.update({
        "target_repo": str(target), "target_remote": remote, "target_branch": _git(target, "branch", "--show-current"),
        "target_dirty": bool(_git(target, "status", "--porcelain", "--untracked-files=no")),
        "git_user": f"{_git(target, 'config', 'user.name')} <{_git(target, 'config', 'user.email')}>",
        "base_default": base_default or ("develop" if "develop" in remote_branches else "main"),
        "remote_branches": [b for b in remote_branches if b in ("develop", "main", "master", "staging")] or remote_branches[:10],
        "extra_commits": extra, "base_on_remote": base_on_remote,
    })
    return out


def create_branch(run_dir: Path, branch: str, reset_author: bool, strip_coauthor: bool) -> dict:
    d = info(run_dir, None)
    if not d.get("ok"):
        raise ValueError(d.get("error") or "Không đưa được kết quả về repo")
    if d["run_state"] != "done":
        raise ValueError("Lần chạy chưa hoàn tất — chỉ đưa kết quả về khi mọi chặng đã xong")
    if not BRANCH_RE.match(branch or ""):
        raise ValueError("Tên nhánh không hợp lệ (chữ, số, . _ - /; không bắt đầu bằng -, không có ..)")
    target, ws = Path(d["target_repo"]), Path(d["workspace"])
    if _git(target, "rev-parse", "-q", "--verify", f"refs/heads/{branch}"):
        raise ValueError(f"Nhánh '{branch}' đã có trong {target} — đặt tên khác")
    steps: list[str] = []
    start_sha = _git(ws, "rev-parse", f"{d['start_ref']}^{{commit}}", check=True)
    # 1. Lấy commit về nhánh mới (không đụng thư mục làm việc)
    _git(target, "fetch", "-q", "--no-tags", str(ws), f"{d['ws_branch']}:refs/heads/{branch}", check=True)
    steps.append(f"git fetch {ws} {d['ws_branch']}:{branch}")
    # 2. (Tuỳ chọn) sửa commit của harness trong worktree tạm
    if reset_author or strip_coauthor:
        tmp_root = paths.home() / "tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        wt = Path(tempfile.mkdtemp(prefix="deliver-", dir=tmp_root))
        try:
            _git(target, "worktree", "add", "-q", "--detach", str(wt), branch, check=True)
            msgfile = wt.parent / f"{wt.name}.msg"
            amend = (f"git log -1 --format=%B > '{msgfile}' && "
                     + (f"sed -i.bak -E '/^[Cc]o-[Aa]uthored-[Bb]y: Claude/d' '{msgfile}' && " if strip_coauthor else "")
                     + f"git commit -q --amend --allow-empty --no-verify {'--reset-author ' if reset_author else ''}-F '{msgfile}'")
            r = subprocess.run(["git", "-C", str(wt), "rebase", "-q", "--no-autosquash", start_sha, "--exec", amend],
                               capture_output=True, text=True)
            if r.returncode != 0:
                subprocess.run(["git", "-C", str(wt), "rebase", "--abort"], capture_output=True)
                raise RuntimeError(f"Sửa commit không thành công: {(r.stderr or r.stdout).strip()[:500]}")
            new_head = _git(wt, "rev-parse", "HEAD", check=True)
            _git(target, "branch", "-f", branch, new_head, check=True)
            steps.append(" + ".join(x for x, on in (("đổi tác giả commit", reset_author), ("bỏ dòng Co-Authored-By: Claude", strip_coauthor)) if on))
        except Exception:
            _git(target, "branch", "-D", branch)          # không để lại nhánh dở
            raise
        finally:
            _git(target, "worktree", "remove", "--force", str(wt))
            shutil.rmtree(wt, ignore_errors=True)
            for f in wt.parent.glob(f"{wt.name}.msg*"):
                f.unlink(missing_ok=True)
            _git(target, "worktree", "prune")
    head = _git(target, "rev-parse", "--short", branch)
    commits = _git(target, "log", "--reverse", "--format=%h %an <%ae> | %s", f"{start_sha}..{branch}").splitlines()
    return {"branch": branch, "head": head, "target_repo": str(target), "commits": commits, "steps": steps,
            "at": datetime.now().isoformat(timespec="seconds")}


def commands(d: dict, branch: str, base: str) -> dict:
    repo = d["target_repo"]
    body = d["customer_reports"].get("vi") or d["customer_reports"].get("ja")
    title = "Nâng cấp " + branch.removeprefix("upgrade/").replace("-", " ")
    pr = f'gh pr create --base {base} --head {branch} --title "{title}"' + (f' --body-file "{body}"' if body else "")
    return {
        "test": f'cd "{repo}"\ngit switch {branch}        # chạy thử: composer install, migrate, mở app…',
        "push": f'cd "{repo}"\ngit push -u origin {branch}',
        "pr": pr, "compare_url": _github_compare(d.get("target_remote", ""), base, branch),
    }
