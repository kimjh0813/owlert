#!/usr/bin/env python3
"""Owlert 맥 bridge — 알림을 모아 ESP32-CAM 부엉이 화면으로 보냄.

  python3 owlert.py                 평소 모드 (Ctrl+C 로 끔)
  python3 owlert.py --check         권한·보드·글꼴 점검
  python3 owlert.py --dump [kakao]  알림 센터 최근 기록을 날것 그대로 (카톡 칸 확인용)
  python3 owlert.py --test          가짜 카톡 알림을 보드에 바로 보내 보기 (bridge 가 꺼져 있을 때)
  python3 owlert.py --inject 방 보낸사람 내용   켜져 있는 bridge 에 가짜 메시지 넣기
  python3 owlert.py --preview       화면 그림을 preview/ 에 PNG 로
"""
import json
import os
import re
import sys
import threading
import time

import serial

import config
import kakao_fast
import notifications
import render
import sources
import summarizer
from board import Board, FACE_HAPPY, find_port
from store import Store

POLL_DB = 0.3           # 알림 db 확인 간격 (쿼리가 가벼워서 자주 봐도 됨)
POLL_FRONT = 1.5
MESSENGERS = {"kakao", "mail", "slack"}   # 스위치를 끄면 아예 안 보이는 앱들 (모으기·요약은 계속)
SAME_ROOM_S = 60          # 같은 방이 이 안에 또 오면 놀란 얼굴 없이 내용만


class RoomTag(str):
    """큐 항목 표시: 앱 이름처럼 비교되지만 방 이름도 들고 있음"""
    room = None


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def remember(m):
    try:
        with open(config.LOG_RECENT) as f:
            lines = f.read().splitlines()[-199:]
    except OSError:
        lines = []
    lines.append(json.dumps({"t": time.time(), "app": m.app, "room": m.room, "sender": m.sender,
                             "body": m.body, "raw": {k: str(v) for k, v in m.raw.items()}}, ensure_ascii=False))
    with open(config.LOG_RECENT, "w") as f:
        f.write("\n".join(lines) + "\n")


