import asyncio
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from workstation.bridge.app import Station, app
from workstation.bridge.signals import (
    GOLD,
    Recorder,
    SerialInput,
    analyze,
    fixture,
    snn,
    validate_xyz,
)


def packet(seq, xyz):
    lines = [f"CLIP,{seq},200,128"]
    lines.extend(f"XYZ,{seq},{i},{x},{y},{z}" for i, (x, y, z) in enumerate(xyz))
    return ("\r\n".join(lines) + f"\r\nEND,{seq}\r\n").encode()


class Fixtures(unittest.TestCase):
    def test_golden_and_mock(self):
        for golden in (False, True):
            for i in range(28):
                xyz, kind = fixture(i, golden)
                self.assertEqual(snn.encode_deltas(xyz, 64), GOLD[kind]["masks"])
                rows, result = analyze(xyz)
                self.assertEqual(list(result["counts"]), GOLD[kind]["counts"])
                self.assertEqual(result["status"], GOLD[kind]["status_byte"])
                self.assertEqual(rows[-1][4:], GOLD[kind]["final_v_out"])

    def test_mock_quiet_spacing_and_handling_arc(self):
        windows = [fixture(i, False) for i in range(32)]
        events = [(i, kind) for i, (_, kind) in enumerate(windows) if kind]
        self.assertEqual(events, [(4, 3), (11, 1), (18, 2), (25, 4)])
        for i, kind in events:
            # four quiet windows before each event
            for rows, _ in windows[i - 4 : i]:
                for x, y, z in rows:
                    self.assertLessEqual(max(abs(x), abs(y), abs(z - 256)), 1)
            if kind in (2, 3):
                arc = windows[i + 1][0] + windows[i + 2][0]
                self.assertGreater(max(math.hypot(x, y) for x, y, _ in arc), 50)
                for sample in arc:
                    self.assertAlmostEqual(math.hypot(*sample), 256, delta=3)

    def test_serial_chunks_and_recovery(self):
        xyz = fixture(0, True)[0]
        xyz[2] = [-32768, 0, 32767]
        raw = packet(1, xyz)
        stream = (
            raw.replace(b"XYZ,1,7,", b"XYZ,1,6,")
            + raw.replace(b"END,1", b"END,2")
            + raw
        )
        reader = SerialInput()
        clips = [
            c
            for i in range(0, len(stream), 17)
            for c in reader.feed(stream[i : i + 17])
        ]
        self.assertEqual(reader.parser.discarded, 2)
        self.assertEqual(clips, [(1, list(map(tuple, xyz)))])

    def test_desk_alert_deduplication(self):
        reader = SerialInput()
        alert = (
            b'{"type":"alert","node_mac":"a","session":3,"sequence":1,"class_id":2}\n'
        )
        status = b'{"type":"status","desk_armed":true,"channel":1}\n'
        found = list(reader.feed(b"boot\n" + status + alert * 2, True))
        self.assertEqual([m["type"] for m in found], ["status", "alert"])

    def test_replay_rejects_invalid(self):
        with self.assertRaises(ValueError):
            validate_xyz([[32768, 0, 0]] * 128)
        with self.assertRaises(ValueError):
            validate_xyz([[0, 0, 0]] * 127)
        with self.assertRaises(ValueError):
            Recorder().start("../escape", 0, 2, "serial", 0)

    def test_websocket(self):
        with patch("workstation.bridge.app.SETTINGS_PATH", None), TestClient(
            app
        ) as client:
            with client.websocket_connect(
                "/ws", headers={"origin": "http://127.0.0.1:5173"}
            ) as ws:
                ws.send_json({"op": "source", "name": "golden"})
                for _ in range(60):
                    m = ws.receive_json()
                    if m.get("version") == 2 and "result" in m:
                        self.assertEqual(m["result"]["pred"], 2)
                        break
                else:
                    self.fail("No replay result")

    def test_saved_replay(self):
        s = Station()
        xyz = fixture(0, True)[0]
        s.command(dict(op="source", name="file", rate=200, xyz=xyz))
        asyncio.run(s.tick())
        self.assertEqual(s.rows[0][:3], xyz[0])
        with self.assertRaises(ValueError):
            s.command(dict(op="start", session="test", label=0, duration=2))

    def test_override_via_websocket(self):
        with patch("workstation.bridge.app.SETTINGS_PATH", None), TestClient(
            app
        ) as client:
            with client.websocket_connect(
                "/ws", headers={"origin": "http://127.0.0.1:5173"}
            ) as ws:
                ws.send_json(
                    dict(
                        op="source",
                        name="file",
                        rate=200,
                        xyz=fixture(0, True)[0],
                        sw3=1,
                    )
                )
                for forced in (True, False):
                    ws.send_json(dict(op="latch", enabled=forced))
                    for _ in range(30):
                        message = ws.receive_json()
                        state = message.get("state", {})
                        if (
                            state.get("source") == "file"
                            and state.get("sw3_override") is forced
                        ):
                            self.assertEqual(state["sw3"], 1)
                            self.assertIs(state["latch"], not forced)
                            break
                    else:
                        self.fail("No override confirmation")

    def test_switch_snapshot_must_match_clip(self):
        raw = packet(5, fixture(0, True)[0])
        reader = SerialInput()
        for extra in (b"SW3,4,1\n", b"SW3,5,2\n", b"SW3,5,1\nSW3,5,0\n"):
            self.assertFalse(list(reader.feed(raw.replace(b"END,5", extra + b"END,5"))))
        self.assertEqual(reader.parser.discarded, 3)
        self.assertEqual(len(list(reader.feed(raw))), 1)
        self.assertIsNone(reader.parser.sw3)

    def test_override_validation_and_unknown_level(self):
        s = Station()
        for bad in ("false", 1, None):
            with self.assertRaises(ValueError):
                s.command(dict(op="latch", enabled=bad))
        s.command(dict(op="latch", enabled=True))
        s.status()
        state = s.view.get_nowait()["state"]
        self.assertIsNone(state["sw3"])
        self.assertIs(state["latch"], False)
        self.assertFalse(Station().sw3_override)


