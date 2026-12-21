#!/usr/bin/env python3
"""Owlert 맥 bridge — 알림을 모아 ESP32-CAM 부엉이 화면으로 보냄.

  python3 owlert.py                 평소 모드 (Ctrl+C 로 끔)
  python3 owlert.py --check         권한·보드·글꼴 점검
  python3 owlert.py --dump [kakao]  알림 센터 최근 기록을 날것 그대로 (카톡 칸 확인용)
  python3 owlert.py --test          가짜 카톡 알림을 보드에 바로 보내 보기 (bridge 가 꺼져 있을 때)
  python3 owlert.py --inject 방 보낸사람 내용   켜져 있는 bridge 에 가짜 메시지 넣기 (--slack 붙이면 슬랙)
  python3 owlert.py --preview       화면 그림을 preview/ 에 PNG 로
  python3 owlert.py --camera [board|mac]   카메라만 돌려 사진마다 사람 수 찍기 (bridge 는 끄고)
  --dry  (평소 모드·--test 에 붙임)   보드 없이: 보낼 프레임을 로그로, 화면은 preview/dry/ 에 PNG 로
"""
import json
import os
import re
import sys
import threading
import time

import serial

import camera
import config
import kakao_fast
import notifications
import render
import sources
import summarizer
from board import Board, DryBoard, FACE_HAPPY, find_port
from store import Room, Store

POLL_DB = 0.3           # 알림 db 확인 간격 (쿼리가 가벼워서 자주 봐도 됨)
POLL_FRONT = 1.5
MESSENGERS = {"kakao", "mail", "slack"}   # 스위치를 끄면 아예 안 보이는 앱들 (모으기·요약은 계속)
READ_GRACE_S = 2          # 받은 지 이만큼 지난 카톡만 '이미 읽음' 인지 목록과 맞춰 봄
SAME_ROOM_S = 60          # 같은 방이 이 안에 또 오면 놀란 얼굴 없이 내용만
APP_NAME = {"kakao": "카톡", "mail": "메일", "slack": "슬랙"}


class RoomTag(str):
    """큐 항목 표시: 앱 이름처럼 비교되지만 방 이름도 들고 있음"""
    room = None
    cycle = False       # 3분마다 도는 요약 슬라이드 (새 메시지가 오면 버림)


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