class Owlert:
    def __init__(self, board, cfg):
        self.b = board
        self.cfg = cfg
        self.store = Store(cfg["quiet_secs"])
        self.queue = []                 # [(app 또는 None, 함수, 보여줄 초)]
        self.busy_until = 0
        self.idle_state = None          # "sleep" | "rotate"
        self.rot_i = 0
        self.rot_next = 0
        self.last_badge = None
        self.last_alert = (None, 0)     # ((app, room), 시각)
        self.ad_res = [re.compile(p) for p in cfg["ad_patterns"]]
        self.was_hidden = False
        self.cur_app = None             # 지금 화면에 띄운 것의 앱 (None = AI·일정)
        board.on_switch(lambda h: None)

    # ─── 숨김 여부: 보드 스위치, 또는 ~/.owlert/hide 파일 (나중에 카메라가 씀) ───
    def hidden(self):
        return self.b.hidden or os.path.exists(os.path.join(config.HOME, "hide")) or not self.cfg["show_content"]

    def is_ad(self, m):
        text = f"{m.room}\n{m.sender}\n{m.body}"
        return any(r.search(text) for r in self.ad_res)

    # ─── 입력 ───
    def on_message(self, m):
        if self.is_ad(m):
            log(f"광고 걸러냄: {m.room} | {m.body[:30]}")
            return
        lag = f" (알림 뒤 {time.time() - m.ts:.1f}초)" if m.ts else (" (빠른 경로)" if m.raw.get("fast") else "")
        who = f"{m.sender}: " if m.sender else ""
        log(f"{'카톡' if m.app == 'kakao' else '메일'} [{m.room}] {who}{m.body[:60]}{lag}")
        try:
            remember(m)
        except OSError:
            pass
        self.store.add(m.app, m.room, m.sender, m.body)
        key, now = (m.app, m.room), time.time()
        self.busy_until = min(self.busy_until, now + 1.5)   # 보던 화면은 짧게 끊고 새 메시지로
        same = self.last_alert[0] == key and now - self.last_alert[1] < SAME_ROOM_S
        self.last_alert = (key, now)
        if self.hidden() and m.app in MESSENGERS:
            return         # 스위치 끔: 메신저는 깨우지도 않음 (나중에 켜면 숫자로 남아 있음)
        if not same:
            a = self.cfg["alert_secs"]
            self.queue.append((m.app, lambda: self.b.alert(m.app, m.room, a + 0.5), a))
        ps = self.cfg["page_secs"]
        tag = RoomTag(m.app)
        tag.room = m.room
        # 같은 방의 아직 못 보여 준 이전 메시지 화면은 건너뜀 (최신 것부터 바로; 이전 것은 자동 전환 카드에 남음)
        self.queue = [q for q in self.queue if getattr(q[0], "room", None) != m.room or q[0] != m.app]
        for img in render.message_pages(m.app, m.room, m.sender, m.body):
            self.queue.append((tag, lambda img=img: self.b.page(img, ps + 1), ps))

    def on_event(self, ev):
        kind = ev.get("kind")
        if kind == "message":            # --inject 로 넣은 가짜 메시지
            self.on_message(notifications.Message(ev.get("app", "kakao"), ev.get("room", "테스트"),
                                                  ev.get("sender", ""), ev.get("body", "")))
        elif kind == "ai_done":
            secs = ev.get("secs")
            if secs is not None and secs < self.cfg["ai_done_min_secs"]:
                return
            src = {"claude": "Claude", "codex": "Codex", "gpt": "GPT"}.get(ev.get("source", ""), ev.get("source") or "AI")
            sub = ""
            if secs is not None:
                sub = f"{round(secs / 60)}분 걸렸어요" if secs >= 90 else f"{int(secs)}초 걸렸어요"
            sub = ev.get("text") or sub
            log(f"AI 작업 끝: {src} {sub}")
            img = render.info("check", f"{src} 작업 끝!", sub)
            self.queue.append((None, lambda: self.b.alert("ai", None, 2), 2))
            self.queue.append((None, lambda: self.b.page(img, 5), 4.5))
            self.queue.append((None, lambda: self.b.face(FACE_HAPPY, 3000), 3))

    def on_calendar(self, before, start, title):
        log(f"일정 {before}분 전: {start.astimezone():%H:%M} {title}")
        img = render.info("calendar", f"{before}분 뒤 {start.astimezone():%H:%M}", title)
        self.queue.append((None, lambda: self.b.alert("calendar", title, 3.5), 3))
        self.queue.append((None, lambda: self.b.page(img, 9), 8))

    def on_read_room(self, app, room):
        """폰이나 맥에서 그 방을 읽음 → 그 방만 지움 (다른 방은 그대로)"""
        if self.store.clear_room(app, room):
            self.queue = [q for q in self.queue if not (q[0] == app and getattr(q[0], "room", None) == room)]
            log(f"[{room}] 읽음 → 부엉이에서도 지움")
            self.idle_state = None
            self.rot_next = 0

    def on_seen(self, app):
        n = self.store.clear_app(app)
        self.queue = [q for q in self.queue if q[0] != app]
        log(f"{'카톡' if app == 'kakao' else '메일'} 열어서 미확인 {n}개 방 지움")
        self.busy_until = 0
        self.idle_state = None

    # ─── 요약 (방마다 조용해지면, 백그라운드) ───
    def summarize_due(self):
        for room, sig in self.store.take_due():
            def work(room=room, sig=sig):
                text = summarizer.summarize(room, self.cfg)
                log(f"요약 [{room.name}] {text}")
                self.store.set_summary(room, sig, text)
                if not self.cfg.get("idle_rotate") and not self.hidden() and \
                        (room.app, room.name) in {(r.app, r.name) for r in self.store.snapshot()}:
                    rs = self.cfg["rotate_secs"]
                    img = render.card(room.app, room.name, text, len(room.msgs), 1, 1, True)
                    self.queue.append((None, lambda: self.b.page(img, rs + 1), rs))   # 요약은 한 번 보여 주고 다시 잠
            threading.Thread(target=work, daemon=True).start()

    # ─── 화면 ───
    def tick_display(self):
        now = time.time()
        hidden = self.hidden()
        if hidden != self.was_hidden:
            self.was_hidden = hidden
            log("표시 숨김" if hidden else "표시 다시 켬")
            if hidden:
                self.queue = [q for q in self.queue if q[0] not in MESSENGERS]   # 메신저 화면만 버림 (일정·AI 는 남김)
                if self.cur_app in MESSENGERS:
                    self.b.sleep()                                           # 보던 메신저 화면은 바로 지움
            self.busy_until = 0
            self.idle_state = None

        n = 0 if hidden else self.store.unread_count()       # 숨김 중엔 안 읽은 숫자도 안 보임
        if n != self.last_badge:
            self.b.badge(n)
            self.last_badge = n

        if now < self.busy_until:
            return
        if self.queue:
            self.cur_app, fn, secs = self.queue.pop(0)
            fn()
            self.busy_until = now + secs
            self.idle_state = None
            return

        rooms = self.store.snapshot()
        if rooms and not hidden and self.cfg.get("idle_rotate"):
            if self.idle_state != "rotate" or now >= self.rot_next:
                self.idle_state = "rotate"
                rooms = list(reversed(rooms))          # 최근 방부터
                self.rot_i %= len(rooms)
                r = rooms[self.rot_i]
                if r.summary:
                    text, is_sum = r.summary, True
                else:
                    _, s, body = r.msgs[-1]
                    who = f"{s}: " if s and s != r.name else ""
                    text, is_sum = (f"새 메시지 {len(r.msgs)}개 · " if len(r.msgs) > 1 else "") + who + body, False
                rs = self.cfg["rotate_secs"]
                if self.rot_i == 0 or len(rooms) == 1:
                    log(f"화면: 자동 전환 카드 {self.rot_i + 1}/{len(rooms)} [{r.name}]")
                self.b.page(render.card(r.app, r.name, text, len(r.msgs), self.rot_i + 1, len(rooms), is_sum), rs + 3)
                self.rot_i += 1
                self.rot_next = now + rs
        elif self.idle_state != "sleep":
            self.idle_state = "sleep"
            log("화면: 잠 (" + ("숨김 상태" if hidden else f"미확인 {self.store.unread_count()}개 · 숫자만 표시") + ")")
            self.b.sleep()


