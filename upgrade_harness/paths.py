"""Đường dẫn dùng chung: thư mục dữ liệu của tms-upgrade và tài nguyên đóng gói kèm."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
BUNDLED_COMPOSE = ASSETS / "docker-compose.yml"


def home() -> Path:
    """$TMS_UPGRADE_HOME, mặc định ~/.tms-upgrade (plans/, runs/, tools/)."""
    return Path(os.environ.get("TMS_UPGRADE_HOME") or Path.home() / ".tms-upgrade").expanduser().resolve()


def runs_dir() -> Path:
    return home() / "runs"


def plans_dir() -> Path:
    return home() / "plans"


def tools_dir() -> Path:
    """Thư mục mount vào /tools. Rector cài riêng ở đây (không đụng dependency của app)."""
    d = home() / "tools"
    rector = d / "rector"
    rector.mkdir(parents=True, exist_ok=True)
    for f in (ASSETS / "rector").iterdir():  # cấu hình đóng gói kèm luôn được cập nhật
        if f.is_file():
            target = rector / f.name
            if not target.exists() or target.read_bytes() != f.read_bytes():
                shutil.copy2(f, target)
    return d


def rector_installed(tools: Path) -> bool:
    return (tools / "rector/vendor/bin/rector").exists()
