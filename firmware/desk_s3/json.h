#pragma once
#include <LockboxLink.h>
#include <stdio.h>

static int formatBatch(char *line, size_t size, const lockbox::Batch &b, int8_t rssi, uint32_t drops) {
  int used = snprintf(line, size,
      "{\"type\":\"samples\",\"v\":1,\"sid\":%lu,\"seq\":%lu,\"ts\":%lu,"
      "\"sw3\":%u,\"edge\":%u,\"int1\":%u,\"levels\":%u,\"edges\":%u,"
      "\"activity\":%u,\"rssi\":%d,\"drops\":%lu,\"xyz\":[",
      (unsigned long)b.session, (unsigned long)b.firstSeq, (unsigned long)b.firstMs,
      unsigned(b.levels >> 9), unsigned(b.edges != 0), unsigned(b.activity != 0),
      unsigned(b.levels), unsigned(b.edges), unsigned(b.activity), int(rssi), (unsigned long)drops);
  for (unsigned i = 0; i < lockbox::batchSize; ++i) {
    if (used < 0 || size_t(used) >= size) return -1;
    const auto &v = b.xyz[i].axis;
    int n = snprintf(line+used, size-used, "%s[%d,%d,%d]", i ? "," : "", v[0], v[1], v[2]);
    if (n < 0) return -1;
    used += n;
  }
  if (size_t(used)+4 > size) return -1;
  line[used++] = ']';
  line[used++] = '}';
  line[used++] = '\n';
  line[used] = 0;
  return used;
}
