"""local bridge server that owns the serial ports"""

import asyncio
import os
import time
from contextlib import suppress

import serial
from serial.tools import list_ports
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from .live import LiveStream
from .takes import Take
from .guided import Guided
from .openings import Openings
from .settings import MOUNTS, SETTINGS_PATH, Preferences
from .signals import Recorder, SerialInput, analyze, fixture, validate_xyz

DESK_BAUD = 230400
STREAM_TIMEOUT = 0.25


class Station:
    def __init__(self, settings_path=None):
        self.settings_path = settings_path
        self.prefs = Preferences.load(settings_path) if settings_path else Preferences()
        self.port_names = {}
        self.rec = Recorder()
        self.openings = Openings()
        self.handling = self.tang = None
        self.trace_config = ()
        self.source = "mock"
        self.connections = {}
        self.sw3_override = False
        self.view = asyncio.Queue(128)
        self.take = Take()
        self.lock = asyncio.Lock()
        self.reset()

    def startup(self):
        # only reopen the s3 port not old captures or overrides
        mode = os.environ.get("LOCKBOX_SNN")
        if mode in ("direct", "hybrid"):
            from .tang import Tang, PRIMARY, WEIGHTS

            self.handling = self.tang = Tang(
                mode == "hybrid", os.environ.get("LOCKBOX_PC") == "1"
            )
            self.trace_config = (PRIMARY, WEIGHTS)
            self.stream = LiveStream(self.trace_config)
        elif os.environ.get("LOCKBOX_DEMO") == "1":
            from .handling import Handling

            self.handling = Handling()
        if self.tang and os.environ.get("LOCKBOX_REPLAY") == "1":
            import json

            folder = self.rec.root / "ml/data/raw/lock-01"
            clips = sorted(
                (json.loads(p.read_bytes()) for p in folder.glob("*.json")),
                key=lambda c: c["capture_utc"],
            )
            by_class = [[c for c in clips if c["label"] == n] for n in (0, 1, 2, 3)]
            if all(by_class):
                self.replay = [c for block in zip(*by_class) for c in block]
                self.source = "file"
                self.tang.check()
                self.status()
                return
            self.emit(error="Recorded replay requires lock-01")
            self.status()
            return
        if self.prefs.s3_port:
            try:
                self.command(dict(op="source", name="serial", s3=self.prefs.s3_port))
            except (OSError, ValueError):
                self.emit(
                    error=f"{self.prefs.s3_port} unavailable. Using simulated data."
                )
        self.status()

    def save_preferences(self):
        if self.settings_path:
            try:
                self.prefs.save(self.settings_path)
            except OSError as exc:
                self.emit(error=f"Could not save hardware preferences: {exc}")

    def reset(self):
        if self.handling:
            self.handling.gate.interrupt("")
        self.replay = None
        self.gate = None
        self.target = 0
        self.desk = None
        self.stream = LiveStream(self.trace_config)
        self.panel_time = None
        self.panel_engine = None
        self.last_batch = None
        self.file_levels = None
        self.last_status = self.last_node = None
        self.index = self.offset = 0
        self.sw3 = self.last_node_clip = None
        self.next = time.monotonic()
        self.version = getattr(self, "version", 0) + 1

    def emit(self, **data):
        if self.view.full():
            if self.take.file:
                self.take.lost += 1
            self.view.get_nowait()
        self.view.put_nowait(dict(version=self.version, **data))

    def streaming(self, now):
        return (
            "s3" in self.connections
            and "c3" not in self.connections
            and self.last_batch is not None
            and now - self.last_batch < STREAM_TIMEOUT
        )

    def owner_present(self, now):
        return (
            self.source == "serial"
            and "s3" in self.connections
            and self.last_status is not None
            and now - self.last_status < 1.0
            and self.desk.get("phone_ap") is True
            and self.desk.get("phone_present") is True
            and self.desk.get("desk_armed") is False
        )

    def status(self):
        now = time.monotonic()
        r = self.rec
        desk_fresh = self.last_status is not None and now - self.last_status < 2
        raw = self.sw3
        if self.source == "serial":
            # dont mix desk switch state into a direct c3 clip
            if "c3" in self.connections:
                if self.last_node_clip is None or now - self.last_node_clip >= 2:
                    raw = None
            elif not self.streaming(now):
                raw = (
                    self.desk.get("sw3")
                    if desk_fresh and "s3" in self.connections
                    else None
                )
                if type(raw) not in (bool, int) or raw not in (0, 1):
                    raw = None
        # viewport expects latch true to mean open
        opened = None if raw is None else bool(raw)
        self.emit(
            state=dict(
                source=self.source,
                ports=list(self.connections),
                connected=bool(self.connections),
                s3_port=self.port_names.get("s3"),
                c3_port=self.port_names.get("c3"),
                saved_s3_port=self.prefs.s3_port,
                sensor_mounting=self.prefs.sensor_mounting,
                streaming=self.streaming(now),
                trained=bool(self.handling and self.streaming(now)),
                fpga=(
                    self.tang.state()
                    if self.tang and (self.streaming(now) or self.source == "file")
                    else None
                ),
                sw3=raw,
                sw3_override=self.sw3_override,
                latch=False if self.sw3_override else opened,
                desk=self.desk,
                ownerPresent=self.owner_present(now),
                deskFresh=desk_fresh,
                seen=int(now - self.last_node) if self.last_node else None,
                remaining=max(0, round(r.until - now, 2)),
                active=bool(r.until),
                opening=self.openings.state(),
                saved=len(r.paths),
                counts=r.counts,
                counted_session=r.counted_session,
                practice=r.practice,
                run_label=getattr(r, "label", None),
                last_take=r.last_take,
                phase=self.gate.phase if self.gate and r.until else "idle",
                reason=self.gate.reason if self.gate else "",
                rejected=r.rejected,
                destination=r.destination,
            )
        )

    def halt(self):
        if self.rec.until and self.gate is self.openings:
            self.openings.interrupt("")
        elif self.rec.until and self.gate:
            self.rec.rejected += int(self.gate.interrupt(""))
        elif self.rec.until and "c3" in self.connections:
            parser = self.connections["c3"][1].parser
            if parser.sequence is not None:
                self.rec.rejected += 1
                parser.discard()
        if self.rec.until and not self.gate and self.stream.xyz:
            self.rec.rejected += 1
        self.rec.until = 0

    def close(self):
        self.halt()
        if self.tang:
            self.tang.close()
            self.tang.next_check = 0
        for port, _ in self.connections.values():
            with suppress(OSError):
                port.close()
        self.connections.clear()
        self.port_names.clear()

    def command(self, msg):
        op = msg["op"]
        if op == "halt":
            self.halt()
        elif op in ("alarm", "ack"):
            if (
                self.source != "serial"
                or "s3" not in self.connections
                or self.last_status is None
                or time.monotonic() - self.last_status >= 2
            ):
                raise ValueError("No active S3 receiver")
            if op == "alarm" and self.owner_present(time.monotonic()):
                raise ValueError("Phone connected. Disconnect it to rearm.")
            port, _ = self.connections["s3"]
            line = ('{"cmd":"' + op + '"}\n').encode("ascii")
            if port.write(line) != len(line):
                raise OSError("Incomplete S3 command")
        elif op == "undo" and isinstance(self.gate, Guided) and self.rec.paths:
            self.halt()
            self.rec.discard()
        elif self.rec.until:
            raise ValueError("Halt capture before changing settings")
        elif op == "pc_detection":
            if not self.tang or self.source not in ("serial", "file"):
                raise ValueError("Select S3 or clip replay in the Tang workstation")
            self.tang.select_pc(msg.get("enabled"))
        elif op == "mount":
            if msg.get("sensor_mounting") not in MOUNTS:
                raise ValueError("Invalid sensor mounting")
            self.prefs.sensor_mounting = msg["sensor_mounting"]
            self.save_preferences()
        elif op == "disconnect":
            self.command(dict(op="source", name="mock"))
        elif op == "latch":
            if type(msg.get("enabled")) is not bool:
                raise ValueError("Expected a Boolean latch override")
            self.sw3_override = msg["enabled"]
        elif op == "opening_inventory":
            self.openings.inventory(self.rec.root)
        elif op == "opening_discard":
            self.openings.discard(msg["style"])
        elif op == "opening_start":
            if (
                self.source != "serial"
                or set(self.connections) != {"s3"}
                or not self.streaming(time.monotonic())
            ):
                raise ValueError("Use a live S3 receiver only for normal openings")
            self.openings.start(self.rec.root, msg["style"], self.sw3_override)
            self.gate = self.openings
            self.rec.until = time.monotonic() + 15
        elif op == "inventory":
            practice = bool(msg.get("practice"))
            if (
                self.rec.counted_session != msg["session"]
                or self.rec.practice != practice
            ):
                self.rec.paths = []
                self.rec.last_take = None
                self.rec.rejected = 0
                self.rec.destination = ""
            self.rec.inventory(msg["session"], self.source, practice)
        elif op == "discard":
            self.rec.discard()
        elif op == "start":
            guided = msg.get("guided") is True
            practice = guided and msg.get("practice") is True
            if guided and "c3" in self.connections:
                raise ValueError("Select the S3 only for guided capture")
            if self.source == "serial":
                if "c3" in self.connections:
                    port, _ = self.connections["c3"]
                    port.reset_input_buffer()
                    self.connections["c3"] = port, SerialInput()
                elif self.streaming(time.monotonic()):
                    # start fresh without resetting the live filter
                    self.stream.xyz = []
                    self.stream.switches = []
                else:
                    raise ValueError(
                        "Waiting for S3 samples or a direct C3 dataset port"
                    )
            self.rec.start(
                msg["session"],
                msg["label"],
                3600 if guided else msg["duration"],
                self.source,
                time.monotonic(),
                msg["target"] if guided else None,
                practice,
            )
            self.gate = Guided() if guided else None
            self.target = msg["target"] if guided else 0
        elif op == "ports":
            scanned = [p.device for p in list_ports.comports()]
            self.emit(
                available=list(dict.fromkeys([*scanned, *self.port_names.values()]))
            )
        elif op == "source":
            name = msg["name"]
            if name not in ("mock", "golden", "serial", "file"):
                raise ValueError("Unknown source")
            level = levels = None
            if name == "file":
                if msg["rate"] != 200:
                    raise ValueError("Expected 200 Hz")
                level = msg.get("sw3")
                if level is not None and (
                    type(level) not in (bool, int) or level not in (0, 1)
                ):
                    raise ValueError("Expected SW3 level 0, 1 or null")
                levels = msg.get("sw3_levels")
                if levels is not None and (
                    not isinstance(levels, list)
                    or len(levels) != 128
                    or any(type(n) is not int or n not in (0, 1) for n in levels)
                    or levels[-1] != level
                ):
                    raise ValueError("Invalid recorded switch levels")
                self.file = validate_xyz(msg["xyz"])
            requested = {k: msg[k] for k in ("c3", "s3") if msg.get(k)}
            if name == "serial":
                if requested == self.port_names:
                    return
                if self.tang:
                    from .tang import find_device

                    if find_device() in requested.values():
                        raise ValueError(
                            "The Tang UART is reserved. Select the S3 port."
                        )
                valid = {p.device for p in list_ports.comports()} | set(
                    self.port_names.values()
                )
                if not requested or any(p not in valid for p in requested.values()):
                    raise ValueError("Select a connected serial port")
                if len(set(requested.values())) != len(requested):
                    raise ValueError("Select distinct ports")
            self.close()
            self.reset()
            self.source = name
            self.sw3 = level
            self.file_levels = levels
            self.rec.paths = []
            self.rec.counted_session = ""
            self.rec.counts = [0] * 4
            self.rec.last_take = None
            self.rec.rejected = 0
            self.rec.destination = ""
            if self.tang and name == "file":
                self.tang.check()
            if name == "serial":
                try:
                    if self.tang and "s3" in requested and "c3" not in requested:
                        self.tang.check()
                    for role, device in requested.items():
                        port = serial.Serial(
                            device,
                            DESK_BAUD if role == "s3" else 115200,
                            timeout=0,
                            write_timeout=0.05,
                        )
                        self.connections[role] = (port, SerialInput())
                        self.port_names[role] = device
                except (OSError, ValueError):
                    self.close()
                    self.source = "mock"
                    raise
                if "s3" in requested:
                    self.prefs.s3_port = requested["s3"]
                self.save_preferences()
        else:
            raise ValueError("Unknown command")

    async def complete(self, seq, xyz, result, generation):
        r = self.rec
        if not self.gate and r.until > time.monotonic() and generation == r.generation:
            await asyncio.to_thread(r.save, seq, xyz, self.sw3, self.sw3_override)
        self.emit(result=result)

    def continuity_lost(self, count):
        if self.handling and count:
            self.handling.gate.interrupt("")
        if not self.rec.until or not count:
            return
        if self.gate is self.openings:
            self.openings.interrupt("Stream gap · repeat opening")
            self.halt()
            self.status()
        elif self.gate:
            self.rec.rejected += int(self.gate.interrupt("Stream gap · wait for Ready"))
        else:
            self.rec.rejected += count

    async def guided_rows(self, seq, rows, levels, activity):
        r = self.rec
        if not self.gate or not r.until:
            return
        for i, (row, level, flag) in enumerate(zip(rows, levels, activity)):
            before = self.gate.phase
            if self.gate is self.openings:
                if self.openings.feed(seq + i, row, level, flag):
                    await asyncio.to_thread(self.openings.save)
                    self.halt()
                    self.status()
                    return
                if before != self.openings.phase:
                    self.status()
                continue
            clip = self.gate.feed(seq + i, row[:3], level, flag)
            if clip:
                await asyncio.to_thread(
                    r.save,
                    clip.first,
                    clip.xyz,
                    clip.switches[-1],
                    self.sw3_override,
                    clip.switches,
                )
                r.last_take = clip.summary()
                if r.counts[r.label] >= self.target:
                    self.halt()
                    self.status()
                    return
                self.status()
                continue
            if self.gate.phase != before:
                self.status()

    def update_panel(self, now):
        if not (self.desk and self.desk.get("panel_v") == 1 and self.streaming(now)):
            return
        if not self.handling:
            return # normal live mode lets the c3 handle alerts
        engine = "F" if self.tang and self.tang.state()["verified"] else "P"
        if (
            self.panel_engine == engine
            and self.panel_time is not None
            and now - self.panel_time < 0.8
        ):
            return
        packet = f"OLED:{engine}:-\n".encode("ascii")
        try:
            if self.connections["s3"][0].write(packet) == len(packet):
                self.panel_engine = engine
                self.panel_time = now
        except serial.SerialTimeoutException:
            # skip oled heartbeat misses instead of stopping capture
            self.panel_time = now

    async def accept_batch(self, frame, now):
        r = self.rec
        for chunk in self.stream.push(frame):
            if chunk.boundary and self.last_batch is not None:
                self.continuity_lost(1)
            changed = self.last_batch is None or self.sw3 != chunk.levels[-1]
            self.last_batch = self.last_node = now
            self.sw3 = chunk.levels[-1]
            self.emit(
                rows=chunk.rows,
                levels=chunk.levels,
                activity=chunk.activity,
                boundary=chunk.boundary,
                **(dict(packet=dict(sid=frame["sid"], seq=chunk.row_seq,
                                    first=frame["seq"], ts=frame["ts"],
                                    drops=frame["drops"], rssi=frame["rssi"]))
                   if self.take.file else {}),
            )
            if changed:
                self.status()
            if self.handling:
                if r.until or chunk.boundary or self.owner_present(now):
                    self.handling.gate.interrupt("")
                if not r.until and not self.owner_present(now):
                    event = self.handling.feed(chunk.row_seq, chunk.rows)
                    if event:
                        if self.tang:
                            self.status()
                            self.emit(
                                result=dict(
                                    pred=event["pred"],
                                    origin=event["origin"],
                                    counts=event["counts"],
                                    status=event["status"],
                                    direct=event["direct"],
                                )
                            )
                        self.emit(handling=event)
            await self.guided_rows(
                chunk.row_seq, chunk.rows, chunk.levels, chunk.activity
            )
            if chunk.result is None:
                continue
            if not self.gate and r.until > time.monotonic():
                await asyncio.to_thread(
                    r.save,
                    chunk.seq,
                    chunk.xyz,
                    self.sw3,
                    self.sw3_override,
                    chunk.switches,
                )
            if self.sw3_override and not self.handling:
                chunk.result.update(bench=True, origin="Host SNN · bench")
            if not self.tang:
                self.emit(result=chunk.result)
            elif not r.until:
                self.tang.preview(chunk.xyz, chunk.result)
                self.status()

    async def tick(self):
        now = time.monotonic()
        if self.rec.until and now >= self.rec.until:
            self.halt()
        if self.source == "serial":
            if (
                self.tang
                and self.tang.port is not None
                and not self.rec.until
                and self.streaming(now)
                and now >= self.tang.next_check
                and not self.tang.gate.take
            ):
                self.tang.check()
                now = time.monotonic()
            if self.last_batch is not None and not self.streaming(now):
                self.continuity_lost(1)
                self.stream.interrupt()
                self.last_batch = None
            for role, (port, decoder) in self.connections.items():
                data = port.read(min(port.in_waiting, 16384))
                before = decoder.parser.discarded
                for frame in decoder.feed(data, role == "s3"):
                    self.take.note(role, frame)
                    if role == "c3":
                        seq, xyz = frame
                        self.last_node = self.last_node_clip = now
                        self.sw3 = decoder.parser.sw3
                        rows, result = analyze(xyz)
                        # preview only desk alerts still come from the board
                        if self.sw3_override:
                            result = dict(result, bench=True, origin="Host SNN · bench")
                        self.emit(rows=rows, boundary=True, edge=self.sw3)
                        await self.complete(seq, xyz, result, self.rec.generation)
                    elif frame["type"] == "samples":
                        if "c3" not in self.connections:
                            try:
                                await self.accept_batch(frame, now)
                            except ValueError as exc:
                                self.continuity_lost(1)
                                self.last_batch = None
                                self.emit(error=str(exc))
                    elif frame["type"] == "status":
                        old_presence = self.owner_present(now)
                        self.last_status, self.desk = now, frame
                        if self.owner_present(now) != old_presence:
                            if self.handling:
                                self.handling.gate.interrupt("")
                            self.status()
                        prior = self.stream.last
                        self.stream.status(frame)
                        if prior is not None and self.stream.last is None:
                            self.continuity_lost(1)
                            self.last_batch = None
                    else:
                        self.last_node = now
                        if self.owner_present(now):
                            continue
                        alert = dict(pred=frame["class_id"], origin="C3 · ESP-NOW")
                        if self.handling and self.streaming(now):
                            self.emit(radio=alert)
                        else:
                            self.emit(alert=alert)
                if self.rec.until:
                    self.rec.rejected += decoder.parser.discarded - before
            self.update_panel(now)
            return
        if now < self.next:
            return
        if self.offset == 0:
            self.generation = self.rec.generation
            if self.source == "file":
                if self.replay:
                    clip = self.replay[self.index % len(self.replay)]
                    self.xyz = validate_xyz(clip["xyz"])
                    self.sw3 = clip.get("sw3")
                    self.file_levels = clip.get("sw3_levels")
                else:
                    self.xyz = self.file
            else:
                self.xyz, kind = fixture(self.index, self.source == "golden")
                # start closed then keep last switch state during quiet gaps
                if kind or self.index == 0:
                    self.sw3 = int(kind == 3)
            self.rows, self.result = analyze(
                self.xyz, *(self.trace_config if self.source == "file" else ())
            )
        levels = (
            self.file_levels[self.offset : self.offset + 8]
            if self.file_levels
            else None
        )
        if levels:
            self.sw3 = levels[-1]
        self.emit(
            rows=self.rows[self.offset : self.offset + 8], edge=self.sw3, levels=levels
        )
        if self.source == "mock":
            await self.guided_rows(
                self.index * 128 + self.offset,
                self.rows[self.offset : self.offset + 8],
                [self.sw3] * 8,
                [0] * 8,
            )
        self.offset += 8
        self.next = max(now - 0.1, self.next + 0.04)
        if self.offset == 128:
            if self.tang and self.source == "file":
                self.tang.preview(self.xyz, self.result)
                event = self.tang.classify(self.xyz)
                self.status()
                self.emit(
                    result=dict(
                        pred=event["pred"],
                        origin=event["origin"],
                        counts=event["counts"],
                        status=event["status"],
                        direct=event["direct"],
                    )
                )
                self.emit(handling=event)
                self.next += 1.6
            else:
                await self.complete(self.index, self.xyz, self.result, self.generation)
            self.index += 1
            self.offset = 0

    async def acquire(self):
        last = 0
        while True:
            async with self.lock:
                try:
                    await self.tick()
                except (OSError, ValueError) as exc:
                    self.halt()
                    if isinstance(exc, serial.SerialException):
                        self.close()
                    self.emit(error=str(exc))
                if time.monotonic() - last >= 0.15:
                    self.status()
                    last = time.monotonic()
            await asyncio.sleep(0.008)


