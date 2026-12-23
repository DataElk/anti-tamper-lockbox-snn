#include <Arduino.h>
#include <LockboxQueues.h>
#include "json.h"
#include <U8x8lib.h>
#include <Wire.h>
#include <atomic>
#include <cstdarg>
#include <WiFi.h>
#include <esp_log.h>
#include <esp_now.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>

constexpr uint8_t kSda = 8;
constexpr uint8_t kScl = 9;
constexpr uint8_t kRedLed = 4;
constexpr uint8_t kBuzzer = 5;
constexpr uint8_t kChannel = lockbox::channel;
#include "phone.h"
constexpr uint32_t kAlarmMs = 1500;
constexpr uint32_t kPollMs = 250;
constexpr size_t kRecentCount = 64;

using lockbox::AlertFrame;
struct RxBatch { lockbox::Batch batch; int8_t rssi; };

struct RxAlert {
  AlertFrame frame;
  uint8_t mac[ESP_NOW_ETH_ALEN];
  int64_t receivedUs;
  int rssiDbm;
  bool hasRssi;
};

struct AlertReport {
  RxAlert rx;
  uint32_t count;
  esp_err_t ackResult;
};

struct AlertKey {
  uint8_t mac[ESP_NOW_ETH_ALEN];
  uint32_t session;
  uint32_t sequence;
};

#ifdef OLED_SH1106
static U8X8_SH1106_128X64_NONAME_HW_I2C oled(U8X8_PIN_NONE, kScl, kSda);
#else
static U8X8_SSD1306_128X64_NONAME_HW_I2C oled(U8X8_PIN_NONE, kScl, kSda);
#endif
static StaticInbox<RxAlert, 16> alertStorage;
static StaticInbox<AlertReport, 16> reportStorage;
static StaticInbox<RxBatch, 24> batchStorage;
static StaticInbox<bool, 4> commandStorage;
static QueueHandle_t incoming, reports, samples, commands;
static std::atomic<uint32_t> rxPackets{0}, queueDrops{0}, badFrames{0};
static uint32_t seqGaps;
static uint8_t deskMac[ESP_NOW_ETH_ALEN];
static esp_err_t radioResult = ESP_ERR_INVALID_STATE;
static std::atomic<uint32_t> events{0}, duplicates{0}, rxDrops{0}, reportDrops{0}, ackErrors{0};
static std::atomic<bool> alarmActive{false};
static std::atomic<bool> oledReady{false};
static std::atomic<int> linkRssi{0};
static std::atomic<uint32_t> lastRxMs{0}, lastHostMs{0};
static std::atomic<char> engine{'-'};
static char displayCache[8][17];

static const char *className(uint8_t classId) {
  return classId == 2 ? "TAMPER_PRY" : "TAMPER_SAW";
}

