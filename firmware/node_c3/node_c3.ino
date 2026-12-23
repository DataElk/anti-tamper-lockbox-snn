#include <Arduino.h>
#include <Wire.h>
#include <driver/gpio.h>
#include <WiFi.h>
#include <LockboxLink.h>
#include <freertos/queue.h>
#include <freertos/semphr.h>
#include <esp_now.h>
#include <esp_random.h>
#include <esp_sleep.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include "pins.h"

#ifndef NODE_C3_WORKSTATION_STREAM
#define NODE_C3_WORKSTATION_STREAM 0
#endif
#ifndef NODE_C3_BENCH_LOG
#define NODE_C3_BENCH_LOG 1
#endif
#ifndef NODE_C3_DATASET_STREAM
#define NODE_C3_DATASET_STREAM 0
#endif

#if NODE_C3_WORKSTATION_STREAM && NODE_C3_DATASET_STREAM
#error "Use either ESP-NOW streaming or direct serial capture"
#endif
using lockbox::Sample;
using lockbox::AlertFrame;
constexpr bool kBenchLog = NODE_C3_BENCH_LOG != 0;
constexpr bool kDatasetStream = NODE_C3_DATASET_STREAM != 0;
constexpr gpio_num_t kLatchPin = GPIO_NUM_1;
constexpr gpio_num_t kSdaPin = GPIO_NUM_6;
constexpr gpio_num_t kSclPin = GPIO_NUM_7;
constexpr uint8_t kAdxlAddress = 0x53;
constexpr uint8_t kDeviceId = 0x00;
constexpr uint8_t kPowerCtl = 0x2D;
constexpr uint8_t kIntSource = 0x30;
constexpr uint8_t kDataX0 = 0x32;
constexpr uint8_t kFifoCtl = 0x38;
constexpr uint8_t kFifoStatus = 0x39;
constexpr uint8_t kFifoTriggered = 0x80;
constexpr uint8_t kFifoTriggerMode = 0xC8;
constexpr unsigned kFifoDepth = 32;
constexpr unsigned kPretriggerSamples = 8;
constexpr unsigned kWindowSamples = 128;
constexpr int64_t kSamplePeriodUs = 5000;
constexpr int64_t kHistoryUs = (kPretriggerSamples + 1) * kSamplePeriodUs;
constexpr int64_t kFirstDrainDeadlineUs = 104500;
constexpr int64_t kWindowTimeoutUs = 650000;

constexpr auto &kDeskMac = lockbox::desk;
constexpr uint8_t kEspNowChannel = lockbox::channel;
constexpr uint8_t kProtocolVersion = lockbox::version;
constexpr uint8_t kAlert = 1;
constexpr uint8_t kAck = 2;
constexpr int64_t kAckTimeoutUs = 100000;
constexpr uint8_t kAbstain = 0xFF;

static Sample window[kWindowSamples];
static bool armed;
static bool fifoPending;
static int64_t armedAtUs;
static uint32_t sequence;
static uint32_t session;
static portMUX_TYPE ackLock = portMUX_INITIALIZER_UNLOCKED;
static AlertFrame expectedAck;
static bool ackReceived;

static lockbox::Switch latch;
static bool latchClosed() {
  latch.update(gpio_get_level(kLatchPin) != 0, esp_timer_get_time());
  return !latch.high;
}

// wait out switch bounce when we arent draining the fifo
static void settleSwitch() {
  do {
    latchClosed();
    if (uint32_t(esp_timer_get_time()) - latch.since >= lockbox::debounceUs) return;
    delay(1);
  } while (true);
}

static bool allowBatteryTx() {
  return latchClosed() && !latch.candidate;
}

static bool readAdxl(uint8_t reg, uint8_t *data, size_t length) {
  Wire.beginTransmission(kAdxlAddress);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0 || Wire.requestFrom(kAdxlAddress, length) != length) {
    return false;
  }
  for (size_t i = 0; i < length; ++i) {
    data[i] = Wire.read();
  }
  return true;
}

