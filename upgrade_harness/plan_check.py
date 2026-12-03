"""Kiểm tra plan trước khi chạy: lỗi (chặn chạy) và cảnh báo."""
from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

from .pipeline import ALL_GATES, Plan

SUPPORTED_PHP = {"7.2", "7.3", "7.4", "8.0", "8.1", "8.2", "8.3", "8.4", "8.5"}


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def validate_plan(path: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    path = Path(path).expanduser().resolve()
    try:
        plan = Plan.load(path)
    except FileNotFoundError:
        return {"ok": False, "errors": [f"Không thấy file plan: {path}"], "warnings": []}
    except (tomllib.TOMLDecodeError, KeyError, TypeError) as e:
        return {"ok": False, "errors": [f"Plan sai cấu trúc: {type(e).__name__}: {e}"], "warnings": []}

    if _git(plan.source, "rev-parse", "--git-dir").returncode != 0:
        errors.append(f"source không phải repo git: {plan.source}")
    else:
        if _git(plan.source, "rev-parse", "--verify", "-q", f"{plan.start_ref}^{{commit}}").returncode != 0:
            errors.append(f"start_ref '{plan.start_ref}' không tồn tại trong {plan.source}")
        else:
            checks = (("characterization_dir", plan.gate_cfg.characterization_dir),
                      ("golden_dir", plan.gate_cfg.golden_dir),
                      ("accepted_diffs_file", plan.accepted_diffs_file)) if plan.characterization else ()
            for label, rel in checks:
                if _git(plan.source, "cat-file", "-e", f"{plan.start_ref}:{rel}").returncode != 0:
                    errors.append(f"{label} '{rel}' không có ở ref {plan.start_ref} — chạy bước lưới an toàn và commit trước")
            if _git(plan.source, "cat-file", "-e", f"{plan.start_ref}:composer.lock").returncode != 0:
                errors.append(f"Không có composer.lock ở ref {plan.start_ref}")
        if _git(plan.source, "status", "--porcelain").stdout.strip():
            warnings.append("Repo nguồn có thay đổi chưa commit — harness chỉ dùng nội dung đã commit ở start_ref")

    if not plan.compose_file.exists():
        errors.append(f"Không thấy compose_file: {plan.compose_file}")
    if not plan.protected:
        errors.append("protected rỗng — phải bảo vệ ít nhất thư mục characterization test")
    if not plan.hops:
        errors.append("Plan chưa có hop nào")
    names = [h.name for h in plan.hops]
    if len(set(names)) != len(names):
        errors.append(f"Tên hop bị trùng: {names}")
    for h in plan.hops:
        if h.php not in SUPPORTED_PHP:
            errors.append(f"hop {h.name}: php '{h.php}' không hỗ trợ (chỉ {', '.join(sorted(SUPPORTED_PHP))})")
        bad = [g for g in h.gates if g not in ALL_GATES]
        if bad:
            errors.append(f"hop {h.name}: gate không tồn tại {bad} (có: {', '.join(ALL_GATES)})")
        if h.rector and not (plan.tools_dir / "rector" / h.rector).exists():
            errors.append(f"hop {h.name}: không thấy cấu hình Rector {plan.tools_dir / 'rector' / h.rector}")
        if "smoke" in h.gates and not plan.gate_cfg.smoke_pages:
            warnings.append(f"hop {h.name}: có gate smoke nhưng smoke_pages rỗng (chỉ kiểm tra /login)")
        if "characterization" not in h.gates and plan.characterization:
            warnings.append(f"hop {h.name}: không có gate characterization — không kiểm được hành vi nghiệp vụ")
        if not h.hints and h.name != names[0]:
            warnings.append(f"hop {h.name}: chưa có hints cho agent")
    if not plan.characterization:
        warnings.append("Đã bỏ qua test đối chiếu (characterization = false): không kiểm được thay đổi hành vi nghiệp vụ")
    elif plan.hops and plan.hops[0].gates != ["boot", "characterization"]:
        warnings.append("Nên có hop đầu tiên 'baseline' (gates = boot, characterization) để xác nhận lưới an toàn xanh trên bản gốc")

    return {
        "ok": not errors, "errors": errors, "warnings": warnings,
        "summary": {"name": plan.name, "source": str(plan.source), "start_ref": plan.start_ref,
                    "hops": [f"{h.name} (PHP {h.php})" for h in plan.hops]},
    }
