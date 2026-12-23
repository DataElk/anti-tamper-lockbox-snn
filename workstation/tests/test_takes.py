import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from workstation.bridge.app import Station
from workstation.bridge.takes import Take
from workstation.tests.test_live import batch


class FilmTest(unittest.TestCase):
    def test_serial_packet_and_result(self):
        with tempfile.TemporaryDirectory() as folder:
            station = Station()
            station.source = "serial"
            station.take = Take(Path(folder))
            name = station.take.begin(123)
            station.sw3_override = True
            packets = [batch(i) for i in range(13)]
            for packet in packets:
                station.take.note("s3", packet)
                asyncio.run(station.accept_batch(packet, 1.0))
            station.take.finish(True)
            lines = list(map(json.loads, Path(name).read_text().splitlines()))
            self.assertEqual([r["value"] for r in lines[1:-1]], packets)
            self.assertEqual(lines[-1], {"complete": True, "lost": 0})
            messages = []
            while not station.view.empty():
                messages.append(station.view.get_nowait())
            chunks = [m for m in messages if "rows" in m]
            self.assertEqual(chunks[-1]["packet"]["seq"], 128)
            self.assertEqual(chunks[-1]["packet"]["first"], 120)
            self.assertEqual(chunks[-1]["levels"], [1, 1])
            self.assertEqual([row[:3] for m in chunks for row in m["rows"]],
                             [v for packet in packets for v in packet["xyz"]])
            self.assertTrue(any("result" in m for m in messages))

    def test_no_overwrite_and_interrupted_take(self):
        with tempfile.TemporaryDirectory() as folder:
            take = Take(Path(folder))
            first = Path(take.begin(1000))
            take.write([dict(at=0, kind="marker", value=1)])
            take.finish(False)
            second = Path(take.begin(1000))
            take.finish(True)
            self.assertNotEqual(first, second)
            self.assertFalse(json.loads(first.read_text().splitlines()[-1])["complete"])
            self.assertTrue(json.loads(second.read_text().splitlines()[-1])["complete"])

