#!/usr/bin/env python3
"""Bước 0 - Khảo sát dự án Laravel trước khi nâng cấp (影響調査).

Đọc composer.json/lock, hỏi Packagist xem từng package trực tiếp đã có bản hỗ trợ
Laravel đích chưa, đếm quy mô code/test, rồi xuất báo cáo Markdown.

Dùng: tms-upgrade survey <repo> --target-laravel 13 --target-php 8.5 > 00-survey.md
Chỉ dùng thư viện chuẩn. Chỉ gửi TÊN package công khai lên Packagist, không gửi source code.
"""
import argparse
import json
import pathlib
import re
import sys
import urllib.request
from datetime import date

# Lộ trình bắt buộc: Laravel chỉ hỗ trợ nâng cấp từng major một
LARAVEL_MIN_PHP = {6: "7.2", 7: "7.2", 8: "7.3", 9: "8.0", 10: "8.1", 11: "8.2", 12: "8.2", 13: "8.3"}
# Kiến thức nghiệp vụ: package đã biết cách xử lý khi nâng cấp Laravel
KNOWN_REPLACEMENTS = {
    "fruitcake/laravel-cors": "bỏ — CORS có sẵn từ Laravel 9 (Illuminate\\Http\\Middleware\\HandleCors)",
    "fideloper/proxy": "bỏ — TrustProxies có sẵn từ Laravel 9",
    "facade/ignition": "spatie/laravel-ignition",
    "fx3costa/laravelchartjs": "icehouse-ventures/laravel-chartjs (fork đang bảo trì)",
    "laravel/framework": None,  # chính là đối tượng nâng cấp, không đánh giá
}
ILLUMINATE_KEYS = ("laravel/framework", "illuminate/support", "illuminate/contracts",
                   "illuminate/database", "illuminate/http", "illuminate/console")


