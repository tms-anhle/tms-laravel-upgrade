"""Pipeline nâng cấp: mỗi hop = bước có tính quyết định → gate → (agent sửa nếu đỏ) → harness kiểm chứng → commit."""
from __future__ import annotations

import json
import os
import re
import shlex
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import paths
from .env import DockerEnv, Workspace, truncate
from .gates import GateConfig, GateResult, format_results, run_gates
from .runstate import RunStatus, read_json

ALL_GATES = ["boot", "characterization", "lint", "deprecations", "compile", "smoke", "audit"]


@dataclass
class Hop:
    name: str
    php: str
    remove: list[str] = field(default_factory=list)
    remove_dev: list[str] = field(default_factory=list)
    require: dict = field(default_factory=dict)
    require_dev: dict = field(default_factory=dict)
    composer_update: bool = False
    rector: str | list[str] | None = None      # một hoặc nhiều cấu hình Rector (nhiều khi gộp chặng)
    migrate_phpunit: bool = False
    gates: list[str] = field(default_factory=lambda: list(ALL_GATES))
    hints: str = ""
    merged_from: list[str] = field(default_factory=list)   # chặng bị bỏ qua đã gộp vào chặng này

    @property
    def rectors(self) -> list[str]:
        return [self.rector] if isinstance(self.rector, str) else list(self.rector or [])


# Composer từ chối cài một gói vì mọi bản khớp ràng buộc đều có lỗ hổng bảo mật chưa vá.
ADVISORY_BLOCK = re.compile(
    r"Root composer\.json requires (?P<pkg>[\w.-]+/[\w.-]+) (?P<constraint>\S+), found .*? but (?:these were|it was) not loaded, "
    r"(?:likely )?because (?:they are|it is) affected by security advisories \((?P<ids>[^)]*)\)")


def blocked_by_advisory(output: str, packages: list[str]) -> dict | None:
    """Gói framework bị Composer chặn vì lỗ hổng chưa vá → thông tin để bỏ qua chặng; None nếu là lỗi khác."""
    for m in ADVISORY_BLOCK.finditer(output):
        if m.group("pkg") in packages:
            return {"package": m.group("pkg"), "constraint": m.group("constraint"),
                    "advisories": re.findall(r"PKSA-[\w-]+|GHSA-[\w-]+|CVE-\d+-\d+", m.group("ids"))}
    return None


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:2]) or (0,)


def merge_hops(skipped: Hop, nxt: Hop, reason: str = "") -> Hop:
    """Gộp chặng bị bỏ qua vào chặng kế tiếp: package gỡ/cài, Rector, gợi ý. Chặng sau thắng khi trùng gói."""
    require = {k: v for k, v in skipped.require.items() if k not in nxt.remove}
    require_dev = {k: v for k, v in skipped.require_dev.items() if k not in nxt.remove_dev}
    remove = [r for r in dict.fromkeys(skipped.remove + nxt.remove) if r not in nxt.require]
    remove_dev = [r for r in dict.fromkeys(skipped.remove_dev + nxt.remove_dev) if r not in nxt.require_dev]
    rectors = list(dict.fromkeys(skipped.rectors + nxt.rectors))
    note = f"[Gộp từ chặng {skipped.name}, bị bỏ qua{': ' + reason if reason else ''}]"
    return Hop(name=nxt.name, php=max(skipped.php, nxt.php, key=_ver), remove=remove, remove_dev=remove_dev,
               require={**require, **nxt.require}, require_dev={**require_dev, **nxt.require_dev},
               composer_update=skipped.composer_update or nxt.composer_update,
               rector=rectors[0] if len(rectors) == 1 else (rectors or None),
               migrate_phpunit=skipped.migrate_phpunit or nxt.migrate_phpunit, gates=nxt.gates,
               hints="\n".join(x for x in (note, skipped.hints.strip(), nxt.hints.strip()) if x),
               merged_from=skipped.merged_from + [skipped.name] + nxt.merged_from)


