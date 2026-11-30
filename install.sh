#!/usr/bin/env bash
# Cài tms-upgrade từ bản clone này: lệnh `tms-upgrade` (CLI + Web UI + MCP server) và plugin Claude Code.
#
#   ./install.sh          hỏi trước khi cài plugin vào Claude Code
#   ./install.sh -y       không hỏi
#   ./install.sh --no-plugin   chỉ cài lệnh tms-upgrade (không đụng cấu hình Claude Code)
#
# Dùng tài khoản Claude Code của terminal hiện tại (biến CLAUDE_CONFIG_DIR nếu bạn dùng nhiều profile).
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
YES=0; PLUGIN=1
for a in "$@"; do case "$a" in -y) YES=1 ;; --no-plugin) PLUGIN=0 ;; esac; done
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✗\033[0m %s\n' "$*"; exit 1; }

echo "▶ Kiểm tra công cụ"
command -v git >/dev/null || fail "Cần git"
command -v uv  >/dev/null || fail "Cần uv (quản lý Python). Cài: https://docs.astral.sh/uv/getting-started/installation/  rồi chạy lại."
ok "uv $(uv --version | awk '{print $2}')"
if command -v docker >/dev/null; then
  docker info >/dev/null 2>&1 && ok "Docker đang chạy" || warn "Docker chưa chạy — cần bật trước khi nâng cấp dự án"
else
  warn "Chưa có Docker — cài Docker Desktop (mọi lệnh PHP/composer chạy trong Docker)"
fi
if command -v claude >/dev/null; then ok "Claude Code CLI"; else warn "Chưa có Claude Code CLI — agent sẽ không chạy được (https://docs.claude.com/claude-code)"; fi

echo "▶ Cài lệnh tms-upgrade (editable — git pull là có bản mới)"
uv tool install --force --editable "$REPO" --python ">=3.11" >/dev/null
BIN_DIR="$(uv tool dir --bin 2>/dev/null || echo "$HOME/.local/bin")"
if command -v tms-upgrade >/dev/null; then
  ok "tms-upgrade → $(command -v tms-upgrade)"
else
  warn "$BIN_DIR chưa có trong PATH — chạy: uv tool update-shell  (rồi mở terminal mới)"
  export PATH="$BIN_DIR:$PATH"
fi

if [ $PLUGIN -eq 1 ] && command -v claude >/dev/null; then
  echo "▶ Plugin Claude Code (slash command /tms-upgrade:*, MCP server, skill)"
  ANSWER=y
  if [ $YES -eq 0 ]; then
    read -r -p "  Cài plugin vào Claude Code (cấu hình: ${CLAUDE_CONFIG_DIR:-$HOME/.claude})? [Y/n] " ANSWER || ANSWER=y
  fi
  if [[ ! "$ANSWER" =~ ^[Nn] ]]; then
    if claude plugin marketplace list 2>/dev/null | grep -q "$REPO"; then
      claude plugin marketplace update tms >/dev/null 2>&1 || true
    else
      claude plugin marketplace add "$REPO" >/dev/null
    fi
    claude plugin install tms-upgrade@tms >/dev/null 2>&1 || claude plugin update tms-upgrade@tms >/dev/null 2>&1 || true
    ok "Plugin tms-upgrade@tms (mở lại Claude Code để nạp)"
  else
    warn "Bỏ qua plugin. Cài sau: claude plugin marketplace add \"$REPO\" && claude plugin install tms-upgrade@tms"
  fi
fi

echo "▶ Kiểm tra lại"
tms-upgrade doctor || true
cat <<EOF

Bắt đầu:
  Web UI:        tms-upgrade ui --open
  Claude Code:   mở Claude Code trong repo Laravel cần nâng cấp → /tms-upgrade:survey
  Thử ví dụ:     $REPO/examples/pharmacy/setup.sh
EOF
