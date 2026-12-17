"""ESP32-CAM 과 USB 시리얼로 이야기하기 (firmware/owlert/owlert.ino 의 프레임 형식)."""
import glob
import os
import struct
import threading
import time

import serial

import render

FACE, ALERT, PAGE, SLEEP, BADGE, PING, SNAP = 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16
FACE_SLEEP, FACE_AWAKE, FACE_HAPPY = 0, 1, 2
KIND = {"kakao": b"k", "mail": b"m", "slack": b"s", "calendar": b"c", "ai": b"a"}


def find_port():
    ports = sorted(glob.glob("/dev/cu.usbserial*") + glob.glob("/dev/cu.wchusbserial*") + glob.glob("/dev/cu.SLAB*"))
    return ports[0] if ports else None


class Board:
    def __init__(self, port=None, log=print):
        self.want_port = port
        self.s = None
        self.log = log
        self.hidden = False          # 보드 스위치로 표시를 껐는지
        self.info = ""
        self.pins = ""
        self.rx_count = 0            # 보드가 잘 받았다고 대답한 프레임 수
        self.tx_count = 0
        self._lock = threading.Lock()
        self._on_switch = None
        self.cam = None              # 보드 hello 의 cam=1 (카메라 넣은 펌웨어) / None = 모름
        self._jpg = None
        self._jpg_ev = threading.Event()

    # ─── 연결 ───
    def connect(self, wait=True):
        while True:
            port = self.want_port or find_port()
            if port:
                try:
                    s = serial.Serial()
                    s.port, s.baudrate, s.timeout = port, 115200, 0.1
                    s.dtr = False      # ESP32-CAM-MB: DTR→IO0, RTS→EN. 둘 다 꺼야 리셋/굽기 모드로 안 빠짐
                    s.rts = False
                    s.open()
                    self.s = s
                    self.log(f"[board] 연결: {port}")
                    threading.Thread(target=self._reader, daemon=True).start()
                    time.sleep(0.3)
                    self.ping()
                    return True
                except serial.SerialException as e:
                    self.log(f"[board] {port} 열기 실패: {e}")
            if not wait:
                return False
            self.log("[board] 보드 기다리는 중 (USB 꽂기)…")
            time.sleep(3)

    @property
    def connected(self):
        return self.s is not None

    def _reader(self):
        """보드 → 맥: 한 줄 텍스트 "@owl …". 단 "@owl jpg len=N" 줄 뒤에는 JPEG N 바이트가 그대로 옴"""
        buf, jpg, need, t_jpg = b"", b"", 0, 0
        while self.s is not None:
            try:
                chunk = self.s.read(self.s.in_waiting or 1)
            except (serial.SerialException, OSError, TypeError, AttributeError):
                break
            if need and time.time() - t_jpg > 2:          # 사진이 중간에 끊김 → 버리고 다시 줄 읽기
                need, jpg = 0, b""
                self._got_jpg(None)
            if not chunk:
                continue
            buf += chunk
            while buf:
                if need:
                    part, buf = buf[:need], buf[need:]
                    jpg += part
                    need -= len(part)
                    t_jpg = time.time()
                    if need:
                        break
                    self._got_jpg(jpg)
                    jpg = b""
                    continue
                if b"\n" not in buf:
                    break
                line, buf = buf.split(b"\n", 1)
                line = line.decode("utf-8", "replace").strip()
                if line.startswith("@owl jpg "):
                    try:
                        n = int(line.split("len=", 1)[1].split()[0])
                    except (IndexError, ValueError):
                        n = 0
                    if 0 < n <= 200_000:
                        need, jpg, t_jpg = n, b"", time.time()
                    else:
                        self._got_jpg(None)                # 카메라 없음 / 못 찍음
                    continue
                self._line(line)
        self.s = None

    def _got_jpg(self, data):
        self._jpg = data
        self._jpg_ev.set()

    def _line(self, line):
        if not line.startswith("@owl "):
            return
        if line.startswith("@owl rx"):
            self.rx_count += 1
            return
        if line.startswith("@owl pins"):
            self.pins = line[10:]
            return
        parts = dict(p.split("=", 1) for p in line[5:].split() if "=" in p)
        if "cam" in parts:
            self.cam = parts["cam"] == "1"
        if "hidden" in parts:
            h = parts["hidden"] == "1"
            if line.startswith("@owl hello"):
                if line != self.info:
                    self.info = line
                    self.log("[board]", line[5:])
            if h != self.hidden:
                self.hidden = h
                self.log("[board] 스위치:", "표시 끔" if h else "표시 켬")
                if self._on_switch:
                    self._on_switch(h)
        elif line.startswith("@owl err"):
            self.log("[board]", line)

    def on_switch(self, fn):
        self._on_switch = fn

    # ─── 보내기 ───
    def _send(self, typ, payload=b""):
        if self.s is None:
            raise serial.SerialException("보드 연결 없음")
        sum_ = 0
        for b in payload:
            sum_ ^= b
        frame = b"\xA5\x5A" + bytes([typ]) + struct.pack("<H", len(payload)) + payload + bytes([sum_])
        with self._lock:
            try:
                for i in range(0, len(frame), 256):
                    self.s.write(frame[i:i + 256])
                self.s.flush()
                self.tx_count += 1
            except (serial.SerialException, OSError) as e:
                self.s = None
                raise serial.SerialException(str(e))

    def ping(self):
        self._send(PING)

    def sleep(self):
        self._send(SLEEP)

    def face(self, mode, ms=3000):
        self._send(FACE, bytes([mode]) + struct.pack("<H", ms))

    def badge(self, n):
        self._send(BADGE, bytes([max(0, min(255, n))]))

    def alert(self, kind, name=None, secs=3.5):
        payload = KIND.get(kind, b"k") + struct.pack("<H", int(secs * 1000))
        if name:
            payload += render.to_bytes(render.name_strip(name))
        self._send(ALERT, payload)

    def page(self, img, secs=6):
        self._send(PAGE, struct.pack("<H", int(min(secs, 65) * 1000)) + render.to_bytes(img))

    def snap(self, timeout=5):
        """보드 카메라 사진 한 장 → JPEG bytes (카메라 없음·대답 없음이면 None)"""
        self._jpg = None
        self._jpg_ev.clear()
        self._send(SNAP)
        self._jpg_ev.wait(timeout)
        return self._jpg


