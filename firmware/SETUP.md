# Phase 2 · wireless workstation

## Build and upload

Use Windows PowerShell in the repository root, Arduino CLI 1.2.0, Arduino ESP32 3.3.3 and U8g2 2.35.30. The wrapper locates the Arduino IDE CLI first, then searches PATH. It compiles without uploading unless a port is specified.

```powershell
[System.IO.Ports.SerialPort]::GetPortNames()
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\firmware\build.ps1 -Profile desk_s3 -Port COM6
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\firmware\build.ps1 -Profile workstation_stream -Port COM5
.\workstation\start.cmd
```

COM6 and COM5 are examples. Identify each by connecting one board at a time. Close serial monitors before flashing. Add `-UploadOnly` to use a precompiled image in `build/phase2/<profile>`. For battery measurements flash `-Profile battery` instead. The independent output folders prevent accidentally uploading the streaming build for a power run.

- C3 FQBN `esp32:esp32:esp32c3:CDCOnBoot=cdc,FlashMode=dio` with no profile flag for battery or `--build-property compiler.cpp.extra_flags=-DNODE_C3_WORKSTATION_STREAM=1` for streaming.
- Both C3 profiles default to production (`BOARD_PROD=1`, INT1 on GPIO5, GPIO0 and GPIO3 unused). Pass `-BoardProd 0` for the original bench board (INT1 on GPIO0 and timing on GPIO3). Use the same option for `-UploadOnly` to select `build/phase2/<profile>_bench`.
- Desk FQBN `esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi`.
- Manual Arduino CLI builds need `--libraries firmware/libraries`. Both sketches use the [shared link header](libraries/LockboxLink/src/LockboxLink.h). The C3 calls `WiFi.STA.begin()` and `WiFi.setTxPower(WIFI_POWER_8_5dBm)`. Channel 1 unicast goes to desk station `30:ED:A0:A8:37:D4`.
- Both sketches handle pinouts, power modes, and direct serial capture via `#define` options in `node_c3/pins.h` and `desk_s3/desk_s3.ino`.

## Version 1 binary samples

All fields are little-endian. The existing 16-byte alert and ACK frames remain separate. One batch is 84 application bytes, 20 packets/s, 1680 bytes/s before ESP-NOW overhead. Session changes indicate boot or a sensor restart. The single-node desk counts received valid batches in `rx_pkts`, nonconsecutive batch boundaries in `seq_gaps`, sample-queue and USB sample losses in `queue_drops`, and invalid 84-byte frames in `bad_frames`.

| Bytes | Field |
|---|---|
| 0–1 | Magic 4C 58 |
| 2–3 | Version 1, count 10 |
| 4–7 | Random session ID |
| 8–11 | First sample sequence number, increments by 10 modulo 2³² |
| 12–15 | First sample time in node uptime ms, estimated from FIFO depth and poll time |
| 16–17 | Physical SW3 high mask, bit i corresponds to sample i |
| 18–19 | Debounced SW3 edge mask |
| 20–21 | INT1 activity mask |
| 22–81 | Ten XYZ triples, signed int16 sensor counts |
| 82–83 | CRC-16/CCITT-FALSE over bytes 0–81, init FFFF, polynomial 1021 |

JSONL exposes masks as `levels`, `edges`, `activity`, plus the last level as `sw3` and any-edge and any-activity flags as `edge`, `int1`. The `drops` field is the running sample queue/USB drop count. The bridge validates dimensions, masks and ranges, ignores late/duplicate frames, and flushes partial windows on counter changes, sequence gaps, session changes, invalid timestamps or a 250 ms stall. Late status changes can conservatively invalidate an additional partial window. It carries the remainder across each 128-sample boundary. Only complete windows produce a result or recording. Node and host windows can start on different samples.

The streaming C3 and desk disable modem sleep through the Arduino API and check the live driver policy. The C3 TX task retries a telemetry batch at most twice after transient queue pressure, internal send errors or failed MAC delivery. The jittered backoffs are 2–4 ms then 5–7 ms, plus scheduler granularity. Urgent alerts can preempt a pending retry. The receiver suppresses identical consecutive retries before queueing. Genuine gaps still increment the loss counters. Check `retry` and `recovered` on the streaming C3 console alongside `tx_fail`. These changes do not cover sustained radio outages.

