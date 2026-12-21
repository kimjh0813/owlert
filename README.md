# owlert

평소엔 잠들어 있다가 알림이 오면 깨어나 보여 주는 부엉이 데스크톱 비서.
ESP32-CAM + SSD1306 OLED(128×64), 맥에서 돌아가는 Python bridge.

```
맥 (bridge/owlert.py)                                      ESP32-CAM ──I2C──▶ OLED 128×64
  알림 센터 기록 → 카톡/메일 읽기                ──USB 시리얼──▶  부엉이 얼굴(잠/깸/놀람/좋아함)
  방별 미확인 모음 · 5분 조용하면 요약                          맥이 그린 화면(한글) 표시
  한글 화면을 1비트 그림으로 렌더                  ◀──────────  스위치 상태 (표시 켬/끔)
  캘린더 · AI 작업 끝
```

## 1차 테스트: 카톡 알림이 보드에 뜨는지

### 0. 준비 (한 번)

```bash
cd ~/Desktop/test/owlert
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

**전체 디스크 접근 권한** — 맥은 알림 기록 파일을 보호해서, 이 권한 없이는 카톡 알림을 읽을 수 없습니다.
시스템 설정 › 개인정보 보호 및 보안 › 전체 디스크 접근 권한 에서 bridge 를 실행할 **터미널 앱**(Terminal / iTerm / VS Code …)을 켜고, 그 터미널을 완전히 껐다 다시 여세요.

카카오톡 쪽: 맥 시스템 설정 › 알림 › 카카오톡 알림 허용, 카카오톡 설정 › 알림 › **메시지 미리보기** 켜기 (끄면 내용 없이 "새 메시지" 로만 옴).

### 1. 점검

```bash
cd bridge && ../.venv/bin/python owlert.py --check
```

`✔ 알림 센터 db 읽기 가능` 과 보드 `hello oled=1 …` 가 나오면 준비 끝.

### 2. 보드 화면만 먼저 보기 (가짜 카톡)

```bash
../.venv/bin/python owlert.py --test
```

놀란 부엉이 + 방 이름 → 메시지 내용 → 요약 카드 → 작업 끝 화면 → 좋아함 → 잠 순서로 나옵니다.

### 3. 진짜 카톡

```bash
../.venv/bin/python owlert.py
```

다른 폰/사람에게 카톡을 받아 보세요. **카톡 창이 맨 앞에 있으면 알림이 안 오므로** 다른 앱을 앞에 두고 테스트합니다.
로그에 `카톡 [방] 보낸사람: 내용` 이 찍히고 보드가 깨어나면 성공. 카톡을 앞으로 띄우면 미확인이 지워지고 다시 잠듭니다.

단톡방에서 방 이름/보낸 사람이 뒤바뀌어 보이면 아래 결과를 알려 주세요 (카톡 버전마다 칸이 달라서 맞춰야 함):

```bash
../.venv/bin/python owlert.py --dump kakao
```

bridge 를 켠 채로 가짜 메시지를 넣어 볼 수도 있습니다:

```bash
../.venv/bin/python owlert.py --inject "피지컬미디어 팀" "김누누" "내일 회의 3시 어때요?"
```

### 보드 없이 돌려 보기 (`--dry`)

평소 모드나 `--test` 뒤에 `--dry` 를 붙이면 USB 보드 없이 돌아갑니다.
보드로 보낼 프레임(ALERT / PAGE / SLEEP / BADGE / FACE)은 로그로 찍히고, 화면은 `preview/dry/` 에 PNG 로 남습니다 (켤 때마다 새로).

```bash
../.venv/bin/python owlert.py --dry
# 다른 터미널에서
../.venv/bin/python owlert.py --inject "피지컬미디어 팀" "김누누" "내일 회의 3시 어때요?"
```

스위치 숨김은 `touch ~/.owlert/hide` / `rm ~/.owlert/hide` 로 흉내 낼 수 있습니다.
슬랙 메시지는 `--inject --slack "#general" "김누누" "배포 끝났어요"` 처럼 넣습니다.

### 슬랙

슬랙도 맥 알림 기록에서 읽습니다 (API 토큰 필요 없음). 시스템 설정 › 알림 › Slack 알림 허용, 슬랙 앱 환경설정 › 알림 에서 받을 알림(DM·멘션·전체)을 고르세요.
채널/보낸 사람이 뒤바뀌어 보이면 `../.venv/bin/python owlert.py --dump slack` 결과로 칸을 맞춥니다.

### 카톡 빠르게 받기 (배너 없이)

맥 알림 기록은 맥이 약 5초씩 모았다가 저장해서, 그것만 읽으면 5초 늦습니다. 그래서 두 길을 같이 씁니다.

- **빠른 경로 (1초 이내)**: 카톡 창의 채팅 목록을 접근성으로 0.3초마다 읽어, 방의 '안읽음 N'이 늘면 바로 표시. 단톡 보낸 사람은 몇 초 뒤 알림 기록이 오면 채워짐.
- 빠른 경로가 켜져 있으면 카톡은 **방마다** 지움: 폰이나 맥에서 그 방을 읽어 '안읽음'이 사라지면 부엉이에서도 그 방만 지움 (카톡 창이 앞에 있다고 한꺼번에 지우지 않음). 창이 닫혀 있던 동안 읽은 방도 창이 다시 읽히면 지움. 목록 위쪽에 안 보이는 등 확인이 안 되는 방은 카톡을 앞에 띄우면 지움.
  필요: 카톡 앱 켜짐 + 메인 창 있음(가려져도 됨), Python.app 에 **손쉬운 사용** 권한. 단톡은 보낸 사람 없이 내용만.
- **기록 경로 (약 5초)**: 알림 기록에서 읽음. 빠른 경로가 이미 보여 준 건 건너뛰고, 놓친 것만 표시.

맥 화면에 배너를 안 띄우려면 시스템 설정 › 알림 › 카카오톡(메일·Slack 도 같음): **알림 허용 켬**, **알림 센터만 체크**, 데스크탑·잠금 화면 체크 해제.
(셋 다 끄거나 알림 허용을 끄면 알림 기록이 안 남아 기록 경로가 아무것도 못 받음)

메일은 크롬 Gmail 알림이 아니라 맥 **메일** 앱(Gmail 계정 추가)으로 받습니다. 크롬 Gmail 알림은 Gmail 이 몇 초 뒤 스스로 닫아서 기록이 남기 전에 사라집니다.

## 기능 현황

| # | 기능 | 상태 |
|---|---|---|
| 1 | 평소 잠, 알림 오면 깸 | ✅ |
| 2 | 카톡(방/보낸 사람 + 내용), 메일(발신자 + 제목), 슬랙(채널/보낸 사람 + 내용) | ✅ 카톡 검증 · Apple Mail/크롬 지메일 알림도 읽음 (미검증) · 슬랙은 알림 기록에서 읽음 (칸 배치 확인 필요: `--dump slack`) |
| 3 | 구글 캘린더 30분·10분 전 | ✅ 비공개 iCal 주소 설정 시 (아래) · 늦게 등록된 일정은 바로 한 번 알림 |
| 4 | AI 작업 끝 | ✅ Claude Code 훅 · Codex CLI notify (ChatGPT 앱은 알림 훅이 없어 제외) |
| 5 | 방별 미확인 모음 · 5분 조용하면 요약 · 광고 제외 | ✅ 기본은 API 없는 간이 요약, `"summary": "gpt"` 로 GPT |
| 6 | 요약 화면 자동 전환 | ✅ 8초 간격, 끝나면 처음부터 |
| 7 | 앱 열면 그 앱 미확인 전부 지움 | ✅ Mail / 크롬 지메일 탭 / Slack · 카톡은 빠른 경로가 켜지면 읽은 방만 지움 |
| 8 | 카메라로 다른 사람 감지 시 숨김 | ✅ YOLO 로 2명 이상 보이면 숨김 — 아래 [카메라](#카메라-2명-이상이면-숨김) |
| 9 | 스위치로 표시 켜고 끄기 | ✅ GPIO15 ↔ GND (올림 = GND 에 닿음 = 표시, 내림 = 숨김) |

숨김 중(스위치·카메라)에도 미확인 수집·요약은 계속되고, 부엉이만 깨어났다 잡니다.

## 설정 — `~/.owlert/config.json` (전부 선택)

```json
{
  "gcal_ics": "https://calendar.google.com/calendar/ical/.../basic.ics",
  "summary": "gpt",
  "openai_api_key": "sk-...",
  "openai_model": "gpt-6-luna",
  "quiet_secs": 300,
  "rotate_secs": 8,
  "summary_every_secs": 180,
  "summary_show_secs": 20,
  "ai_done_min_secs": 0,
  "show_content": true
}
```

- **요약 슬라이드**: 안 읽은 방이 `quiet_secs`(5분) 조용하면 AI 요약을 한 번 띄우고, 그 뒤 부엉이(잠) 상태에서 `summary_every_secs`(3분)마다 요약 1 → 요약 2 → … → 부엉이 순서로 한 장에 `summary_show_secs`(20초)씩 다시 보여 줌. 방을 읽으면 빠지고, 새 메시지가 오면 슬라이드를 끊고 새 메시지부터.
- **구글 캘린더**: 캘린더 설정 › 내 캘린더 › 통합 › *iCal 형식의 비공개 주소* 복사. 30초마다 가져옴 (`calendar_every_secs`).
  30분·10분 전을 이미 지나서 등록된 일정은 가져오자마자 남은 시간으로 한 번 알림: 14분 전 등록 → 바로 "14분 뒤", 10분 전에 한 번 더 / 9분 전 등록 → "9분 뒤" 한 번.
- **Claude Code 작업 끝**: [`mac/claude-hooks.json`](mac/claude-hooks.json) 의 `hooks` 를 `~/.claude/settings.json` 에 합치기.
- **Codex CLI**: `~/.codex/config.toml` 에 `notify = ["sh", "/Users/<you>/Desktop/test/owlert/mac/ai_done.sh", "done", "codex"]`.

## 카메라: 2명 이상이면 숨김

카메라 사진에서 사람을 세서(YOLO, 맥 안에서) **2명 이상**이면 스위치를 내린 것처럼 메신저 내용을 숨깁니다.
그 뒤 **10초** 동안 계속 1명 이하로 보이면 다시 보여 줍니다. 일정·AI 작업 끝 화면은 스위치처럼 그대로 나옵니다.
사진은 메모리에서만 쓰고 버립니다 (저장·전송 없음, ultralytics 사용 통계도 끔).

1. 설치 (PyTorch 포함 수백 MB): `.venv/bin/pip install -r requirements-camera.txt`
2. `~/.owlert/config.json` 에 `"camera": "board"` (ESP32-CAM) 또는 `"camera": "mac"` (맥 웹캠)
   - `board`: 카메라를 넣은 펌웨어를 다시 구워야 함. 보드 hello 에 `cam=1` 이 보이면 됨.
     사진은 USB 시리얼로 받음 (QVGA, 한 장 ~1초).
   - `mac`: 처음 켤 때 맥이 터미널의 카메라 권한을 물음 (자동 실행이면 Python.app 에 카메라 권한).
3. 처음 켤 때 모델 `yolo11n.pt`(약 5MB)를 `~/.owlert/` 에 한 번 받음.
4. 점검 (bridge 는 끄고): `../.venv/bin/python owlert.py --camera` (또는 `--camera board` / `--camera mac`)
   사진마다 `사람 N명 (확신도 …)` 이 찍히고, 박스 그린 사진이 `preview/camera.jpg` 에 계속 덮어써짐 → 각도 확인.

| 설정 | 기본 | |
|---|---|---|
| `cam_people` | 2 | 이 수 이상이면 숨김 |
| `cam_clear_secs` | 10 | 사람이 줄고 이만큼 지나면 숨김 풀기 |
| `cam_every_secs` | 1.0 | 사진 간격 |
| `cam_conf` | 0.5 | 사람으로 볼 최소 확신도 (어깨만 보이는 사람을 놓치면 낮추기) |
| `cam_imgsz` | 320 | YOLO 입력 크기 (멀리 있는 사람까지 보려면 480·640) |
| `cam_rotate` | 0 | 카메라가 돌아가 달렸으면 시계 방향 90/180/270 |

카메라가 30초 넘게 사진을 못 주면 카메라 숨김은 풀리고 로그에 남습니다 (확실히 숨기려면 스위치).

## 하드웨어

| OLED | ESP32-CAM |
|---|---|
| VCC | 3V3 |
| GND | GND |
| SDA | GPIO13 |
| SCL | GPIO14 |

펌웨어가 부팅 때 GPIO 15/14/13/12/2 의 모든 짝을 훑어 OLED 를 스스로 찾습니다 (지금 배선: SDA=13, SCL=14).
스위치는 GPIO15 ↔ GND (펌웨어의 `SW_PIN`). 올리면(GND 에 닿으면) 표시, 내리면 숨김. 부팅 로그 `@owl pins gpio15=1 gpio12=1 gpio2=…` 로 어느 핀이 GND 에 닿았는지 볼 수 있어요.

### 펌웨어 굽기

```bash
A="/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli"
"$A" compile --fqbn esp32:esp32:esp32cam firmware/owlert && "$A" upload --fqbn esp32:esp32:esp32cam -p /dev/cu.usbserial-130 firmware/owlert
```

(bridge 가 켜져 있으면 포트를 잡고 있으니 먼저 끄기.)
처음 보드에 있던 펌웨어는 `firmware/backup/original_firmware_4MB.bin` 에 통째로 백업해 두었습니다 (git 에는 안 올라감). 되돌리기:
`esptool --port /dev/cu.usbserial-130 write-flash 0 firmware/backup/original_firmware_4MB.bin`

### 시리얼 프레임 (115200)

`A5 5A | type | len(2, LE) | payload | xor(payload)` —
`0x10` 얼굴, `0x11` 알림(종류 + ms + 128×16 이름), `0x12` 화면(ms + 1024B), `0x13` 잠, `0x14` 미확인 수, `0x15` ping, `0x16` 카메라 사진 요청.
보드 → 맥: `@owl hello … cam=1`, `@owl sw hidden=0/1`, `@owl rx …`, `@owl jpg len=N` + JPEG N 바이트.

## 자동 실행

```bash
mac/install.sh       # 로그인 때 자동 실행, 로그 ~/.owlert/bridge.log
mac/install.sh off
```

자동 실행은 터미널 밖에서 돌기 때문에, 스크립트가 알려 주는 **Python.app** 에 전체 디스크 접근 권한을 따로 줘야 합니다.

## 파일

| 파일 | 하는 일 |
|---|---|
| `bridge/owlert.py` | 메인 루프, 화면 순서 정하기, 점검/테스트 명령 |
| `bridge/notifications.py` | 알림 센터 db 읽기 (카톡/메일) |
| `bridge/store.py` | 방별 미확인, 방별 5분 타이머, 앱 단위 지우기 |
| `bridge/summarizer.py` | 간이 요약 / GPT 요약 |
| `bridge/sources.py` | 맨 앞 앱, 이벤트 파일, 구글 캘린더 |
| `bridge/render.py` | 한글 화면 그리기 (`--preview` 로 PNG 확인) |
| `bridge/board.py` | 시리얼 프레임, 보드 카메라 사진 받기 |
| `bridge/camera.py` | 카메라 사진에서 사람 세기 (YOLO) → 숨김 |
| `firmware/owlert/owlert.ino` | 부엉이 얼굴, 화면 표시, 스위치, 카메라 사진 |
| `mac/ai_done.sh` | AI 작업 시작/끝 기록 (Claude 훅, Codex notify) |

참고: [nu87-desk-penguin](https://github.com/haeun2525/nu87-desk-penguin) — 알림 센터 db 를 읽고 한글을 맥에서 그려 보내는 방식을 참고했습니다.
