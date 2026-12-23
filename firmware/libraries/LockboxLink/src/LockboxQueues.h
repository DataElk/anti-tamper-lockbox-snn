#pragma once
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>

template<typename T, unsigned N> struct StaticInbox {
  StaticQueue_t control;
  alignas(4) uint8_t bytes[sizeof(T)*N];
  QueueHandle_t create() { return xQueueCreateStatic(N, sizeof(T), bytes, &control); }
};
