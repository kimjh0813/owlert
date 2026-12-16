#!/bin/zsh
# 로그인할 때 bridge 자동 실행 (launchd). 끄기: mac/install.sh off
# 자동 실행은 터미널 밖에서 돌아서, '전체 디스크 접근 권한'을 아래 PY(Python.app) 에 직접 줘야 카톡 알림이 읽힘
set -e
L=com.owlert.bridge; PL=~/Library/LaunchAgents/$L.plist
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
launchctl bootout gui/$(id -u)/$L 2>/dev/null || true
if [[ "$1" == off ]]; then rm -f $PL; echo "자동 실행 끔"; exit; fi
mkdir -p ~/.owlert ~/Library/LaunchAgents
PY="$ROOT/.venv/bin/python"
[[ -x $PY ]] || { echo "먼저: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"; exit 1; }
REAL=$(cd "$ROOT" && .venv/bin/python -c 'import sys,os;print(os.path.realpath(sys.executable))')
cat > $PL <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$L</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-u</string><string>$ROOT/bridge/owlert.py</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT/bridge</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$HOME/.owlert/bridge.log</string>
  <key>StandardErrorPath</key><string>$HOME/.owlert/bridge.log</string>
</dict></plist>
PLIST
launchctl bootstrap gui/$(id -u) $PL
echo "자동 실행 등록 — 로그: tail -f ~/.owlert/bridge.log"
APP="${REAL%/bin/*}/Resources/Python.app"
echo "전체 디스크 접근 권한을 줄 것: $APP  (목록에서 + → Cmd+Shift+G 로 경로 붙여넣기)"