static bool writeAdxl(uint8_t reg, uint8_t value) {
  Wire.beginTransmission(kAdxlAddress);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

static bool rearmFifo() {
  uint8_t source, status;
  if (!writeAdxl(kFifoCtl, 0x00) || !writeAdxl(kFifoCtl, kFifoTriggerMode) ||
      !readAdxl(kIntSource, &source, 1) || !readAdxl(kFifoStatus, &status, 1)) {
    return false;
  }
  armedAtUs = esp_timer_get_time();
  // trigger during read can leave int1 low while fifo_trig is still set
  fifoPending = (status & kFifoTriggered) != 0;
  return true;
}

static bool configureAdxl() {
  uint8_t device;
  if (!readAdxl(kDeviceId, &device, 1) || device != 0xE5 ||
      !writeAdxl(kPowerCtl, 0x00) ||
      !writeAdxl(0x2C, 0x0B) || // 200 hz
      !writeAdxl(0x31, 0x0B) || // full res plus minus 16g
      !writeAdxl(0x24, 0x04) || // 250 mg activity thresh
      !writeAdxl(0x27, 0xF0) || // ac xyz activity
      !writeAdxl(0x2F, 0x00) || // map activity to int1
      !writeAdxl(0x2E, 0x10)) { // enable activity int
    return false;
  }

  return true;
}

static bool armNode() {
  if (!configureAdxl()) return false;
  esp_sleep_disable_wakeup_source(ESP_SLEEP_WAKEUP_ALL);
  return gpio_wakeup_enable(kActivityPin, GPIO_INTR_HIGH_LEVEL) == ESP_OK &&
         gpio_wakeup_enable(kLatchPin, GPIO_INTR_HIGH_LEVEL) == ESP_OK &&
         esp_sleep_enable_gpio_wakeup() == ESP_OK &&
         rearmFifo() && writeAdxl(kPowerCtl, 0x08);
}

static void sleepDisarmed() {
  armed = false;
  if (!writeAdxl(kPowerCtl, 0x00)) {
    if (kBenchLog) Serial.println("ADXL345 standby write failed");
    delay(100);
    return;
  }
  gpio_wakeup_disable(kActivityPin);
  gpio_wakeup_disable(kLatchPin);
  esp_sleep_disable_wakeup_source(ESP_SLEEP_WAKEUP_ALL);
  // deep sleep until sw3 closes again
  const esp_err_t result =
      esp_deep_sleep_enable_gpio_wakeup(1ULL << kLatchPin, ESP_GPIO_WAKEUP_GPIO_LOW);
  if (result == ESP_OK && !latchClosed()) {
    esp_deep_sleep_try_to_start();
  }
  if (!latchClosed()) {
    if (kBenchLog) Serial.println("Deep-sleep entry failed");
    delay(10);
  }
}

static bool readSample(Sample &sample) {
  uint8_t bytes[6];
  if (!readAdxl(kDataX0, bytes, sizeof(bytes))) {
    return false;
  }
  for (unsigned axis = 0; axis < 3; ++axis) {
    const int32_t raw = bytes[axis * 2] | (static_cast<int32_t>(bytes[axis * 2 + 1]) << 8);
    sample.axis[axis] = raw < 32768 ? raw : raw - 65536;
  }
  return true;
}

static const char *captureWindow(int64_t wakeUs) {
  if (wakeUs - armedAtUs < kHistoryUs) {
    return "pre-trigger history still filling";
  }
  delayMicroseconds(5); // let fifo trigger bit settle

  unsigned collected = 0;
  while (collected < kWindowSamples) {
    if (!latchClosed()) {
      return "latch opened";
    }
    const int64_t pollUs = esp_timer_get_time();
    if (pollUs - wakeUs >= kWindowTimeoutUs) {
      return "sample collection timed out";
    }
    uint8_t status;
    if (!readAdxl(kFifoStatus, &status, 1)) {
      return "FIFO status read failed";
    }
    const unsigned entries = status & 0x3F;
    const bool firstBatch = collected == 0;
    if (!(status & kFifoTriggered) || (firstBatch && entries < kPretriggerSamples)) {
      return "FIFO trigger or pre-trigger samples missing";
    }
    if (entries >= kFifoDepth) {
      return "FIFO full, sample continuity unknown";
    }
    if (entries == 0) {
      delay(1);
      continue;
    }

    for (unsigned n = 0; n < entries && collected < kWindowSamples; ++n) {
      if (!readSample(window[collected++])) {
        return "XYZ burst read failed";
      }
      const int64_t elapsedUs = esp_timer_get_time() - pollUs;
      // one new sample might already be due while reading status
      if (elapsedUs >= (kFifoDepth - entries + n) * kSamplePeriodUs) {
        return "FIFO drain stalled";
      }
      if (firstBatch && n == 0 &&
          elapsedUs + (entries - kPretriggerSamples + 1) * kSamplePeriodUs > kFirstDrainDeadlineUs) {
        return "first FIFO read missed the guarded deadline";
      }
    }
    if (firstBatch) setTimingMarker(false);
  }
  return nullptr;
}

static uint8_t classifyWindow() {
  // simple backup rule count ticks with delta around 0.25g
  unsigned activeTicks = 0;
  for (unsigned t = 1; t < kWindowSamples; ++t) {
    for (unsigned axis = 0; axis < 3; ++axis) {
      const int32_t delta = static_cast<int32_t>(window[t].axis[axis]) - window[t - 1].axis[axis];
      if (delta >= 64 || delta <= -64) {
        ++activeTicks;
        break;
      }
    }
  }
  if (activeTicks == 0) return kAbstain;
  return activeTicks >= 8 ? 2 : 0;
}

static void printDatasetClip(bool physicalOpen) {
  static unsigned long clipId;
  ++clipId;
  Serial.printf("CLIP,%lu,%u,%u\n", clipId, static_cast<unsigned>(1000000 / kSamplePeriodUs),
                kWindowSamples);
  Serial.printf("SW3,%lu,%u\n", clipId, unsigned(physicalOpen));
  for (unsigned tick = 0; tick < kWindowSamples; ++tick) {
    const Sample &sample = window[tick];
    Serial.printf("XYZ,%lu,%u,%d,%d,%d\n", clipId, tick, sample.axis[0], sample.axis[1], sample.axis[2]);
  }
  Serial.printf("END,%lu\n", clipId);
  Serial.flush();
}

static void receiveAck(const esp_now_recv_info_t *info, const uint8_t *data, int length) {
  if (length != static_cast<int>(sizeof(AlertFrame)) || (info->des_addr[0] & 1) ||
      memcmp(info->src_addr, kDeskMac, sizeof(kDeskMac)) != 0) {
    return;
  }
  portENTER_CRITICAL(&ackLock);
  if (memcmp(data, &expectedAck, sizeof(expectedAck)) == 0) ackReceived = true;
  portEXIT_CRITICAL(&ackLock);
}

static bool nowStarted;
static esp_err_t startRadio() {
  WiFi.persistent(false);
  if (!WiFi.STA.begin() || !WiFi.setTxPower(WIFI_POWER_8_5dBm)) return ESP_FAIL;
  esp_err_t err = esp_wifi_set_ps(WIFI_PS_NONE);
  if (err == ESP_OK) err = esp_wifi_set_channel(kEspNowChannel, WIFI_SECOND_CHAN_NONE);
  if (err == ESP_OK) err = esp_now_init();
  if (err != ESP_OK) return err;
  nowStarted = true;
  esp_now_peer_info_t peer = {};
  memcpy(peer.peer_addr, kDeskMac, sizeof(kDeskMac));
  peer.channel = kEspNowChannel;
  peer.ifidx = WIFI_IF_STA;
  err = esp_now_add_peer(&peer);
  return err == ESP_OK ? esp_now_register_recv_cb(receiveAck) : err;
}

static void stopRadio() {
  const bool ok = !nowStarted || esp_now_deinit() == ESP_OK;
  nowStarted = false;
  if (!WiFi.mode(WIFI_OFF) || !ok) {
    setTimingMarker(false);
    ESP.restart();
  }
}

static esp_err_t exchangeAlert(const AlertFrame &alert) {
  portENTER_CRITICAL(&ackLock);
  expectedAck = alert;
  expectedAck.kind = kAck;
  ackReceived = false;
  portEXIT_CRITICAL(&ackLock);
  if (!NODE_C3_WORKSTATION_STREAM && !allowBatteryTx()) return ESP_ERR_INVALID_STATE;
  const esp_err_t result = esp_now_send(kDeskMac, reinterpret_cast<const uint8_t *>(&alert), sizeof(alert));
  if (result != ESP_OK) return result;
  const int64_t deadlineUs = esp_timer_get_time() + kAckTimeoutUs;
  while (esp_timer_get_time() < deadlineUs && (NODE_C3_WORKSTATION_STREAM || latchClosed())) {
    portENTER_CRITICAL(&ackLock);
    const bool received = ackReceived;
    portEXIT_CRITICAL(&ackLock);
    if (received) return ESP_OK;
    delay(1);
  }
  return NODE_C3_WORKSTATION_STREAM || latchClosed() ? ESP_ERR_TIMEOUT : ESP_ERR_INVALID_STATE;
}

static esp_err_t sendTamperAlert(uint8_t classId, uint32_t wakeMs) {
  if (!allowBatteryTx()) return ESP_ERR_INVALID_STATE;
  esp_err_t result = startRadio();
  if (result == ESP_OK) {
    if (sequence == 0) session = esp_random();
    const AlertFrame alert = {session, ++sequence, wakeMs, kProtocolVersion, kAlert, classId, 0};
    result = exchangeAlert(alert);
  }
  stopRadio();
  return result;
}

#if NODE_C3_WORKSTATION_STREAM
#include "stream.h"
#endif

void setup() {
  pinMode(kLatchPin, INPUT_PULLUP);
  pinMode(kActivityPin, INPUT);
  initTimingMarker();
  if (kBenchLog || kDatasetStream) Serial.begin(115200);
  while (!Wire.begin(kSdaPin, kSclPin, 400000)) {
    if (kBenchLog) Serial.println("Could not start the ADXL345 I2C bus");
    delay(100);
  }
  Wire.setTimeOut(5);
  latch.since = esp_timer_get_time();
  settleSwitch();
#if NODE_C3_WORKSTATION_STREAM
  startStream();
#endif
}

void loop() {
#if NODE_C3_WORKSTATION_STREAM
  vTaskDelay(pdMS_TO_TICKS(1000));
  stream::diagnostics();
#else
  settleSwitch();
  if (!latchClosed()) {
    sleepDisarmed();
    return;
  }
  if (!armed) {
    armed = armNode();
    if (!armed) {
      if (kBenchLog) Serial.println("Could not arm ADXL345 and GPIO wake");
      delay(100);
      return;
    }
  }

  if (!fifoPending && gpio_get_level(kActivityPin) == 0) {
    const esp_err_t sleep = esp_light_sleep_start();
    if (sleep != ESP_OK && sleep != ESP_ERR_SLEEP_REJECT) {
      if (kBenchLog) Serial.printf("Light-sleep entry failed: %s\n", esp_err_to_name(sleep));
      delay(10);
      return;
    }
  }
  setTimingMarker(true);
  const int64_t wakeUs = esp_timer_get_time();
  if (!latchClosed() || (!fifoPending && gpio_get_level(kActivityPin) == 0)) {
    setTimingMarker(false);
    return;
  }

  const char *captureError = captureWindow(wakeUs);
  const bool physicalOpen = !latchClosed();
  setTimingMarker(false);
  if (captureError == nullptr && latchClosed()) {
    setTimingMarker(true);
    const uint8_t classId = classifyWindow();
    setTimingMarker(false);

    if (allowBatteryTx() && (classId == 2 || classId == 3)) {
      setTimingMarker(true);
      const esp_err_t result = sendTamperAlert(classId, static_cast<uint32_t>(wakeUs / 1000));
      setTimingMarker(false);
      if (kBenchLog) {
        Serial.printf("Class %u, ESP-NOW: %s\n", classId,
                      result == ESP_OK ? "application ACK" : esp_err_to_name(result));
      }
    } else if (kBenchLog) {
      if (classId == kAbstain) Serial.println("Abstain, radio off");
      else Serial.printf("Class %u, radio off\n", classId);
    }
  } else if (kBenchLog && captureError != nullptr) {
    Serial.printf("Capture discarded: %s\n", captureError);
  }

  if (kDatasetStream && captureError == nullptr) printDatasetClip(physicalOpen);

  if (latchClosed()) {
    armed = rearmFifo();
    if (!armed && kBenchLog) Serial.println("Could not rearm ADXL345 FIFO");
  }
#endif
}
