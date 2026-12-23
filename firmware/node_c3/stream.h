#pragma once
#include <LockboxQueues.h>
#include <atomic>

namespace stream {
using lockbox::Batch;
static StaticInbox<Batch, 12> sampleStore;
static StaticInbox<AlertFrame, 4> alertStore;
static QueueHandle_t batches, alerts;
static TaskHandle_t producer;
static StaticSemaphore_t doneStore;
static SemaphoreHandle_t done;
static std::atomic<uint32_t> batchDrops{0}, alertDrops{0}, sensorResets{0};
static std::atomic<uint32_t> txFailures{0}, ackTimeouts{0}, acknowledged{0};
static std::atomic<uint32_t> retries{0}, recovered{0};
static std::atomic<bool> delivered{false};

static void diagnostics() {
  if (!kBenchLog || !Serial || Serial.availableForWrite() < 208) return;
  Serial.printf("stream ack=%lu timeout=%lu tx_fail=%lu batch_drop=%lu alert_drop=%lu sensor_reset=%lu retry=%lu recovered=%lu\n",
                (unsigned long)acknowledged.load(), (unsigned long)ackTimeouts.load(),
                (unsigned long)txFailures.load(), (unsigned long)batchDrops.load(),
                (unsigned long)alertDrops.load(), (unsigned long)sensorResets.load(),
                (unsigned long)retries.load(), (unsigned long)recovered.load());
}

static void sent(const esp_now_send_info_t *, esp_now_send_status_t result) {
  delivered = result == ESP_NOW_SEND_SUCCESS;
  xSemaphoreGive(done);
}

// keep arduino sleep flag and wifi driver in sync after restarts
static esp_err_t startStreamRadio() {
  esp_err_t err = startRadio();
  if (err != ESP_OK) return err;
  WiFi.setSleep(false);
  wifi_ps_type_t policy;
  err = esp_wifi_get_ps(&policy);
  if (err != ESP_OK) return err;
  if (policy != WIFI_PS_NONE) return ESP_FAIL;
  return esp_now_register_send_cb(sent);
}

// this task owns sending alerts jump ahead of retries
static void transmit(void *) {
  for (;;) {
    if (startStreamRadio() == ESP_OK) {
      xSemaphoreTake(done, 0);
      Batch pending;
      unsigned attempt = 0;
      int64_t due = 0;
      for (;;) {
        AlertFrame alert;
        const bool urgent = xQueueReceive(alerts, &alert, 0) == pdTRUE;
        esp_err_t err;
        if (urgent) {
          err = exchangeAlert(alert);
          if (err == ESP_OK) ++acknowledged;
          if (err == ESP_ERR_TIMEOUT) ++ackTimeouts;
        } else {
          if (attempt) {
            const int64_t remaining = due - esp_timer_get_time();
            if (remaining > 0) {
              ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS((remaining + 999) / 1000) + 1);
              continue;
            }
            ++retries;
          } else if (!xQueueReceive(batches, &pending, 0)) {
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(100));
            continue;
          }
          err = esp_now_send(kDeskMac, reinterpret_cast<const uint8_t *>(&pending), sizeof(pending));
        }

        if (err == ESP_OK || (urgent && err == ESP_ERR_TIMEOUT)) {
          if (!xSemaphoreTake(done, pdMS_TO_TICKS(250))) {
            ++txFailures;
            break; // dont mix a late callback with the next packet
          }
          if (delivered) {
            if (!urgent) {
              if (attempt) ++recovered;
              attempt = 0;
            }
            continue;
          }
        } else if (err != ESP_ERR_ESPNOW_NO_MEM && err != ESP_ERR_ESPNOW_INTERNAL) {
          ++txFailures;
          break;
        }
        if (urgent) {
          ++txFailures;
        } else if (attempt < 2) {
          // resend the exact same bytes and crc
          const unsigned backoffMs = (attempt == 0 ? 2 : 5) + esp_random() % 3;
          due = esp_timer_get_time() + 1000 * backoffMs;
          ++attempt;
        } else {
          ++txFailures;
          attempt = 0;
        }
      }
    } else {
      ++txFailures;
    }
    stopRadio();
    vTaskDelay(pdMS_TO_TICKS(250));
  }
}

static TaskHandle_t sender;
static Batch packet;
static uint32_t firstMs, nextSeq;
static unsigned tick;
static bool closedWindow;
static bool reportedOpen;

