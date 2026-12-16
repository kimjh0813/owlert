"""방 하나의 미확인 메시지 요약.

summary = "local" : API 없이 '메시지 n개 · 마지막 내용' (1차 테스트용)
summary = "gpt"   : OpenAI Chat Completions 로 한 문장 요약 (키: config openai_api_key 또는 OPENAI_API_KEY)
"""
import json
import os
import urllib.request

PROMPT = (
    "너는 데스크톱 알림 비서야. 아래는 한 대화방에서 사용자가 아직 확인하지 않은 메시지들이야. "
    "무슨 이야기인지 한국어 한 문장(40자 안팎)으로 요약해. '~하고 있어요/~했어요' 같은 부드러운 말투로, "
    "방 이름을 주어로 써. 예: \"피지컬미디어 팀에서 발표 역할과 회의 시간을 논의하고 있어요.\" "
    "요약 문장만 답해."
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
        "model": cfg.get("openai_model", "gpt-5-mini"),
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
    with urllib.request.urlopen(req, timeout=60) as r:
        out = json.load(r)
    return out["choices"][0]["message"]["content"].strip()


def summarize(room, cfg):
    if cfg.get("summary") == "gpt":
        try:
            return gpt(room, cfg)
        except Exception as e:
            print("[summary] GPT 실패, 로컬 요약 사용:", e)
    return local(room)
