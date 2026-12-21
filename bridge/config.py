"""설정 — ~/.owlert/config.json (없으면 기본값). 맥 밖으로 나가는 건 없음."""
import json
import os
import ssl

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
    "summary_every_secs": 180,    # 부엉이(잠) 상태에서 이 간격마다 AI 요약들을 한 장씩 다시 보여 줌 (0 = 안 함)
    "summary_show_secs": 20,      # 요약 한 장 보여 주는 시간
    "alert_secs": 2.0,            # 놀란 얼굴 + 이름
    "page_secs": 6,               # 메시지 내용 한 장
    "summary": "local",           # "local" (API 안 씀) | "gpt"
    "openai_api_key": "",         # 비우면 환경변수 OPENAI_API_KEY
    "openai_model": "gpt-6-luna",
    "gcal_ics": "",               # 구글 캘린더 '비공개 주소(iCal 형식)'
    "calendar_before_mins": [30, 10],   # 이 시각을 지나서 등록된 일정은 바로 한 번 알림
    "calendar_every_secs": 30,    # 캘린더 가져오는 간격
    "ai_done_min_secs": 0,        # 이보다 짧게 걸린 AI 작업은 알리지 않음 (0 = 매번)
    "ad_patterns": [r"[\(\[]\s*광고\s*[\)\]]"],
    # 카메라: 사람이 cam_people 명 이상 보이면 메신저 내용 숨김 (bridge/camera.py)
    "camera": "",                 # "" 끔 | "board" ESP32-CAM 카메라 | "mac" 맥 웹캠
    "cam_people": 2,
    "cam_clear_secs": 10,         # 사람이 줄고 이만큼 계속 적게 보이면 숨김 풀기
    "cam_every_secs": 1.0,        # 사진 간격
    "cam_conf": 0.5,              # 사람이라고 볼 최소 확신도 (0~1, 낮추면 잘 찾지만 헛것도 셈)
    "cam_imgsz": 320,             # YOLO 입력 크기 (클수록 멀리 있는 사람도 찾지만 느림)
    "cam_rotate": 0,              # 카메라가 돌아가 달렸으면 시계 방향 각도 (90 / 180 / 270)
    "cam_index": 0,               # "mac": 몇 번째 카메라
    "cam_model": "yolo11n.pt",    # ~/.owlert/ 아래 (없으면 처음 켤 때 한 번 받음, 약 5MB)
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


def ssl_context():
    """HTTPS 인증서: python.org 파이썬은 기본 인증서 목록이 없어 certifi 것을 씀 (없으면 시스템 기본)"""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def ensure_home():
    os.makedirs(HOME, exist_ok=True)
