/*
 * Owlert — ESP32-CAM + SSD1306 OLED (128x64) 부엉이 알림 비서
 *
 * 보드는 "화면"만 맡는다. 무엇을 언제 보여줄지는 맥의 bridge 가 정해서 USB 시리얼로 보낸다.
 * 한글 글꼴이 보드에 없으니 글자가 들어간 화면은 맥이 1비트 그림으로 그려서 보낸다.
 *
 * ── 배선 ─────────────────────────────────────────────
 *   OLED VCC → 3V3, GND → GND, SDA/SCL → 아래 후보 중 아무 핀
 *   부팅할 때 GPIO 15,14,13,12,2 의 모든 짝을 훑어 OLED(0x3C/0x3D)가 대답하는 핀을 스스로 찾는다.
 *   (고정하고 싶으면 아래 OLED_SDA / OLED_SCL 을 숫자로)
 *   스위치: GPIO15 ↔ GND (SW_PIN, −1 로 두면 OLED 가 안 쓰는 13 → 12 → 2 중 첫 번째)
 *          스위치 올림(GND 닿음, LOW) = 표시 켬, 내림(HIGH) = 표시 끔
 *
 * ── 시리얼 (115200) ───────────────────────────────────
 *   맥 → 보드: 바이너리 프레임  A5 5A | type | len(2, LE) | payload | xor(payload)
 *     0x10 FACE   [mode]                 0=잠 1=깸 2=좋아함
 *     0x11 ALERT  [kind][ms 2B][name 256B 선택]  놀란 얼굴 + 아이콘 (+ 128x16 이름)
 *     0x12 PAGE   [ms 2B][1024B]         맥이 그린 128x64 화면을 ms 동안
 *     0x13 SLEEP  []                     지금 보이는 것 지우고 잠
 *     0x14 BADGE  [count]                잘 때 구석에 안 읽은 수
 *     0x15 PING   []                     hello 다시 보내기
 *     0x16 SNAP   []                     카메라 사진 한 장 (맥이 YOLO 로 사람 수를 셈)
 *   보드 → 맥: 한 줄 텍스트 "@owl ..."
 *     @owl hello oled=1 sda=15 scl=14 sw=13 hidden=0 cam=1
 *     @owl sw hidden=1
 *     @owl jpg len=N  ← 이 줄 바로 뒤에 JPEG N 바이트 (카메라 없으면 len=0)
 *
 * ── 카메라 (AI-Thinker ESP32-CAM 기본 핀) ──────────────
 *   QVGA 320x240 JPEG. 115200 에서 한 장 ~0.5–1초. 사진은 보드에 남기지 않음.
 *   OLED 는 Wire(I2C 0번), 카메라 SCCB 는 I2C 1번(GPIO26/27)이라 겹치지 않음.
 */
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "esp_camera.h"

// ─────────── 핀 (−1 = 자동) ───────────
static int OLED_SDA = -1, OLED_SCL = -1;
static int SW_PIN = 15;                  // 스위치: GPIO15 ↔ GND (sw_probe.py 로 확인)
static const int PROBE_PINS[] = { 15, 14, 13, 12, 2 };
static const int SW_CANDIDATES[] = { 13, 12, 2 };

static const int W = 128, H = 64;
Adafruit_SSD1306 display(W, H, &Wire, -1);
bool oledOk = false;
uint8_t oledAddr = 0;
bool camOk = false;

// ─────────── 상태 ───────────
enum Mode { M_SLEEP, M_AWAKE, M_HAPPY, M_ALERT, M_PAGE };
Mode mode = M_SLEEP;
uint32_t modeStart = 0, modeUntil = 0;   // modeUntil = 0 이면 끝없음
char alertKind = 'k';
bool alertHasName = false;
uint8_t nameBmp[256];
uint8_t pageBmp[1024];
uint8_t badge = 0;
bool hidden = false;                      // 스위치로 끔
float t = 0;
uint32_t blinkAt = 3000, blinkStart = 0;