class Capture(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.s = Station()
        self.s.rec = Recorder(Path(self.temp.name))

    async def test_mock_starts_closed_and_preserves_switch_during_handling(self):
        for index, expected in ((0, 0), (4, 1), (5, 1), (6, 1), (11, 0)):
            self.s.index = index
            self.s.offset = self.s.next = 0
            await self.s.tick()
            self.assertEqual(self.s.view.get_nowait()["edge"], expected)

    async def test_mock_lock_and_discard(self):
        s = self.s
        s.command(dict(op="start", session="mock", label=1, duration=10))
        for cmd in [dict(op="source", name="golden"), dict(op="discard")]:
            with self.assertRaises(ValueError):
                s.command(cmd)
        for _ in range(32):
            s.next = 0
            await s.tick()
        first, last = s.rec.paths
        self.assertIn("mock", first.parts)
        self.assertNotIn("raw", first.parts)
        s.command(dict(op="halt"))
        s.command(dict(op="discard"))
        self.assertTrue(first.exists())
        self.assertFalse(last.exists())

    async def test_mock_high_is_recorded_as_simulated(self):
        s = self.s
        s.index = 4
        s.command(dict(op="latch", enabled=True))
        s.command(dict(op="start", session="sw3", label=2, duration=10))
        with self.assertRaises(ValueError):
            s.command(dict(op="latch", enabled=False))
        for _ in range(16):
            s.next = 0
            await s.tick()
        clip = json.loads(s.rec.paths[0].read_text())
        self.assertEqual(
            (clip["sw3"], clip["sw3_source"], clip["sw3_override"]),
            (1, "simulated", True),
        )
        self.assertEqual(s.view.get_nowait()["edge"], 1)

    async def test_serial_override_preserves_physical_snapshot(self):
        s = self.s
        xyz = fixture(0, True)[0]
        source = Mock(in_waiting=16000)
        s.source = "serial"
        s.connections["c3"] = (source, SerialInput())
        s.command(dict(op="latch", enabled=True))
        s.command(dict(op="start", session="bench", label=2, duration=10))
        for seq, level in enumerate((1, 0, None)):
            frame = packet(seq, xyz)
            if level is not None:
                frame = frame.replace(b"END,", f"SW3,{seq},{level}\r\nEND,".encode())
            source.read.return_value = frame
            await s.tick()
            self.assertEqual(s.view.get_nowait()["edge"], level)
            result = s.view.get_nowait()["result"]
            self.assertTrue(result["bench"])
            self.assertEqual(result["pred"], 2)
            s.status()
            state = s.view.get_nowait()["state"]
            self.assertEqual(state["sw3"], level)
            self.assertIs(state["latch"], False)
            clip = json.loads(s.rec.paths[-1].read_text())
            self.assertEqual(clip["sw3"], level)
            self.assertTrue(clip["sw3_override"])
            self.assertEqual(
                clip["sw3_source"], "physical" if level is not None else "unknown"
            )
            self.assertEqual(clip["xyz"], xyz)
        s.halt()
        s.command(dict(op="latch", enabled=False))
        s.status()
        self.assertIsNone(s.view.get_nowait()["state"]["latch"])
        source.write.assert_not_called()

    async def test_desk_sw3_staleness(self):
        s = self.s
        s.source = "serial"
        s.connections["s3"] = (Mock(in_waiting=100), SerialInput())
        s.connections["s3"][
            0
        ].read.return_value = b'{"type":"status","desk_armed":true,"sw3":1}\n'
        await s.tick()
        s.status()
        self.assertIs(s.view.get_nowait()["state"]["latch"], True)
        s.last_status -= 3
        s.status()
        self.assertIsNone(s.view.get_nowait()["state"]["sw3"])

    async def test_serial_to_schema_and_timeout(self):
        s = self.s
        xyz = fixture(0, True)[0]
        xyz[0] = [-32768, 0, 32767]
        with patch("workstation.bridge.app.list_ports.comports") as ports, patch(
            "workstation.bridge.app.serial.Serial"
        ) as port:
            ports.return_value = [Mock(device="COM9")]
            s.command(dict(op="source", name="serial", c3="COM9"))
            s.command(dict(op="start", session="trial", label=2, duration=3))
            port.return_value.in_waiting = 9999
            port.return_value.read.return_value = packet(17, xyz) + b"CLIP,18,200,128\n"
            await s.tick()
            path = s.rec.paths[0]
            self.assertEqual(path.parent, s.rec.root / "ml/data/raw/trial")
            saved = json.loads(path.read_text())
            self.assertIsNone(saved["sw3"])
            self.assertFalse(saved["sw3_override"])
            self.assertEqual(saved["xyz"], xyz)
            self.assertEqual(
                (saved["label"], saved["source_sequence"], saved["sample_rate_hz"]),
                (2, 17, 200),
            )
            s.rec.until = 1
            await s.tick()
            self.assertEqual(s.rec.until, 0)
            self.assertEqual(s.rec.rejected, 1)
            self.assertEqual(len(s.rec.paths), 1)
