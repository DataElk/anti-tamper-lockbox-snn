"""tests live s3 json lines through the bridge"""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from workstation.bridge.app import Station, DESK_BAUD
from workstation.bridge.live import LiveStream, UINT32
from workstation.bridge.signals import Recorder, analyze, fixture


def batch(index, *, sid=23, drops=0, switch_at=75, xyz=None):
    seq = index * 10
    levels = sum(int(seq + i >= switch_at) << i for i in range(10))
    edge = 1 << (switch_at - seq) if seq <= switch_at < seq + 10 else 0
    return dict(
        type="samples",
        v=1,
        sid=sid,
        seq=seq,
        ts=seq * 5,
        sw3=levels >> 9,
        edge=int(bool(edge)),
        int1=1,
        levels=levels,
        edges=edge,
        activity=4,
        rssi=-61,
        drops=drops,
        xyz=xyz if xyz is not None else [[seq + i, 0, 256] for i in range(10)],
    )


def wire(*messages):
    return b"".join(
        json.dumps(m, separators=(",", ":")).encode() + b"\n" for m in messages
    )


class Reassembly(unittest.TestCase):
    def test_exact_reference_and_remainder(self):
        xyz = fixture(0, True)[0] + fixture(2, True)[0] + [[0, 0, 256]] * 4
        live = LiveStream()
        segments = [
            segment
            for i in range(26)
            for segment in live.push(batch(i, xyz=xyz[10 * i : 10 * i + 10]))
        ]
        rows = [r for part in segments for r in part.rows]
        self.assertEqual(sum(s.boundary for s in segments), 1)
        self.assertEqual(len(rows), 260)
        self.assertEqual(live.xyz, xyz[-4:])
        for n, complete in enumerate(s for s in segments if s.result):
            start = n * 128
            expected, result = analyze(xyz[start : start + 128])
            self.assertEqual(complete.seq, start)
            self.assertEqual(complete.xyz, xyz[start : start + 128])
            self.assertEqual(rows[start : start + 128], expected)
            self.assertEqual(complete.result, result)
        self.assertEqual([s.seq for s in segments if s.result], [0, 128])

    def test_sequence_and_time_wrap(self):
        live = LiveStream()
        for i in range(13):
            m = batch(i)
            m["seq"] = (m["seq"] - 6) & UINT32
            m["ts"] = (m["ts"] - 20) & UINT32
            segments = list(live.push(m))
        self.assertEqual(segments[0].seq, UINT32 - 5)
        self.assertIsNotNone(segments[0].result)
        self.assertEqual(live.dropped, 0)

    def test_invalid_masks_and_payload_do_not_bridge(self):
        for key, bad in (
            ("v", 2),
            ("levels", 1024),
            ("edge", 1),
            ("sw3", True),
            ("activity", -1),
            ("ts", 1.2),
            ("rssi", -129),
            ("xyz", [[32768, 0, 0]] * 10),
            ("xyz", [[0, 0, 0]] * 9),
        ):
            live = LiveStream()
            list(live.push(batch(0)))
            with self.assertRaises(ValueError):
                list(live.push(dict(batch(1), **{key: bad})))
            self.assertEqual(live.dropped, 1)
            self.assertEqual(live.xyz, [])

    def test_loss_restart_late_and_drop_counts(self):
        for next_frame in (
            batch(3),
            batch(2, sid=99),
            batch(2, drops=1),
            dict(batch(2), ts=5000),
        ):
            live = LiveStream()
            list(live.push(batch(0)))
            list(live.push(batch(1)))
            self.assertEqual(list(live.push(batch(1))), [])
            self.assertEqual(list(live.push(batch(0))), [])
            self.assertTrue(list(live.push(next_frame))[0].boundary)
            self.assertEqual(live.dropped, 1)
            self.assertEqual(live.xyz, next_frame["xyz"])