def run():
    config.ensure_home()
    cfg = config.load()
    b = Board(cfg["serial_port"], log=log)
    b.connect()
    o = Owlert(b, cfg)
    db = notifications.NotificationDB()
    events = sources.EventTail()
    cal = sources.Calendar()
    fast = kakao_fast.KakaoFast(log=log)
    fast.start()
    codex = sources.CodexTail()
    next_db = next_front = next_cal = next_codex = 0
    last_gpt = 0
    db_warned = False
    log("알림 기다리는 중 — 카톡" + (" · 캘린더" if cfg["gcal_ics"] else "") +
        f" · 요약={cfg['summary']}")
    while True:
        try:
            now = time.time()
            if now >= next_db:
                next_db = now + POLL_DB
                try:
                    for m in db.poll():
                        if m.app == "gpt":               # ChatGPT/Codex 앱이 답을 끝냄 → 완료 화면
                            if time.time() - last_gpt > 30:   # 작업 기록으로 이미 보여 줬으면 건너뜀
                                o.on_event({"kind": "ai_done", "source": "gpt"})
                            continue
                        if m.app == "kakao" and fast.seen(m):
                            if m.sender and m.sender != m.room:   # 단톡: 보낸 사람 채워 넣기
                                o.store.fill_sender(m.app, m.room, m.body, m.sender)
                            continue                     # 빠른 경로로 이미 보여 줌
                        o.on_message(m)
                    if db_warned:
                        log("알림 db 열림")
                        db_warned = False
                except notifications.PermissionError_ as e:
                    if not db_warned:
                        log("알림 db 못 엶 → '전체 디스크 접근 권한' 필요:", e)
                        log(f"   실행 중인 앱(터미널 등)과 {os.path.realpath(sys.executable)} 에 권한을 주세요")
                        db_warned = True
                    next_db = now + 10
                except Exception as e:
                    log("알림 db 읽기 실패:", e)
                    db.c = None
                    next_db = now + 5
            while not fast.out.empty():
                o.on_message(fast.out.get())
            while not fast.read_out.empty():
                o.on_read_room("kakao", fast.read_out.get())
            for ev in events.poll():
                o.on_event(ev)
            if now >= next_codex:
                next_codex = now + 1
                for name, secs in codex.poll():
                    last_gpt = time.time()
                    o.on_event({"kind": "ai_done", "source": "gpt", "secs": secs})   # Claude 와 같은 모양: "N초 걸렸어요"
            if now >= next_cal:
                next_cal = now + 20
                for before, start, title in cal.poll(cfg):
                    o.on_calendar(before, start, title)
            if now >= next_front:
                next_front = now + POLL_FRONT
                pending = o.store.apps()
                if fast.snapshot is not None:
                    pending.discard("kakao")         # 카톡 창이 읽히면 방마다 '안읽음' 으로 지움 (앱이 앞에 있다고 다 지우지 않음)
                app = sources.seen_app(pending)
                if app:
                    o.on_seen(app)
            o.summarize_due()
            o.tick_display()
        except serial.SerialException as e:
            log("보드 끊김:", e)
            b.connect()
            o.idle_state = None
            o.last_badge = None
        time.sleep(0.1)


