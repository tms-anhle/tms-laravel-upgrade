"""Mini agent harness: vòng lặp agent tối giản quanh Claude API.
Chạy: pip install anthropic && export ANTHROPIC_API_KEY=... && python mini_harness.py
"""
import json, subprocess, pathlib
import anthropic

client = anthropic.Anthropic()

# 1) TOOLS: mô tả cho model biết nó "được phép xin" làm gì
TOOLS = [
    {"name": "read_file", "description": "Đọc nội dung một file text.",
     "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"name": "run_bash", "description": "Chạy một lệnh shell và trả về output.",
     "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
]

# 2) THỰC THI TOOL + PERMISSION: harness chạy lệnh thật, không phải model
def execute_tool(name, args):
    if name == "read_file":
        return pathlib.Path(args["path"]).read_text()[:20000]
    if name == "run_bash":
        if input(f"  ⚠️  Cho phép chạy `{args['command']}`? [y/N] ").lower() != "y":
            return "User từ chối chạy lệnh này."
        r = subprocess.run(args["command"], shell=True, capture_output=True, text=True, timeout=60)
        return (r.stdout + r.stderr)[:20000] or "(không có output)"
    return f"Tool không tồn tại: {name}"

# 3) AGENT LOOP: gọi model -> chạy tool -> đưa kết quả lại -> lặp
def run_turn(messages):
    step = 0
    while True:
        step += 1
        resp = client.beta.messages.create(
            model="claude-opus-5-5", max_tokens=16000,
            system="Bạn là coding agent. Dùng tool để kiểm tra trước khi trả lời.",
            tools=TOOLS, messages=messages,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        messages.append({"role": "assistant", "content": resp.content})  # giữ nguyên toàn bộ block
        print(f"\n[vòng {step}] stop_reason={resp.stop_reason}")
        for b in resp.content:
            if b.type == "text":
                print(f"🤖 {b.text}")
        if resp.stop_reason == "refusal":
            return print("⛔ Model từ chối yêu cầu.")
        if resp.stop_reason != "tool_use":
            return  # model xong việc, trả quyền cho user
        results = []
        for b in resp.content:
            if b.type == "tool_use":
                print(f"🔧 {b.name}({json.dumps(b.input, ensure_ascii=False)})")
                try:
                    out, err = execute_tool(b.name, b.input), False
                except Exception as e:
                    out, err = f"Lỗi: {e}", True
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": err})
        messages.append({"role": "user", "content": results})  # tất cả kết quả trong 1 message

# 4) REPL: lịch sử hội thoại chính là "bộ nhớ ngắn hạn" của agent
if __name__ == "__main__":
    history = []
    while (q := input("\n👤 > ").strip()) not in ("", "exit"):
        history.append({"role": "user", "content": q})
        run_turn(history)