void setMode(Mode m, uint32_t ms) {
  mode = m; modeStart = millis(); modeUntil = ms ? millis() + ms : 0;
}

// ─────────── I2C 자동 찾기 ───────────
bool probeAddr(uint8_t a) { Wire.beginTransmission(a); return Wire.endTransmission() == 0; }

bool findOled() {
  if (OLED_SDA >= 0 && OLED_SCL >= 0) {
    Wire.begin(OLED_SDA, OLED_SCL, 400000);
    if (probeAddr(0x3C)) { oledAddr = 0x3C; return true; }
    if (probeAddr(0x3D)) { oledAddr = 0x3D; return true; }
    Wire.end();
    return false;
  }
  for (int a : PROBE_PINS) for (int b : PROBE_PINS) {
    if (a == b) continue;
    Wire.begin(a, b, 100000);
    delay(2);
    uint8_t found = probeAddr(0x3C) ? 0x3C : (probeAddr(0x3D) ? 0x3D : 0);
    if (found) { OLED_SDA = a; OLED_SCL = b; oledAddr = found; Wire.setClock(400000); return true; }
    Wire.end();
  }
  return false;
}

// ─────────── 카메라 ───────────
bool initCamera() {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = 5;  c.pin_d1 = 18; c.pin_d2 = 19; c.pin_d3 = 21;
  c.pin_d4 = 36; c.pin_d5 = 39; c.pin_d6 = 34; c.pin_d7 = 35;
  c.pin_xclk = 0; c.pin_pclk = 22; c.pin_vsync = 25; c.pin_href = 23;
  c.pin_sscb_sda = 26; c.pin_sscb_scl = 27;
  c.pin_pwdn = 32; c.pin_reset = -1;
  c.xclk_freq_hz = 20000000;
  c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = FRAMESIZE_QVGA;          // 320x240: 책상 앞 사람 세기엔 충분
  c.jpeg_quality = 14;                    // 클수록 작고 거칢 (10~20)
  c.sccb_i2c_port = 1;                    // OLED(Wire)가 0번을 씀
  if (psramFound()) {
    c.fb_count = 2; c.fb_location = CAMERA_FB_IN_PSRAM; c.grab_mode = CAMERA_GRAB_LATEST;   // 늘 최신 화면
  } else {
    c.fb_count = 1; c.fb_location = CAMERA_FB_IN_DRAM; c.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
  }
  return esp_camera_init(&c) == ESP_OK;
}

// 사진 한 장: 머리 줄 + JPEG. TX 버퍼(16KB)에 넣고 바로 돌아오므로 부엉이 움직임이 안 멈춤.
// 뒤에 찍는 "@owl ..." 줄은 같은 버퍼에서 사진 다음 차례로 나가서 섞이지 않음.
void sendSnap() {
  camera_fb_t *fb = camOk ? esp_camera_fb_get() : nullptr;
  if (!fb) { Serial.println("@owl jpg len=0"); return; }
  Serial.printf("@owl jpg len=%u\n", (unsigned)fb->len);
  Serial.write(fb->buf, fb->len);
  esp_camera_fb_return(fb);
}

// ─────────── 그리기 도우미 ───────────
// 도넛 조각: 각도 0=오른쪽, 90=아래 (화면 y 가 아래로 커지므로)
void fillArc(int cx, int cy, int r0, int r1, float a0, float a1) {
  for (int y = cy - r1; y <= cy + r1; y++) {
    if (y < 0 || y >= H) continue;
    for (int x = cx - r1; x <= cx + r1; x++) {
      if (x < 0 || x >= W) continue;
      int dx = x - cx, dy = y - cy, d2 = dx * dx + dy * dy;
      if (d2 > r1 * r1 || d2 < r0 * r0) continue;
      float a = atan2f((float)dy, (float)dx) * 57.2958f;
      if (a < 0) a += 360;
      if ((a >= a0 && a <= a1) || (a + 360 >= a0 && a + 360 <= a1)) display.drawPixel(x, y, SSD1306_WHITE);
    }
  }
}