app = FastAPI(docs_url=None, redoc_url=None)
owner = asyncio.Lock()


@app.websocket("/ws")
async def stream(ws: WebSocket):
    if (
        ws.headers.get("origin")
        not in ("http://127.0.0.1:5173", "http://localhost:5173")
        or owner.locked()
    ):
        await ws.close()
        return
    async with owner:
        await ws.accept()
        station = Station(SETTINGS_PATH)
        station.startup()

        async def send():
            while True:
                await ws.send_json(await station.view.get())

        async def receive():
            while True:
                msg = await ws.receive_json()
                if msg.get("op") == "take" and os.environ.get("LOCKBOX_FILM") == "1":
                    take = station.take
                    try:
                        if msg["action"] == "start":
                            name = take.begin(msg["wall"])
                            station.emit(film=dict(status="recording", name=name))
                        elif msg["action"] == "batch" and take.file:
                            records, take.pending = take.pending, []
                            writer = asyncio.create_task(
                                asyncio.to_thread(take.write, records + msg["records"])
                            )
                            try:
                                await asyncio.shield(writer)
                            except asyncio.CancelledError:
                                await writer
                                raise
                        elif msg["action"] == "stop" and take.file:
                            name = take.finish(True)
                            station.emit(film=dict(status="saved", name=name, lost=take.lost))
                    except (OSError, TypeError, KeyError, ValueError) as exc:
                        with suppress(OSError, ValueError):
                            take.finish(False)
                        station.emit(film=dict(status="error", name=str(exc)))
                    continue
                station.take.note("command", msg)
                async with station.lock:
                    try:
                        station.command(msg)
                    except (KeyError, TypeError, ValueError, OSError) as exc:
                        if isinstance(exc, serial.SerialException):
                            station.close()
                        station.emit(error=str(exc))
                    station.status()

        tasks = [asyncio.create_task(f()) for f in (station.acquire, send, receive)]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                with suppress(WebSocketDisconnect):
                    task.result()
        finally:
            async with station.lock:
                for task in tasks:
                    task.cancel()
                station.close()
            await asyncio.gather(*tasks, return_exceptions=True)
            station.take.finish(False)
