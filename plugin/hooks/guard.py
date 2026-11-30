#!/usr/bin/env python3
"""Hook PreToolUse của plugin tms-upgrade (chỉ thư viện chuẩn).

Chặn trong phiên chat của người dùng:
- ghi file golden (__golden__/) — golden chỉ được ghi trên bản gốc qua tool `golden`;
- sửa vendor/ trong workspace của harness;
- lệnh shell ghi lại golden hoặc lách cơ chế chặn advisory bảo mật của Composer.
Exit 2 + stderr = chặn, lý do trả lại cho model.
"""
import json
import os
import re
import sys

RUNS_MARK = os.sep + "runs" + os.sep
BASH_DENY = [
    (r"UPDATE_GOLDEN", "golden chỉ được ghi trên bản gốc qua tool `golden` của tms-upgrade"),
    (r"policy\.advisories|audit\.block|--no-security|COMPOSER_NO_AUDIT|audit\.ignore",
     "không được tắt/lách cơ chế chặn advisory bảo mật của Composer"),
]


def block(msg: str) -> int:
    print(f"[tms-upgrade] BỊ CHẶN: {msg}", file=sys.stderr)
    return 2


def main() -> int:
    try:
        ev = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input") or {}
    if tool == "Bash":
        cmd = inp.get("command", "")
        for pattern, why in BASH_DENY:
            if re.search(pattern, cmd):
                return block(why)
        return 0
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = os.path.abspath(inp.get("file_path") or inp.get("notebook_path") or "")
        parts = path.split(os.sep)
        if "__golden__" in parts:
            return block("không sửa file golden bằng tay — golden là chuẩn hành vi của bản gốc. "
                         "Khác biệt do framework: để agent đề xuất (propose-diff) và người duyệt.")
        tms_home = os.path.abspath(os.path.expanduser(os.environ.get("TMS_UPGRADE_HOME", "~/.tms-upgrade")))
        if path.startswith(tms_home + RUNS_MARK) and "vendor" in parts:
            return block("không sửa vendor/ trong workspace — thay đổi sẽ mất khi composer install.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
