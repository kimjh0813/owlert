"""미확인 메시지를 (앱, 방) 별로 모아 두기 + 방마다 조용해지면 요약.

- 같은 방에 새 메시지가 오면 그 방의 타이머만 다시 시작 (다른 방은 그대로)
- 요약은 내용이 바뀌었을 때만 다시 (sig 로 비교)
- 앱을 열면 그 앱의 방·요약·타이머를 한꺼번에 지움
"""
import hashlib
import threading
import time
from dataclasses import dataclass, field


@dataclass
class Room:
    app: str
    name: str
    msgs: list = field(default_factory=list)   # [(ts, sender, body)]
    last_ts: float = 0.0
    summary: str = ""
    summary_sig: str = ""
    summarizing: bool = False

    def sig(self):
        h = hashlib.sha1()
        for ts, s, b in self.msgs:
            h.update(f"{ts}|{s}|{b}\n".encode())
        return h.hexdigest()

    def is_person(self):
        """1:1 방인지: 보낸 사람이 전부 방 이름과 같을 때만 (메일은 방 = 보낸 곳이라 제외)"""
        who = {s for _, s, _ in self.msgs if s}
        return self.app != "mail" and who == {self.name}


class Store:
    def __init__(self, quiet_secs=300, max_msgs=50):
        self.rooms = {}                 # (app, room) → Room, 들어온 순서 유지
        self.quiet = quiet_secs
        self.max_msgs = max_msgs
        self.lock = threading.Lock()
        self.version = 0                # 바뀔 때마다 +1 (화면 다시 그릴지 판단)

    def add(self, app, room, sender, body, ts=None):
        ts = ts or time.time()
        with self.lock:
            key = (app, room)
            r = self.rooms.pop(key, None) or Room(app, room)
            r.msgs.append((ts, sender, body))
            r.msgs = r.msgs[-self.max_msgs:]
            r.last_ts = time.time()      # 타이머는 받은 시각 기준
            self.rooms[key] = r          # 최근 방이 뒤로
            self.version += 1

    def clear_app(self, app):
        with self.lock:
            keys = [k for k in self.rooms if k[0] == app]
            for k in keys:
                del self.rooms[k]
            if keys:
                self.version += 1
            return len(keys)

    def clear_room(self, app, room):
        with self.lock:
            if self.rooms.pop((app, room), None) is None:
                return False
            self.version += 1
            return True

    def fill_full(self, app, room, body, sender):
        """빠른 경로로 들어온 메시지를 알림 기록의 온전한 것으로 채움: 단톡은 보낸 사람, 단톡·1:1 모두 '…' 로 잘린 내용"""
        with self.lock:
            r = self.rooms.get((app, room))
            if not r:
                return
            for i in range(len(r.msgs) - 1, -1, -1):
                ts, s, b = r.msgs[i]
                head = b.rstrip("…")
                if (not s or (s == sender and b != head)) and head and body.startswith(head):
                    r.msgs[i] = (ts, sender or s, body)
                    self.version += 1
                    return

    def move(self, app, src, dst, bodies):
        """src 방의 메시지 중 내용이 bodies 에 있는 것을 dst 방으로 옮김 (단톡 메시지가 보낸 사람 이름 방으로 잘못 들어갔을 때)"""
        with self.lock:
            s = self.rooms.get((app, src))
            if not s:
                return 0
            moved = [x for x in s.msgs if x[2] in bodies]
            if not moved:
                return 0
            s.msgs = [x for x in s.msgs if x[2] not in bodies]
            if not s.msgs:
                del self.rooms[(app, src)]
            d = self.rooms.pop((app, dst), None) or Room(app, dst)
            d.msgs = sorted(d.msgs + moved)[-self.max_msgs:]
            d.last_ts = max(d.last_ts, s.last_ts)
            self.rooms[(app, dst)] = d
            self.version += 1
            return len(moved)

    def apps(self):
        with self.lock:
            return {k[0] for k in self.rooms}

    def take_due(self, now=None):
        """조용해진 지 quiet 초가 지났고 내용이 바뀐 방들 → [(복사본, sig)] (요약 중 표시)"""
        now = now or time.time()
        out = []
        with self.lock:
            for r in self.rooms.values():
                if r.summarizing or now - r.last_ts < self.quiet:
                    continue
                sig = r.sig()
                if sig == r.summary_sig:
                    continue
                r.summarizing = True
                out.append((Room(r.app, r.name, list(r.msgs), r.last_ts), sig))
        return out

    def set_summary(self, room, sig, text):
        with self.lock:
            r = self.rooms.get((room.app, room.name))
            if r is None:
                return                   # 그 사이 앱을 열어서 지워짐
            r.summarizing = False
            if r.sig() == sig:           # 요약하는 동안 새 메시지가 안 왔을 때만 저장
                r.summary, r.summary_sig = text, sig
                self.version += 1

    def snapshot(self):
        with self.lock:
            return [Room(r.app, r.name, list(r.msgs), r.last_ts, r.summary, r.summary_sig) for r in self.rooms.values()]

    def unread_count(self):
        with self.lock:
            return sum(len(r.msgs) for r in self.rooms.values())