class KakaoRooms:
    """카톡 채팅방 번호(알림 iden 앞부분) → 방 이름.
    지금 카톡은 단톡 알림에 방 이름 없이 보낸 사람만 넣어서(titl=보낸 사람) 따로 배움:
      - 빠른 경로로 받은 메시지와 기록 경로 메시지가 맞으면 배움
      - 빠른 경로가 꺼져 있던 동안 온 메시지는 기억해 두었다가, 카톡 창이 다시 읽히면 방별 마지막 메시지와 맞춰 배움
    배우면 보낸 사람 이름 방으로 잘못 들어간 메시지를 진짜 방으로 옮김. 배운 짝은 ~/.owlert/kakao_rooms.json 에 저장."""

    def __init__(self, store, path=None):
        self.store = store
        self.path = path or os.path.join(config.HOME, "kakao_rooms.json")
        try:
            with open(self.path) as f:
                self.map = json.load(f)
        except (OSError, ValueError):
            self.map = {}
        self.pending = {}               # 채팅방 번호 → [(시각, 알림 titl, 내용)] 방을 아직 모르는 기록 경로 메시지

    @staticmethod
    def chat_of(m):
        return str(m.raw.get("iden") or "").split("_")[0]

    def learn(self, chat, room):
        """배움 + 기억해 둔 메시지 옮김 → 옮긴 [(titl, 방, 개수)]"""
        moved = []
        items = self.pending.pop(chat, [])
        titls = {t for _, t, _ in items}
        for titl in titls - {room}:
            n = self.store.move("kakao", titl, room, {b for _, t, b in items if t == titl})
            if n:
                moved.append((titl, room, n))
        if chat and self.map.get(chat) != room:
            self.map[chat] = room
            try:
                with open(self.path, "w") as f:
                    json.dump(self.map, f, ensure_ascii=False)
            except OSError:
                pass
        return moved

    def resolve(self, m):
        """아는 채팅방이면 m 을 (방, 보낸 사람)으로 고침. 모르면 나중에 맞춰 보려고 기억"""
        chat = self.chat_of(m)
        if not chat:
            return
        room = self.map.get(chat)
        if room:
            if room != m.room:
                m.sender, m.room = m.room, room
        else:
            self.pending.setdefault(chat, []).append((time.time(), m.room, m.body))

    def unsure(self):
        """진짜 방을 아직 몰라 알림 제목(보낸 사람일 수 있음) 이름으로 들어간 방들"""
        return {t for items in self.pending.values() for _, t, _ in items}

    def match_snapshot(self, snapshot):
        """카톡 창 채팅 목록 {방: (시각, 마지막 메시지, 안읽음)} 과 기억해 둔 메시지를 맞춰 봄 → 옮긴 [(titl, 방, 개수)]"""
        moved, now = [], time.time()
        for chat in list(self.pending):
            items = [x for x in self.pending[chat] if now - x[0] < 600]   # 10분 지난 건 포기
            if not items:
                del self.pending[chat]
                continue
            self.pending[chat] = items
            norms = {kakao_fast._norm(b) for _, _, b in items} - {""}
            for name, (_, last, _) in snapshot.items():
                last = kakao_fast._norm(last)
                if last and any(n == last or n.startswith(last) or last.startswith(n) for n in norms):
                    moved += self.learn(chat, name)
                    break
        return moved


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
        self.cycle_next = 0             # 다음 요약 슬라이드 시각
        self.cam = None                 # camera.CameraWatch (켰을 때)
        board.on_switch(lambda h: None)

    # ─── 숨김 여부: 보드 스위치, 카메라(사람 2명 이상), 또는 ~/.owlert/hide 파일 ───
    def hidden(self):
        return (self.b.hidden or (self.cam is not None and self.cam.crowded)
                or os.path.exists(os.path.join(config.HOME, "hide")) or not self.cfg["show_content"])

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
        log(f"{APP_NAME.get(m.app, m.app)} [{m.room}] {who}{m.body[:60]}{lag}")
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
        self.queue = [q for q in self.queue if (getattr(q[0], "room", None) != m.room or q[0] != m.app)
                      and not getattr(q[0], "cycle", False)]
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
            if self.cur_app == app and getattr(self.cur_app, "room", None) == room:
                self.busy_until = 0              # 그 방 내용이 떠 있으면 바로 내림
            self.idle_state = None
            self.rot_next = 0

    def sync_kakao(self, visible, unsure=()):
        """남아 있는 카톡 방을 지금 채팅 목록 {방: 안읽음 수} 과 맞춤: 안읽음이 0 이면 지움.
        안읽음이 N → 0 으로 바뀌는 순간을 못 봤어도(창이 닫혀 있었거나 오자마자 읽음) 남지 않게.
        unsure: 단톡인데 보낸 사람 이름으로 들어간 방들 — 같은 이름의 1:1 방과 헷갈리므로 맞추지 않음.
        → 목록으로 확인할 수 없는 방들 (카톡을 앞에 띄우면 지움)"""
        now, unknown = time.time(), []
        for r in self.store.snapshot():
            if r.app != "kakao":
                continue
            if r.name in unsure or r.name not in visible:
                unknown.append(r.name)
            elif visible[r.name] == 0 and now - r.last_ts >= READ_GRACE_S:
                self.on_read_room("kakao", r.name)
        return unknown

    def on_seen(self, app):
        n = self.store.clear_app(app)
        self.queue = [q for q in self.queue if q[0] != app]
        log(f"{APP_NAME.get(app, app)} 열어서 미확인 {n}개 방 지움")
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
                    self.queue_summaries([Room(room.app, room.name, room.msgs, summary=text)])   # 한 번 보여 주고 다시 잠
            threading.Thread(target=work, daemon=True).start()

    def fresh_summaries(self):
        """요약이 있고, 요약 뒤로 새 메시지가 안 온 방들 (최근 방부터)"""
        return [r for r in reversed(self.store.snapshot()) if r.summary and r.summary_sig == r.sig()]

    def queue_summaries(self, rooms):
        """요약 카드 1/N → 2/N → … 각 summary_show_secs 초, 끝나면 큐가 비어 다시 잠. 다음 슬라이드는 그 뒤 summary_every_secs"""
        ss = self.cfg["summary_show_secs"]
        for i, r in enumerate(rooms):
            tag = RoomTag(r.app)
            tag.room, tag.cycle = r.name, True
            img = render.card(r.app, r.name, r.summary, len(r.msgs), i + 1, len(rooms), True, r.is_person())
            self.queue.append((tag, lambda img=img: self.b.page(img, ss + 1), ss))
        self.cycle_next = time.time() + ss * len(rooms) + self.cfg["summary_every_secs"]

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

        if not hidden and not self.cfg.get("idle_rotate") and self.cfg["summary_every_secs"] and now >= self.cycle_next:
            rooms = self.fresh_summaries()
            if rooms:
                log(f"화면: 요약 슬라이드 {len(rooms)}장 (" + " → ".join(r.name for r in rooms) + " → 부엉이)")
                self.queue_summaries(rooms)
                return
            self.cycle_next = now + self.cfg["summary_every_secs"]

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
                self.b.page(render.card(r.app, r.name, text, len(r.msgs), self.rot_i + 1, len(rooms), is_sum, r.is_person()), rs + 3)
                self.rot_i += 1
                self.rot_next = now + rs
        elif self.idle_state != "sleep":
            self.idle_state = "sleep"
            log("화면: 잠 (" + ("숨김 상태" if hidden else f"미확인 {self.store.unread_count()}개 · 숫자만 표시") + ")")
            self.b.sleep()


