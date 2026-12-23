"""starts the bridge and ui on localhost"""

import argparse
import os
from contextlib import contextmanager
from pathlib import Path
import socket
import subprocess
import threading
import time
import urllib.request
import webbrowser

import uvicorn

URL = "http://127.0.0.1:5173/"


@contextmanager
def services(browser=False):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 5173))
    # random port stops stale browser tabs from grabbing the new session
    config = uvicorn.Config(
        "workstation.bridge.app:app", host="127.0.0.1", port=0, ws_max_size=65536
    )
    with config.bind_socket() as endpoint:
        with serve_frontend(browser, config, endpoint) as vite:
            yield vite


@contextmanager
def serve_frontend(browser, config, endpoint):
    env = dict(os.environ, VITE_WORKSTATION_PORT=str(endpoint.getsockname()[1]))
    frontend = Path(__file__).parent / "frontend"
    vite_cli = ["node", "node_modules/vite/bin/vite.js"]
    if not browser:
        # skip hot reload while recording
        subprocess.run([*vite_cli, "build"], cwd=frontend, env=env, check=True)
        vite_cli.append("preview")
    bridge = uvicorn.Server(config)
    worker = threading.Thread(
        target=bridge.run, kwargs={"sockets": [endpoint]}, daemon=True
    )
    vite = subprocess.Popen(
        [*vite_cli, "--host", "127.0.0.1", "--port", "5173", "--strictPort"],
        cwd=frontend,
        env=env,
    )
    worker.start()
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if vite.poll() is not None or not worker.is_alive():
                raise RuntimeError("Close any other workstation using port 5173.")
            if bridge.started:
                try:
                    with urllib.request.urlopen(URL, timeout=1) as response:
                        if b"Lockbox" in response.read() and vite.poll() is None:
                            break
                except OSError:
                    pass
            time.sleep(0.1)
        else:
            raise RuntimeError("Workstation services did not start within 30 seconds.")
        yield vite
    finally:
        bridge.should_exit = True
        if vite.poll() is None:
            vite.terminate()
        vite.wait()
        worker.join(timeout=5)


def desktop():
    import webview

    webview.create_window(
        "Lockbox  /  Signal workstation",
        URL,
        width=1480,
        height=940,
        min_size=(1080, 680),
        background_color="#0B0C0E",
        maximized=True,
    )
    webview.start(gui="edgechromium")


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Open the system browser instead of WebView2",
    )
    args = parser.parse_args()
    try:
        with services(args.browser) as vite:
            if not args.browser:
                try:
                    desktop()
                    return
                except Exception as exc:
                    print(f"Native window unavailable ({exc}). Opening browser.")
            print(f"Browser mode at {URL}  |  Ctrl+C stops both services.")
            webbrowser.open(URL)
            while vite.poll() is None:
                time.sleep(0.3)
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(
            f"Workstation failed to start ({exc}). Check port 5173."
        ) from exc


if __name__ == "__main__":
    run()