class DeskBridge(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.station = Station()
        self.station.rec = Recorder(Path(tmp.name))
        self.port = Mock(in_waiting=16384)
        self.port.write.side_effect = len
        with patch(
            "workstation.bridge.app.list_ports.comports",
            return_value=[Mock(device="COM8")],
        ), patch(
            "workstation.bridge.app.serial.Serial", return_value=self.port
        ) as connect:
            self.station.command(dict(op="source", name="serial", s3="COM8"))
            connect.assert_called_once_with(
                "COM8", 230400, timeout=0, write_timeout=0.05
            )
            self.assertEqual(DESK_BAUD, 230400)
        self.status = dict(
            type="status",
            desk_armed=True,
            channel=1,
            queue_drops=0,
            seq_gaps=0,
            bad_frames=0,
        )

    async def receive(self, *frames):
        self.port.read.return_value = wire(*frames)
        await self.station.tick()

    def messages(self):
        s = self.station
        while not s.view.empty():
            yield s.view.get_nowait()

    async def guided_frame(self, i, high=False):
        xyz = [[0, 0, 256] for _ in range(10)]
        if i == 18:
            xyz[0] = [110, 0, 256]
        await self.receive(batch(i, xyz=xyz, switch_at=0 if high else 9999))

    def arm(self, practice=False):
        self.station.command(
            dict(
                op="start",
                session="lock-01",
                label=0,
                guided=True,
                practice=practice,
                target=1,
            )
        )

    async def test_guided_raw_onset_goal_resume_and_undo(self):
        await self.guided_frame(0)
        self.arm()
        for i in range(1, 30):
            await self.guided_frame(i)
        r = self.station.rec
        self.assertFalse(r.until)
        clip = json.loads(r.paths[0].read_text())
        self.assertEqual(clip["source_sequence"], 172)
        self.assertEqual(clip["sw3_levels"], [0] * 128)
        self.assertEqual(
            clip["xyz"], [[0, 0, 256]] * 8 + [[110, 0, 256]] + [[0, 0, 256]] * 119
        )
        with self.assertRaises(ValueError):
            self.arm()
        self.station.command(dict(op="discard"))
        self.assertEqual(r.counts, [0] * 4)
        self.arm()

    async def test_guided_gap(self):
        await self.guided_frame(0)
        self.arm()
        for i in range(1, 32):
            if i != 21:
                await self.guided_frame(i)
        self.assertFalse(self.station.rec.paths)
        self.assertGreater(self.station.rec.rejected, 0)

    async def test_guided_ignores_switch_before_and_during_motion(self):
        await self.guided_frame(0, True)
        self.station.command(dict(op="latch", enabled=True))
        self.arm()
        for i in range(1, 30):
            frame = batch(i, switch_at=195, xyz=[[0, 0, 256] for _ in range(10)])
            if i < 8:
                frame = batch(i, switch_at=0, xyz=frame["xyz"])
            if i == 8:
                frame.update(edges=1, edge=1)
            if i == 18:
                frame["xyz"][0][0] = 110
            await self.receive(frame)
        r = self.station.rec
        self.assertEqual(r.rejected, 0)
        clip = json.loads(r.paths[0].read_text())
        self.assertEqual(clip["sw3_levels"], [0] * 23 + [1] * 105)
        self.assertTrue(clip["sw3_override"])
        self.assertEqual(clip["source_sequence"], 172)

    async def test_practice_open_separate(self):
        await self.guided_frame(0, True)
        self.arm(True)
        for i in range(1, 30):
            await self.guided_frame(i, True)
        path = self.station.rec.paths[0]
        self.assertIn("practice", path.parts)
        self.assertEqual(json.loads(path.read_text())["sw3_levels"], [1] * 128)

    async def test_opening_countdown_exact_data_and_discard(self):
        s = self.station
        await self.guided_frame(0, True)
        s.command(dict(op="opening_start", style="quick"))
        for i in range(1, 221):
            await s.accept_batch(batch(i, switch_at=0), time.monotonic())
            if i == 60:
                self.assertEqual(s.openings.phase, "capturing")
                self.assertFalse(s.openings.xyz)
        self.assertFalse(s.rec.until)
        self.assertFalse(s.rec.paths)
        self.assertEqual(s.openings.phase, "saved")
        path = s.openings.last
        self.assertIn("openings", path.parts)
        doc = json.loads(path.read_text())
        self.assertNotIn("label", doc)
        self.assertEqual(doc["source_sequence"], 610)
        self.assertEqual(doc["xyz"], [[i, 0, 256] for i in range(610, 2210)])
        self.assertEqual(doc["sw3_levels"], [1] * 1600)
        s.command(dict(op="opening_inventory"))
        self.assertEqual(s.openings.counts, [0, 0, 1, 0, 0])
        with self.assertRaises(ValueError):
            s.command(dict(op="opening_discard", style="normal"))
        s.command(dict(op="opening_discard", style="quick"))
        self.assertFalse(path.exists())
        self.assertEqual(sum(s.openings.counts), 0)

    async def test_opening_gap_cancel_and_source_guard(self):
        s = self.station
        cmd = dict(op="opening_start", style="normal")
        with self.assertRaises(ValueError):
            s.command(cmd)
        await self.guided_frame(0)
        s.command(cmd)
        s.command(dict(op="halt"))
        self.assertFalse(s.rec.until)
        s.command(cmd)
        for i in range(1, 64):
            if i != 62:
                await s.accept_batch(batch(i), time.monotonic())
        self.assertFalse(s.rec.until)
        self.assertIn("gap", s.openings.reason)
        self.assertIsNone(s.openings.last)
        self.assertFalse(list(s.rec.root.rglob("*.json")))

    async def test_demo_separates_radio_and_host_decisions(self):
        s = self.station
        s.handling = Mock()
        event = dict(pred=2, name="Pry", origin="Host Extra Trees", attack=True)
        s.handling.feed.return_value = event
        radio = dict(type="alert", class_id=2, node_mac="C3", session=5, sequence=27)
        await self.receive(self.status, batch(0), radio)
        msgs = list(self.messages())
        self.assertIn(event, [m["handling"] for m in msgs if "handling" in m])
        self.assertEqual([m["radio"]["pred"] for m in msgs if "radio" in m], [2])
        self.assertFalse(any("alert" in m for m in msgs))
        self.port.write.assert_not_called()
        s.handling.reset_mock()
        self.start()
        await self.receive(batch(1))
        s.handling.feed.assert_not_called()
        s.handling.gate.interrupt.assert_called()

    async def test_phone_suppresses_alerts_until_disconnect_or_expiry(self):
        s = self.station
        s.handling = Mock()
        s.handling.feed.return_value = None
        present = dict(self.status, phone_ap=True, phone_present=True, desk_armed=False)
        alert = dict(type="alert", class_id=2, node_mac="C3", session=6, sequence=1)
        await self.receive(present, batch(0), alert)
        self.assertTrue(s.owner_present(time.monotonic()))
        self.assertTrue(
            any(m.get("state", {}).get("ownerPresent") for m in self.messages())
        )
        self.assertFalse(s.owner_present(s.last_status + 1.1))
        s.handling.feed.assert_not_called()
        with self.assertRaises(ValueError):
            s.command(dict(op="alarm"))
        s.command(dict(op="ack"))
        self.port.write.assert_called_once_with(b'{"cmd":"ack"}\n')
        await self.receive(
            dict(self.status, phone_ap=True, phone_present=False), batch(1)
        )
        self.assertFalse(s.owner_present(time.monotonic()))
        s.handling.feed.assert_called_once()
        s.command(dict(op="alarm"))
        self.port.write.assert_called_with(b'{"cmd":"alarm"}\n')

    async def test_panel_is_display_only_and_follows_engine(self):
        s = self.station
        s.handling = Mock()
        s.handling.feed.return_value = None
        await self.receive(dict(self.status, panel_v=1), batch(0))
        self.port.write.assert_called_once_with(b"OLED:P:-\n")
        s.tang = Mock()
        s.tang.next_check = float("inf")
        s.tang.state.return_value = {"verified": True}
        s.update_panel(time.monotonic())
        self.port.write.assert_called_with(b"OLED:F:-\n")
        s.tang.state.return_value = {"verified": False}
        s.update_panel(time.monotonic())
        self.port.write.assert_called_with(b"OLED:P:-\n")
        self.assertEqual(self.port.write.call_count, 3)

    def start(self):
        self.station.command(dict(op="start", session="physical", label=2, duration=30))

    async def test_real_format_force_preserves_raw_and_activates_bench(self):
        s = self.station
        with self.assertRaises(ValueError):
            self.start()
        await self.receive(self.status, batch(0))
        s.command(dict(op="latch", enabled=True))
        self.start()
        xyz = fixture(0, True)[0] + [[0, 0, 256]] * 2
        await self.receive(
            *(batch(i, xyz=xyz[(i - 1) * 10 : i * 10]) for i in range(1, 14))
        )
        self.assertEqual(len(s.rec.paths), 1)
        clip = json.loads(s.rec.paths[0].read_text())
        self.assertEqual(clip["source_sequence"], 10)
        self.assertEqual(clip["xyz"], xyz[:128])
        self.assertEqual(clip["sw3_levels"], [0] * 65 + [1] * 63)
        self.assertEqual(
            (clip["sw3_source"], clip["sw3"], clip["sw3_override"]),
            ("physical", 1, True),
        )
        s.status()
        messages = list(self.messages())
        self.assertFalse(messages[-1]["state"]["latch"])
        self.assertEqual(messages[-1]["state"]["sw3"], 1)
        self.assertTrue(messages[-1]["state"]["streaming"])
        self.assertEqual(sum(sum(m.get("activity", [])) for m in messages), 14)
        result = next(m["result"] for m in messages if "result" in m)
        self.assertEqual(result["pred"], 2)
        self.assertTrue(result["bench"])
        self.port.write.assert_not_called()

    async def test_serial_loss_and_status_reports(self):
        s = self.station
        await self.receive(self.status, batch(0))
        self.start()
        await self.receive(*(batch(i) for i in range(1, 12)))
        await self.receive(batch(13), batch(14))
        self.assertEqual(s.rec.rejected, 1)
        self.assertFalse(s.rec.paths)
        await self.receive(dict(self.status, queue_drops=1))
        self.assertEqual(s.rec.rejected, 2)
        await self.receive(*(batch(i, drops=1) for i in range(15, 28)))
        self.assertEqual(len(s.rec.paths), 1)
        clip = json.loads(s.rec.paths[0].read_text())
        self.assertEqual([row[0] for row in clip["xyz"]], list(range(150, 278)))
        s.last_batch -= 1
        await self.receive()
        s.status()
        state = list(self.messages())[-1]["state"]
        self.assertFalse(state["streaming"])
        self.assertIsNone(state["sw3"])
        self.assertEqual(state["rejected"], 3)

    async def test_desk_commands_and_serial_alert(self):
        s = self.station
        with self.assertRaises(ValueError):
            s.command(dict(op="alarm"))
        event = dict(type="alert", class_id=3, node_mac="C3", session=2, sequence=50)
        await self.receive(self.status, event, event, batch(0))
        self.assertEqual(
            [m["alert"]["pred"] for m in self.messages() if "alert" in m], [3]
        )
        self.start()
        for op in ("alarm", "ack"):
            s.command(dict(op=op))
            self.port.write.assert_called_with(wire(dict(cmd=op)))
        s.last_status = time.monotonic() - 3
        with self.assertRaises(ValueError):
            s.command(dict(op="ack"))
        self.assertEqual(self.port.write.call_count, 2)

    async def test_split_line_atomicity(self):
        s = self.station
        raw = wire(batch(0))
        for part in (raw[:13], raw[13:-1], b"", raw[-1:]):
            self.port.read.return_value = part
            await s.tick()
        self.assertEqual(len(s.stream.xyz), 10)
        self.assertEqual(sum("rows" in m for m in self.messages()), 1)

    async def test_recorded_edges_replay_without_inheriting_override(self):
        s = self.station
        levels = [0] * 63 + [1] * 65
        s.command(
            dict(
                op="source",
                name="file",
                xyz=fixture(0, True)[0],
                rate=200,
                sw3=1,
                sw3_levels=levels,
                sw3_override=True,
            )
        )
        for _ in range(16):
            s.next = 0
            await s.tick()
        self.assertEqual(
            [n for m in self.messages() for n in m.get("levels", [])], levels
        )
        self.assertFalse(s.sw3_override)
        self.port.write.assert_not_called()