PREVIEW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "preview")


def make_board(cfg, dry):
    if dry:
        return DryBoard(log=log, out_dir=os.path.normpath(os.path.join(PREVIEW, "dry")))
    return Board(cfg["serial_port"], log=log)


def run(dry=False):
    config.ensure_home()
    cfg = config.load()
    b = make_board(cfg, dry)
    b.connect()
    o = Owlert(b, cfg)
    db = notifications.NotificationDB()
    events = sources.EventTail()
    cal = sources.Calendar(log=log)
    fast = kakao_fast.KakaoFast(log=log)
    fast.start()
    codex = sources.CodexTail()
    next_db = next_front = next_cal = next_codex = 0
    last_gpt = 0
    rooms = KakaoRooms(o.store)
    db_warned = False
    if cfg["camera"]:
        cam = camera.CameraWatch(cfg, b, log)
        if cam.start():                  # 모델은 백그라운드에서 불러옴 (몇 초)
            o.cam = cam
    log("알림 기다리는 중 — 카톡 · 메일 · 슬랙" + (" · 캘린더" if cfg["gcal_ics"] else "") +
        f" · 요약={cfg['summary']}" + (f" · 카메라={cfg['camera']}" if o.cam else ""))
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
                        if m.app == "kakao":
                            room = fast.seen(m)
                            if room:                         # 빠른 경로로 이미 보여 줌
                                for titl, r, n in rooms.learn(rooms.chat_of(m), room):
                                    log(f"[{titl}] 로 들어간 {n}개 → [{r}] 방으로 옮김")
                                if m.sender and m.sender != room:   # 단톡: 보낸 사람 채워 넣기
                                    o.store.fill_sender(m.app, room, m.body, m.sender)
                                continue
                            rooms.resolve(m)                 # 단톡이면 방 이름 바로잡기 (titl=보낸 사람)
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
            if rooms.pending and fast.snapshot is not None:
                try:
                    snap = dict(fast.snapshot)
                except RuntimeError:                         # 빠른 경로 스레드가 고치는 중
                    snap = {}
                for titl, r, n in rooms.match_snapshot(snap):
                    log(f"[{titl}] 로 들어간 {n}개 → [{r}] 방으로 옮김 (카톡 창 목록으로 확인)")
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
                next_cal = now + 1
                for before, start, title in cal.poll(cfg):
                    o.on_calendar(before, start, title)
            if now >= next_front:
                next_front = now + POLL_FRONT
                visible, unknown = fast.visible, []
                if visible is not None:              # 카톡 창이 읽히면 방마다 '안읽음' 으로 지움 (앱이 앞에 있다고 다 지우지 않음)
                    unknown = o.sync_kakao(visible, rooms.unsure())
                pending = o.store.apps()
                if visible is not None and not unknown:
                    pending.discard("kakao")
                app = sources.seen_app(pending)
                if app == "kakao" and visible is not None:
                    for name in unknown:             # 목록에서 확인 안 되는 방만
                        o.on_read_room("kakao", name)
                elif app:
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
    cfg = config.load()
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
        if cfg["camera"] == "board" and b.info and b.cam is not True:
            ok = False
            print("✘ \"camera\": \"board\" 인데 보드 hello 에 cam=1 이 없음 → 카메라 넣은 펌웨어를 굽기")
    print("✔ 글꼴:", render.FONT_FILE)
    if cfg["camera"]:
        try:
            import ultralytics
            print(f"✔ 카메라: {cfg['camera']} · ultralytics {ultralytics.__version__}")
        except ImportError:
            ok = False
            print(f"✘ 카메라를 켰는데 ultralytics 가 없음 → .venv/bin/pip install -r ../requirements-camera.txt")
    return ok