void pix(const char *const *rows, int n, int x, int y, int s = 1) {
  for (int r = 0; r < n; r++)
    for (int k = 0; rows[r][k]; k++)
      if (rows[r][k] == '#') display.fillRect(x + k * s, y + r * s, s, s, SSD1306_WHITE);
}
const char *const ZZZ[] = { "####", "..#.", ".#..", "####" };
const char *const TALK[] = {
  "..#######..", ".#########.", "###########", "###########", "###########",
  ".#########.", "..#######..", "..##.......", ".#........." };
const char *const MAIL[] = {
  "###########", "##.......##", "#.#.....#.#", "#..#...#..#", "#...#.#...#",
  "#....#....#", "#.........#", "###########" };
const char *const SLACK[] = {
  "..#..#...", "..#..#...", "#########", "..#..#...", "..#..#...",
  "#########", "..#..#...", "..#..#...", "..#..#..." };
const char *const CAL[] = {
  ".#.....#.", "#########", "#########", "#.......#", "#.#.#.#.#",
  "#.......#", "#.#.#.#.#", "#.......#", "#########" };
const char *const CHECK[] = {
  "..........#", ".........##", "........##.", "#......##..", "##....##...",
  ".##..##....", "..####.....", "...##......" };

const char *const *iconFor(char k, int &n) {
  switch (k) {
    case 'm': n = 8; return MAIL;
    case 's': n = 9; return SLACK;
    case 'c': n = 9; return CAL;
    case 'a': n = 8; return CHECK;
    default:  n = 9; return TALK;
  }
}

// ─────────── 부엉이 얼굴 ───────────
// 눈 두 개 (사진처럼 넓게) + 작은 부리
void drawBeak(int cx, int cy) {
  display.fillTriangle(cx - 4, cy, cx + 4, cy, cx, cy + 5, SSD1306_WHITE);
}

void drawSleep() {
  float breathe = sinf(t * 1.2f) * 1.5f;
  int ey = 30 + (int)lroundf(breathe);
  // 감은 눈 ◡ (아래쪽 호)
  fillArc(40, ey - 6, 13, 16, 25, 155);
  fillArc(88, ey - 6, 13, 16, 25, 155);
  // z 가 오른쪽 위로 떠오름
  float p = fmodf(t * 0.3f, 1.0f);
  pix(ZZZ, 4, 108 + (int)(p * 6), 14 - (int)(p * 10));
  if (p > 0.45f) pix(ZZZ, 4, 116 + (int)(p * 3), 8 - (int)(p * 6));
  // 안 읽은 수 (작게, 왼쪽 위)
  if (badge && !hidden) {
    pix(TALK, 9, 2, 2);
    display.setTextSize(1); display.setTextColor(SSD1306_WHITE);
    display.setCursor(16, 3); display.print(badge > 99 ? 99 : badge);
  }
}

void drawOpenEyes(int lx, int rx, int y, int r, int pr, float gx, float gy, bool blink) {
  if (blink) {
    display.fillRect(lx - r, y - 1, r * 2, 3, SSD1306_WHITE);
    display.fillRect(rx - r, y - 1, r * 2, 3, SSD1306_WHITE);
    return;
  }
  for (int x : { lx, rx }) {
    display.fillCircle(x, y, r, SSD1306_WHITE);
    display.fillCircle(x + (int)(gx * (r - pr - 2)), y + (int)(gy * (r - pr - 2)), pr, SSD1306_BLACK);
  }
}

void drawAwake() {
  uint32_t now = millis();
  bool blink = now - blinkStart < 140;
  if (now >= blinkAt) { blinkStart = now; blinkAt = now + 2200 + random(3000); }
  float gx = sinf(t * 0.7f) * 0.6f, gy = sinf(t * 0.45f) * 0.3f;
  drawOpenEyes(40, 88, 28, 14, 6, gx, gy, blink);
  drawBeak(64, 44);
}