static void formatMac(const uint8_t *mac, char (&text)[18]) {
  snprintf(text, sizeof(text), "%02X:%02X:%02X:%02X:%02X:%02X",
           mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
}

static void onDataRecv(const esp_now_recv_info_t *info, const uint8_t *data, int length) {
  if (!info || !data || !info->des_addr || !info->src_addr ||
      memcmp(info->des_addr, deskMac, sizeof(deskMac)) != 0) return;

  if (length == sizeof(lockbox::Batch)) {
    RxBatch rx = {};
    memcpy(&rx.batch, data, sizeof(rx.batch));
    if (!lockbox::valid(rx.batch)) { ++badFrames; return; }
    // retries can resend the same batch so skip duplicates
    static lockbox::Batch lastQueued = {};
    if (memcmp(&rx.batch, &lastQueued, sizeof(lastQueued)) == 0) return;
    rx.rssi = info->rx_ctrl ? info->rx_ctrl->rssi : 0;
    if (xQueueSend(samples, &rx, 0) == pdTRUE) {
      lastQueued = rx.batch;
      ++rxPackets;
    } else {
      ++queueDrops;
    }
    return;
  }
  if (length != sizeof(AlertFrame)) return;
  RxAlert rx = {};
  memcpy(&rx.frame, data, sizeof(rx.frame));
  if (rx.frame.version != 1 || rx.frame.kind != 1 || rx.frame.reserved != 0 ||
      (rx.frame.classId != 2 && rx.frame.classId != 3)) return;
  memcpy(rx.mac, info->src_addr, sizeof(rx.mac));
  rx.receivedUs = esp_timer_get_time();
  rx.hasRssi = info->rx_ctrl != nullptr;
  if (rx.hasRssi) rx.rssiDbm = info->rx_ctrl->rssi;
  if (xQueueSend(incoming, &rx, 0) != pdTRUE) ++rxDrops;
}

static bool seenAlert(const RxAlert &rx) {
  static AlertKey recent[kRecentCount];
  static size_t used, cursor;
  for (size_t i = 0; i < used; ++i) {
    const AlertKey &key = recent[i];
    if (key.session == rx.frame.session && key.sequence == rx.frame.sequence &&
        memcmp(key.mac, rx.mac, sizeof(key.mac)) == 0) {
      return true;
    }
  }
  AlertKey &key = recent[cursor];
  memcpy(key.mac, rx.mac, sizeof(key.mac));
  key.session = rx.frame.session;
  key.sequence = rx.frame.sequence;
  cursor = (cursor + 1) % kRecentCount;
  if (used < kRecentCount) ++used;
  return false;
}

static esp_err_t sendAck(const RxAlert &rx) {
  if (!esp_now_is_peer_exist(rx.mac)) {
    esp_now_peer_info_t peer = {};
    memcpy(peer.peer_addr, rx.mac, sizeof(peer.peer_addr));
    peer.channel = kChannel;
    peer.ifidx = WIFI_IF_STA;
    const esp_err_t result = esp_now_add_peer(&peer);
    if (result != ESP_OK) return result;
  }
  AlertFrame ack = rx.frame;
  ack.kind = 2;
  return esp_now_send(rx.mac, reinterpret_cast<const uint8_t *>(&ack), sizeof(ack));
}

static void alertTask(void *) {
  uint32_t alarmStarted = 0;
  for (;;) {
    if (ownerPresent() && alarmActive) {
      digitalWrite(kRedLed, LOW);
      digitalWrite(kBuzzer, LOW);
      alarmActive = false;
    }
    bool on;
    if (xQueueReceive(commands, &on, 0) == pdTRUE) {
      if (ownerPresent()) on = false;
      digitalWrite(kRedLed, on ? HIGH : LOW);
      digitalWrite(kBuzzer, on ? HIGH : LOW);
      alarmStarted = millis();
      alarmActive = on;
    }
    RxAlert rx;
    if (xQueueReceive(incoming, &rx, pdMS_TO_TICKS(10)) == pdTRUE) {
      const bool duplicate = seenAlert(rx);
      if (ownerPresent()) {
        if (sendAck(rx) != ESP_OK) ++ackErrors;
        continue;
      }
      AlertReport report = {};
      if (duplicate) {
        ++duplicates;
      } else {
        report.count = ++events;
      }
      report.ackResult = sendAck(rx);
      if (report.ackResult != ESP_OK) ++ackErrors;
      if (!duplicate) {
        report.rx = rx;
        if (xQueueSend(reports, &report, 0) != pdTRUE) ++reportDrops;
      }
    }
    if (alarmActive && millis() - alarmStarted >= kAlarmMs) {
      digitalWrite(kRedLed, LOW);
      digitalWrite(kBuzzer, LOW);
      alarmActive = false;
    }
  }
}

static esp_err_t startRadio() {
  WiFi.persistent(false);
#ifdef LOCKBOX_PHONE
  // register wifi handlers before bringing the radio up
  WiFi.onEvent(phoneEvent);
  if (!WiFi.mode(WIFI_AP_STA) || !WiFi.STA.begin()) {
#else
  if (!WiFi.STA.begin()) {
#endif
    WiFi.mode(WIFI_OFF);
    return ESP_FAIL;
  }
#ifdef LOCKBOX_PHONE
  startPhone();
#endif
  // setSleep can return false when cached so check the driver directly
  WiFi.setSleep(false);
  wifi_ps_type_t policy;
  esp_err_t result = esp_wifi_set_ps(WIFI_PS_NONE);
  if (result == ESP_OK) result = esp_wifi_get_ps(&policy);
  if (result == ESP_OK && policy != WIFI_PS_NONE) result = ESP_FAIL;
  if (result == ESP_OK &&
      (result = esp_wifi_set_channel(kChannel, WIFI_SECOND_CHAN_NONE)) == ESP_OK &&
      (result = esp_wifi_get_mac(WIFI_IF_STA, deskMac)) == ESP_OK &&
      (result = esp_now_init()) == ESP_OK) {
    result = esp_now_register_recv_cb(onDataRecv);
    if (result != ESP_OK) esp_now_deinit();
  }
  if (result != ESP_OK) {
    WiFi.mode(WIFI_OFF);
  }
  return result;
}

static bool i2cPresent(uint8_t address) {
  Wire.beginTransmission(address);
  return Wire.endTransmission() == 0;
}

static void drawLine(uint8_t row, const char *format, ...) {
  char text[17];
  va_list args;
  va_start(args, format);
  vsnprintf(text, sizeof(text), format, args);
  va_end(args);
  const size_t length = strlen(text);
  memset(text + length, ' ', 16 - length);
  text[16] = '\0';
  if (strcmp(displayCache[row], text) != 0) {
    oled.drawString(0, row, text);
    memcpy(displayCache[row], text, sizeof(text));
  }
}

static void updateOled() {
  const uint32_t rx = lastRxMs.load(), host = lastHostMs.load(), now = millis();
  const bool live = rx && now-rx < 1200;
  const bool linked = live && host && now-host < 2500;
  const bool present = ownerPresent();
  const char mode = linked ? engine.load() : '-';
  const int rssi = linkRssi.load();
  drawLine(0, radioResult != ESP_OK ? "RADIO ERROR" : present ? "LOCKBOX DISARMED" : "LOCKBOX    ARMED");
  drawLine(1, alarmActive ? "*** ALARM ON ***" : "----------------");
  drawLine(2, live ? "Sensor: ONLINE" : "Sensor: OFFLINE");
  if (live && rssi < 0) drawLine(3, "RSSI: %d dBm", rssi);
  else drawLine(3, "RSSI: --");
  drawLine(4, "Engine: %s", mode=='F' ? "FPGA SNN" : mode=='P' ? "PC TREES" :
           mode=='H' ? "HOST SNN" : "C3 RULE");
  drawLine(5, present ? "Owner: PRESENT" : "Owner: ABSENT");
}

// run oled on its own task so slow i2c never blocks serial or alarms
static void peripherals(void *) {
  if (!Wire.begin(kSda, kScl, 400000)) {
    vTaskDelete(nullptr);
    return;
  }
  Wire.setTimeOut(5);
  uint8_t address = 0;
  for (;;) {
    const uint8_t found = i2cPresent(0x3C) ? 0x3C : (i2cPresent(0x3D) ? 0x3D : 0);
    if (found && found != address) {
      oled.setI2CAddress(found << 1);
      oled.setBusClock(400000);
      oled.begin();
      oled.setFont(u8x8_font_chroma48medium8_r);
      memset(displayCache, 0, sizeof(displayCache));
    }
    address = found;
    oledReady = address != 0;
    if (address) updateOled();
    vTaskDelay(pdMS_TO_TICKS(address ? 250 : 1000));
  }
}

// skip writing if usb buffer is tight so we dont send half a line
static bool writeLine(const char *line, size_t capacity, int length) {
  if (length <= 0 || size_t(length) >= capacity || !Serial ||
      Serial.availableForWrite() < length) return false;
  return Serial.write(reinterpret_cast<const uint8_t *>(line), length) == size_t(length);
}

static void printSamples(const RxBatch &rx) {
  static bool synced;
  static uint32_t session, expected;
  linkRssi = rx.rssi;
  lastRxMs = millis();
  const auto &b = rx.batch;
  if (synced && session == b.session && expected != b.firstSeq) ++seqGaps;
  synced = true;
  session = b.session;
  expected = b.firstSeq + b.count;
  char line[448];
  const int length = formatBatch(line, sizeof(line), b, rx.rssi, queueDrops.load());
  if (!writeLine(line, sizeof(line), length)) ++queueDrops;
}

static void printAlert(const AlertReport &report) {
  const RxAlert &rx = report.rx;
  if (rx.hasRssi) linkRssi = rx.rssiDbm;
  lastRxMs = millis();
  char mac[18], rssi[8], line[384];
  formatMac(rx.mac, mac);
  if (rx.hasRssi) snprintf(rssi, sizeof(rssi), "%d", rx.rssiDbm);
  else strcpy(rssi, "null");
  const int length = snprintf(line, sizeof(line),
           "{\"type\":\"alert\",\"node_mac\":\"%s\",\"session\":%lu,\"sequence\":%lu,"
           "\"node_wake_ms\":%lu,\"desk_rx_ms\":%llu,\"class_id\":%u,\"class_name\":\"%s\","
           "\"rssi_dbm\":%s,\"events\":%lu,\"rx_to_alarm_us\":null,\"ack_queued\":%s,\"ack_result\":\"%.31s\"}\n",
           mac, static_cast<unsigned long>(rx.frame.session), static_cast<unsigned long>(rx.frame.sequence),
           static_cast<unsigned long>(rx.frame.wakeMs), static_cast<unsigned long long>(rx.receivedUs / 1000),
           rx.frame.classId, className(rx.frame.classId), rssi, static_cast<unsigned long>(report.count),
           report.ackResult == ESP_OK ? "true" : "false",
           esp_err_to_name(report.ackResult));
  if (!writeLine(line, sizeof(line), length)) ++reportDrops;
}

static void printStatus(uint32_t now) {
  char mac[18], power[112], line[640];
#ifdef LOCKBOX_PHONE
  const bool disarmed = ownerPresent();
#endif
  formatMac(deskMac, mac);
  // keep old json keys around for older clients
  strcpy(power, "\"battery_mv\":null,\"current_ua\":null,\"power_uw\":null");
  const int length = snprintf(line, sizeof(line),
           "{\"type\":\"status\",\"uptime_ms\":%lu,\"desk_mac\":\"%s\",\"channel\":%u,"
#ifdef LOCKBOX_PHONE
           "\"phone_ap\":%s,\"phone_present\":%s,"
#endif
           "\"desk_armed\":%s,\"node_armed\":null,\"radio_result\":\"%.31s\",\"alert_active\":%s,"
           "\"events\":%lu,\"duplicates\":%lu,\"rx_drops\":%lu,\"report_drops\":%lu,\"ack_errors\":%lu,"
           "\"rx_pkts\":%lu,\"seq_gaps\":%lu,\"queue_drops\":%lu,\"bad_frames\":%lu,"
           "\"oled\":%s,\"ina219\":false,\"panel_v\":1,\"panel_engine\":\"%c\",\"alarm_mode\":\"manual\",\"panel_rssi\":%d,%s}\n",
           static_cast<unsigned long>(now), mac, kChannel,
#ifdef LOCKBOX_PHONE
           phoneReady ? "true" : "false", disarmed ? "true" : "false",
           radioResult == ESP_OK && !disarmed ? "true" : "false",
#else
           radioResult == ESP_OK ? "true" : "false",
#endif
           esp_err_to_name(radioResult), alarmActive ? "true" : "false",
           static_cast<unsigned long>(events.load()), static_cast<unsigned long>(duplicates.load()),
           static_cast<unsigned long>(rxDrops.load()), static_cast<unsigned long>(reportDrops.load()),
           static_cast<unsigned long>(ackErrors.load()),
           (unsigned long)rxPackets.load(), (unsigned long)seqGaps,
           (unsigned long)queueDrops.load(), (unsigned long)badFrames.load(),
           oledReady ? "true" : "false", engine.load(), linkRssi.load(), power);
  if (!writeLine(line, sizeof(line), length)) ++reportDrops;
}

static void readCommands() {
  static char line[32];
  static unsigned used;
  static bool overflow;
  for (unsigned i = 0; i < 64 && Serial.available(); ++i) {
    int ch = Serial.read();
    if (ch < 0) break;
    if (ch == '\r') continue;
    if (ch != '\n') {
      if (used >= sizeof(line)-1 || !ch) overflow = true;
      else line[used++] = char(ch);
      continue;
    }
    line[used] = 0;
    if (!overflow) {
      // display only never triggers the alarm
      if (used == 8 && !memcmp(line, "OLED:", 5) && line[6] == ':' &&
          strchr("FPH", line[5]) && strchr("-012345", line[7])) {
        const uint32_t now = millis();
        engine = line[5];
        lastHostMs = now;
      }
      bool on = strcmp(line, "{\"cmd\":\"alarm\"}") == 0;
      if ((on || strcmp(line, "{\"cmd\":\"ack\"}") == 0) &&
          xQueueSend(commands, &on, 0) != pdTRUE) ++reportDrops;
    }
    used = 0;
    overflow = false;
  }
}

void setup() {
  pinMode(kRedLed, OUTPUT);
  pinMode(kBuzzer, OUTPUT);
  digitalWrite(kRedLed, LOW);
  digitalWrite(kBuzzer, LOW);
  esp_log_level_set("*", ESP_LOG_NONE);
  Serial.setTxBufferSize(4096);
  Serial.begin(lockbox::deskBaud);
  incoming = alertStorage.create();
  reports = reportStorage.create();
  samples = batchStorage.create();
  commands = commandStorage.create();
  if (!incoming || !reports || !samples || !commands ||
      xTaskCreate(alertTask, "espnow-alert", 4096, nullptr, 5, nullptr) != pdPASS) {
    ESP.restart();
  }
  radioResult = startRadio();
  xTaskCreate(peripherals, "desk-i2c", 4096, nullptr, 1, nullptr);
  printStatus(millis());
}

void loop() {
#ifdef LOCKBOX_PHONE
  pollPhone(millis());
#endif
  readCommands();
  AlertReport report;
  for (unsigned i = 0; i < 16 && xQueueReceive(reports, &report, 0) == pdTRUE; ++i) {
    printAlert(report);
  }
  static uint32_t lastStatus;
  const uint32_t now = millis();
  if (now - lastStatus >= kPollMs) {
    lastStatus = now;
    printStatus(now);
  }
  RxBatch rx;
  for (unsigned i = 0; i < 4 && xQueueReceive(samples, &rx, 0) == pdTRUE; ++i) {
    printSamples(rx);
  }
  delay(1);
}
