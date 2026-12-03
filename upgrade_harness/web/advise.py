"""Khi một chặng không đạt: agent phân tích (CHỈ ĐỌC) và đề xuất phương án để người dùng chọn — mục tiêu là nâng cấp được.

Quyết định của người dùng ghi vào <run>/decisions.json (pipeline đọc khi chạy tiếp):
  {"waivers": {"<hop>": [{"gate": "audit", "reason": "...", "at": "..."}]}, "instructions": {"<hop>": "..."}}
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from ..env import truncate
from ..policy import parse_options
from ..runstate import _write_json, read_json
from .jobs import Job, run_claude

GATE_NAMES = {"boot", "characterization", "lint", "deprecations", "compile", "smoke", "audit"}


def decisions(run_dir: Path) -> dict:
    return read_json(run_dir / "decisions.json") or {"waivers": {}, "instructions": {}}


def save_decision(run_dir: Path, hop: str, waive: list[dict] | None, instruction: str | None) -> dict:
    d = decisions(run_dir)
    d.setdefault("waivers", {})
    d.setdefault("instructions", {})
    now = datetime.now().isoformat(timespec="seconds")
    if waive is not None:
        items = []
        for w in waive:
            g = str(w.get("gate", ""))
            if g not in GATE_NAMES:
                raise ValueError(f"Không có bước kiểm tra '{g}'")
            reason = str(w.get("reason", "")).strip()
            if not reason:
                raise ValueError(f"Cần ghi lý do khi bỏ qua bước '{g}'")
            items.append({"gate": g, "reason": reason[:500], "at": now})
        d["waivers"][hop] = items
    if instruction is not None:
        d["instructions"][hop] = instruction.strip()[:6000]
    d["updated"] = now
    _write_json(run_dir / "decisions.json", d)
    return d


def advice_path(run_dir: Path, hop: str) -> Path:
    return run_dir / f"advice-{hop}.json"


def advise_job(job: Job, run_dir: Path, hop: str) -> dict:
    rep = read_json(run_dir / "report.json") or {}
    status = read_json(run_dir / "status.json") or {}
    h = next((x for x in rep.get("hops", []) if x.get("name") == hop), {})
    failed = [g for g in h.get("gates", []) if not g.get("ok")]
    gates_txt = "\n\n".join(f"### {g['name']}: {g['summary']}\n```\n{truncate(g.get('details') or '', 3500)}\n```" for g in failed) \
        or "(không có chi tiết bước kiểm tra — xem log)"
    steps_txt = "\n".join(f"- [{'OK' if ok else 'LỖI'}] {lbl}" for lbl, ok in h.get("steps", []))
    agent = h.get("agent") or {}
    plan_hints = ""
    try:
        import tomllib  # noqa: PLC0415
        plan = tomllib.loads(Path(status.get("plan", "")).read_text())
        plan_hints = next((x.get("hints", "") for x in plan.get("hops", []) if x.get("name") == hop), "")
    except (OSError, ValueError):
        pass
    dec = decisions(run_dir)
    prompt = f"""Bạn là kỹ sư nâng cấp Laravel. Một chặng nâng cấp CHƯA ĐẠT và agent sửa lỗi chưa xử lý được. Mục tiêu của người dùng:
PHẢI nâng cấp được. Hãy phân tích nguyên nhân rồi đề xuất 2–4 phương án cụ thể để NGƯỜI DÙNG chọn, mỗi phương án nói rõ rủi ro.

Thư mục hiện tại là bản sao làm việc đang dừng ở chặng {hop}. Chỉ được ĐỌC (Read/Grep/Glob), không sửa file, không chạy lệnh.
Đọc code, composer.json, vendor/<package>/UPGRADING.md… để đề xuất cho chính xác.

# Các bước tự động của chặng
{steps_txt or '(không có)'}

# Bước kiểm tra không đạt
{gates_txt}

# Agent sửa lỗi đã làm ({agent.get('status', 'chưa chạy')}, {agent.get('steps', 0)} lượt)
{agent.get('summary') or '(không có tóm tắt)'}

# Gợi ý trong kế hoạch cho chặng này
{plan_hints or '(không có)'}

# Quyết định trước đó của người dùng cho chặng này
{json.dumps({"waivers": dec.get("waivers", {}).get(hop, []), "instruction": dec.get("instructions", {}).get(hop, "")}, ensure_ascii=False)}

# Nguyên tắc
- Ưu tiên phương án SỬA (kind "instruction"): chỉ dẫn cụ thể để agent làm (file, package, cách sửa). Luôn có ít nhất 1.
- Chỉ đề xuất bỏ qua bước kiểm tra (kind "waive", liệt kê gates) khi thật sự khó sửa; nêu rủi ro thật (nghiệp vụ, bảo mật, vận hành).
- Không đề xuất: tắt cơ chế chặn lỗ hổng của Composer, sửa test đối chiếu / kết quả mẫu, hạ version để né lỗ hổng.
- Có thể đề xuất thay package, đổi cấu hình, tách chặng, hoặc chấp nhận một khác biệt cụ thể (nói rõ).

Trả lời: 3–6 câu phân tích nguyên nhân, rồi MỘT khối ```json:
{{"options": [{{"title": "...", "detail": "làm gì, sửa ở đâu", "risk_level": "thấp|trung bình|cao", "risk": "...",
  "kind": "instruction"|"waive", "instruction": "chỉ dẫn cho agent (kind=instruction)", "gates": ["(kind=waive)"]}}]}}
"""
    res = run_claude(job, prompt, run_dir / "app", ["Read", "Grep", "Glob"], max_budget_usd=1.5, timeout_s=900)
    options = parse_options(res["text"])
    if not options:
        raise RuntimeError("Agent không trả về phương án hợp lệ — thử lại")
    analysis = res["text"].split("```json")[0].strip()[:3000]
    out = {"hop": hop, "options": options, "analysis": analysis, "at": datetime.now().isoformat(timespec="seconds"),
           "cost_usd": res["cost_usd"]}
    _write_json(advice_path(run_dir, hop), out)
    return {"options": len(options), "cost_usd": res["cost_usd"]}
