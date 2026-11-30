"""Bước 3 — lưới an toàn: ghi golden trên BẢN GỐC rồi chạy lại để phát hiện snapshot không ổn định.

Chạy trực tiếp trên repo của người dùng (test đang được viết ở đó), trong Docker với DB tạm.
Chỉ đọc/ghi: vendor/ (composer install), .env (chỉ tạo nếu chưa có), thư mục golden.
"""
from __future__ import annotations

import difflib
import re
import subprocess
from pathlib import Path

from . import paths
from .env import DockerEnv, truncate


def _tests_line(output: str) -> str:
    m = re.search(r"Tests:\s+(.*)", output)
    return m.group(1).strip() if m else ""


def record_golden(repo: Path, php: str, characterization_dir: str, golden_dir: str | None = None,
                  db_name: str = "app", verify_only: bool = False) -> dict:
    repo = Path(repo).expanduser().resolve()
    golden = repo / (golden_dir or f"{characterization_dir}/__golden__")
    if not (repo / characterization_dir).is_dir():
        raise FileNotFoundError(f"Không thấy thư mục test {characterization_dir} trong {repo}")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        raise RuntimeError("Docker daemon không chạy")
    env = DockerEnv(paths.BUNDLED_COMPOSE, f"tmsg-{repo.name}".lower()[:40], repo, paths.tools_dir(),
                    {"HARNESS_DB_NAME": db_name})
    log: list[str] = []
    try:
        b = env.build(php)
        if not b.ok:
            raise RuntimeError(f"Không build được image PHP {php}:\n{truncate(b.output, 1500)}")
        if not (repo / "vendor/autoload.php").exists():
            r = env.sh("composer install --no-progress --no-interaction 2>&1", timeout=900, with_db=False)
            log.append("composer install: " + ("OK" if r.ok else "LỖI"))
            if not r.ok:
                return {"ok": False, "stage": "composer install", "output": truncate(r.output, 4000), "log": log}
        if not (repo / ".env").exists():
            env.sh("cp .env.example .env && php artisan key:generate --force 2>&1", with_db=False)
            log.append("tạo .env từ .env.example + key:generate")

        before = {p.name for p in golden.glob("*.txt") if not p.name.endswith(".actual.txt")} if golden.exists() else set()
        for f in golden.glob("*.actual.txt") if golden.exists() else []:
            f.unlink()
        if not verify_only:
            r1 = env.sh(f"UPDATE_GOLDEN=1 php artisan test {characterization_dir} 2>&1", timeout=1200)
            log.append(f"lần 1 (UPDATE_GOLDEN=1): {_tests_line(r1.output) or ('OK' if r1.ok else 'LỖI')}")
            if not r1.ok:
                return {"ok": False, "stage": "ghi golden", "output": truncate(r1.output, 6000), "log": log}
        r2 = env.sh(f"php artisan test {characterization_dir} 2>&1", timeout=1200)
        log.append(f"lần 2 (so sánh): {_tests_line(r2.output) or ('OK' if r2.ok else 'LỖI')}")
        actual = sorted(golden.glob("*.actual.txt")) if golden.exists() else []
        unstable = []
        for a in actual[:15]:
            g = golden / a.name.replace(".actual.txt", ".txt")
            diff = "".join(difflib.unified_diff(g.read_text(errors="replace").splitlines(True),
                                                a.read_text(errors="replace").splitlines(True),
                                                fromfile=f"golden/{g.name}", tofile=f"lần2/{a.name}", n=1))
            unstable.append({"name": g.name, "diff": truncate(diff, 1500)})
        files = sorted(p.name for p in golden.glob("*.txt") if not p.name.endswith(".actual.txt")) if golden.exists() else []
        return {
            "ok": r2.ok and not actual,
            "golden_dir": str(golden.relative_to(repo)),
            "golden_count": len(files),
            "new_files": sorted(set(files) - before),
            "unstable_count": len(actual),
            "unstable": unstable,
            "test_output": "" if r2.ok else truncate(r2.output, 5000),
            "log": log,
        }
    finally:
        env.down()
