"""Agent sửa lỗi khi gate đỏ — phát triển từ vòng lặp của mini_harness.py.

Khác mini_harness: tool bị giới hạn trong dự án, guardrail chặn sửa golden/lách bảo mật,
ngân sách bước + chi phí, khác biệt chấp nhận phải được NGƯỜI duyệt, lưu trajectory.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import anthropic

from .agent_budget import Budget
from .env import DockerEnv, Workspace, truncate
from .gates import GateConfig, format_results, run_gates
from .policy import AgentOutcome, apply_accepted_diff, check_command, check_writable, valid_php_regex

MODEL = "claude-opus-5-5"
# Giá Claude Opus 5.5 (USD / 1M token): input 4, output 20, cache read 0.20, cache write ~1.25× input.
# Ước tính — nếu fallback phục vụ bằng model khác thì giá thực có thể khác.
PRICE = {"input": 4.0, "output": 20.0, "cache_read": 0.20, "cache_write": 5.0}

SYSTEM = """Bạn là kỹ sư nâng cấp hệ thống Laravel legacy, làm việc trong một harness tự động.
Harness đã chạy các bước có tính quyết định (composer, Rector) cho một bước nâng cấp và có cửa kiểm tra (gate) đang ĐỎ.
Nhiệm vụ: sửa code/cấu hình để mọi gate XANH, rồi gọi `finish`.

Nguyên tắc bắt buộc:
1. GIỮ NGUYÊN HÀNH VI NGHIỆP VỤ, kể cả bug có sẵn. Characterization test (golden) ghi lại hành vi bản gốc — không sửa golden, không sửa test. Thấy bug có sẵn: ghi lại bằng `note_finding` (kind=bug), KHÔNG sửa.
2. THAY ĐỔI TỐI THIỂU: chỉ sửa những gì cần cho phiên bản mới. Không refactor, không "làm đẹp", không đổi style.
3. BẢO MẬT: không tắt/lách cơ chế chặn advisory của Composer, không hạ version để né advisory, không cài package bị abandoned khi có bản thay thế.
4. Khác biệt output do framework/package (markup, trường JSON mới, trang lỗi mặc định...) mà KHÔNG đổi nghiệp vụ: đề xuất bằng `propose_accepted_diff` kèm lý do — người sẽ duyệt. Không bao giờ dùng nó để che lỗi nghiệp vụ.
5. Ưu tiên cách làm theo upgrade guide chính thức của Laravel/package. Đọc mã nguồn package trong vendor/ khi cần xác minh API.
6. Ghi lại phát hiện quan trọng cho khách bằng `note_finding`: bug có sẵn, thay đổi cấu hình triển khai (biến .env mới...), quyết định kỹ thuật.

