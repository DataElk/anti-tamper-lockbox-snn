#pragma once
#include <stddef.h>
#include <stdint.h>

namespace lockbox {
constexpr uint8_t channel = 1;
constexpr uint8_t desk[6] = {0x30, 0xED, 0xA0, 0xA8, 0x37, 0xD4};
constexpr uint32_t deskBaud = 230400;
constexpr uint8_t version = 1;
constexpr uint8_t batchSize = 10;
constexpr uint16_t magic = 0x584C; // lx little endian
constexpr uint16_t mask = (1u << batchSize) - 1;
constexpr uint32_t debounceUs = 18000;

struct Switch {
  bool high = true;
  bool candidate = true;
  uint32_t since = 0;

  bool update(bool raw, uint32_t now) {
    if (raw != candidate) {
      candidate = raw;
      since = now;
    }
    if (candidate == high || now - since < debounceUs) return false;
    high = candidate;
    return true;
  }
};

struct Sample { int16_t axis[3]; };

struct AlertFrame {
  uint32_t session;
  uint32_t sequence;
  uint32_t wakeMs;
  uint8_t version;
  uint8_t kind;
  uint8_t classId;
  uint8_t reserved;
};
static_assert(sizeof(AlertFrame) == 16 && offsetof(AlertFrame, kind) == 13, "alert/ACK ABI");

struct Batch {
  uint16_t magic;
  uint8_t version;
  uint8_t count;
  uint32_t session;
  uint32_t firstSeq;
  uint32_t firstMs;
  uint16_t levels;
  uint16_t edges;
  uint16_t activity;
  Sample xyz[batchSize];
  uint16_t crc;
};
static_assert(sizeof(Sample) == 6 && offsetof(Batch, xyz) == 22 &&
              offsetof(Batch, crc) == 82 && sizeof(Batch) == 84, "samples ABI");

// crc16 ccitt false init ffff poly 1021
inline uint16_t crc16(const void *bytes, size_t length) {
  const uint8_t *p = static_cast<const uint8_t *>(bytes);
  uint16_t crc = 0xffff;
  while (length--) {
    crc ^= uint16_t(*p++) << 8;
    for (int i = 0; i < 8; ++i)
      crc = (crc << 1) ^ ((crc & 0x8000) ? 0x1021 : 0);
  }
  return crc;
}

inline bool valid(const Batch &b) {
  const unsigned transitions = (b.levels ^ (b.levels << 1)) & (mask & ~1u);
  return b.magic == magic && b.version == version && b.count == batchSize &&
         ((b.levels | b.edges | b.activity) & ~mask) == 0 &&
         (b.edges & ~1u) == transitions && b.crc == crc16(&b, offsetof(Batch, crc));
}
}
