"""설정 — ~/.owlert/config.json (없으면 기본값). 맥 밖으로 나가는 건 없음."""
import json
import os

HOME = os.path.expanduser("~/.owlert")
CONFIG = os.path.join(HOME, "config.json")
EVENTS = os.path.join(HOME, "events.jsonl")     # ai_done.sh / 테스트 주입이 한 줄씩 씀
LOG_RECENT = os.path.join(HOME, "recent.jsonl")  # 받은 알림 최근 200개 (디버깅용, 맥 안에만)

DEFAULTS = {
    "serial_port": None,          # None = /dev/cu.usbserial* 첫 번째
    "show_content": True,         # False 면 이름·내용 없이 부엉이만
    "quiet_secs": 300,            # 방마다 마지막 메시지 뒤 이만큼 조용하면 요약
    "rotate_secs": 8,             # 요약/미확인 화면 자동 전환 간격
    "idle_rotate": False,         # True: 메시지 뒤 미확인 방 카드를 계속 돌림 / False: 보여 주고 바로 잠 (숫자만 남음)
    "alert_secs": 2.0,            # 놀란 얼굴 + 이름
    "page_secs": 6,               # 메시지 내용 한 장
    "summary": "local",           # "local" (API 안 씀) | "gpt"
    "openai_api_key": "",         # 비우면 환경변수 OPENAI_API_KEY
    "openai_model": "gpt-5-mini",
    "gcal_ics": "",               # 구글 캘린더 '비공개 주소(iCal 형식)'
    "calendar_before_mins": [30, 10],
    "ai_done_min_secs": 0,        # 이보다 짧게 걸린 AI 작업은 알리지 않음 (0 = 매번)
    "ad_patterns": [r"[\(\[]\s*광고\s*[\)\]]"],
}


def load():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG) as f:
            cfg.update(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as e:
        print("[config] config.json 읽기 실패, 기본값 사용:", e)
    return cfg


def ensure_home():
    os.makedirs(HOME, exist_ok=True)
