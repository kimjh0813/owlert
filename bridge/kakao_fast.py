"""카톡 빠른 경로 — 맥 알림 기록은 약 5초 늦게 저장되므로, 카톡 창 채팅 목록을 직접 읽어 바로 가져온다.

  1) 카톡 창 채팅 목록 위쪽 행들을 접근성(AX)으로 0.3초마다 읽는다 (화면에 아무것도 안 띄움)
  2) 방의 '안읽음 N' 이 늘면 그 방의 마지막 메시지를 새 메시지로 본다 (내가 보낸 건 안읽음이 안 늘어 무시)
     '안읽음' 이 0 이 되면 그 방을 읽은 것 → 부엉이에서도 그 방만 지움
  3) 몇 초 뒤 알림 기록(db)으로 같은 메시지가 오면 seen() 이 True → 중복 표시 안 함
     빠른 경로가 놓친 것(같은 방에 연달아 온 앞 메시지 등)은 db 경로로 평소처럼 표시

필요: 카톡 앱이 켜져 있고 메인 창이 있음(다른 창 뒤에 가려져도 됨), 실행하는 Python 에 '손쉬운 사용' 권한.
조건이 안 맞으면 아무것도 안 하고, db 경로(약 5초)만 동작.
"""
import queue
import re
import subprocess
import threading
import time

KAKAO_BUNDLE = "com.kakao.KakaoTalkMac"
POLL = 0.3                      # 채팅 목록 읽는 간격
ROWS = 12                       # 위에서부터 이만큼만 읽음 (새 메시지 온 방은 맨 위로 올라옴)
SKIP_ROOMS = {"조용한 채팅방"}   # 알림 끈 방들을 모아 둔 폴더 행
UNREAD_RE = re.compile(r"^(?:안읽음\s*)?(\d+)\+?$")   # 안읽음 배지: '5', '999+', '안읽음 3'

try:
    import ApplicationServices as AS
    from AppKit import NSRunningApplication
except Exception:                # pyobjc 없음 → 빠른 경로 끔
    AS = None


def _attr(el, name):
    err, v = AS.AXUIElementCopyAttributeValue(el, name, None)
    return v if err == 0 else None


def _norm(s):
    s = (s or "").replace("\r", "")
    s = s.split("\n")[0]                     # 목록은 첫 줄 + "\n…" 로 잘라 보여 줌
    s = s.rstrip("…").strip()
    return re.sub(r"\s+", " ", s)


def badge():
    """카톡 독 아이콘 숫자 (없으면 0). lsappinfo 실패 시 None"""
    try:
        out = subprocess.run(["lsappinfo", "info", "-only", "StatusLabel", "KakaoTalk"],
                             capture_output=True, text=True, timeout=2).stdout
    except Exception:
        return None
    m = re.search(r'"label"="(\d+)', out)
    return int(m.group(1)) if m else 0


