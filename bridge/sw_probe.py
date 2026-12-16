#!/usr/bin/env python3
"""스위치가 어느 핀에 꽂혔는지 찾기 (bridge 를 끄고 실행).

보드를 2초마다 다시 켜서 부팅 때 찍는 '@owl pins gpioX=레벨' 을 읽는다.
그 사이 스위치를 껐다 켰다 하면, 값이 바뀌는 핀이 스위치 핀이다.
(1 = 풀업 상태, 0 = GND 에 닿음)
"""
import time

import serial

from board import find_port

port = find_port()
if not port:
    raise SystemExit("보드 포트 없음 (USB 확인)")
s = serial.Serial()
s.port, s.baudrate, s.timeout = port, 115200, 0.2
s.dtr = s.rts = False
s.open()
print("스위치를 2~3초마다 껐다 켰다 해 주세요 (30초)\n")
seen = {}
end = time.time() + 30
while time.time() < end:
    s.rts = True; time.sleep(0.1); s.rts = False      # EN 눌렀다 뗌 = 재부팅
    t = time.time() + 2.5
    while time.time() < t:
        line = s.readline().decode(errors="replace").strip()
        if line.startswith("@owl pins"):
            print(time.strftime("%H:%M:%S"), line[10:], flush=True)
            for p in line[10:].split():
                k, v = p.split("=")
                seen.setdefault(k, set()).add(v)
            break
s.close()
moved = [k for k, v in seen.items() if len(v) > 1]
print("\n바뀐 핀:", ", ".join(moved) if moved else "없음 — 스위치가 이 핀들(15·12·2) 말고 다른 곳에 있거나 GND 에 안 이어졌어요")
