#!/usr/bin/env bash
# Dựng lại dự án mẫu của PoC: Pharmacy Management System (Laravel 8, MIT) + bộ test đối chiếu đã viết sẵn.
#
#   examples/pharmacy/setup.sh [thư-mục-đích]      (mặc định: ~/tms-examples/pharmacy)
#
# Việc làm:
#   1. clone repo gốc từ GitHub, về đúng commit PoC đã dùng (0f6455e), tag baseline-l8
#   2. áp 2 patch chứa characterization test (tests/Feature/Characterization)
#   3. chụp lại kết quả mẫu (golden) trên máy này bằng Docker, PHP 8.1
#   4. commit + tag safety-net-l8, ghi plan vào thư mục plans của tms-upgrade
# Sau đó: mở UI (tms-upgrade ui --open) → dự án "pharmacy" → bước Nâng cấp.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-$HOME/tms-examples/pharmacy}"
UPSTREAM="https://github.com/MusheAbdulHakim/Pharmacy-management-system.git"
BASE="0f6455e"
GIT_ID=(-c user.name="tms-upgrade example" -c user.email="example@localhost")

command -v tms-upgrade >/dev/null || { echo "✗ Chưa có lệnh tms-upgrade — chạy ./install.sh ở thư mục gốc repo trước."; exit 1; }
docker info >/dev/null 2>&1 || { echo "✗ Docker chưa chạy — mở Docker Desktop rồi chạy lại."; exit 1; }
[ -e "$DEST" ] && { echo "✗ $DEST đã tồn tại — xoá đi hoặc truyền thư mục khác."; exit 1; }

echo "▶ 1/4 Clone $UPSTREAM → $DEST"
git clone -q "$UPSTREAM" "$DEST"
git -C "$DEST" checkout -q -b tms-example "$BASE"
git -C "$DEST" tag baseline-l8

echo "▶ 2/4 Áp bộ test đối chiếu"
git -C "$DEST" "${GIT_ID[@]}" am -q --whitespace=nowarn "$HERE"/patches/*.patch

# Ổn định kết quả mẫu theo ngày chạy (bản patch gốc chụp vào một ngày cố định, chạy ngày khác sẽ lệch):
#  - đóng băng thời gian TRƯỚC khi app boot (migration/seeder cũng dùng giờ cố định);
#  - app dùng hàm ngày thuần của PHP (date_create(NULL) ở trang permission → ngày hôm nay thật, Carbon không đóng băng được)
#    → chuẩn hoá ngày hôm nay thành [TODAY]: vẫn ghi lại hành vi "hiển thị ngày hôm nay", nhưng không lệch theo ngày.
python3 - "$DEST/tests/Feature/Characterization/CharacterizationTestCase.php" <<'PY'
import sys
p = sys.argv[1]
s = open(p).read()
old = "        parent::setUp();\n\n        Carbon::setTestNow(Carbon::parse(self::FROZEN_NOW));\n"
new = "        Carbon::setTestNow(Carbon::parse(self::FROZEN_NOW));\n        parent::setUp();\n\n"
s = s.replace(old, new, 1)
anchor = "    protected function normalize(string $s): string\n    {\n"
today = ("        // Ngày hôm nay THẬT (hàm ngày thuần của PHP, không bị Carbon::setTestNow đóng băng) → [TODAY]\n"
         "        foreach (['D M Y', 'Y-m-d', 'd/m/Y', 'M d, Y'] as $fmt) {\n"
         "            $s = str_replace(date($fmt), '[TODAY]', $s);\n"
         "        }\n")
if anchor in s and "[TODAY]" not in s:
    s = s.replace(anchor, anchor + today, 1)
open(p, "w").write(s)
PY

echo "▶ 3/4 Chụp kết quả mẫu trên bản gốc (Docker, PHP 8.1 — lần đầu build image mất vài phút)"
tms-upgrade golden "$DEST" --php 8.1 > "$DEST/.golden-result.json" || {
  echo "✗ Chụp kết quả mẫu không thành công — xem $DEST/.golden-result.json"; exit 1; }
rm -f "$DEST/.golden-result.json"

echo "▶ 4/4 Commit + tag safety-net-l8, ghi plan"
git -C "$DEST" add -A tests/Feature/Characterization
git -C "$DEST" "${GIT_ID[@]}" commit -q -m "Đóng băng thời gian trước khi boot + chụp lại kết quả mẫu" || true
git -C "$DEST" tag safety-net-l8
PLANS="${TMS_UPGRADE_HOME:-$HOME/.tms-upgrade}/plans"
mkdir -p "$PLANS"
if [ -e "$PLANS/pharmacy.toml" ]; then
  echo "  (đã có $PLANS/pharmacy.toml — ghi plan mẫu thành pharmacy-example.toml)"
  OUT="$PLANS/pharmacy-example.toml"; sed -e 's/^name = "pharmacy"/name = "pharmacy-example"/' "$HERE/plan.toml" > "$OUT.tmp"
else
  OUT="$PLANS/pharmacy.toml"; cp "$HERE/plan.toml" "$OUT.tmp"
fi
sed -e "s#__REPO__#$DEST#" "$OUT.tmp" > "$OUT" && rm -f "$OUT.tmp"
tms-upgrade validate "$OUT" >/dev/null && echo "  plan hợp lệ: $OUT"

echo
echo "✓ Xong. Mở giao diện:  tms-upgrade ui --open   → dự án $(basename "$OUT" .toml) → bước Nâng cấp"
echo "  Hoặc trong Claude Code: /tms-upgrade:run $(basename "$OUT" .toml)"