static void collect(const Sample &sample, uint32_t ms, bool activity, bool open) {
  if (!packet.count) {
    packet = {};
    packet.magic = lockbox::magic;
    packet.version = lockbox::version;
    packet.session = session;
    packet.firstSeq = nextSeq;
    packet.firstMs = ms;
  }
  const unsigned bit = 1u << packet.count;
  if (open) packet.levels |= bit;
  if (open != reportedOpen) packet.edges |= bit;
  if (activity) packet.activity |= bit;
  reportedOpen = open;
  packet.xyz[packet.count++] = sample;
  ++nextSeq; // keep counting even if a packet gets dropped

  if (!tick) {
    firstMs = ms;
    closedWindow = true;
  }
  closedWindow &= !open && !latch.candidate;
  window[tick++] = sample;
  if (tick == kWindowSamples) {
    tick = 0;
    const uint8_t cls = classifyWindow();
    if (closedWindow && (cls == 2 || cls == 3)) {
      const AlertFrame frame = {session, ++sequence, firstMs, kProtocolVersion, kAlert, cls, 0};
      if (!xQueueSend(alerts, &frame, 0)) ++alertDrops;
      xTaskNotifyGive(sender);
    }
  }
  if (packet.count == lockbox::batchSize) {
    packet.crc = lockbox::crc16(&packet, offsetof(Batch, crc));
    if (!xQueueSend(batches, &packet, 0)) ++batchDrops;
    packet.count = 0;
    xTaskNotifyGive(sender);
  }
}

// timer callback stay fast no i2c or wifi here
static void pace(void *) { xTaskNotifyGive(producer); }

static void acquire(void *) {
  producer = xTaskGetCurrentTaskHandle();
  esp_timer_create_args_t args = {};
  args.name = "adxl200";
  args.callback = pace;
  args.skip_unhandled_events = true;
  esp_timer_handle_t timer;
  ESP_ERROR_CHECK(esp_timer_create(&args, &timer));
  ESP_ERROR_CHECK(esp_timer_start_periodic(timer, kSamplePeriodUs));
  for (;;) {
    while (!configureAdxl() || !rearmFifo() || !writeAdxl(kPowerCtl, 0x08)) {
      vTaskDelay(pdMS_TO_TICKS(250));
    }
    session = esp_random();
    nextSeq = tick = packet.count = 0;
    reportedOpen = latch.high;
    int64_t last = esp_timer_get_time();
    int64_t drained = last;
    for (;;) {
      if (!ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(25))) break;
      const int64_t now = esp_timer_get_time();
      latch.update(gpio_get_level(kLatchPin) != 0, now);
      // poll faster than the 8 sample pretrigger limit
      if (now - last >= 35000 || now - drained >= 35000) break;
      last = now;
      uint8_t status;
      if (!readAdxl(kFifoStatus, &status, 1)) break;
      const unsigned entries = status & 0x3f;
      if (entries >= kPretriggerSamples) break;
      if (!entries) continue; // sensor clock sets the rate
      uint8_t source;
      const bool pin = gpio_get_level(kActivityPin) != 0;
      if (!readAdxl(kIntSource, &source, 1) || (source & 1)) break;
      bool good = true;
      for (unsigned n = 0; n < entries; ++n) {
        Sample sample;
        setTimingMarker(true);
        good = readSample(sample);
        setTimingMarker(false);
        const int64_t finished = esp_timer_get_time();
        if (!good || finished - drained >= 35000 || finished - now >= 30000) {
          good = false;
          break;
        }
        drained = finished;
        const bool latest = (n + 1 == entries);
        const int64_t sampleUs = now - int64_t(entries - n - 1) * kSamplePeriodUs;
        collect(sample, sampleUs / 1000, latest && (pin || (source & 0x10)),
                latest ? latch.high : reportedOpen);
      }
      if (!good) break;
    }
    // start a fresh session on any gap
    ++sensorResets;
  }
}
}

static void startStream() {
  using namespace stream;
  done = xSemaphoreCreateBinaryStatic(&doneStore);
  batches = sampleStore.create();
  alerts = alertStore.create();
  if (!done || !batches || !alerts ||
      xTaskCreate(transmit, "now-tx", 6144, nullptr, 3, &sender) != pdPASS ||
      xTaskCreate(acquire, "adxl", 4096, nullptr, 6, nullptr) != pdPASS) {
    ESP.restart();
  }
}
