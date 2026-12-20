"""OLED(128×64, 1비트)용 화면 그리기. 보드에 한글 글꼴이 없어서 맥이 그림으로 만들어 보낸다."""
import re
import unicodedata

from fontTools.ttLib import TTCollection
from PIL import Image, ImageDraw, ImageFont

W, H = 128, 64
FONT_FILE = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
BOLD = ImageFont.truetype(FONT_FILE, 14, index=6)
BODY = ImageFont.truetype(FONT_FILE, 12, index=4)
SMALL = ImageFont.truetype(FONT_FILE, 11, index=4)
_CMAP = set(TTCollection(FONT_FILE)[6].getBestCmap())


# ─────────── 글자 다듬기: 글꼴에 없는 글자(이모지 등)는 빼거나 비슷한 글자로 ───────────
def _fix(ch):
    if ord(ch) in _CMAP or ch in " \n":
        return ch
    n = unicodedata.normalize("NFKC", ch)
    return n if n and all(ord(c) in _CMAP for c in n) else " "


def clean(text):
    t = "".join(_fix(ch) for ch in unicodedata.normalize("NFC", text or ""))
    return re.sub(r"[ \t]+", " ", t).strip()


# ─────────── 줄바꿈 ───────────
_probe = ImageDraw.Draw(Image.new("1", (1, 1)))


def width(text, font):
    return _probe.textlength(text, font=font)


def wrap(text, font, max_w, max_lines):
    """띄어쓰기 기준 줄바꿈, 긴 단어는 글자 단위. 넘치면 마지막 줄 끝 …"""
    fits = lambda s: width(s, font) <= max_w
    lines = []
    for para in (text or "").split("\n"):
        cur = ""
        for word in para.split():
            cand = (cur + " " + word).strip()
            if fits(cand):
                cur = cand
                continue
            if cur:
                lines.append(cur)
            cur = ""
            for ch in word:
                if fits(cur + ch):
                    cur += ch
                else:
                    lines.append(cur)
                    cur = ch
        if cur:
            lines.append(cur)
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and not fits(last + "…"):
            last = last[:-1]
        lines = lines[:max_lines - 1] + [last + "…"]
    return lines


def ellipsize(text, font, max_w):
    return wrap(text.replace("\n", " "), font, max_w, 1)[0] if text.strip() else ""


# ─────────── 작은 아이콘 (도트) ───────────
ICONS = {
    "kakao": ["..#######..", ".#########.", "###########", "###########", "###########",
              ".#########.", "..#######..", "..##.......", ".#........."],
    "mail": ["###########", "##.......##", "#.#.....#.#", "#..#...#..#", "#...#.#...#",
             "#....#....#", "#.........#", "###########"],
    "calendar": [".#.....#.", "#########", "#########", "#.......#", "#.#.#.#.#",
                 "#.......#", "#.#.#.#.#", "#.......#", "#########"],
    "check": ["..........#", ".........##", "........##.", "#......##..", "##....##...",
              ".##..##....", "..####.....", "...##......"],
    "slack": ["..#..#...", "..#..#...", "#########", "..#..#...", "..#..#...",
              "#########", "..#..#...", "..#..#...", "..#..#..."],
    "summary": ["#########", "#.......#", "#.#####.#", "#.......#", "#.####..#",
                "#.......#", "#.###...#", "#.......#", "#########"],
}


def icon(d, name, x, y, scale=1):
    for j, row in enumerate(ICONS[name]):
        for i, c in enumerate(row):
            if c == "#":
                d.rectangle([x + i * scale, y + j * scale, x + i * scale + scale - 1, y + j * scale + scale - 1], fill=1)


