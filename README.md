# Wireless anti-tamper lockbox

A battery-powered ESP32-C3 samples an ADXL345 at 200 Hz and sends motion data over ESP-NOW to an ESP32-S3. The desktop workstation displays motion and runs local detection. The Tang Nano 9K accelerates a 6-16-4 spiking neural network over USB UART.

## Run on Windows

Install Python 3.11 with the Python launcher, Node.js 24 with npm, and WebView2. Run these commands from the repository root. The first launch installs dependencies.

- `workstation\start.cmd` opens the workstation with simulated telemetry. Select Golden replay for built-in test signals.
- `workstation\tang.cmd` uses the FPGA and a host-side Extra Trees readout with PC fallback. Add `--direct` for standalone SNN decisions or `--pc` for PC detection.
- `workstation\tang.cmd --reload` loads the supplied volatile FPGA image after power loss. Install Gowin Programmer and put `programmer_cli.exe` on PATH.

For live operation, build the `workstation_stream` and `desk_s3` profiles using the [firmware instructions](firmware/SETUP.md). Configure the receiver MAC for your hardware. Select the S3 serial port in Source settings. The workstation discovers the Tang separately. The optional phone demo requires a locally generated key.

## Project files

- [Firmware](firmware/) includes both ESP32 sketches and the shared packet protocol.
- [FPGA](fpga/) includes Verilog, constraints, simulations, reference vectors and the demo bitstream.
- [ML](ml/) includes the fixed-point reference, dataset recorder and benchmarks.
- [Workstation](workstation/) includes the Python bridge, React frontend, trained models and training tools.

Raw recordings, private settings and credentials are excluded. Retraining and recorded-session replay require local data. The included trained models run without the training dataset.
