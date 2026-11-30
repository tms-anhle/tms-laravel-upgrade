"""Chính sách dùng chung cho mọi backend agent (API hoặc Claude Code) — không phụ thuộc SDK."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .env import Workspace

# Lệnh agent không được chạy: lách chính sách bảo mật, ghi đè golden, thao tác git phá huỷ.
DENY_PATTERNS = [
    (r"policy\.advisories|audit\.block|--no-security|COMPOSER_NO_AUDIT|ignore-id", "không được tắt/lách cơ chế chặn advisory bảo mật của Composer"),
    (r"UPDATE_GOLDEN", "không được ghi lại golden — golden là chuẩn hành vi của bản gốc"),
    (r"__golden__", "không được thao tác thư mục golden bằng shell — dùng công cụ đọc file"),
    (r"\bgit\s+(push|reset|checkout|restore|clean|stash|rebase|commit|tag)\b", "harness tự quản lý git"),
    (r"rm\s+-rf\s+(/|~|\.)(\s|$)", "lệnh xoá nguy hiểm"),
]


def check_command(command: str) -> str | None:
    """Trả về lý do chặn, hoặc None nếu lệnh được phép."""
    for pattern, why in DENY_PATTERNS:
        if re.search(pattern, command):
            return f"BỊ CHẶN bởi chính sách harness: {why}."
    return None


def check_writable(ws: Workspace, rel: str) -> str | None:
    if ws.is_protected(rel):
        return (f"BỊ CHẶN: {rel} là file được bảo vệ (golden/characterization test). "
                "Nếu là khác biệt của framework, hãy đề xuất chấp nhận khác biệt để người duyệt.")
    if rel == "vendor" or rel.startswith("vendor/"):
        return "BỊ CHẶN: không sửa vendor/ — thay đổi sẽ mất khi composer install."
    return None


def apply_accepted_diff(ws: Workspace, accepted_diffs_file: str, item: dict) -> None:
    """Harness (không phải agent) chèn khác biệt đã được người duyệt vào ACCEPTED_DIFFS, rồi chụp lại snapshot bảo vệ."""
    p = ws.resolve(accepted_diffs_file)
    text = p.read_text()
    esc = lambda s: s.replace("\\", "\\\\").replace("'", "\\'")  # noqa: E731 - chuỗi PHP nháy đơn
    entry = (f"        // [harness, người duyệt] {item['reason']}\n"
             f"        ['{esc(item['pattern'])}', '{esc(item['replacement'])}'],\n")
    marker = "    protected const ACCEPTED_DIFFS = ["
    start = text.index(marker)
    end = text.index("    ];", start)
    p.write_text(text[:end] + entry + text[end:])
    ws.snapshot_protected()


def valid_php_regex(pattern: str) -> str | None:
    try:
        re.compile(pattern.strip("/").rsplit("/", 1)[0] if pattern.startswith("/") else pattern)
    except re.error as e:
        return f"Regex không hợp lệ: {e}"
    return None


@dataclass
class AgentOutcome:
    status: str                  # fixed | budget_exhausted | refused | gave_up | error
    summary: str = ""
    steps: int = 0
    cost_usd: float = 0.0
    findings: list[dict] = field(default_factory=list)
    accepted_diffs: list[dict] = field(default_factory=list)
    rejected_diffs: list[dict] = field(default_factory=list)
