"""Môi trường thực thi: workspace git riêng cho mỗi lần chạy + container Docker theo version PHP."""
from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Dòng log của docker compose (tạo/khởi động container) — bỏ khỏi output gửi cho agent
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_COMPOSE_NOISE = re.compile(r"^\s*(Container|Network|Volume|Image)\s.*(Creat|Start|Wait|Health|Remov|Stop|Built|Pull)", re.I)


@dataclass
class CmdResult:
    code: int
    output: str

    @property
    def ok(self) -> bool:
        return self.code == 0


def truncate(text: str, limit: int = 12000) -> str:
    """Cắt output dài: giữ đầu + cuối (lỗi thường nằm ở cuối)."""
    if len(text) <= limit:
        return text
    head, tail = text[: limit // 3], text[-(limit * 2 // 3):]
    return f"{head}\n... [đã cắt {len(text) - limit} ký tự] ...\n{tail}"


class Workspace:
    """Bản clone git của dự án đích, dùng riêng cho một lần chạy harness."""

    def __init__(self, path: Path, protected_globs: list[str]):
        self.path = path.resolve()
        self.protected_globs = protected_globs
        self._protected_snapshot: dict[str, bytes] = {}

    @classmethod
    def clone(cls, source: Path, ref: str, dest: Path, branch: str, protected_globs: list[str]) -> "Workspace":
        subprocess.run(["git", "clone", "-q", str(source), str(dest)], check=True)
        subprocess.run(["git", "-C", str(dest), "checkout", "-q", "-b", branch, ref], check=True)
        # Không bao giờ commit các file rác sinh ra khi nâng cấp
        with open(dest / ".git/info/exclude", "a") as f:
            f.write("\n.phpunit.cache\n*.bak\n*.actual.txt\n")
        ws = cls(dest, protected_globs)
        ws.snapshot_protected()
        return ws

    def git(self, *args: str, check: bool = True) -> str:
        r = subprocess.run(["git", "-C", str(self.path), *args], capture_output=True, text=True, check=check)
        return r.stdout.strip()

    def commit(self, message: str, tag: str | None = None) -> str:
        self.git("add", "-A")
        self.git("-c", "user.name=upgrade-harness", "-c", "user.email=harness@localhost",
                 "commit", "-q", "--allow-empty", "-m", message)
        if tag:
            self.git("tag", "-f", tag)
        return self.git("rev-parse", "--short", "HEAD")

    # ------------------------------------------------------------ đường dẫn & bảo vệ file

    def resolve(self, rel: str) -> Path:
        """Đường dẫn tương đối trong workspace; chặn thoát ra ngoài (../, đường dẫn tuyệt đối)."""
        p = (self.path / rel).resolve()
        if p != self.path and self.path not in p.parents:
            raise PermissionError(f"Đường dẫn nằm ngoài dự án: {rel}")
        return p

    def is_protected(self, rel: str) -> bool:
        rel = str(Path(rel))
        return any(fnmatch.fnmatch(rel, g) for g in self.protected_globs)

    def _protected_files(self) -> list[str]:
        out = []
        for f in self.path.rglob("*"):
            if f.is_file() and ".git" not in f.parts and "vendor" not in f.parts:
                rel = str(f.relative_to(self.path))
                if self.is_protected(rel) and not rel.endswith(".actual.txt"):
                    out.append(rel)
        return out

    def snapshot_protected(self) -> None:
        """Chụp nội dung file được bảo vệ (golden, characterization test). Gọi lại sau khi người duyệt thay đổi."""
        self._protected_snapshot = {rel: (self.path / rel).read_bytes() for rel in self._protected_files()}

    def save_snapshot(self, path: Path) -> None:
        """Ghi snapshot ra đĩa — để tiến trình công cụ (backend Claude Code) dùng chung."""
        import base64, json  # noqa: E401, PLC0415
        path.write_text(json.dumps({k: base64.b64encode(v).decode() for k, v in self._protected_snapshot.items()}))

    def load_snapshot(self, path: Path) -> None:
        import base64, json  # noqa: E401, PLC0415
        self._protected_snapshot = {k: base64.b64decode(v) for k, v in json.loads(path.read_text()).items()}

    def restore_protected(self) -> list[str]:
        """Khôi phục mọi thay đổi trái phép trên file được bảo vệ. Trả về danh sách file đã khôi phục."""
        restored = []
        current = set(self._protected_files())
        for rel, data in self._protected_snapshot.items():
            p = self.path / rel
            if not p.exists() or p.read_bytes() != data:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
                restored.append(rel)
        for rel in current - self._protected_snapshot.keys():  # file mới tạo trong vùng bảo vệ
            (self.path / rel).unlink()
            restored.append(rel)
        return restored


class DockerEnv:
    """Chạy lệnh trong container PHP (docker compose), app mount tại /app."""

    def __init__(self, compose_file: Path, project: str, app_dir: Path, tools_dir: Path, extra_env: dict | None = None):
        self.compose_file = compose_file.resolve()
        self.project = project
        self.app_dir = app_dir.resolve()
        self.tools_dir = tools_dir.resolve()
        self.extra_env = dict(extra_env or {})   # vd HARNESS_DB_NAME — biến dùng trong file compose
        self.php = "8.1"

    @staticmethod
    def compose_env_from(project_env: dict) -> dict:
        """Biến cho file compose đóng gói kèm, suy ra từ [project.env] của plan."""
        out = {}
        if project_env.get("DB_DATABASE"):
            out["HARNESS_DB_NAME"] = str(project_env["DB_DATABASE"])
        if project_env.get("DB_PASSWORD"):
            out["HARNESS_DB_PASSWORD"] = str(project_env["DB_PASSWORD"])
        return out

    def _env(self) -> dict:
        return {**os.environ, **self.extra_env, "PHP_VERSION": self.php, "APP_DIR": str(self.app_dir),
                "TOOLS_DIR": str(self.tools_dir)}

    def _compose(self, *args: str) -> list[str]:
        return ["docker", "compose", "-f", str(self.compose_file), "-p", self.project, *args]

    def _image_exists(self) -> bool:
        """Image của file compose (vd tms-upgrade-php:8.5) đã có → không cần build lại."""
        try:
            cfg = subprocess.run(self._compose("config", "--images"), env=self._env(), capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return False
        images = [i for i in cfg.stdout.split() if f":{self.php}" in i]
        return bool(images) and subprocess.run(["docker", "image", "inspect", images[0]], capture_output=True).returncode == 0

    def build(self, php: str, retries: int = 1, timeout: int = 1800) -> CmdResult:
        """Build image PHP (cache theo version). Thử lại khi lỗi — apt/pecl hay lỗi mạng tạm thời."""
        self.php = php
        if self._image_exists():
            return CmdResult(0, "image đã có sẵn")
        out = ""
        code = 1
        for _ in range(retries + 1):
            try:
                r = subprocess.run(self._compose("build", "-q", "php"), env=self._env(), capture_output=True, text=True,
                                   timeout=timeout)
                out += r.stdout + r.stderr
                code = r.returncode
            except subprocess.TimeoutExpired:
                out += f"\n[docker build quá {timeout}s]"
                code = 124
            if code == 0:
                return CmdResult(0, out)
        return CmdResult(code, out)

    def sh(self, command: str, timeout: int = 600, with_db: bool = True) -> CmdResult:
        args = self._compose("run", "--rm", "-T", *([] if with_db else ["--no-deps"]), "php", "sh", "-c", command)
        try:
            r = subprocess.run(args, env=self._env(), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            return CmdResult(124, out + f"\n[TIMEOUT sau {timeout}s]")
        text = _ANSI.sub("", r.stdout + r.stderr)
        lines = [ln for ln in text.splitlines() if not _COMPOSE_NOISE.match(ln)]
        return CmdResult(r.returncode, "\n".join(lines))

    def down(self) -> None:
        subprocess.run(self._compose("down", "-v"), env=self._env(), capture_output=True)
