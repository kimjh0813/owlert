#!/bin/sh
# AI 작업 시작/끝을 owlert bridge 에 알림 (~/.owlert/events.jsonl 에 한 줄)
#   ai_done.sh start claude     ← Claude Code UserPromptSubmit 훅
#   ai_done.sh done  claude     ← Claude Code Stop 훅
#   ai_done.sh done  codex      ← Codex CLI notify (뒤에 붙는 JSON 인자는 무시)
D="$HOME/.owlert"; mkdir -p "$D"
WHAT="${1:-done}"; SRC="${2:-ai}"
NOW=$(date +%s)
if [ "$WHAT" = start ]; then
  echo "$NOW" > "$D/ai_start_$SRC"
  exit 0
fi
START=$(cat "$D/ai_start_$SRC" 2>/dev/null); rm -f "$D/ai_start_$SRC"
if [ -n "$START" ]; then
  printf '{"kind":"ai_done","source":"%s","secs":%s,"t":%s}\n' "$SRC" "$((NOW - START))" "$NOW" >> "$D/events.jsonl"
else
  printf '{"kind":"ai_done","source":"%s","t":%s}\n' "$SRC" "$NOW" >> "$D/events.jsonl"
fi
exit 0