def test(dry=False):
    b = make_board(config.load(), dry)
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


def camera_test(src=None):
    """카메라만 돌려 보기: 사진마다 사람 수를 로그로, 박스 그린 사진은 preview/camera.jpg 에 덮어씀"""
    config.ensure_home()
    cfg = config.load()
    cfg["camera"] = src or cfg["camera"] or "mac"
    b = None
    if cfg["camera"] == "board":
        b = Board(cfg["serial_port"], log=log)
        if not b.connect(wait=False):
            log("보드를 못 엶 — USB 를 확인하고, 켜져 있는 bridge 는 끄세요 (포트를 같이 못 씀)")
            return
        time.sleep(2)                    # hello 기다림
        log("보드:", b.info[5:] if b.info else "(대답 없음)")
    os.makedirs(PREVIEW, exist_ok=True)
    out = os.path.normpath(os.path.join(PREVIEW, "camera.jpg"))
    log(f"사진마다 사람 수를 찍음. 박스 그린 사진은 {out} 에 계속 덮어씀 (Ctrl+C 로 끔)")
    camera.CameraWatch(cfg, b, log, debug_out=out).run()


def inject(args, app="kakao"):
    config.ensure_home()
    room = args[0] if args else "테스트방"
    sender = args[1] if len(args) > 1 else room
    body = " ".join(args[2:]) if len(args) > 2 else "안녕하세요! 테스트 메시지예요."
    with open(config.EVENTS, "a") as f:
        f.write(json.dumps({"kind": "message", "app": app, "room": room, "sender": sender, "body": body},
                           ensure_ascii=False) + "\n")
    print("넣음:", app, room, sender, body)


def preview():
    out = PREVIEW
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
    dry = "--dry" in a
    slack = "--slack" in a
    a = [x for x in a if x not in ("--dry", "--slack")]
    try:
        if not a:
            run(dry)
        elif a[0] == "--check":
            sys.exit(0 if check() else 1)
        elif a[0] == "--dump":
            notifications.dump(30, (a[1].lower() if len(a) > 1 else None))
        elif a[0] == "--test":
            test(dry)
        elif a[0] == "--inject":
            inject(a[1:], "slack" if slack else "kakao")
        elif a[0] == "--preview":
            preview()
        elif a[0] == "--camera":
            camera_test(a[1] if len(a) > 1 else None)
        else:
            print(__doc__)
    except KeyboardInterrupt:
        pass
