# `fpga/` - Sipeed Tang Nano 9K (`GW1NR-9`) Event-Skipping Bit-Exact SNN

## Contents
- `rtl/snn_core.v`: Synthesizable Verilog-2001 `6 -> 16 -> 4` LIF core with source-outer **event-skipping fan-out schedule** and exact 32-bit `cycle_count` + `synapse_adds` telemetry (`2,945` cycles / `0` adds on quiet windows up to `21,868` cycles / `14,224` adds on peak stress, vs. `46,209` cycles / `20,480` dense MACs).
- `rtl/tang_top.v`: Tang Nano 9K `27.000 MHz` top-level wrapper implementing the `115200 8N1` UART framing (`0xAA 0x55` 131-byte request -> 12-byte reply), plus non-invasive `0xAA 0x56` (`synapse_adds` telemetry readback) and `0xAA 0x57` (runtime 160-byte `int8` weight upload).
- `tang_nano_9k.cst`: Gowin EDA physical constraints (`clk` pin `52` `LVCMOS33`; BL702 `uart_tx` pin `17` / `uart_rx` pin `18` `LVCMOS33`; `btn_rst_n` `S1` pin `3` `LVCMOS18` `PULL_MODE=UP`; active-low `led_n[0..5]` pins `10,11,13,14,15,16` `LVCMOS18`).
- `tb/tb_snn_core.v`: Self-checking core testbench (102 unit LIF datapath vectors + 24 golden windows across 5 weight banks).
- `tb/tb_tang_top.v`: End-to-end `27.000 MHz` / `115200 8N1` serial-wire framing, double-`0xAA` sync recovery, checksum rejection (`rx_err_flag`), LED status, and weight-upload testbench.
- `sim.ps1`: Compiles and runs both `tb_snn_core` and `tb_tang_top` under `iverilog -g2001 -Wall`.
- `replay.py`: Host PC golden-raster UART replay & latency/sparsity benchmark (`--port COMx` for live Tang Nano 9K, `--self-test` for offline protocol check).

## Quick Commands
```powershell
# Run full RTL + UART framing simulation suite
powershell -ExecutionPolicy Bypass -File .\fpga\sim.ps1

# Offline protocol & table check
python fpga/replay.py --self-test

# Replay 24 golden windows on physical Tang Nano 9K over BL702 USB-UART
python fpga/replay.py --port COM5 --repeats 5 --csv fpga/build/replay_bench.csv
```