# ─────────── 점검 / 테스트 도구 ───────────
def check():
    ok = True
    print("python:", os.path.realpath(sys.executable))
    try:
        notifications.NotificationDB().open()
        print("✔ 알림 센터 db 읽기 가능")
    except notifications.PermissionError_ as e:
        ok = False
        print("✘ 알림 센터 db 못 읽음:", e)
        print("  → 시스템 설정 › 개인정보 보호 및 보안 › 전체 디스크 접근 권한 에서")
        print("    지금 쓰는 터미널 앱(Terminal / iTerm / VS Code 등)을 켜고, 터미널을 다시 여세요.")
    port = find_port()
    print(("✔ 보드 포트: " + port) if port else "✘ 보드 포트 없음 (USB 확인)")
    ok = ok and bool(port)
    if port:
        b = Board(port, log=lambda *a: None)
        b.connect(wait=False)
        time.sleep(1.5)
        print("  보드:", b.info[5:] if b.info else "(대답 없음 — firmware/owlert 를 구웠나요?)")
    print("✔ 글꼴:", render.FONT_FILE)
    return ok


def test():
    b = Board(config.load()["serial_port"], log=log)
    b.connect()
    time.sleep(1)
    m = ("kakao", "피지컬미디어 팀", "김누누", "내일 발표 순서 정해야 해요! 회의 3시에 할까요?")
    log("가짜 카톡 알림 →", m[1])
    b.alert("kakao", m[1], 4)
    time.sleep(4)
    for img in render.message_pages(*m):
        b.page(img, 6)
        time.sleep(6)
    b.page(render.card("kakao", m[1], "피지컬미디어 팀에서 발표 역할과 회의 시간을 논의하고 있어요.", 3, 1, 2, True), 6)
    time.sleep(6)
    b.page(render.info("check", "Claude 작업 끝!", "3분 걸렸어요"), 4)
    time.sleep(4)
    b.face(FACE_HAPPY, 3000)
    time.sleep(3)
    b.sleep()
    time.sleep(0.5)
    log(f"끝 — 보낸 프레임 {b.tx_count}개 중 보드가 받았다고 답한 것 {b.rx_count}개")


def inject(args):
    config.ensure_home()
    room = args[0] if args else "테스트방"
    sender = args[1] if len(args) > 1 else room
    body = " ".join(args[2:]) if len(args) > 2 else "안녕하세요! 테스트 메시지예요."
    with open(config.EVENTS, "a") as f:
        f.write(json.dumps({"kind": "message", "app": "kakao", "room": room, "sender": sender, "body": body},
                           ensure_ascii=False) + "\n")
    print("넣음:", room, sender, body)


def preview():
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "preview")
    os.makedirs(out, exist_ok=True)
    shots = {
        "name": render.name_strip("피지컬미디어 팀"),
        "message": render.message_pages("kakao", "피지컬미디어 팀", "김누누", "내일 발표 순서 정해야 해요! 회의 3시에 할까요? 😀")[0],
        "message_long": render.message_pages("kakao", "엄마", "엄마", "밥은 먹었니? 오늘 저녁에 집에 오면 반찬 가져가렴. 김치랑 멸치볶음 해놨어. 그리고 주말에 할머니댁 가는 거 잊지 말고 ㅎㅎ")[0],
        "mail": render.message_pages("mail", "GitHub", "GitHub", "[owlert] New pull request: 알림 요약 기능 추가")[0],
        "card_summary": render.card("kakao", "피지컬미디어 팀", "피지컬미디어 팀에서 발표 역할과 회의 시간을 논의하고 있어요.", 5, 1, 3, True),
        "card_latest": render.card("kakao", "엄마", "새 메시지 2개 · 밥은 먹었니?", 2, 2, 3),
        "calendar": render.info("calendar", "30분 뒤 15:00", "피지컬미디어 주간회의"),
        "ai_done": render.info("check", "Claude 작업 끝!", "3분 걸렸어요"),
    }
    for name, img in shots.items():
        p = os.path.join(out, f"{name}.png")
        render.save_preview(img, p)
        print(p)


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if not a:
            run()
        elif a[0] == "--check":
            sys.exit(0 if check() else 1)
        elif a[0] == "--dump":
            notifications.dump(30, (a[1].lower() if len(a) > 1 else None))
        elif a[0] == "--test":
            test()
        elif a[0] == "--inject":
            inject(a[1:])
        elif a[0] == "--preview":
            preview()
        else:
            print(__doc__)
    except KeyboardInterrupt:
        pass