@dataclass
class Plan:
    name: str
    source: Path
    start_ref: str
    compose_file: Path
    tools_dir: Path
    protected: list[str]
    accepted_diffs_file: str
    env: dict
    gate_cfg: GateConfig
    hops: list[Hop]
    path: Path | None = None
    bundled_tools: bool = False
    skip_insecure: bool = True                       # bỏ qua chặng mà Composer từ chối cài framework vì lỗ hổng chưa vá
    characterization: bool = True                    # false = người dùng bỏ qua test đối chiếu → bỏ gate characterization
    framework_packages: list[str] = field(default_factory=lambda: ["laravel/framework"])     # tools_dir mặc định (~/.tms-upgrade/tools) → harness tự cài Rector

    @classmethod
    def load(cls, path: Path) -> "Plan":
        path = Path(path).expanduser().resolve()
        d = tomllib.loads(path.read_text())
        base = path.parent
        p, g = d["project"], d["gates"]
        rel = lambda v: (base / Path(v).expanduser()).resolve()  # noqa: E731 - đường dẫn tính từ thư mục chứa plan
        return cls(
            name=p["name"], source=rel(p["source"]), start_ref=p["start_ref"],
            compose_file=rel(p["compose_file"]) if p.get("compose_file") else paths.BUNDLED_COMPOSE,
            tools_dir=rel(p["tools_dir"]) if p.get("tools_dir") else paths.tools_dir(),
            protected=p["protected"], accepted_diffs_file=p["accepted_diffs_file"], env=p.get("env", {}),
            gate_cfg=GateConfig(characterization_dir=g["characterization_dir"], golden_dir=g["golden_dir"],
                                compile_commands=g.get("compile_commands", ["route:cache", "view:cache"]),
                                smoke_login=g.get("smoke_login", {}), smoke_pages=g.get("smoke_pages", [])),
            hops=[Hop(**{**h, "gates": [g for g in h.get("gates", ALL_GATES) if p.get("characterization", True) or g != "characterization"]})
                  for h in d["hops"]],
            path=path, bundled_tools=not p.get("tools_dir"),
            skip_insecure=bool(p.get("skip_insecure_framework", True)),
            characterization=bool(p.get("characterization", True)),
            framework_packages=list(p.get("framework_packages", ["laravel/framework"])),
        )


@dataclass
class HopReport:
    name: str
    php: str
    status: str = "pending"      # passed | fixed_by_agent | needs_human | needs_agent
    seconds: float = 0.0
    steps: list[tuple[str, bool, str]] = field(default_factory=list)
    gates: list = field(default_factory=list)
    agent: dict | None = None
    commit: str = ""
    note: str = ""
    blocked: dict | None = None


