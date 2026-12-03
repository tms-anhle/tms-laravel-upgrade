"""Cửa kiểm tra (gate) sau mỗi bước nâng cấp. Harness tự chạy — KHÔNG tin agent tự báo "đã xong"."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from .env import DockerEnv, Workspace, truncate

APP_PHP_DIRS = "app config database routes resources/views"


# phpunit.xml của nhiều dự án ép DB khi test (vd DB_CONNECTION=sqlite, DB_DATABASE=:memory:). Harness chạy test trên
# MySQL trong Docker → dùng bản cấu hình tạm đã bỏ các dòng <env>/<server> DB_*, xoá ngay sau khi chạy.
_PHPUNIT_PREP = ('c=phpunit.xml; [ -f "$c" ] || c=phpunit.xml.dist; o=; '
                 'if [ -f "$c" ] && grep -Eq \'<(env|server) name="DB_\' "$c"; then '
                 'sed -E \'/<(env|server) name="DB_[A-Z_]+"/d\' "$c" > .phpunit.tms.xml; o="-c .phpunit.tms.xml"; fi; ')
_PHPUNIT_DONE = 'rc=$?; rm -f .phpunit.tms.xml; (exit $rc)'


def test_cmd(test_dir: str) -> str:
    """Lệnh chạy test cho mọi phiên bản Laravel: `php artisan test` (Laravel 7+), nếu không có hoặc phải dùng cấu hình
    tạm thì `vendor/bin/phpunit`. Luôn chạy trên DB MySQL của harness."""
    return ("{ " + _PHPUNIT_PREP +
            f"if [ -z \"$o\" ] && php artisan list --raw 2>/dev/null | grep -q '^test '; then php artisan test {test_dir}; "
            f"else vendor/bin/phpunit $o {test_dir}; fi; " + _PHPUNIT_DONE + "; }")


def phpunit_cmd(args: str) -> str:
    """vendor/bin/phpunit với cùng cấu hình DB như test_cmd."""
    return "{ " + _PHPUNIT_PREP + f"vendor/bin/phpunit $o {args}; " + _PHPUNIT_DONE + "; }"


def tests_summary(output: str) -> str:
    """Dòng tổng kết của artisan test ("Tests: …") hoặc PHPUnit ("OK (…)" / "Tests: …, Failures: …")."""
    m = re.search(r"Tests:\s+(.*)", output) or re.search(r"^OK \((.*)\)", output, re.M)
    return m.group(1).strip() if m else ""


@dataclass
class GateResult:
    name: str
    ok: bool
    summary: str
    details: str = ""
    waived: bool = False          # người dùng cho bỏ qua bước này ở chặng này (chấp nhận rủi ro)


@dataclass
class GateConfig:
    characterization_dir: str
    golden_dir: str
    compile_commands: list[str] = field(default_factory=lambda: ["route:cache", "view:cache"])
    smoke_login: dict = field(default_factory=dict)   # {"email": ..., "password": ...}
    smoke_pages: list[str] = field(default_factory=list)


def _error_lines(ws: Workspace) -> str:
    """Lỗi duy nhất trong laravel.log (ngữ cảnh rất có ích khi snapshot trả 500)."""
    log = ws.path / "storage/logs/laravel.log"
    if not log.exists():
        return ""
    seen = []
    for m in re.finditer(r"^\[[^\]]+\] \w+\.ERROR: (.{0,300})", log.read_text(errors="replace"), re.M):
        msg = m.group(1).split(' {"')[0]
        if msg not in seen:
            seen.append(msg)
    return "\n".join(seen)


def gate_boot(env: DockerEnv, ws: Workspace, cfg: GateConfig) -> GateResult:
    for f in ("bootstrap/cache/packages.php", "bootstrap/cache/services.php"):
        (ws.path / f).unlink(missing_ok=True)  # cache cũ (namespace package đổi) làm app không boot
    r = env.sh("php artisan package:discover --no-ansi 2>&1", with_db=False)
    return GateResult("boot", r.ok, "App boot OK" if r.ok else "App không boot được", "" if r.ok else truncate(r.output, 6000))


def gate_characterization(env: DockerEnv, ws: Workspace, cfg: GateConfig) -> GateResult:
    golden = ws.path / cfg.golden_dir
    for f in golden.glob("*.actual.txt"):
        f.unlink()
    log = ws.path / "storage/logs/laravel.log"
    if log.exists():
        log.write_text("")
    r = env.sh(f"{test_cmd(cfg.characterization_dir)} 2>&1", timeout=900)
    actual = sorted(golden.glob("*.actual.txt"))
    if r.ok and not actual:
        return GateResult("characterization", True, f"Khớp golden ({tests_summary(r.output) or 'pass'})")

    parts = []
    if actual:
        parts.append(f"{len(actual)} snapshot khác golden: " + ", ".join(a.name.removesuffix('.actual.txt') for a in actual))
        budget = 9000
        for a in actual:
            g = golden / a.name.replace(".actual.txt", ".txt")
            diff = "".join(difflib.unified_diff(
                g.read_text(errors="replace").splitlines(True), a.read_text(errors="replace").splitlines(True),
                fromfile=f"golden/{g.name}", tofile=f"actual/{a.name}", n=2))
            diff = truncate(diff, 2500)
            if budget - len(diff) < 0:
                parts.append("... (còn diff khác — đọc file .actual.txt trong thư mục golden)")
                break
            budget -= len(diff)
            parts.append(diff)
    else:
        parts.append("Test lỗi trước khi so snapshot (exception):\n" + truncate(r.output, 5000))
    errors = _error_lines(ws)
    if errors:
        parts.append("Lỗi trong storage/logs/laravel.log:\n" + truncate(errors, 3000))
    return GateResult("characterization", False, f"{len(actual)} snapshot khác / test lỗi", "\n\n".join(parts))


def gate_lint(env: DockerEnv, ws: Workspace, cfg: GateConfig) -> GateResult:
    r = env.sh(f"find {APP_PHP_DIRS} -name '*.php' -print0 2>/dev/null | xargs -0 -n1 php -l 2>&1 | grep -v '^No syntax errors' || true",
               with_db=False)
    bad = r.output.strip()
    return GateResult("lint", not bad, "php -l sạch" if not bad else "Lỗi cú pháp", truncate(bad, 4000))


def gate_deprecations(env: DockerEnv, ws: Workspace, cfg: GateConfig) -> GateResult:
    flag = ("$(vendor/bin/phpunit --version 2>/dev/null | grep -Eq 'PHPUnit ([1-9][0-9])\\.' && echo --display-deprecations)")
    target = cfg.characterization_dir if (ws.path / cfg.characterization_dir).is_dir() else ""  # bỏ qua test đối chiếu → cả bộ test
    r = env.sh(f"{phpunit_cmd(f'{flag} {target}')} 2>&1", timeout=900)
    app_code = r"/app/(app|config|database|routes|resources)/\S+"
    lines = r.output.splitlines()
    found = set()
    for i, ln in enumerate(lines):
        # PHPUnit 10+: "1) /app/config/database.php:62" rồi nội dung ở dòng kế tiếp
        m = re.match(rf"^\d+\) ({app_code})$", ln.strip())
        if m and i + 1 < len(lines):
            found.add(f"{m.group(1)}: {lines[i + 1].strip()}")
        # PHP display_errors: "Deprecated: ... in /app/config/database.php on line 62"
        elif "eprecat" in ln and re.search(app_code, ln):
            found.add(ln.strip())
    app_lines = sorted(found)
    return GateResult("deprecations", not app_lines,
                      "0 deprecation từ code app" if not app_lines else f"{len(app_lines)} deprecation từ code app",
                      "\n".join(app_lines[:30]))


def gate_compile(env: DockerEnv, ws: Workspace, cfg: GateConfig) -> GateResult:
    script = "; ".join(
        f'php artisan {c} >/tmp/o 2>&1 && echo "OK   {c}" || {{ echo "FAIL {c}"; tail -15 /tmp/o; }}' for c in cfg.compile_commands)
    r = env.sh(script + "; php artisan optimize:clear >/dev/null 2>&1", with_db=False)
    ok = "FAIL" not in r.output
    return GateResult("compile", ok, "cache route/view OK" if ok else "Lỗi khi cache/compile", "" if ok else truncate(r.output, 4000))


def gate_smoke(env: DockerEnv, ws: Workspace, cfg: GateConfig) -> GateResult:
    """Chạy server thật (session file, debugbar theo .env) — bắt lỗi môi trường mà test không thấy."""
    login = cfg.smoke_login
    pages = " ".join(cfg.smoke_pages)
    script = f"""
