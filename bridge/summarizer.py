"""방 하나의 미확인 메시지 요약.

summary = "local" : API 없이 '메시지 n개 · 마지막 내용' (1차 테스트용)
summary = "gpt"   : OpenAI Chat Completions 로 한 문장 요약 (키: config openai_api_key 또는 OPENAI_API_KEY)
"""
import json
import os
import urllib.request

import config

PROMPT = (
    "너는 책상 위 작은 OLED 화면(한 줄 12자, 3줄)에 띄울 알림 요약을 쓰는 비서야. "
    "아래는 한 대화방에서 사용자가 아직 안 읽은 메시지들이야. 방 이름은 화면 위에 따로 나오니 쓰지 마.\n"
    "규칙:\n"
    "- 공백 포함 36자 이내, 한 덩어리로.\n"
    "- 중요한 것만: 사용자에게 온 요청·질문, 정해진 일, 날짜·시간·장소, 마감, 숫자, 문제 발생.\n"
    "- 인사, 잡담, 감탄, 이모티콘, 맞장구('ㅇㅋ', '좋아요'), 반복 내용은 버려.\n"
    "- 중요한 게 여럿이면 쉼표로 이어. 누가 했는지가 중요하면 이름을 짧게.\n"
    "- 군더더기 없는 메모체로 끝내 (예: '~함', '~ 예정', '~ 요청'). 존댓말·설명 금지.\n"
    "- 정말 별 내용이 없으면 '잡담 위주, 확인 필요 없음'.\n"
    "예: \"내일 3시 회의 확정, 자료는 박미미 준비\" / \"배포 실패, 김누누가 로그 확인 요청\"\n"
    "요약만 답해."
)


def local(room):
    n = len(room.msgs)
    _, sender, body = room.msgs[-1]
    who = f"{sender}: " if sender and sender != room.name else ""
    return f"메시지 {n}개 · {who}{body}"


def gpt(room, cfg):
    key = cfg.get("openai_api_key") or os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OpenAI 키 없음 (config openai_api_key 또는 OPENAI_API_KEY)")
    lines = "\n".join(f"{s}: {b}" for _, s, b in room.msgs[-30:])
    body = {
        "model": cfg.get("openai_model", "gpt-6-luna"),
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": f"방 이름: {room.name}\n메시지:\n{lines}"},
        ],
    }
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60, context=config.ssl_context()) as r:
        out = json.load(r)
    return out["choices"][0]["message"]["content"].strip()


def summarize(room, cfg):
    if cfg.get("summary") == "gpt":
        try:
            return gpt(room, cfg)
        except Exception as e:
            print("[summary] GPT 실패, 로컬 요약 사용:", e)
    return local(room)
