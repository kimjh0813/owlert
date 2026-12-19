"""카메라로 사람 수 세기 → 사람이 cam_people(2)명 이상 보이면 메신저 내용 숨김 (스위치를 내린 것과 같음).

  사람 찾기는 YOLO(ultralytics, COCO 'person') — 맥 안에서 돌림.
  사진은 메모리에서만 쓰고 버림. 저장·전송 안 함 (--camera 점검 때만 preview/camera.jpg 한 장을 덮어씀).

  camera = "board"  ESP32-CAM 카메라 (USB 시리얼로 JPEG 를 받음, 카메라를 넣은 펌웨어를 구워야 함)
           "mac"    맥 웹캠 (OpenCV, 터미널에 카메라 권한 필요)

  숨김: 사람이 cam_people 명 이상 보인 사진이 한 장이라도 있으면 바로
  풀림: 그 뒤 cam_clear_secs 초 동안 계속 적게 보이면
  카메라가 LOST_SECS 초 넘게 사진을 못 주면 카메라 숨김은 풀고 로그로 알림 (계속 숨기고 싶으면 스위치)
"""
import io
import os
import threading
import time

import config

PERSON = 0          # COCO 클래스 번호: 사람
LOST_SECS = 30


class CameraWatch:
    def __init__(self, cfg, board=None, log=print, debug_out=None):
        self.cfg = cfg
        self.board = board
        self.log = log
        self.debug_out = debug_out      # --camera 점검: 박스 그린 사진을 여기에 덮어씀
        self.source = str(cfg.get("camera") or "").lower()
        self.crowded = False            # True = 사람이 많음 → 숨김
        self.count = None               # 마지막으로 센 사람 수
        self.last_crowd = 0             # 마지막으로 많이 보인 시각
        self.last_ok = time.time()      # 마지막으로 사진을 받은 시각
        self.failing = False
        self.model = None
        self.cap = None

    # ─── 상태 (사진 한 장마다) ───
    def update(self, n, now=None):
        now = time.time() if now is None else now
        changed = n != self.count
        self.count = n
        if n >= self.cfg["cam_people"]:
            self.last_crowd = now
            if not self.crowded:
                self.crowded = True
                self.log(f"카메라: 사람 {n}명 → 내용 숨김")
        elif self.crowded and now - self.last_crowd >= self.cfg["cam_clear_secs"]:
            self.crowded = False
            self.log(f"카메라: {self.cfg['cam_clear_secs']:g}초 동안 {n}명 → 숨김 풀림")
        return changed

    def no_frame(self, why, now=None):
        now = time.time() if now is None else now
        if not self.failing:
            self.failing = True
            self.log(f"카메라: 사진 못 받음 — {why}")
        if self.crowded and now - self.last_ok >= LOST_SECS:
            self.crowded = False
            self.log(f"카메라: {LOST_SECS}초 동안 사진이 없어 카메라 숨김 풀림 (계속 숨기려면 스위치)")

    # ─── 사진 ───
    def _grab_board(self):
        jpg = self.board.snap(timeout=5)
        if not jpg:
            hint = " (보드 hello 에 cam=1 이 없음 → 카메라 넣은 펌웨어를 구워야 함)" if self.board.cam is not True else ""
            raise IOError("보드 카메라 대답 없음" + hint)
        from PIL import Image
        return Image.open(io.BytesIO(jpg)).convert("RGB")

    def _grab_mac(self):
        import cv2
        from PIL import Image
        if self.cap is None:
            cap = cv2.VideoCapture(int(self.cfg["cam_index"]))
            if not cap.isOpened():
                raise IOError("맥 카메라를 못 엶 (시스템 설정 › 개인정보 보호 및 보안 › 카메라 에서 터미널 허용)")
            self.cap = cap
        for _ in range(3):              # 쌓여 있던 옛 화면은 버리고 지금 화면
            self.cap.grab()
        ok, frame = self.cap.retrieve()
        if not ok:
            self.cap.release()
            self.cap = None
            raise IOError("맥 카메라 화면 없음")
        return Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))

    def grab(self):
        img = self._grab_board() if self.source == "board" else self._grab_mac()
        rot = int(self.cfg["cam_rotate"]) % 360
        return img.rotate(-rot, expand=True) if rot else img     # cam_rotate: 시계 방향 각도

    # ─── 사람 세기 ───
    def load(self):
        try:
            from ultralytics import YOLO
        except ImportError:
            raise RuntimeError("ultralytics 가 없음 → .venv/bin/pip install -r requirements-camera.txt")
        try:
            from ultralytics import settings
            settings.update({"sync": False})    # ultralytics 사용 통계 안 보냄
        except Exception:
            pass
        path = os.path.expanduser(self.cfg["cam_model"])
        if not os.path.isabs(path):
            path = os.path.join(config.HOME, path)
        if not os.path.exists(path):
            self.log(f"카메라: 모델을 처음 한 번 받음 → {path}")
        self.model = YOLO(path)

    def count_people(self, img):
        r = self.model.predict(img, classes=[PERSON], conf=self.cfg["cam_conf"],
                               imgsz=self.cfg["cam_imgsz"], verbose=False)[0]
        return len(r.boxes), r

    # ─── 돌리기 ───
    def start(self):
        if self.source not in ("board", "mac"):
            self.log(f"카메라: camera={self.source!r} 는 모르는 값 (\"board\" 또는 \"mac\") → 끔")
            return False
        threading.Thread(target=self.run, daemon=True).start()
        return True

    def run(self):
        try:
            self.load()
        except Exception as e:
            self.log(f"카메라 끔: {e}")
            return
        where = "보드 카메라" if self.source == "board" else "맥 웹캠"
        self.log(f"카메라 켬 ({where}) — 사람 {self.cfg['cam_people']}명 이상 보이면 내용 숨김")
        every = self.cfg["cam_every_secs"]
        while True:
            t0 = time.time()
            try:
                img = self.grab()
            except Exception as e:
                self.no_frame(e)
                time.sleep(max(every, 3))
                continue
            if self.failing:
                self.failing = False
                self.log("카메라: 사진 다시 받음")
            self.last_ok = time.time()
            try:
                n, r = self.count_people(img)
            except Exception as e:
                self.log(f"카메라: 사람 세기 실패 — {e}")
                time.sleep(max(every, 3))
                continue
            changed = self.update(n)
            if self.debug_out:
                self.show_debug(n, r, t0, changed)
            elif changed:
                self.log(f"카메라: 사람 {n}명")      # 사람 수가 바뀔 때만
            time.sleep(max(0.05, every - (time.time() - t0)))

    def show_debug(self, n, r, t0, changed=True):
        confs = ", ".join(f"{c:.2f}" for c in r.boxes.conf.tolist())
        if changed:                                  # 로그는 사람 수가 바뀔 때만, 사진은 매번 덮어씀
            self.log(f"사람 {n}명" + (f" (확신도 {confs})" if n else "") +
                     f" · {(time.time() - t0) * 1000:.0f}ms" + (" · 숨김 중" if self.crowded else ""))
        try:
            from PIL import Image
            Image.fromarray(r.plot()[..., ::-1].copy()).save(self.debug_out)   # plot() 은 BGR
        except Exception as e:
            self.log(f"점검 사진 저장 실패: {e}")