php artisan migrate:fresh --seed --force >/tmp/m 2>&1 || {{ echo "FAIL migrate"; tail -5 /tmp/m; }}
php artisan serve --host=127.0.0.1 --port=8000 >/tmp/serve.log 2>&1 &
for i in 1 2 3 4 5 6 7 8 9 10; do curl -s -o /dev/null http://127.0.0.1:8000/login && break; sleep 1; done
J=/tmp/cj; T=$(curl -s -c $J http://127.0.0.1:8000/login | grep -o 'name="_token" value="[^"]*' | head -1 | sed 's/.*value="//')
echo "GET /login $(curl -s -o /dev/null -w %{{http_code}} http://127.0.0.1:8000/login)"
echo "POST /login $(curl -s -o /dev/null -w %{{http_code}} -b $J -c $J --data-urlencode "_token=$T" --data-urlencode "email={login.get('email','')}" --data-urlencode "password={login.get('password','')}" http://127.0.0.1:8000/login)"
for u in {pages}; do echo "GET $u $(curl -s -o /dev/null -w %{{http_code}} -b $J http://127.0.0.1:8000$u)"; done
"""
    r = env.sh(script, timeout=300)
    expected = {"GET /login": "200", "POST /login": "302", **{f"GET {p}": "200" for p in cfg.smoke_pages}}
    got = dict(ln.rsplit(" ", 1) for ln in r.output.splitlines() if re.match(r"^(GET|POST) \S+ \d{3}$", ln))
    bad = [f"{k}: {got.get(k, '???')} (cần {v})" for k, v in expected.items() if got.get(k) != v]
    details = ""
    if bad:
        details = "\n".join(bad) + "\n\n" + truncate(r.output, 2000)
        errors = _error_lines(ws)
        if errors:
            details += "\n\nLỗi trong laravel.log:\n" + truncate(errors, 2000)
    return GateResult("smoke", not bad, f"server thật: {len(expected) - len(bad)}/{len(expected)} OK", details)


def gate_audit(env: DockerEnv, ws: Workspace, cfg: GateConfig) -> GateResult:
    r = env.sh("composer audit --no-interaction 2>&1", with_db=False)
    return GateResult("audit", r.ok, "Không có advisory" if r.ok else "Còn advisory bảo mật", "" if r.ok else truncate(r.output, 3000))


GATES = {
    "boot": gate_boot, "characterization": gate_characterization, "lint": gate_lint,
    "deprecations": gate_deprecations, "compile": gate_compile, "smoke": gate_smoke, "audit": gate_audit,
}


def run_gates(names: list[str], env: DockerEnv, ws: Workspace, cfg: GateConfig, stop_on_fail: bool = True) -> list[GateResult]:
    """Chạy lần lượt; mặc định dừng ở gate đỏ đầu tiên để agent tập trung sửa một chỗ."""
    results = []
    for n in names:
        res = GATES[n](env, ws, cfg)
        results.append(res)
        print(f"    [{'PASS' if res.ok else 'FAIL'}] {n}: {res.summary}", flush=True)
        if not res.ok and stop_on_fail:
            break
    return results


def format_results(results: list[GateResult]) -> str:
    out = []
    for r in results:
        out.append(f"[{'PASS' if r.ok else 'FAIL'}] {r.name}: {r.summary}")
        if not r.ok and r.details:
            out.append(r.details)
    return "\n".join(out)