# ─────────── 화면들 ───────────
def name_strip(text):
    """알림 때 얼굴 아래 이름 한 줄 (128×16)"""
    img = Image.new("1", (W, 16), 0)
    d = ImageDraw.Draw(img)
    text = ellipsize(clean(text), BOLD, W - 2)
    x = max(0, (W - width(text, BOLD)) // 2)
    d.text((x, 8), text, font=BOLD, fill=1, anchor="lm")
    return img


def _header(d, ico, title, right=""):
    icon(d, ico, 0, 3)
    rw = width(right, SMALL) + 3 if right else 0
    d.text((14, 0), ellipsize(title, BOLD, W - 15 - rw), font=BOLD, fill=1)
    if right:
        d.text((W - rw + 2, 2), right, font=SMALL, fill=1)
    d.line([0, 16, W - 1, 16], fill=1)


def message_pages(app, room, sender, body, max_pages=2):
    """메시지 내용: 맨 위 = 아이콘 + 방(또는 발신자), 아래 3줄 = (보낸 사람:) 내용"""
    room, sender, body = clean(room), clean(sender), clean(body)
    text = body or "(내용 없음)"
    if app in ("kakao", "slack") and sender and sender != room:
        text = f"{sender}: {text}"
    lines = wrap(text, BODY, W - 2, 3 * max_pages)
    pages = []
    for p in range(0, len(lines), 3):
        img = Image.new("1", (W, H))
        d = ImageDraw.Draw(img)
        _header(d, app if app in ("mail", "slack") else "kakao", room)
        for i, ln in enumerate(lines[p:p + 3]):
            d.text((1, 18 + i * 15), ln, font=BODY, fill=1)
        if p + 3 < len(lines):
            d.polygon([(122, 59), (127, 59), (124, 63)], fill=1)   # ▼ 다음 장 있음
        pages.append(img)
    return pages


def _summary_header(d, app, room, person, right=""):
    """요약 카드 제목: 흰 띠에 '홍길동님의 메시지 요약' — 새 메시지 화면과 한눈에 구분. 길면 이름만 줄임"""
    d.rectangle([0, 0, W - 1, 15], fill=1)
    rw = width(right, SMALL) + 5 if right else 0
    room_w, what = W - 4 - rw, "메일 요약" if app == "mail" else "메시지 요약"
    tails = [f"님의 {what}", f"님 {what}", "님 요약"] if person else [f" {what}", " 요약"]
    tail = next((t for t in tails if width(room + t, SMALL) <= room_w), tails[-1])
    title = ellipsize(room, SMALL, room_w - width(tail, SMALL)) + tail
    d.text((2, 8), title, font=SMALL, fill=0, anchor="lm")
    if right:
        d.text((W - 2, 8), right, font=SMALL, fill=0, anchor="rm")


def card(app, room, text, count=0, index=None, total=None, is_summary=False, person=False):
    """자동 전환용 카드 한 장 — 방 이름 + (n/N) + 요약(또는 마지막 메시지) 3줄. person: 1:1 방이면 이름에 '님'"""
    room, text = clean(room), clean(text)
    img = Image.new("1", (W, H))
    d = ImageDraw.Draw(img)
    right = f"{index}/{total}" if total and total > 1 else ""
    if is_summary:
        _summary_header(d, app, room, person, right)
    else:
        _header(d, app if app in ("mail", "slack") else "kakao", room, right)
    lines = wrap(text, BODY, W - 2, 3)
    for i, ln in enumerate(lines):
        d.text((1, 18 + i * 15), ln, font=BODY, fill=1)
    return img


def info(kind, title, body=""):
    """아이콘(크게) + 제목 + 본문 — 일정, AI 작업 끝"""
    title, body = clean(title), clean(body)
    img = Image.new("1", (W, H))
    d = ImageDraw.Draw(img)
    icon(d, kind, 3, 20, scale=3)
    tx = 40
    t_lines = wrap(title, BOLD, W - tx, 2)
    b_lines = wrap(body, BODY, W - tx, max(1, 3 - len(t_lines))) if body else []
    h = len(t_lines) * 17 + len(b_lines) * 15
    y = max(0, (H - h) // 2)
    for ln in t_lines:
        d.text((tx, y), ln, font=BOLD, fill=1)
        y += 17
    for ln in b_lines:
        d.text((tx, y), ln, font=BODY, fill=1)
        y += 15
    return img


# ─────────── 바이트로 (한 줄 = 16바이트, 왼쪽 픽셀이 MSB) ───────────
def to_bytes(img):
    return img.convert("1").tobytes()   # PIL "1" 모드 raw 가 바로 이 형식 (행 우선, MSB 먼저)


def save_preview(img, path, scale=4):
    img.convert("L").resize((img.width * scale, img.height * scale), Image.NEAREST).save(path)
