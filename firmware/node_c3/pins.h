#pragma once
#include <Arduino.h>
#include <driver/gpio.h>

#ifndef BOARD_PROD
#define BOARD_PROD 1
#endif

#if BOARD_PROD == 1
constexpr gpio_num_t kActivityPin = GPIO_NUM_5;
// prod board leaves gpio0 and gpio3 free
static inline void initTimingMarker() {}
static inline void setTimingMarker(bool) {}
#elif BOARD_PROD == 0
constexpr gpio_num_t kActivityPin = GPIO_NUM_0;
constexpr gpio_num_t kMarkerPin = GPIO_NUM_3;
static inline void setTimingMarker(bool high) {
  gpio_set_level(kMarkerPin, high);
}
static inline void initTimingMarker() {
  pinMode(kMarkerPin, OUTPUT);
  setTimingMarker(false);
}
#else
#error "BOARD_PROD must be 1 (production) or 0 (bench)"
#endif