Cách làm: đọc lỗi → định vị file → sửa bằng edit_file → chạy `run_gates` để kiểm chứng → lặp. Lệnh `bash` chạy trong container PHP tại /app (đã có composer, php, artisan). Output dài sẽ bị cắt.
Khi `run_gates` báo tất cả PASS, gọi `finish` với tóm tắt ngắn các thay đổi."""


def _tool(name: str, description: str, props: dict, required: list[str]) -> dict:
    return {"name": name, "description": description, "eager_input_streaming": True,
            "input_schema": {"type": "object", "properties": props, "required": required, "additionalProperties": False}}


TOOLS = [
    _tool("bash", "Chạy lệnh shell trong container PHP (cwd /app). Dùng cho composer, artisan, grep, đọc vendor/.",
          {"command": {"type": "string"}, "timeout": {"type": "integer", "description": "giây, mặc định 300"}}, ["command"]),
    _tool("read_file", "Đọc file trong dự án (đường dẫn tương đối). Có thể đọc theo dòng.",
          {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    _tool("edit_file", "Thay đúng một đoạn văn bản (old_string phải xuất hiện đúng 1 lần) trong file của dự án.",
          {"path": {"type": "string"}, "old_string": {"type": "string"}, "new_string": {"type": "string"}},
          ["path", "old_string", "new_string"]),
    _tool("write_file", "Ghi toàn bộ nội dung file (tạo mới hoặc thay thế). Ưu tiên edit_file cho file có sẵn.",
          {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _tool("run_gates", "Chạy lại toàn bộ cửa kiểm tra của bước này; dừng ở gate đỏ đầu tiên và trả chi tiết lỗi.", {}, []),
    _tool("propose_accepted_diff",
          "Đề xuất chấp nhận một khác biệt output không phải nghiệp vụ. Người duyệt; nếu đồng ý, regex được áp cho CẢ golden "
          "và kết quả mới khi so sánh (preg_replace của PHP, có delimiter, vd '/foo/m').",
          {"pattern": {"type": "string", "description": "regex PHP, vd '/^\\s*\"newKey\": false,\\n/m'"},
           "replacement": {"type": "string"},
           "reason": {"type": "string", "description": "vì sao đây là khác biệt của framework/package, không đổi nghiệp vụ"}},
          ["pattern", "replacement", "reason"]),
    _tool("note_finding", "Ghi một phát hiện vào báo cáo cho khách.",
          {"kind": {"type": "string", "enum": ["bug", "deploy", "decision", "risk"]}, "text": {"type": "string"}},
          ["kind", "text"]),
    _tool("finish", "Kết thúc khi mọi gate đã PASS. Harness sẽ tự kiểm chứng lại.",
          {"summary": {"type": "string"}}, ["summary"]),
]
_REQUIRED = {t["name"]: (t["input_schema"]["required"], t["input_schema"]["properties"]) for t in TOOLS}
_PY_TYPES = {"string": str, "integer": int}


def _validate(name: str, args) -> str | None:
    """eager_input_streaming tắt validate phía API → tự kiểm tra input trước khi chạy tool."""
    if name not in _REQUIRED:
        return f"Tool không tồn tại: {name}"
    if not isinstance(args, dict):
        return "Input không phải object JSON"
    required, props = _REQUIRED[name]
    for k in required:
        if k not in args:
            return f"Thiếu tham số bắt buộc: {k}"
    for k, v in args.items():
        if k not in props:
            return f"Tham số không hợp lệ: {k}"
        if not isinstance(v, _PY_TYPES[props[k]["type"]]):
            return f"Sai kiểu tham số {k}"
    return None


class FixerAgent:
    def __init__(self, env: DockerEnv, ws: Workspace, gate_cfg: GateConfig, gate_names: list[str],
                 accepted_diffs_file: str, budget: Budget, trajectory_path: Path, effort: str = "high"):
        self.env, self.ws, self.gate_cfg, self.gate_names = env, ws, gate_cfg, gate_names
        self.accepted_diffs_file = accepted_diffs_file
        self.budget, self.trajectory_path, self.effort = budget, trajectory_path, effort
        self.client = anthropic.Anthropic()
        self.outcome = AgentOutcome(status="error")
        self.log: list[dict] = []

    # ------------------------------------------------------------------ tools

    def _bash(self, command: str, timeout: int = 300) -> tuple[str, bool]:
        if (why := check_command(command)):
            return why, True
        r = self.env.sh(f"cd /app && {command}", timeout=min(timeout, 900))
        restored = self.ws.restore_protected()
        out = truncate(r.output) or "(không có output)"
        if restored:
            out += f"\n\nCẢNH BÁO: lệnh đã sửa file được bảo vệ, harness đã khôi phục: {', '.join(restored)}"
        return f"[exit {r.code}]\n{out}", r.code != 0

    def _read(self, path: str, start_line: int = 1, end_line: int | None = None) -> tuple[str, bool]:
        p = self.ws.resolve(path)
        lines = p.read_text(errors="replace").splitlines()
        end = min(end_line or len(lines), len(lines))
        body = "\n".join(f"{i}\t{lines[i - 1]}" for i in range(max(start_line, 1), end + 1))
        return truncate(body, 20000) or "(file rỗng)", False

    def _check_writable(self, path: str) -> str | None:
        return check_writable(self.ws, path)

    def _edit(self, path: str, old_string: str, new_string: str) -> tuple[str, bool]:
        if (err := self._check_writable(path)):
            return err, True
        p = self.ws.resolve(path)
        text = p.read_text()
        n = text.count(old_string)
        if n != 1:
            return f"old_string xuất hiện {n} lần (cần đúng 1). Thêm ngữ cảnh xung quanh.", True
        p.write_text(text.replace(old_string, new_string, 1))
        return f"Đã sửa {path}", False

    def _write(self, path: str, content: str) -> tuple[str, bool]:
        if (err := self._check_writable(path)):
            return err, True
        p = self.ws.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return f"Đã ghi {path} ({len(content)} ký tự)", False

    def _gates(self) -> tuple[str, bool]:
        results = run_gates(self.gate_names, self.env, self.ws, self.gate_cfg)
        self.last_gates_ok = all(r.ok for r in results) and len(results) == len(self.gate_names)
        return format_results(results), not self.last_gates_ok

    def _propose(self, pattern: str, replacement: str, reason: str) -> tuple[str, bool]:
        item = {"pattern": pattern, "replacement": replacement, "reason": reason}
        if (err := valid_php_regex(pattern)):
            return err, True
        approved = False
        if sys.stdin.isatty():
            print("\n  ┌─ ĐỀ XUẤT CHẤP NHẬN KHÁC BIỆT ─────────────────")
            print(f"  │ Lý do : {reason}\n  │ Regex : {pattern}\n  │ Thay  : {replacement!r}")
            approved = input("  └─ Duyệt? [y/N] ").strip().lower() == "y"
        if not approved:
            self.outcome.rejected_diffs.append(item)
            return ("Người duyệt TỪ CHỐI (hoặc đang chạy không tương tác). Khác biệt này phải được xử lý bằng cách sửa code "
                    "để output giống bản gốc, hoặc dừng lại và báo cần người quyết định."), True
        self._apply_accepted_diff(item)
        self.outcome.accepted_diffs.append(item)
        return "Đã duyệt và thêm vào ACCEPTED_DIFFS. Chạy run_gates để kiểm tra.", False

    def _apply_accepted_diff(self, item: dict) -> None:
        apply_accepted_diff(self.ws, self.accepted_diffs_file, item)

    def _dispatch(self, name: str, args: dict) -> tuple[str, bool]:
        if name == "bash":
            return self._bash(args["command"], args.get("timeout", 300))
        if name == "read_file":
            return self._read(args["path"], args.get("start_line", 1), args.get("end_line"))
        if name == "edit_file":
            return self._edit(args["path"], args["old_string"], args["new_string"])
        if name == "write_file":
            return self._write(args["path"], args["content"])
        if name == "run_gates":
            return self._gates()
        if name == "propose_accepted_diff":
            return self._propose(args["pattern"], args["replacement"], args["reason"])
        if name == "note_finding":
            self.outcome.findings.append(args)
            return "Đã ghi nhận.", False
        if name == "finish":
            # Không tin agent: tự chạy lại gate
            text, failed = self._gates()
            if failed:
                return "CHƯA THỂ KẾT THÚC — gate vẫn đỏ:\n" + text, True
            self.outcome.summary = args["summary"]
            self.done = True
            return "Đã xác nhận mọi gate PASS.", False
        return f"Tool không tồn tại: {name}", True

    # ------------------------------------------------------------------ loop

    def _cost(self, usage) -> float:
        g = lambda k: getattr(usage, k, 0) or 0  # noqa: E731
        return (g("input_tokens") * PRICE["input"] + g("output_tokens") * PRICE["output"]
                + g("cache_read_input_tokens") * PRICE["cache_read"]
                + g("cache_creation_input_tokens") * PRICE["cache_write"]) / 1e6

    def _save(self, messages: list) -> None:
        def dump(c):
            if isinstance(c, list):
                return [dump(x) for x in c]
            return c.model_dump(mode="json", exclude_none=True) if hasattr(c, "model_dump") else c
        data = {"model": MODEL, "outcome": self.outcome.__dict__, "steps": self.log,
                "messages": [{"role": m["role"], "content": dump(m["content"])} for m in messages]}
        self.trajectory_path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str))

    def _call(self, messages: list):
        """Streaming (max_tokens lớn) + fallback phía server khi bị refusal. Thử lại nếu tool input JSON hỏng."""
        for attempt in range(3):
            try:
                with self.client.beta.messages.stream(
                    model=MODEL, max_tokens=64000, system=SYSTEM, tools=TOOLS, messages=messages,
                    thinking={"type": "adaptive"}, output_config={"effort": self.effort},
                    cache_control={"type": "ephemeral"},
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                ) as stream:
                    return stream.get_final_message()
            except ValueError as e:  # SDK không parse được tool input JSON khi stream
                if attempt == 2:
                    raise
                print(f"    (tool input JSON lỗi, gửi lại: {e})", flush=True)

    def run(self, task: str) -> AgentOutcome:
        self.done = False
        self.last_gates_ok = False
        messages: list = [{"role": "user", "content": task}]
        t0 = time.time()
        while not self.done:
            if self.outcome.steps >= self.budget.max_steps:
                self.outcome.status = "budget_exhausted"
                self.outcome.summary = f"Hết ngân sách bước ({self.budget.max_steps})"
                break
            if self.outcome.cost_usd >= self.budget.max_cost_usd:
                self.outcome.status = "budget_exhausted"
                self.outcome.summary = f"Hết ngân sách chi phí (${self.budget.max_cost_usd:.2f})"
                break
            self.outcome.steps += 1
            try:
                resp = self._call(messages)
            except anthropic.APIError as e:
                self.outcome.status, self.outcome.summary = "error", f"Lỗi API: {e}"
                break
            self.outcome.cost_usd += self._cost(resp.usage)
            messages.append({"role": "assistant", "content": resp.content})  # giữ nguyên mọi block (thinking...)
            for b in resp.content:
                if b.type == "text" and b.text.strip():
                    print(f"    🤖 {b.text.strip()[:300]}", flush=True)
            if resp.stop_reason == "refusal":
                self.outcome.status, self.outcome.summary = "refused", "Model từ chối yêu cầu"
                break
            if resp.stop_reason == "max_tokens":
                self.outcome.status, self.outcome.summary = "error", "Response bị cắt (max_tokens) — không chạy tool dở dang"
                break
            uses = [b for b in resp.content if b.type == "tool_use"]
            if not uses:
                # Model dừng mà không gọi finish → nhắc một lần bằng message thường (append-only)
                messages.append({"role": "user", "content": "Gate vẫn chưa được xác nhận. Tiếp tục sửa, hoặc gọi finish nếu run_gates đã PASS hết."})
                continue
            results = []
            for b in uses:
                if (err := _validate(b.name, b.input)):
                    out, is_err = json.dumps({"INVALID_INPUT": err}, ensure_ascii=False), True
                else:
                    try:
                        out, is_err = self._dispatch(b.name, b.input)
                    except Exception as e:  # noqa: BLE001 - lỗi tool trả về cho model tự xử lý
                        out, is_err = f"Lỗi: {type(e).__name__}: {e}", True
                brief = json.dumps(b.input, ensure_ascii=False)[:160]
                print(f"    🔧 [{self.outcome.steps}] {b.name} {brief}{' ✗' if is_err else ''}", flush=True)
                self.log.append({"step": self.outcome.steps, "tool": b.name, "input": b.input, "error": is_err,
                                 "output": out[:2000], "t": round(time.time() - t0, 1)})
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": is_err})
            messages.append({"role": "user", "content": results})  # mọi kết quả trong một message
            self._save(messages)
        if self.done:
            self.outcome.status = "fixed"
        self._save(messages)
        return self.outcome
