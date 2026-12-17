"""맥 알림 센터 기록(SQLite)에서 새 알림 읽기.

macOS 15 이후 위치: ~/Library/Group Containers/group.com.apple.usernoted/db2/db
  app(app_id, identifier) / record(rec_id, app_id, data=바이너리 plist, delivered_date ...)
  data 의 "req" 안에 titl(제목) subt(부제) body(본문)
읽으려면 '전체 디스크 접근 권한' 이 필요 (터미널에서 돌리면 그 터미널 앱, 자동 실행이면 Python.app).
"""
import os
import plistlib
import re
import sqlite3
from dataclasses import dataclass, field

DB = os.path.expanduser("~/Library/Group Containers/group.com.apple.usernoted/db2/db")

KAKAO = "com.kakao.kakaotalkmac"
MAIL = "com.apple.mail"
CHROME = "com.google.chrome.framework.alertnotificationservice"
SLACK = "com.tinyspeck.slackmacgap"
GPT = {"com.openai.codex", "com.openai.chat"}   # ChatGPT / Codex 앱: 답이 끝나면 titl=대화 제목, body=답


@dataclass
class Message:
    app: str          # "kakao" | "mail" | "slack"
    room: str         # 카톡: 대화방(1:1이면 상대 이름) / 메일: 발신자 / 슬랙: 채널(DM 이면 상대)
    sender: str       # 카톡·슬랙: 보낸 사람 / 메일: 발신자
    body: str         # 카톡·슬랙: 메시지 / 메일: 제목
    ts: float = 0.0
    raw: dict = field(default_factory=dict, repr=False)


class PermissionError_(Exception):
    pass


def parse(ident, data):
    """(identifier, plist bytes) → Message | None"""
    try:
        req = plistlib.loads(data).get("req", {})
    except Exception:
        return None
    titl = (req.get("titl") or "").strip()
    subt = (req.get("subt") or "").strip()
    body = (req.get("body") or "").strip()
    ident = (ident or "").lower()
    if ident == KAKAO:
        # 1:1  → titl=상대, subt 없음
        # 단톡 → titl=방 이름, subt=보낸 사람 (카톡 버전에 따라 다를 수 있어 --dump 로 확인)
        sender = subt or titl
        return Message("kakao", titl or sender, sender, body, raw=req)
    if ident == MAIL:
        # Apple Mail: titl=보낸 사람, subt=제목, body=미리보기
        subject = subt or (body.splitlines()[0] if body else "")
        return Message("mail", titl, titl, subject, raw=req)
    if ident == SLACK:
        return _slack(titl, subt, body, req)
    if ident in GPT:
        return Message("gpt", titl or "GPT", "", body, raw=req)
    if ident == CHROME and "mail.google.com" in subt:
        # 크롬 지메일: titl=보낸 사람, subt=mail.google.com, body=제목(+미리보기)
        return Message("mail", titl, titl, body.splitlines()[0] if body else "", raw=req)
    return None


_SLACK_PREFIX = re.compile(r"^(new message (from|in)|새 메시지:?)\s*", re.I)
_SLACK_WHO = re.compile(r"^(\w[^:\n]{0,39}?)(?<!\s):\s+(.+)", re.S)   # "이름: 내용" (콜론 앞 띄어쓰기 없음)


def _slack(titl, subt, body, req):
    """슬랙 알림 → Message. 지금 슬랙(맥 앱)은
      titl=워크스페이스, subt=채널(또는 DM 상대), body="보낸 사람: 내용" (봇·혼자 쓰는 글은 내용만)
    옛 버전 모양(titl=#채널 / "New message from X")도 받음.
    """
    body = body.replace("\u200b", "")
    if subt:
        room, sender = subt.strip(), ""
    else:
        room, sender = _SLACK_PREFIX.sub("", titl).strip() or "Slack", ""
    m = _SLACK_WHO.match(body)
    if m:
        sender, body = m.group(1).strip(), m.group(2).strip()
    return Message("slack", room, sender or room, body, raw=req)


class NotificationDB:
    """알림 센터 db 에서 새 알림 읽기.
    알림을 지우면 기록이 지워지고 rec_id 가 다시 작은 번호부터 쓰일 수 있어서,
    번호(rec_id > last)와 받은 시각(delivered_date) 둘 다로 찾고, 본 것은 (rec_id, 시각) 으로 거름."""
    def __init__(self):
        self.c = None
        self.last = 0
        self.last_date = 0.0
        self.seen = {}                  # (rec_id, delivered) → 본 시각(cocoa)

    def open(self):
        try:
            self.c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=2)
            self.last, self.last_date = self.c.execute(
                "select coalesce(max(rec_id), 0), coalesce(max(delivered_date), 0) from record").fetchone()
            self.seen = {(rid, t): t or 0 for rid, t in self.c.execute(       # 켜기 전 알림은 본 것으로
                "select rec_id, delivered_date from record where delivered_date > ?", (self.last_date - 10,))}
        except sqlite3.Error as e:
            self.c = None
            raise PermissionError_(str(e))

    def poll(self):
        """새로 쌓인 알림들 → [Message]"""
        if self.c is None:
            self.open()
        rows = self.c.execute(
            "select r.rec_id, a.identifier, r.data, r.delivered_date from record r "
            "join app a on a.app_id = r.app_id where r.rec_id > ? or r.delivered_date > ? order by r.rec_id",
            (self.last, self.last_date - 5)).fetchall()
        out = []
        for rid, ident, data, delivered in rows:
            key = (rid, delivered)
            if key in self.seen:
                continue
            self.seen[key] = delivered or 0
            self.last = max(self.last, rid)
            self.last_date = max(self.last_date, delivered or 0)
            m = parse(ident, data)
            if m:
                m.ts = delivered + 978307200 if delivered else 0   # Cocoa 기준 시각(2001) → unix
                out.append(m)
        if len(self.seen) > 500:
            self.seen = {k: v for k, v in self.seen.items() if v > self.last_date - 60}
        return out


def dump(n=20, only=None):
    """최근 알림 n개를 날것 그대로 출력 — 카톡이 어느 칸에 방/보낸 사람을 넣는지 확인용"""
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    q = ("select r.rec_id, a.identifier, r.data from record r join app a on a.app_id = r.app_id "
         "order by r.rec_id desc limit ?")
    for rid, ident, data in c.execute(q, (n * 5 if only else n,)).fetchall():
        if only and only not in (ident or "").lower():
            continue
        try:
            req = plistlib.loads(data).get("req", {})
        except Exception:
            req = {}
        print(f"#{rid} {ident}")
        for k in ("titl", "subt", "body"):
            if req.get(k):
                print(f"   {k}: {req[k]!r}")
        print(f"   parsed: {parse(ident, data)}")
