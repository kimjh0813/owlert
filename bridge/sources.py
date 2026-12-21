"""알림 센터 말고 다른 입력들: 맨 앞 앱, 이벤트 파일(AI 작업 끝·테스트 주입), 구글 캘린더."""
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import config

APP_BUNDLES = {
    "kakao": ("com.kakao.kakaotalkmac",),
    "mail": ("com.apple.mail",),
    "slack": ("com.tinyspeck.slackmacgap",),
}


# ─────────── 맨 앞 앱 → 그 앱 미확인 지우기 ───────────
def front_bundle():
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=3).stdout.strip()
        out = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn],
                             capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return ""
    # 출력 예: "CFBundleIdentifier"="com.kakao.KakaoTalkMac"
    # macOS 27: 여러 줄 중 한 줄이 bundleID="com.kakao.KakaoTalkMac" (뒤에 bundle path 등이 더 붙음)
    m = re.search(r'(?:CFBundleIdentifier"?|bundleID)\s*=\s*"([^"]+)"', out, re.I)
    return m.group(1).lower() if m else ""


def chrome_on_gmail():
    try:
        r = subprocess.run(["osascript", "-e",
                            'tell application "Google Chrome" to get URL of active tab of front window'],
                           capture_output=True, text=True, timeout=3)
        return "mail.google.com" in r.stdout
    except Exception:
        return False


def seen_app(pending_apps):
    """지금 맨 앞에 있는 앱이 미확인 항목이 있는 앱이면 그 이름 ('kakao' / 'mail' / 'slack')"""
    if not pending_apps:
        return None
    b = front_bundle()
    for app, bundles in APP_BUNDLES.items():
        if app in pending_apps and b in bundles:
            return app
    if "mail" in pending_apps and b == "com.google.chrome" and chrome_on_gmail():
        return "mail"
    return None


# ─────────── ChatGPT / Codex 앱 작업 기록 (~/.codex/sessions/**.jsonl) ───────────
class CodexTail:
    """ChatGPT(Work)·Codex 앱이 답을 끝내면 기록 파일에 task_complete 가 붙음 → [(대화 제목, 걸린 초)]
    창이 맨 앞이라 맥 알림이 안 남을 때도 잡힘. 켤 때 이미 있던 줄은 건너뜀."""
    SKIP = {"Guardian review"}              # 앱 내부 검토용 대화

    def __init__(self, root=os.path.expanduser("~/.codex/sessions")):
        self.root = root
        self.pos = {}                       # 파일 → 읽은 위치
        self.names = {}
        self.first = True

    def _name(self, thread):
        if thread not in self.names:
            try:
                with open(os.path.join(os.path.dirname(self.root), "session_index.jsonl")) as f:
                    for line in f:
                        try:
                            j = json.loads(line)
                            self.names[j["id"]] = j.get("thread_name") or ""
                        except (ValueError, KeyError):
                            pass
            except OSError:
                pass
        return self.names.get(thread, "")

    def poll(self):
        out = []
        for d, _, files in os.walk(self.root):
            for fn in files:
                if not fn.endswith(".jsonl"):
                    continue
                path = os.path.join(d, fn)
                try:
                    size = os.path.getsize(path)
                except OSError:
                    continue
                start = self.pos.get(path)
                if start is None:
                    start = size if self.first else 0     # 처음 보는 파일: 켤 때 있던 건 건너뜀, 새 파일은 처음부터
                if size < start:
                    start = 0
                if size == start:
                    self.pos[path] = size
                    continue
                with open(path, "rb") as f:
                    f.seek(start)
                    chunk = f.read(size - start)
                end = chunk.rfind(b"\n") + 1           # 다 안 쓴 마지막 줄은 다음에
                self.pos[path] = start + end
                for line in chunk[:end].splitlines():
                    if b'"task_complete"' not in line:
                        continue
                    try:
                        p = json.loads(line).get("payload", {})
                    except ValueError:
                        continue
                    if p.get("type") != "task_complete" or p.get("turn_id") != p.get("root_turn_id"):
                        continue                          # 하위 에이전트 차례는 무시
                    thread = fn[:-6][-36:]                # rollout-...-<thread id>.jsonl
                    self.names.pop(thread, None)          # 제목이 바뀌었을 수 있어 다시 읽음
                    name = self._name(thread)
                    if name in self.SKIP:
                        continue
                    ms = p.get("duration_ms")
                    out.append((name or (p.get("last_agent_message") or "")[:30], ms / 1000 if ms else None))
        self.first = False
        return out