class DryBoard(Board):
    """보드 없이 돌려 보기 (--dry): 보내려던 프레임을 로그로 찍고, 화면은 PNG 로 저장.
    스위치 숨김은 ~/.owlert/hide 파일을 만들었다 지우는 걸로 흉내."""
    FACES = {FACE_SLEEP: "잠", FACE_AWAKE: "깸", FACE_HAPPY: "좋아함"}

    def __init__(self, port=None, log=print, out_dir=None):
        super().__init__(port, log)
        self.out_dir = out_dir
        self.n = 0

    def connect(self, wait=True):
        self.s = "dry"
        self.info = "@owl hello dry=1"
        if self.out_dir:
            os.makedirs(self.out_dir, exist_ok=True)
            for f in glob.glob(os.path.join(self.out_dir, "*.png")):   # 지난번 것 지움
                os.remove(f)
            self.log(f"[dry] 가짜 보드 — 화면은 {self.out_dir} 에 PNG 로 저장")
        else:
            self.log("[dry] 가짜 보드")
        return True

    def _save(self, img, tag):
        self.n += 1
        if not self.out_dir:
            return ""
        p = os.path.join(self.out_dir, f"{self.n:04d}_{tag}.png")
        render.save_preview(img, p)
        return f" → {os.path.relpath(p)}"

    def _send(self, typ, payload=b""):
        self.tx_count += 1
        self.rx_count += 1

    def ping(self):
        pass

    def sleep(self):
        self._send(SLEEP)
        self.log("[dry] SLEEP 잠")

    def face(self, mode, ms=3000):
        self._send(FACE)
        self.log(f"[dry] FACE {self.FACES.get(mode, mode)} {ms / 1000:g}초")

    def badge(self, n):
        self._send(BADGE)
        self.log(f"[dry] BADGE 미확인 {n}")

    def alert(self, kind, name=None, secs=3.5):
        self._send(ALERT)
        where = self._save(render.name_strip(name), "alert") if name else ""
        self.log(f"[dry] ALERT {kind} {name or ''!r} {secs:g}초{where}")

    def page(self, img, secs=6):
        self._send(PAGE)
        self.log(f"[dry] PAGE {min(secs, 65):g}초{self._save(img, 'page')}")

    def snap(self, timeout=5):
        return None                  # 가짜 보드엔 카메라 없음 (--dry 에선 "camera": "mac" 을 쓰기)
