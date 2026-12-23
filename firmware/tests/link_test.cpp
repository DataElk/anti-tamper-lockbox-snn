// build g++ -std=c++17 -Ifirmware/libraries/LockboxLink/src firmware/tests/link_test.cpp -o build/link_test.exe
#include "../desk_s3/json.h"
#include <cassert>
#include <cstring>

int main() {
  using namespace lockbox;
  static_assert(channel == 1 && deskBaud == 230400);
  assert(crc16("123456789", 9) == 0x29B1);

  Switch sw;
  assert(!sw.update(false, 100));
  assert(!sw.update(true, 4500));
  assert(!sw.update(false, 8000));
  assert(!sw.update(false, 25999) && sw.high);
  assert(sw.update(false, 26000) && !sw.high);
  assert(!sw.update(true, UINT32_MAX - 12000));
  assert(sw.update(true, 6000) && sw.high);

  Batch b = {};
  b.magic = magic;
  b.version = version;
  b.count = batchSize;
  b.session = 0x12345678;
  b.levels = mask;
  for (auto &row : b.xyz) row.axis[2] = 256;
  char line[448];
  for (unsigned i = 0; i < 20; ++i) {
    b.firstSeq = 1000 + 10 * i;
    b.firstMs = 5000 + 50 * i;
    b.crc = crc16(&b, offsetof(Batch, crc));
    assert(valid(b));
    int n = formatBatch(line,sizeof(line),b,-62,0);
    assert(n > 0 && size_t(n) == strlen(line) && line[n-1]=='\n');
    fputs(line, stdout);
  }

  for (size_t bit = 0; bit < sizeof(b)*8; ++bit) {
    Batch damaged = b;
    reinterpret_cast<uint8_t *>(&damaged)[bit/8] ^= 1u << (bit%8);
    assert(!valid(damaged));
  }
  b.version = 2;
  b.crc = crc16(&b, offsetof(Batch, crc));
  assert(!valid(b));
  b.version = version;
  b.firstSeq = b.firstMs = b.session = UINT32_MAX;
  for (auto &row : b.xyz) for (auto &axis : row.axis) axis = INT16_MIN;
  b.activity = mask;
  // valid level and edge masks cap the longest json line at 412 bytes
  int longest = 0;
  for (unsigned i = 0; i <= mask; ++i) {
    b.levels = i;
    b.edges = ((i ^ (i<<1)) & mask) | 1;
    b.crc = crc16(&b, offsetof(Batch, crc));
    assert(valid(b));
    int n = formatBatch(line, sizeof(line), b, -128, UINT32_MAX);
    assert(n>0);
    if (n>longest) longest=n;
  }
  assert(longest == 412);
  assert(formatBatch(line, 20, b, -128, UINT32_MAX) < 0);
  fprintf(stderr, "Passed: 672 CRC bit flips, debounce/wrap, valid sample maximum %d bytes LF included.\n",longest);
}