void drawHappy() {
  float bob = -fabsf(sinf(t * 8)) * 3;
  int y = 32 + (int)bob;
  fillArc(40, y + 4, 10, 14, 200, 340);   // ^ ^
  fillArc(88, y + 4, 10, 14, 200, 340);
  drawBeak(64, y + 10);
}

void drawAlert() {
  bool showName = alertHasName;   // 숨길지는 맥이 정함 (메신저만 숨기고 AI·일정은 보임)
  int cy = showName ? 20 : 28;
  int lx = showName ? 30 : 40, rx = showName ? 66 : 88, r = showName ? 12 : 14;
  drawOpenEyes(lx, rx, cy, r, 3, 0, 0, false);   // 놀라서 동그래진 눈
  drawBeak((lx + rx) / 2, cy + r + 1);
  int n; const char *const *ic = iconFor(alertKind, n);
  int by = (showName ? 8 : 16) - (int)lroundf(fabsf(sinf(t * 7)) * 5);
  pix(ic, n, 98, by, 2);
  display.fillRect(123, by - 9, 3, 7, SSD1306_WHITE);
  display.fillRect(123, by, 3, 2, SSD1306_WHITE);
  if (showName) display.drawBitmap(0, 47, nameBmp, 128, 16, SSD1306_WHITE);
}

// ─────────── 시리얼 프레임 받기 ───────────
enum RxSt { R_SYNC0, R_SYNC1, R_TYPE, R_LEN0, R_LEN1, R_DATA, R_SUM };
RxSt rx = R_SYNC0;
uint8_t rxType; uint16_t rxLen, rxPos; uint8_t rxSum;
uint8_t rxBuf[1100];
uint32_t rxLastByte = 0;

void sendHello() {
  Serial.printf("@owl hello oled=%d sda=%d scl=%d addr=0x%02X sw=%d hidden=%d cam=%d\n",
                oledOk, OLED_SDA, OLED_SCL, oledAddr, SW_PIN, hidden, camOk);
}

void handleFrame() {
  uint8_t *p = rxBuf;
  Serial.printf("@owl rx type=0x%02X len=%u\n", rxType, rxLen);
  switch (rxType) {
    case 0x10:
      if (rxLen >= 1) {
        if (p[0] == 0) setMode(M_SLEEP, 0);
        else if (p[0] == 1) setMode(M_AWAKE, 0);
        else setMode(M_HAPPY, rxLen >= 3 ? (p[1] | (p[2] << 8)) : 3000);
      }
      break;
    case 0x11:
      if (rxLen >= 3) {
        alertKind = (char)p[0];
        uint16_t ms = p[1] | (p[2] << 8);
        alertHasName = rxLen >= 3 + 256;
        if (alertHasName) memcpy(nameBmp, p + 3, 256);
        setMode(M_ALERT, ms);
      }
      break;
    case 0x12:
      if (rxLen >= 2 + 1024) {
        uint16_t ms = p[0] | (p[1] << 8);
        memcpy(pageBmp, p + 2, 1024);
        setMode(M_PAGE, ms);
      }
      break;
    case 0x13: setMode(M_SLEEP, 0); break;
    case 0x14: if (rxLen >= 1) badge = p[0]; break;
    case 0x15: sendHello(); break;
    case 0x16: sendSnap(); break;
  }
}

void pollSerial() {
  if (rx != R_SYNC0 && millis() - rxLastByte > 500) rx = R_SYNC0;   // 끊긴 프레임 버림
  while (Serial.available()) {
    uint8_t c = Serial.read();
    rxLastByte = millis();
    switch (rx) {
      case R_SYNC0: if (c == 0xA5) rx = R_SYNC1; break;
      case R_SYNC1: rx = (c == 0x5A) ? R_TYPE : (c == 0xA5 ? R_SYNC1 : R_SYNC0); break;
      case R_TYPE: rxType = c; rx = R_LEN0; break;
      case R_LEN0: rxLen = c; rx = R_LEN1; break;
      case R_LEN1:
        rxLen |= c << 8; rxPos = 0; rxSum = 0;
        if (rxLen > sizeof(rxBuf)) { rx = R_SYNC0; break; }
        rx = rxLen ? R_DATA : R_SUM; break;
      case R_DATA:
        rxBuf[rxPos++] = c; rxSum ^= c;
        if (rxPos >= rxLen) rx = R_SUM;
        break;
      case R_SUM:
        if (c == rxSum) handleFrame();
        else Serial.println("@owl err checksum");
        rx = R_SYNC0;
        break;
    }
  }
}