class Pipeline:
    def __init__(self, plan: Plan, run_dir: Path, agent_mode: str, budget, effort: str, start_ref: str | None,
                 agent_opts: dict | None = None):
        self.plan, self.run_dir, self.agent_mode, self.budget, self.effort = plan, run_dir, agent_mode, budget, effort
        self.agent_opts = agent_opts or {}
        self.start_ref = start_ref or plan.start_ref
        self.reports: list[HopReport] = []
        self.findings: list[dict] = []
        self.accepted: list[dict] = []
        self.rejected: list[dict] = []
        self.status = RunStatus(run_dir)
        self.resumed = False
        self._rector_checked = False

    # ------------------------------------------------------------------ setup

    def setup(self) -> None:
        import subprocess  # noqa: PLC0415
        if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
            raise SystemExit("✗ Docker daemon không chạy — khởi động Docker rồi chạy lại.")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        run_id = self.run_dir.name
        self.status.update(run_id=run_id, plan=str(self.plan.path or ""), project=self.plan.name, run_dir=str(self.run_dir),
                           agent=self.agent_mode, start_ref=self.start_ref, pid=os.getpid(), state="running",
                           phase="setup", workspace=str(self.run_dir / "app"))
        compose_env = DockerEnv.compose_env_from(self.plan.env)
        if self.resumed:
            print(f"▶ Chạy tiếp trên workspace có sẵn: {self.run_dir / 'app'}", flush=True)
            self.ws = Workspace(self.run_dir / "app", self.plan.protected)
            self.ws.snapshot_protected()
            self.env = DockerEnv(self.plan.compose_file, f"uh-{run_id}".lower(), self.ws.path, self.plan.tools_dir, compose_env)
            return
        print(f"▶ Workspace: clone {self.plan.source} @ {self.start_ref}", flush=True)
        self.ws = Workspace.clone(self.plan.source, self.start_ref, self.run_dir / "app",
                                  f"harness/{run_id}", self.plan.protected)
        self.env = DockerEnv(self.plan.compose_file, f"uh-{run_id}".lower(), self.ws.path, self.plan.tools_dir, compose_env)
        env_file = self.ws.path / ".env"
        text = (self.ws.path / ".env.example").read_text()
        for k, v in self.plan.env.items():  # artisan serve không truyền env của container → phải nằm trong .env
            text = re.sub(rf"^{k}=.*$", f"{k}={v}", text, flags=re.M) if re.search(rf"^{k}=", text, re.M) else text + f"\n{k}={v}"
        env_file.write_text(text)

    def _step(self, rep: HopReport, label: str, cmd: str, timeout: int = 900, with_db: bool = False) -> bool:
        r = self.env.sh(cmd, timeout=timeout, with_db=with_db)
        self._last_output = r.output
        rep.steps.append((label, r.ok, truncate(r.output, 4000)))
        print(f"    {'✓' if r.ok else '✗'} {label}", flush=True)
        return r.ok

    def deterministic_steps(self, hop: Hop, rep: HopReport, first: bool) -> None:
        b = self.env.build(hop.php)
        rep.steps.append((f"docker build PHP {hop.php}", b.ok, truncate(b.output, 2000)))
        print(f"    {'✓' if b.ok else '✗'} docker build PHP {hop.php}", flush=True)
        if not b.ok:
            raise RuntimeError(f"Không build được image PHP {hop.php}:\n{truncate(b.output, 1500)}")
        if hop.rectors and self.plan.bundled_tools and not self._rector_checked:
            self._rector_checked = True
            if not paths.rector_installed(self.plan.tools_dir):
                self._step(rep, "cài Rector (một lần, vào ~/.tms-upgrade/tools)",
                           "cd /tools/rector && composer install --no-progress --no-interaction -q 2>&1", with_db=False)
        if first:
            self._step(rep, "composer install (theo lock)", "composer install --no-progress --no-interaction 2>&1")
            self._step(rep, "key:generate", "php artisan key:generate --force 2>&1")
        q = lambda items: " ".join(shlex.quote(i) for i in items)  # noqa: E731
        if hop.remove:
            self._step(rep, "composer remove", f"composer remove --no-update -q {q(hop.remove)} 2>&1")
        if hop.remove_dev:
            self._step(rep, "composer remove --dev", f"composer remove --dev --no-update -q {q(hop.remove_dev)} 2>&1")
        if hop.require:
            self._step(rep, "composer require", f"composer require --no-update -q {q(f'{k}:{v}' for k, v in hop.require.items())} 2>&1")
        if hop.require_dev:
            self._step(rep, "composer require --dev", f"composer require --dev --no-update -q {q(f'{k}:{v}' for k, v in hop.require_dev.items())} 2>&1")
        if hop.require or hop.require_dev or hop.remove or hop.remove_dev or hop.composer_update:
            ok = self._step(rep, "composer update -W", "composer update -W --no-progress --no-scripts --no-interaction 2>&1")
            if not ok:
                rep.blocked = blocked_by_advisory(self._last_output, self.plan.framework_packages)
                return  # Rector cần autoload mới; để agent xử lý xung đột dependency trước
        for f in ("bootstrap/cache/packages.php", "bootstrap/cache/services.php"):
            (self.ws.path / f).unlink(missing_ok=True)
        for rc in hop.rectors:
            self._step(rep, f"rector ({rc})", f"/tools/rector/vendor/bin/rector process --config /tools/rector/{rc} --no-progress-bar 2>&1")
            self.ws.restore_protected()  # Rector không được đụng tới characterization test
        if hop.migrate_phpunit:
            self._step(rep, "phpunit --migrate-configuration", "vendor/bin/phpunit --migrate-configuration 2>&1; rm -f phpunit.xml.bak")

    # ------------------------------------------------------------------ agent

    def decisions(self, hop: Hop) -> tuple[dict, str]:
        """(gate được bỏ qua → lý do, chỉ dẫn của người dùng) cho chặng này — từ decisions.json (UI ghi)."""
        d = read_json(self.run_dir / "decisions.json") or {}
        waived = {w["gate"]: w.get("reason", "") for w in (d.get("waivers") or {}).get(hop.name, []) if w.get("gate") in hop.gates}
        return waived, ((d.get("instructions") or {}).get(hop.name) or "").strip()

    def effective_gates(self, hop: Hop) -> list[str]:
        waived, _ = self.decisions(hop)
        return [g for g in hop.gates if g not in waived]

    def run_hop_gates(self, hop: Hop, stop_on_fail: bool = True) -> list:
        waived, _ = self.decisions(hop)
        res = run_gates(self.effective_gates(hop), self.env, self.ws, self.plan.gate_cfg, stop_on_fail=stop_on_fail)
        for g in hop.gates:
            if g in waived:
                res.append(GateResult(g, True, f"Bỏ qua theo quyết định của người dùng — {waived[g] or 'chấp nhận rủi ro'}", waived=True))
                print(f"    [BỎ QUA] {g}: theo quyết định của người dùng", flush=True)
        return res

    def agent_task(self, hop: Hop, rep: HopReport) -> str:
        steps = "\n".join(f"- [{'OK' if ok else 'LỖI'}] {label}" + (f"\n```\n{out}\n```" if not ok else "")
                          for label, ok, out in rep.steps)
        prev = "\n".join(f"- ({f['kind']}) {f['text']}" for f in self.findings) or "(chưa có)"
        waived, instruction = self.decisions(hop)
        user = ""
        if instruction:
            user += f"## CHỈ DẪN CỦA NGƯỜI DÙNG (ưu tiên cao nhất — làm theo, vẫn giữ các nguyên tắc bắt buộc)\n{instruction}\n\n"
        if waived:
            user += ("## Gate người dùng đã cho BỎ QUA ở chặng này (không cần sửa, không chạy)\n"
                     + "\n".join(f"- {g}: {r or 'chấp nhận rủi ro'}" for g, r in waived.items()) + "\n\n")
        return f"""# Bước nâng cấp: {hop.name} (PHP {hop.php})

{user}
## Các bước harness đã chạy
{steps}

## Gate cần XANH (theo thứ tự): {', '.join(self.effective_gates(hop))}
Kết quả hiện tại:
{format_results(rep.gates)}

## Gợi ý từ kế hoạch nâng cấp
{hop.hints or '(không có)'}

## Phát hiện từ các bước trước
{prev}

File được bảo vệ (không được sửa): {', '.join(self.plan.protected)}.
Khác biệt chấp nhận được nằm trong {self.plan.accepted_diffs_file} (ACCEPTED_DIFFS) — chỉ thêm qua công cụ đề xuất khác biệt (người duyệt)."""

    def run_agent(self, hop: Hop, rep: HopReport):
        if self.agent_mode == "claude-code":
            from .agent_cc import ClaudeCodeAgent
            agent = ClaudeCodeAgent(self.env, self.ws, self.plan.gate_cfg, self.effective_gates(hop), self.plan.accepted_diffs_file,
                                    self.budget, self.run_dir / f"trajectory-{hop.name}.jsonl", self.run_dir,
                                    effort=self.effort, **self.agent_opts)
            out = agent.run(self.agent_task(hop, rep), hop.name)
        else:
            from .agent import FixerAgent  # import muộn: chế độ --agent none không cần SDK/API key
            agent = FixerAgent(self.env, self.ws, self.plan.gate_cfg, self.effective_gates(hop), self.plan.accepted_diffs_file,
                               self.budget, self.run_dir / f"trajectory-{hop.name}.json", effort=self.effort)
            out = agent.run(self.agent_task(hop, rep))
        self.findings += out.findings
        self.accepted += [{**d, "hop": hop.name} for d in out.accepted_diffs]
        self.rejected += [{**d, "hop": hop.name} for d in out.rejected_diffs]
        rep.agent = {"status": out.status, "summary": out.summary, "steps": out.steps, "cost_usd": round(out.cost_usd, 3),
                     "accepted_diffs": len(out.accepted_diffs), "rejected_diffs": len(out.rejected_diffs),
                     "options": getattr(out, "options", [])}
        print(f"    🤖 agent: {out.status} — {out.steps} bước, ~${out.cost_usd:.2f} — {out.summary}", flush=True)
        return out

    # ------------------------------------------------------------------ main

    # ------------------------------------------------------------------ resume

    def load_previous(self) -> tuple[list[str], str | None]:
        """Đọc run cũ: trả về (hop đã commit, hop đang dở). Hop đã commit giữ trong báo cáo."""
        prev = read_json(self.run_dir / "report.json") or {}
        self.findings = prev.get("findings", [])
        self.accepted = prev.get("accepted_diffs", [])
        self.rejected = prev.get("rejected_diffs", [])
        done, stuck = [], None
        for h in prev.get("hops", []):
            rep = HopReport(h["name"], h["php"], h["status"], h.get("seconds", 0.0),
                            [(lbl, ok, "") for lbl, ok in h.get("steps", [])],
                            [GateResult(**g) for g in h.get("gates", [])], h.get("agent"), h.get("commit", ""),
                            h.get("note", ""), h.get("blocked"))
            if rep.commit or rep.status == "skipped_insecure":
                self.reports.append(rep)
                done.append(rep.name)
            elif stuck is None and rep.status in ("needs_human", "needs_agent"):
                stuck = rep.name  # bước tự động đã chạy xong ở lần trước → chỉ chạy lại gate
        self.resumed = True
        return done, stuck

    def run(self, only: list[str] | None = None, resume: bool = False) -> bool:
        skip_steps_for = None
        done: list[str] = []
        if resume:
            done, skip_steps_for = self.load_previous()
        self.setup()
        if not self.plan.characterization:
            note = ("Không có test đối chiếu (người dùng bỏ qua): harness KHÔNG kiểm được thay đổi hành vi nghiệp vụ so với bản gốc — "
                    "chỉ kiểm tra khởi động app, cú pháp, hàm sắp bỏ, cache, mở thử trang trên server thật, bảo mật package. "
                    "Cần kiểm thử nghiệp vụ thủ công trước khi triển khai.")
            if not any(f.get("text") == note for f in self.findings):
                self.findings.append({"kind": "risk", "text": note})
            print("  ⚠ Đã bỏ qua test đối chiếu — không có bước so với bản gốc", flush=True)
        selected = [h for h in self.plan.hops if not only or h.name in only]
        skipped_before = {r.name: r for r in self.reports if r.status == "skipped_insecure"}
        hops, carry = [], None
        for h in selected:  # chặng đã bỏ qua ở lần chạy trước → gộp lại vào chặng kế tiếp
            if h.name in skipped_before:
                carry = merge_hops(carry, h) if carry else h
                continue
            if carry:
                h, carry = merge_hops(carry, h, skipped_before[carry.merged_from[0] if carry.merged_from else carry.name].note), None
            if h.name not in done:
                hops.append(h)
        self.status.update(phase="hops", plan_hops=[h.name for h in self.plan.hops], selected_hops=[h.name for h in hops])
        for name in done:
            self.status.set_hop(name, status=next(r.status for r in self.reports if r.name == name))
        ok = False
        try:
            i = -1
            while i + 1 < len(hops):
                i += 1
                hop = hops[i]
                rep = HopReport(hop.name, hop.php)
                if hop.merged_from:
                    rep.note = f"Gộp thêm chặng bị bỏ qua: {', '.join(hop.merged_from)}"
                    print(f"  (gộp từ chặng bị bỏ qua: {', '.join(hop.merged_from)})", flush=True)
                self.reports.append(rep)
                print(f"\n━━ Hop {i + 1}/{len(hops)}: {hop.name} (PHP {hop.php}) ━━", flush=True)
                t0 = time.time()
                if hop.name == skip_steps_for:
                    print("  (chạy tiếp: bỏ qua bước tự động — đã chạy ở lần trước, giữ nguyên chỉnh sửa của người)", flush=True)
                    self.status.set_hop(hop.name, php=hop.php, status="running", step="build")
                    b = self.env.build(hop.php)
                    rep.steps.append((f"docker build PHP {hop.php} (chạy tiếp)", b.ok, truncate(b.output, 2000)))
                    if not b.ok:
                        raise RuntimeError(f"Không build được image PHP {hop.php}")
                    if self.plan.skip_insecure and (hop.require or hop.require_dev or hop.remove or hop.composer_update):
                        # Chạy thử composer (không ghi gì): chặng dừng ở lần trước có thể là do framework bị chặn vì lỗ hổng
                        r = self.env.sh("composer update -W --dry-run --no-progress --no-scripts --no-interaction 2>&1",
                                        timeout=900, with_db=False)
                        rep.blocked = None if r.ok else blocked_by_advisory(r.output, self.plan.framework_packages)
                        if rep.blocked:
                            print("  (composer chạy thử: framework bị chặn vì lỗ hổng chưa vá)", flush=True)
                else:
                    self.status.set_hop(hop.name, php=hop.php, status="running", step="deterministic")
                    self.deterministic_steps(hop, rep, first=(i == 0 and not self.resumed))
                if rep.blocked and self.plan.skip_insecure:
                    b = rep.blocked
                    why = (f"Composer từ chối cài {b['package']} {b['constraint']}: mọi bản khớp đều có lỗ hổng bảo mật chưa vá "
                           f"({', '.join(b['advisories'][:6]) or 'advisory'}).")
                    rep.seconds = time.time() - t0
                    if i + 1 < len(hops):
                        self.ws.git("reset", "-q", "--hard", "HEAD")   # bỏ thay đổi composer.json/lock của chặng này
                        self.ws.git("clean", "-q", "-fd")
                        nxt = hops[i + 1]
                        hops[i + 1] = merge_hops(hop, nxt, why)
                        rep.status, rep.note = "skipped_insecure", f"{why} Bỏ qua, gộp vào chặng {nxt.name}."
                        self.findings.append({"kind": "decision", "text": f"Bỏ qua chặng {hop.name}: {why} Không cài bản có lỗ hổng — "
                                              f"nhảy thẳng sang chặng {nxt.name} (gộp các thay đổi package, Rector, gợi ý)."})
                        self.status.set_hop(hop.name, status=rep.status, seconds=round(rep.seconds), note=rep.note, blocked=b)
                        print(f"  ⏭ {hop.name}: bỏ qua — {why} → gộp vào {nxt.name}", flush=True)
                        continue
                    rep.status, rep.note = "needs_human", f"{why} Đây là chặng cuối, không còn chặng nào để gộp vào."
                    self.status.set_hop(hop.name, status=rep.status, seconds=round(rep.seconds), note=rep.note, blocked=b)
                    self.status.update(state="needs_human", message=f"Chặng {hop.name} bị chặn vì lỗ hổng chưa vá và là chặng cuối — "
                                       f"cần chọn đích khác (vd major cao hơn)")
                    print(f"  ⛔ {hop.name}: {rep.note}", flush=True)
                    return False
                print("  Gate:", flush=True)
                self.status.set_hop(hop.name, step="gates")
                rep.gates = self.run_hop_gates(hop)
                green = all(g.ok for g in rep.gates) and len(rep.gates) == len(hop.gates)
                self.status.set_hop(hop.name, gates=[{"name": g.name, "ok": g.ok, "summary": g.summary, "waived": g.waived}
                                                     for g in rep.gates])
                if not green and self.agent_mode != "none":
                    print("  Agent sửa lỗi:", flush=True)
                    self.status.set_hop(hop.name, step="agent", trajectory=str(self.run_dir / f"trajectory-{hop.name}.jsonl"))
                    self.run_agent(hop, rep)
                    print("  Harness kiểm chứng lại toàn bộ gate:", flush=True)
                    self.status.set_hop(hop.name, step="verify", agent=rep.agent)
                    rep.gates = self.run_hop_gates(hop, stop_on_fail=False)
                    green = all(g.ok for g in rep.gates)
                    rep.status = "fixed_by_agent" if green else "needs_human"
                elif not green:
                    rep.status = "needs_agent"
                else:
                    rep.status = "passed"
                rep.seconds = time.time() - t0
                self.status.set_hop(hop.name, status=rep.status, seconds=round(rep.seconds), agent=rep.agent,
                                    gates=[{"name": g.name, "ok": g.ok, "summary": g.summary, "waived": g.waived} for g in rep.gates])
                if not green:
                    print(f"  ⛔ Dừng ở hop {hop.name}: {rep.status}. Workspace giữ nguyên để người xem: {self.ws.path}", flush=True)
                    self.status.update(state=rep.status, message=f"Dừng ở hop {hop.name}: {rep.status}")
                    return False
                waived, _ = self.decisions(hop)
                if waived:
                    rep.note = (rep.note + " " if rep.note else "") + "Bỏ qua bước kiểm tra theo quyết định người dùng: " + \
                        "; ".join(f"{g} ({r or 'chấp nhận rủi ro'})" for g, r in waived.items())
                    for g, r in waived.items():
                        text = f"Chặng {hop.name}: bỏ qua bước kiểm tra '{g}' theo quyết định của người dùng — {r or 'chấp nhận rủi ro'}."
                        if not any(f.get("text") == text for f in self.findings):
                            self.findings.append({"kind": "risk", "text": text})
                rep.commit = self.ws.commit(f"harness: {hop.name} (PHP {hop.php})\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>",
                                            tag=f"hop-{hop.name}")
                self.status.set_hop(hop.name, commit=rep.commit, step="done")
                print(f"  ✅ {hop.name}: {rep.status} → commit {rep.commit} ({rep.seconds:.0f}s)", flush=True)
            ok = True
            self.status.update(state="done", message="Tất cả hop đã xanh và commit")
            return True
        except BaseException as e:
            stopped = isinstance(e, (KeyboardInterrupt, SystemExit))
            if self.reports and self.reports[-1].status == "pending":
                self.reports[-1].status = "stopped" if stopped else "error"
                self.status.set_hop(self.reports[-1].name, status=self.reports[-1].status)
            self.status.update(state="stopped" if stopped else "error", message=f"{type(e).__name__}: {e}"[:1000])
            raise
        finally:
            self.write_report()
            self.env.down()
            self.status.update(finished=datetime.now().isoformat(timespec="seconds"), ok=ok)

    # ------------------------------------------------------------------ report

    def write_report(self) -> None:
        L = [f"# Báo cáo nâng cấp — {self.plan.name}", "",
             f"Run: `{self.run_dir.name}` · bắt đầu từ `{self.start_ref}` · agent: `{self.agent_mode}` · {datetime.now():%Y-%m-%d %H:%M}", "",
             "## Kết quả từng hop", "", "| Hop | PHP | Kết quả | Thời gian | Agent | Commit |", "|---|---|---|---|---|---|"]
        icon = {"passed": "✅ tự động", "fixed_by_agent": "✅ agent sửa", "needs_agent": "⏸ cần agent", "needs_human": "⛔ cần người",
                "skipped_insecure": "⏭ bỏ qua (lỗ hổng chưa vá)"}
        for r in self.reports:
            a = f"{r.agent['steps']} lượt, ~${r.agent['cost_usd']}" if r.agent else "—"
            L.append(f"| {r.name} | {r.php} | {icon.get(r.status, r.status)} | {r.seconds:.0f}s | {a} | `{r.commit or '-'}` |")
        total_cost = sum(r.agent["cost_usd"] for r in self.reports if r.agent)
        L += ["", f"Tổng chi phí agent (ước tính): **${total_cost:.2f}**", ""]
        for r in self.reports:
            L += [f"## {r.name}", ""] + ([f"> {r.note}", ""] if r.note else []) + ["Bước có tính quyết định:"]
            L += [f"- {'✓' if ok else '✗'} {label}" for label, ok, _ in r.steps]
            L += ["", "Gate:"] + [f"- {'✓' if g.ok else '✗'} {g.name}: {g.summary}" for g in r.gates]
            if r.agent:
                L += ["", f"Agent: **{r.agent['status']}** — {r.agent['summary']}"]
            failed = [g for g in r.gates if not g.ok]
            if failed:
                L += ["", "<details><summary>Chi tiết gate đỏ</summary>", "", "```", truncate(format_results(failed), 6000), "```", "</details>"]
            L.append("")
        if self.findings:
            L += ["## Phát hiện (agent ghi nhận)", ""] + [f"- **{f['kind']}**: {f['text']}" for f in self.findings] + [""]
        if self.accepted or self.rejected:
            L += ["## Khác biệt đề xuất chấp nhận", "", "| Hop | Duyệt | Lý do | Regex |", "|---|---|---|---|"]
            L += [f"| {d['hop']} | ✅ | {d['reason']} | `{d['pattern']}` |" for d in self.accepted]
            L += [f"| {d['hop']} | ❌ | {d['reason']} | `{d['pattern']}` |" for d in self.rejected]
            L.append("")
        (self.run_dir / "report.md").write_text("\n".join(L))
        (self.run_dir / "report.json").write_text(json.dumps(
            {"hops": [{**r.__dict__, "steps": [s[:2] for s in r.steps], "gates": [g.__dict__ for g in r.gates]} for r in self.reports],
             "findings": self.findings, "accepted_diffs": self.accepted, "rejected_diffs": self.rejected},
            ensure_ascii=False, indent=1, default=str))
        print(f"\n📄 Báo cáo: {self.run_dir / 'report.md'}", flush=True)