# ─────────── 이벤트 파일 (~/.owlert/events.jsonl) ───────────
class EventTail:
    """다른 프로그램이 한 줄씩 붙여 쓰는 JSON 을 읽음. 켤 때 이미 있던 줄은 건너뜀."""

    def __init__(self, path=config.EVENTS):
        self.path = path
        try:
            self.pos = os.path.getsize(path)
        except OSError:
            self.pos = 0

    def poll(self):
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self.pos:          # 파일을 비웠으면 처음부터
            self.pos = 0
        if size == self.pos:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            data = f.read()
        end = data.rfind(b"\n") + 1  # 아직 다 안 쓴 마지막 줄은 다음에
        self.pos += end
        out = []
        for line in data[:end].decode("utf-8", "replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out


# ─────────── 구글 캘린더 (비공개 iCal 주소) ───────────
class Calendar:
    def __init__(self, log=print):
        self.log = log
        self.events = []
        self.next_fetch = 0
        self.busy = False
        self.failed = False
        self.done = set()

    def _fetch(self, url):
        import icalendar
        import recurring_ical_events
        data = urllib.request.urlopen(url, timeout=15, context=config.ssl_context()).read()
        cal = icalendar.Calendar.from_ical(data)
        now = datetime.now(timezone.utc)
        evs = []
        for e in recurring_ical_events.of(cal).between(now - timedelta(hours=1), now + timedelta(days=1)):
            start = e.get("DTSTART").dt
            if not isinstance(start, datetime):
                continue                         # 종일 일정은 건너뜀
            if start.tzinfo is None:
                start = start.astimezone()
            evs.append((start, str(e.get("SUMMARY", "일정")), str(e.get("UID", "")) + start.isoformat()))
        return evs

    def _refresh(self, url):
        """따로 도는 스레드에서 가져옴 (인터넷이 느려도 카톡 알림이 밀리지 않게)"""
        try:
            self.events = self._fetch(url)
            if self.failed:
                self.log("캘린더 다시 가져옴")
            self.failed = False
        except Exception as e:
            if not self.failed:                  # 끊긴 동안 매번 찍지 않고 처음 한 번만
                self.log("캘린더 가져오기 실패 (계속 다시 시도):", e)
            self.failed = True
        finally:
            self.busy = False

    def poll(self, cfg):
        """알릴 일정 → [(남은 분, 시작 datetime, 제목)]"""
        url = cfg.get("gcal_ics")
        if not url:
            return []
        if time.time() >= self.next_fetch and not self.busy:
            self.next_fetch = time.time() + max(10, cfg.get("calendar_every_secs", 30))
            self.busy = True
            threading.Thread(target=self._refresh, args=(url,), daemon=True).start()
        return self.due(cfg.get("calendar_before_mins", [30, 10]))

    def due(self, befores, now=None):
        """30분·10분 전에 알림. 그 시각을 이미 지나서 알게 된 일정(방금 등록, 맥이 자다 깸)은
        바로 한 번 '실제 남은 시간' 으로 알리고, 남은 시각은 원래대로 또 알림."""
        now = now or datetime.now(timezone.utc)
        out = []
        for start, title, uid in self.events:
            mins = (start - now).total_seconds() / 60
            if mins <= 0:
                continue
            due = [b for b in befores if mins <= b and f"{uid}:{b}" not in self.done]
            if not due:
                continue
            if mins < min(due) - 2:              # 늦은 알림: 2분 안에 올 다음 알림과는 합침 (11분 → 10분 연달아 안 뜨게)
                due += [b for b in befores if mins - 2 <= b < mins]
            self.done.update(f"{uid}:{b}" for b in due)
            out.append((max(1, round(mins)), start, title))
        return out
