#!/usr/bin/env python3
"""알림 배너가 접근성(AX) 트리에 어떻게 보이는지 찍어 보기 — 배너 즉시 읽기를 만들기 위한 1회용 점검.
실행한 터미널 앱에 '손쉬운 사용' 권한이 있어야 함. 실행 후 카톡을 받으면 트리가 출력됨 (Ctrl+C 로 끔).
"""
import time

import ApplicationServices as AS
from AppKit import NSRunningApplication

ATTRS = ("AXRole", "AXSubrole", "AXIdentifier", "AXTitle", "AXDescription", "AXValue", "AXLabel")


def attr(el, name):
    err, v = AS.AXUIElementCopyAttributeValue(el, name, None)
    return v if err == 0 else None


def walk(el, depth=0, out=None, max_children=None, max_lines=None):
    out = [] if out is None else out
    if depth > 14 or (max_lines and len(out) >= max_lines):
        return out
    info = {a: attr(el, a) for a in ATTRS}
    info = {k: str(v) for k, v in info.items() if v not in (None, "")}
    out.append("  " * depth + " ".join(f"{k[2:]}={v!r}" for k, v in info.items()))
    kids = list(attr(el, "AXChildren") or [])
    if max_children and len(kids) > max_children:
        out.append("  " * (depth + 1) + f"... 자식 {len(kids)}개 중 앞 {max_children}개만")
        kids = kids[:max_children]
    for ch in kids:
        walk(ch, depth + 1, out, max_children, max_lines)
    return out


def main():
    # prompt=True: 맥이 권한 창을 띄우고, 실제로 권한이 필요한 프로그램(Python 등)을 목록에 넣어 줌
    if not AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True}):
        import os, sys
        exe = os.path.realpath(sys.executable)
        app = exe.split("/bin/")[0] + "/Resources/Python.app"
        print("✘ 손쉬운 사용 권한 없음.")
        print("  방금 뜬 창에서 '시스템 설정 열기' → 목록에 새로 생긴 항목(Python 등)을 켜세요.")
        print("  창이 안 뜨면 손쉬운 사용 목록에서 + → Cmd+Shift+G → 아래 경로 추가:")
        print("   ", app)
        print("  켠 뒤 Terminal 을 Cmd+Q 로 껐다 다시 열고 다시 실행.")
        return
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--kakao":     # 카톡 창 트리를 파일로 한 번 저장
        ka = NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.kakao.KakaoTalkMac")
        if not ka:
            print("카카오톡이 안 켜져 있음")
            return
        el = AS.AXUIElementCreateApplication(ka[0].processIdentifier())
        AS.AXUIElementSetMessagingTimeout(el, 1.0)
        lines = []
        wins = attr(el, "AXWindows") or []
        print(f"카톡 창 {len(wins)}개 읽는 중…", flush=True)
        for w in wins:
            lines += walk(w, max_children=25, max_lines=3000)
        out = __file__.replace("ax_probe.py", "kakao_tree.txt")
        open(out, "w").write("\n".join(lines) + "\n")
        print(f"카톡 창 {len(attr(el, 'AXWindows') or [])}개, {len(lines)}줄 저장 → {out}")
        return
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.notificationcenterui")
    if not apps:
        print("NotificationCenter 프로세스 없음")
        return
    nc = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
    print("배너 기다리는 중… 카톡을 받아 보세요 (Ctrl+C 로 끔)")
    last = None
    while True:
        lines = []
        for w in attr(nc, "AXWindows") or []:
            lines += walk(w)
        dump = "\n".join(lines)
        if dump != last and len(lines) > 1:
            print(time.strftime("%H:%M:%S"), "─" * 40)
            print(dump, flush=True)
        last = dump
        time.sleep(0.2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