The 1.5 s alarm is independent of optional I²C. With a fresh S3 status in serial mode, Escalate Alarm sends `{"cmd":"alarm"}` and Yes, It's Me sends `{"cmd":"ack"}`. Preview Reset affects only the desktop.

For ACK verification, open the **C3** console separately at 115200 while the workstation owns **only the S3**. The C3 prints one line per second from its low-priority loop. A confirmed application ACK increments `ack`. Check that `timeout`, `tx_fail`, `batch_drop`, `alert_drop` and `sensor_reset` stay flat. S3 `ack_queued` alone cannot prove reception at the C3.

## Bandwidth

USB CDC uses 230400 on the desk and in the bridge. These are conservative 8N1 equivalent line budgets with one LF per line. Native USB CDC throughput also depends on the driver and host. The actual JSON rate varies with values.

| Traffic | Line bytes | Budget |
|---|---:|---:|
| Sample fixture, flat [0,0,256], 9-digit session, 4-digit seq and ts | 254 | 5080 B/s |
| Samples, maximum valid field widths at int16 extremes | 412 | 8240 B/s |
| Status, maximum independent field widths | 500 | 2000 B/s |
| Alert, maximum independent field widths, reserve 2/s | 316 | 632 B/s |

The protocol-valid maximum sample length is 412 because the level and edge masks cannot both be four-digit values. Using 413 as a simple independent bound also leaves ample headroom. Error strings are bounded at 31 bytes. At most one C3 alert is generated per 640 ms classification window. Budgeting two per second gives 10872 B/s including status, or 5.625% free at 115200 and 52.8125% free at 230400. Counters, error conditions, and full-range field widths here are conservative test inputs. No physical throughput is implied.

## Bench check

With the S3 connected and the desktop closed, the optional read-only check uses the workstation Python environment. Run the launcher once to install it. Keep the sensor flat for the first two seconds.

```powershell
.\workstation\.venv\Scripts\python -m workstation.tools.check_stream --port COM6 --seconds 10
```

Expect about 200 Hz, zero session changes and no new errors or missing sequences. The [ADXL345 datasheet](https://www.analog.com/media/en/technical-documentation/data-sheets/adxl345.pdf) gives a **typical** 3.9 mg/LSB in full resolution. The workstation maps 256 counts to 0.9984 g. The live display defaults to +Y Up (0°), mapping [x, y, z] to [x, −z, y] before subtracting the scope baseline [0, 0, 256]. Motion uses the un-tared enclosure vector. The monitor and saved clips show raw sensor XYZ. Per-device bias, mounting angle and sensitivity must be checked on the real board. Only the original bench board pulses GPIO3 around each streaming burst read. Measure the average period over many samples because FIFO polling can bunch reads.

1. **0–15 s** Open Settings, select only the S3 receiver, connect, and leave the node flat. Check channel 1, XYZ activity, the floor after 1.5 s of stillness, and no growing loss counters.
2. **15–25 s** Open and close SW3. Check the physical level and lid. Tilt the board, set it down and watch the floor return.
3. **25–40 s** With the switch closed, shake for a full 128-tick window. Expect a class-2 desk alert, LED and buzzer. In the phone preview use Escalate Alarm then Yes, It's Me while the pulse is active.
4. **40–55 s** Open SW3, press L, then 2. Set a four-second run and start with Space outside input fields. Check for complete JSON clips in `ml/data/raw/<session>/`. Stop can discard the final incomplete window.
5. **55–60 s** Verify 128 XYZ rows and 128 physical switch values. When open throughout, expect `sw3: 1` and `sw3_override: true`. Release the override with L.

This is a smoke test. Separately verify actual RF ACK at the C3, wake timing, sensor continuity and battery currents.

## Local verification

```powershell
g++ -std=c++17 -Wall -Wextra -Werror -Ifirmware/libraries/LockboxLink/src firmware/tests/link_test.cpp -o build/phase2/link_test.exe
.\build\phase2\link_test.exe | Set-Content -Encoding ascii build/phase2/samples.jsonl
.\workstation\.venv\Scripts\python -m workstation.tools.check_stream --replay build/phase2/samples.jsonl
.\workstation\.venv\Scripts\python -m unittest discover -s workstation/tests -v
node --test workstation/tests/*.test.mjs
npm.cmd --prefix workstation/frontend run typecheck
npm.cmd --prefix workstation/frontend run build
```