class KakaoFast:
    def __init__(self, log=print):
        self.log = log
        self.out = queue.Queue()             # Message 들
        self.read_out = queue.Queue()        # 안읽음이 0 이 된 방 이름들 (폰·맥에서 읽음)
        self.recent = []                     # [(시각, 방, 내용 norm)] — db 중복 걸러내기용
        self.lock = threading.Lock()
        self.snapshot = None                 # {방: (시각 글자, 마지막 메시지, 안읽음 수)}
        self.visible = None                  # {방: 안읽음 수} 방금 목록에 실제로 보인 방만 (못 읽으면 None)
        self.ok = False

    # ─── 시작 ───
    def start(self):
        if AS is None:
            self.log("[fast] pyobjc 없음 → 카톡 빠른 경로 끔 (알림 기록만 사용, 약 5초)")
            return False
        if not AS.AXIsProcessTrusted():
            self.log("[fast] 손쉬운 사용 권한 없음 → 카톡 빠른 경로 끔 (알림 기록만 사용, 약 5초)")
            return False
        threading.Thread(target=self._run, daemon=True).start()
        return True

    # ─── 카톡 창 채팅 목록 읽기 ───
    def _table(self):
        apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(KAKAO_BUNDLE)
        if not apps:
            return None
        app = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
        AS.AXUIElementSetMessagingTimeout(app, 0.5)
        for w in _attr(app, "AXWindows") or []:
            if _attr(w, "AXIdentifier") != "Main Window":
                continue
            for ch in _attr(w, "AXChildren") or []:
                if _attr(ch, "AXRole") == "AXScrollArea":
                    for t in _attr(ch, "AXChildren") or []:
                        if _attr(t, "AXRole") == "AXTable":
                            return t
        return None

    def read_rows(self):
        """[(방, 단톡인지, 시각 글자, 마지막 메시지, 안읽음 수)] — 위에서부터 ROWS 개"""
        t = self._table()
        if t is None:
            return None
        rows = []
        for r in (_attr(t, "AXRows") or [])[:ROWS]:
            cells = _attr(r, "AXChildren") or []
            if not cells:
                continue
            name = when = last = None
            group, unread = False, 0
            for el in _attr(cells[0], "AXChildren") or []:
                ident = _attr(el, "AXIdentifier")
                if ident == "_NS:40":
                    name = _attr(el, "AXValue")
                elif ident == "_NS:69":
                    when = _attr(el, "AXValue")
                elif ident == "Count Label":                 # 단톡 인원 수 (안읽음 아님)
                    group = True
                elif ident == "_NS:138":                     # 예전 카톡: '안읽음 3'
                    m = re.search(r"\d+", str(_attr(el, "AXValue") or ""))
                    unread = int(m.group()) if m else 1
                elif not ident and _attr(el, "AXRole") == "AXStaticText":
                    m = UNREAD_RE.match(str(_attr(el, "AXValue") or "").strip())   # 지금 카톡: 이름 없는 '5' / '999+'
                    if m:
                        unread = int(m.group(1))
                elif _attr(el, "AXRole") == "AXScrollArea":
                    for ta in _attr(el, "AXChildren") or []:
                        if _attr(ta, "AXRole") == "AXTextArea":
                            last = _attr(ta, "AXValue")
            if name and name not in SKIP_ROOMS:
                rows.append((str(name), group, str(when or ""), str(last or ""), unread))
        return rows

    # ─── 감시 루프: 목록을 계속 읽어 방별 '안읽음' 이 늘면 새 메시지 ───
    def _run(self):
        self._refresh(first=True)
        while True:
            try:
                self._refresh()
            except Exception as e:
                self.log("[fast] 오류:", e)
                time.sleep(2)
            time.sleep(POLL)

    def _refresh(self, first=False):
        try:
            rows = self.read_rows()
        except Exception:
            rows = None
        if rows is None:
            if self.snapshot is not None:
                self.log("[fast] 카톡 창을 못 읽음 (창을 닫았나요?) — 알림 기록만 사용 (약 5초)")
            elif first:
                self.log("[fast] 카톡 메인 창을 못 찾음 — 카톡을 켜 두면 자동으로 빠른 경로 켜짐")
            self.snapshot = self.visible = None
            return
        names = [r[0] for r in rows]             # 이름이 같은 방이 둘이면 어느 쪽인지 몰라서 뺌
        visible = {r[0]: r[4] for r in rows if names.count(r[0]) == 1}
        if self.snapshot is None:
            if not self.ok:
                self.ok = True
                self.log(f"[fast] 카톡 빠른 경로 켬 (채팅 목록 {len(rows)}개 방 읽힘)")
            else:
                self.log("[fast] 카톡 창 다시 읽힘")
            self.snapshot = {n: (w, l, u) for n, _, w, l, u in rows}
            self.visible = visible
            return
        for name, group, when, last, unread in rows:
            prev = self.snapshot.get(name)
            pu = prev[2] if prev else 0
            if unread > pu or (unread > 0 and prev and (when, last) != prev[:2]):
                if last:
                    self._emit(name, group, last)
            elif unread == 0 and pu > 0:
                self.read_out.put(name)          # 그 방을 읽음
            self.snapshot[name] = (when, last, unread)
        self.visible = visible                   # 새 메시지를 out 에 넣은 뒤에 바꿈

    def _emit(self, room, group, last):
        from notifications import Message
        with self.lock:
            self.recent.append((time.time(), room, _norm(last)))
            self.recent = [x for x in self.recent if time.time() - x[0] < 60]
        # 단톡은 목록에 보낸 사람이 안 나와서 비워 둠 (몇 초 뒤 알림 기록이 오면 채움)
        self.out.put(Message("kakao", room, "" if group else room, last.replace("\n…", "…"), ts=0,
                             raw={"fast": True}))

    # ─── db 로 온 알림이 이미 빠른 경로로 보여 준 것인지 ───
    def seen(self, m):
        """빠른 경로로 이미 보여 준 메시지면 그 방 이름, 아니면 None.
        지금 카톡은 단톡 알림에 방 이름 없이 보낸 사람만 넣어서(titl=보낸 사람), 방이 달라도 내용이 같으면 같은 메시지로 봄
        (방 이름까지 맞는 것을 먼저 고름)"""
        body = _norm(m.body)
        if not body:
            return None
        with self.lock:
            pick = None
            for i, (t, room, text) in enumerate(self.recent):
                if not text or not (body == text or body.startswith(text) or text.startswith(body)):
                    continue
                if room in (m.room, m.sender):
                    pick = i
                    break
                if pick is None:
                    pick = i
            if pick is None:
                return None
            room = self.recent[pick][1]
            del self.recent[pick]
            return room