def packagist_versions(name):
    """Lấy danh sách version stable đã giải nén từ Packagist p2 (định dạng minified)."""
    url = f"https://repo.packagist.org/p2/{name}.json"
    req = urllib.request.Request(url, headers={"User-Agent": "tms-upgrade/0.2"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)["packages"].get(name, [])
    expanded, prev = [], {}
    for entry in data:  # mỗi entry chỉ chứa phần khác so với entry trước
        cur = dict(prev)
        for k, v in entry.items():
            if v == "__unset":
                cur.pop(k, None)
            else:
                cur[k] = v
        expanded.append(cur)
        prev = cur
    return expanded


def supports_laravel(version_entry, major):
    """True nếu version này khai báo hỗ trợ Laravel `major` (qua laravel/framework hoặc illuminate/*)."""
    req = version_entry.get("require", {})
    constraints = [req[k] for k in ILLUMINATE_KEYS if k in req]
    if not constraints:
        return None  # package không phụ thuộc Laravel
    return any(re.search(rf"(?<![\d.]){major}(\.|\b)", c) for c in constraints)


def analyze_package(name, locked_version, target):
    try:
        versions = packagist_versions(name)
    except Exception as e:  # noqa: BLE001 - báo lỗi vào report thay vì dừng
        return {"name": name, "locked": locked_version, "error": str(e)}
    if not versions:
        return {"name": name, "locked": locked_version, "error": "không tìm thấy trên Packagist"}
    latest = versions[0]
    first_ok = None
    laravel_dep = False
    for v in reversed(versions):  # cũ -> mới, tìm bản đầu tiên hỗ trợ Laravel đích
        s = supports_laravel(v, target)
        if s is not None:
            laravel_dep = True
        if s:
            first_ok = v["version"]
            break
    abandoned = latest.get("abandoned")
    return {
        "name": name,
        "locked": locked_version,
        "latest": latest["version"],
        "latest_date": (latest.get("time") or "")[:10],
        "laravel_dep": laravel_dep,
        "first_ok": first_ok,
        "abandoned": abandoned,
        "meta": any("laravel" in k for k in latest.get("require", {}) if "/" in k),
    }


def verdict(p, target):
    if KNOWN_REPLACEMENTS.get(p["name"]):
        return f"🔵 thay bằng: {KNOWN_REPLACEMENTS[p['name']]}"
    if "error" in p:
        return "❓ lỗi tra cứu"
    if p["abandoned"]:
        repl = p["abandoned"] if isinstance(p["abandoned"], str) else "không có"
        return f"🔴 ABANDONED (thay thế: {repl})"
    if not p["laravel_dep"]:
        if p.get("meta"):
            return "🟡 meta-package — kiểm tra package con"
        return "⚪ không phụ thuộc Laravel"
    if not p["first_ok"]:
        return f"🔴 chưa có bản hỗ trợ L{target}"
    if p["first_ok"].lstrip("v").split(".")[0] != p["locked"].lstrip("v").split(".")[0]:
        return f"🟡 phải lên major {p['first_ok']}"
    return "🟢 OK"


def count_files(root, pattern, exclude=("vendor", "node_modules", "storage")):
    return sum(1 for f in root.rglob(pattern) if not any(part in exclude for part in f.parts))


def survey(app: pathlib.Path, target_laravel: int = 13, target_php: str = "8.5") -> tuple[str, dict]:
    """Khảo sát repo Laravel. Trả về (báo cáo Markdown, dữ liệu có cấu trúc)."""
    app = pathlib.Path(app).expanduser().resolve()
    for f in ("composer.json", "composer.lock"):
        if not (app / f).exists():
            raise FileNotFoundError(f"Không thấy {f} trong {app} — cần repo Laravel có composer.lock")
    composer = json.loads((app / "composer.json").read_text())
    lock = json.loads((app / "composer.lock").read_text())
    locked = {p["name"]: p for p in lock["packages"] + lock.get("packages-dev", [])}

    fw = locked["laravel/framework"]["version"]
    cur_major = int(fw.lstrip("v").split(".")[0])

    # PHP tối thiểu thực tế mà lock file đòi hỏi (khác với khai báo trong composer.json)
    php_floor = []
    for p in locked.values():
        m = re.search(r">=\s*(\d+\.\d+)", p.get("require", {}).get("php", ""))
        if m:
            php_floor.append((tuple(map(int, m.group(1).split("."))), p["name"]))
    php_floor.sort(reverse=True)

    direct = {**composer.get("require", {}), **composer.get("require-dev", {})}
    pkgs = [n for n in direct if "/" in n and n != "laravel/framework"]
    results = []
    for n in pkgs:
        print(f"  tra cứu {n} ...", file=sys.stderr)
        results.append(analyze_package(n, locked.get(n, {}).get("version", "?"), target_laravel))

    php_files = count_files(app, "*.php") - (count_files(app / "tests", "*.php") if (app / "tests").exists() else 0)
    blade = count_files(app, "*.blade.php")
    tests = count_files(app / "tests", "*Test.php") if (app / "tests").exists() else 0
    characterization = sorted(str(p.relative_to(app)) for p in app.glob("tests/**/Characterization") if p.is_dir())
    env_example = (app / ".env.example").read_text(errors="replace") if (app / ".env.example").exists() else ""
    db_driver = (re.search(r"^DB_CONNECTION=(\S+)", env_example, re.M) or [None, "?"])[1]

    out = []
    w = out.append
    w(f"# 影響調査レポート — {composer.get('name', app.name)}")
    w(f"\nNgày khảo sát: {date.today()} · Đích: **Laravel {target_laravel} / PHP {target_php}**\n")
    w("## 1. Hiện trạng")
    w(f"- Laravel đang chạy (theo lock): **{fw}**")
    w(f"- PHP khai báo trong composer.json: `{composer['require'].get('php')}`")
    if php_floor:
        (ver, who) = php_floor[0]
        w(f"- PHP tối thiểu THỰC TẾ theo composer.lock: **{ver[0]}.{ver[1]}** (do `{who}`)")
    w(f"- Quy mô: {php_files} file PHP (kể cả {blade} blade), {tests} file test")
    w(f"- DB (theo .env.example): `{db_driver}`")
    w(f"- Characterization test có sẵn: {', '.join(characterization) or 'không'}")
    w("\n## 2. Lộ trình bắt buộc")
    steps = list(range(cur_major + 1, target_laravel + 1))
    w("| Bước | Laravel | PHP tối thiểu |\n|---|---|---|")
    for i, m in enumerate(steps, 1):
        w(f"| {i} | {m - 1} → {m} | {LARAVEL_MIN_PHP.get(m, '?')} |")
    w(f"| {len(steps) + 1} | PHP → {target_php} | — |")
    w(f"\n## 3. Tương thích package trực tiếp (đích Laravel {target_laravel})")
    w("| Package | Đang dùng | Mới nhất | Bản đầu tiên hỗ trợ L{} | Đánh giá |".format(target_laravel))
    w("|---|---|---|---|---|")
    order = {"🔴": 0, "❓": 1, "🔵": 2, "🟡": 3, "🟢": 4, "⚪": 5}
    for p in sorted(results, key=lambda p: order.get(verdict(p, target_laravel)[0], 9)):
        p["verdict"] = verdict(p, target_laravel)
        w(f"| `{p['name']}` | {p['locked']} | {p.get('latest', '-')} ({p.get('latest_date', '')}) "
          f"| {p.get('first_ok') or '-'} | {p['verdict']} |")
    blue = [p for p in results if p["verdict"].startswith("🔵")]
    red = [p for p in results if p["verdict"].startswith("🔴")]
    yellow = [p for p in results if p["verdict"].startswith("🟡")]
    w("\n## 4. Rủi ro chính")
    w(f"- {len(red)} package chặn (🔴) chưa có hướng xử lý, {len(blue)} package cần thay thế (🔵), "
      f"{len(yellow)} package phải lên major hoặc kiểm tra thêm (🟡).")
    if tests <= 2 and not characterization:
        w("- **Gần như không có test** → bắt buộc dựng characterization test trước khi nâng cấp.")
    data = {
        "repo": str(app), "name": composer.get("name", app.name), "laravel": fw, "laravel_major": cur_major,
        "php_declared": composer["require"].get("php"),
        "php_floor": f"{php_floor[0][0][0]}.{php_floor[0][0][1]}" if php_floor else None,
        "php_floor_from": php_floor[0][1] if php_floor else None,
        "php_files": php_files, "blade_files": blade, "test_files": tests, "characterization_dirs": characterization,
        "db_driver": db_driver, "target_laravel": target_laravel, "target_php": target_php,
        "required_steps": [f"{m - 1}->{m}" for m in steps], "packages": results,
        "counts": {"blocked": len(red), "replace": len(blue), "major_or_check": len(yellow)},
    }
    return "\n".join(out), data


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tms-upgrade survey")
    ap.add_argument("app", type=pathlib.Path)
    ap.add_argument("--target-laravel", type=int, default=13)
    ap.add_argument("--target-php", default="8.5")
    ap.add_argument("--json", action="store_true", help="in dữ liệu JSON thay vì Markdown")
    a = ap.parse_args(argv)
    md, data = survey(a.app, a.target_laravel, a.target_php)
    print(json.dumps(data, ensure_ascii=False, indent=1) if a.json else md)


if __name__ == "__main__":
    main()