// ─────────── 스위치 ───────────
bool readHidden() {
  if (SW_PIN < 0) return false;
  return digitalRead(SW_PIN) == HIGH;     // 스위치 내림(GND 떨어짐) = 표시 끔, 올림(GND) = 표시 켬
}

void pollSwitch() {
  static bool last = false; static uint32_t changedAt = 0; static bool stable = false;
  bool now = readHidden();
  if (now != last) { last = now; changedAt = millis(); }
  if (millis() - changedAt > 40 && stable != now) {   // 떨림 걸러냄
    stable = now; hidden = now;
    Serial.printf("@owl sw hidden=%d\n", hidden);
  }
}

// ─────────── setup / loop ───────────
void setup() {
  Serial.setRxBufferSize(4096);   // 1KB 화면이 한 번에 와도 넘치지 않게
  Serial.setTxBufferSize(16384);  // 카메라 사진(JPEG ~5–12KB)을 기다리지 않고 한 번에 넣기
  Serial.begin(115200);
  delay(50);
  randomSeed(esp_random());

  oledOk = findOled();
  if (oledOk) {
    oledOk = display.begin(SSD1306_SWITCHCAPVCC, oledAddr, true, false);   // Wire.begin 은 이미 함
    if (oledOk) { display.clearDisplay(); display.display(); }
  }
  camOk = initCamera();
  if (oledOk) {   // 카메라 초기화가 OLED 방향 설정을 흐트러뜨려 화면이 180도 뒤집히는 걸 막음: 정방향 다시 지정
    display.ssd1306_command(0xA1);   // 세그먼트 좌우
    display.ssd1306_command(0xC8);   // COM 위아래
  }
  if (SW_PIN < 0) {
    for (int c : SW_CANDIDATES) if (c != OLED_SDA && c != OLED_SCL) { SW_PIN = c; break; }
  }
  // 스위치를 어디 꽂았는지 찾기 쉽게: 남는 핀들의 레벨(풀업 상태)을 한 번 알려 줌 (0 = GND 에 닿아 있음)
  Serial.print("@owl pins");
  for (int c : PROBE_PINS) {
    if (c == OLED_SDA || c == OLED_SCL) continue;
    pinMode(c, INPUT_PULLUP); delay(2);
    Serial.printf(" gpio%d=%d", c, digitalRead(c));
  }
  Serial.println();
  if (SW_PIN >= 0) pinMode(SW_PIN, INPUT_PULLUP);
  delay(5);
  hidden = readHidden();
  setMode(M_SLEEP, 0);
  sendHello();
}

void loop() {
  pollSerial();
  pollSwitch();

  static uint32_t lastFrame = 0;
  uint32_t now = millis();
  if (now - lastFrame < 33) return;   // ~30fps
  t += (now - lastFrame) / 1000.0f;
  lastFrame = now;

  if (modeUntil && (int32_t)(now - modeUntil) >= 0) setMode(M_SLEEP, 0);

  static uint32_t lastHello = 0;       // 맥이 나중에 붙어도 알 수 있게 가끔 알림
  if (now - lastHello > 10000) { lastHello = now; sendHello(); }

  if (!oledOk) return;
  display.clearDisplay();
  switch (mode) {
    case M_SLEEP: drawSleep(); break;
    case M_AWAKE: drawAwake(); break;
    case M_HAPPY: drawHappy(); break;
    case M_ALERT: drawAlert(); break;
    case M_PAGE: display.drawBitmap(0, 0, pageBmp, 128, 64, SSD1306_WHITE); break;
  }
  display.display();
}
