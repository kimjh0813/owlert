"""ESP32-CAM 과 USB 시리얼로 이야기하기 (firmware/owlert/owlert.ino 의 프레임 형식)."""
import glob
import struct
import threading
import time

import serial

import render

FACE, ALERT, PAGE, SLEEP, BADGE, PING = 0x10, 0x11, 0x12, 0x13, 0x14, 0x15
FACE_SLEEP, FACE_AWAKE, FACE_HAPPY = 0, 1, 2
KIND = {"kakao": b"k", "mail": b"m", "calendar": b"c", "ai": b"a"}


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
        buf = b""
        while self.s is not None:
            try:
                chunk = self.s.read(256)
            except (serial.SerialException, OSError, TypeError):
                break
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._line(line.decode("utf-8", "replace").strip())
        self.s = None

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
