"""Chọn thư mục dự án: duyệt thư mục, gợi ý đường dẫn, quét dự án Laravel trên máy, hộp thoại chọn thư mục của macOS,
mở thư mục bằng Finder / VS Code. Chỉ đọc tên thư mục và vài file nhận diện (artisan, composer.json/lock)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path.home()
SKIP = {"node_modules", "vendor", ".git", "Library", "storage", "Applications", "Pictures", "Music", "Movies"}
SCAN_ROOTS = ["Documents", "Projects", "projects", "Code", "code", "Sites", "workspace", "Workspace", "dev", "src",
              "www", "Herd", "Desktop", "repos", "git", "work"]
_scan_cache: dict = {"at": 0.0, "items": []}
_scan_lock = threading.Lock()


def _laravel_info(d: Path) -> dict | None:
    if not ((d / "artisan").is_file() and (d / "composer.json").is_file()):
        return None
    ver = None
    lock = d / "composer.lock"
    if lock.is_file():
        try:
            m = re.search(r'"name":\s*"laravel/framework",\s*"version":\s*"v?([\d.]+)"', lock.read_text(errors="replace"))
            ver = m.group(1) if m else None
        except OSError:
            pass
    return {"laravel": ver, "git": (d / ".git").exists()}


def _expand(p: str) -> Path:
    p = (p or "").strip()
    if not p:
        return HOME
    return Path(os.path.expanduser(p)).resolve()


def list_dir(path: str) -> dict:
    d = _expand(path)
    if not d.is_dir():
        raise ValueError(f"Không phải thư mục: {d}")
    dirs = []
    try:
        entries = sorted(d.iterdir(), key=lambda x: x.name.lower())
    except PermissionError as e:
        raise ValueError(f"Không có quyền đọc {d}") from e
    for e in entries:
        if e.name.startswith(".") or not e.is_dir():
            continue
        try:
            info = _laravel_info(e)
        except OSError:
            info = None
        dirs.append({"name": e.name, "path": str(e), "laravel": info})
        if len(dirs) >= 400:
            break
    return {"path": str(d), "parent": str(d.parent) if d != d.parent else None, "dirs": dirs,
            "here": _laravel_info(d), "home": str(HOME)}


def suggest(q: str) -> list[dict]:
    """Gợi ý khi gõ: hoàn thành đường dẫn đang gõ + dự án Laravel đã quét có tên/đường dẫn chứa chuỗi gõ."""
    q = (q or "").strip()
    out: list[dict] = []
    if q.startswith(("/", "~")):
        p = Path(os.path.expanduser(q))
        base, prefix = (p, "") if q.endswith("/") else (p.parent, p.name.lower())
        if base.is_dir():
            try:
                for e in sorted(base.iterdir(), key=lambda x: x.name.lower()):
                    if e.is_dir() and not e.name.startswith(".") and e.name.lower().startswith(prefix):
                        out.append({"path": str(e), "laravel": _laravel_info(e)})
                        if len(out) >= 12:
                            break
            except PermissionError:
                pass
    ql = q.lower().lstrip("~/")
    if ql:
        for it in scan(cached_only=True):
            if ql in it["path"].lower() and all(o["path"] != it["path"] for o in out):
                out.append({"path": it["path"], "laravel": {"laravel": it["laravel"], "git": it["git"]}})
            if len(out) >= 20:
                break
    return out


def scan(cached_only: bool = False, max_seconds: float = 10.0) -> list[dict]:
    """Tìm dự án Laravel (có artisan + composer.json) trong các thư mục làm việc thường gặp, sâu tối đa 4 cấp."""
    with _scan_lock:
        if time.time() - _scan_cache["at"] < 300 or cached_only:
            return _scan_cache["items"]
        t0, items, seen = time.time(), [], set()

        def walk(d: Path, depth: int):
            if time.time() - t0 > max_seconds or len(items) >= 300:
                return
            try:
                info = _laravel_info(d)
            except OSError:
                return
            if info:
                rp = str(d.resolve())
                if rp not in seen:
                    seen.add(rp)
                    items.append({"name": d.name, "path": rp, **info})
                return  # không đi sâu vào trong một dự án
            if depth <= 0:
                return
            try:
                children = [c for c in d.iterdir() if c.is_dir() and not c.name.startswith(".") and c.name not in SKIP]
            except (PermissionError, OSError):
                return
            for c in children:
                walk(c, depth - 1)

        for r in SCAN_ROOTS:
            root = HOME / r
            if root.is_dir():
                walk(root, 4)
        items.sort(key=lambda x: x["path"].lower())
        _scan_cache.update(at=time.time(), items=items)
        return items


def native_pick() -> dict:
    """Hộp thoại chọn thư mục của hệ điều hành (server chạy trên máy người dùng): macOS osascript, Linux zenity/kdialog."""
    title = "Chọn thư mục dự án Laravel cần nâng cấp"
    if sys.platform == "darwin" and shutil.which("osascript"):
        cmd = ["osascript", "-e", f'POSIX path of (choose folder with prompt "{title}")']
    elif shutil.which("zenity") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        cmd = ["zenity", "--file-selection", "--directory", f"--title={title}"]
    elif shutil.which("kdialog") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        cmd = ["kdialog", "--getexistingdirectory", str(HOME), "--title", title]
    else:
        return {"supported": False}
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        return {"supported": True, "cancelled": True}
    return {"supported": True, "path": r.stdout.strip().rstrip("/") or "/"}


def open_path(path: str, allowed_roots: list[Path], app: str = "finder") -> dict:
    p = _expand(path)
    if not p.exists():
        raise ValueError(f"Không tồn tại: {p}")
    if not any(p == r or r in p.parents for r in allowed_roots):
        raise ValueError("Chỉ mở được thư mục của dự án hoặc dữ liệu tms-upgrade")
    mac = sys.platform == "darwin"
    if app == "vscode":
        if shutil.which("code"):
            cmd = ["code", str(p)]
        elif mac:
            cmd = ["open", "-a", "Visual Studio Code", str(p)]
        else:
            raise ValueError("Không thấy lệnh `code` — trong VS Code: Command Palette → “Shell Command: Install 'code' command in PATH”")
    elif mac:
        cmd = ["open", "-R", str(p)] if p.is_file() else ["open", str(p)]
    elif shutil.which("xdg-open"):
        cmd = ["xdg-open", str(p if p.is_dir() else p.parent)]
    else:
        raise ValueError(f"Không mở được trình quản lý file trên máy này — đường dẫn: {p}")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise ValueError(r.stderr.strip() or "Không mở được")
    return {"opened": str(p), "app": app}
