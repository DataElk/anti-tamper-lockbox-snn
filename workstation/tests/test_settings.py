"""tests saved settings and port handling with mocks"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from serial import SerialException

from workstation.bridge.app import Station


class PreferencesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "user_settings.json"
        scan = patch("workstation.bridge.app.list_ports.comports")
        self.scan = scan.start()
        self.addCleanup(scan.stop)
        self.scan.return_value = [Mock(device="COM5"), Mock(device="COM7")]
        serial = patch("workstation.bridge.app.serial.Serial")
        self.open = serial.start()
        self.addCleanup(serial.stop)

    def start(self):
        station = Station(self.path)
        station.startup()
        self.addCleanup(station.close)
        return station

    def state(self, station):
        station.status()
        while not station.view.empty():
            latest = station.view.get_nowait()
        return latest["state"]

    def test_first_start_and_bad_config(self):
        for contents in (None, "{", "[]", '{"sensor_mounting":1,"s3_port":[]}'):
            if contents:
                self.path.write_text(contents)
            state = self.state(self.start())
            self.assertEqual(state["sensor_mounting"], "+Y Up (90°)")
            self.assertFalse(state["connected"])
            self.assertIsNone(state["s3_port"])
        self.open.assert_not_called()

    def test_restore_only_s3_and_mount(self):
        s = self.start()
        s.command(dict(op="source", name="serial", s3="COM5", c3="COM7"))
        s.command(dict(op="mount", sensor_mounting="+Y Up (270°)"))
        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")),
            dict(s3_port="COM5", sensor_mounting="+Y Up (270°)"),
        )
        self.assertEqual(self.state(s)["c3_port"], "COM7")
        s.command(dict(op="disconnect"))
        self.assertFalse(self.state(s)["connected"])
        self.assertEqual(self.state(s)["saved_s3_port"], "COM5")
        self.open.reset_mock()
        restarted = self.start()
        first = restarted.view.get_nowait()["state"]
        self.assertEqual(first["sensor_mounting"], "+Y Up (270°)")
        self.assertEqual(first["s3_port"], "COM5")
        self.assertIsNone(first["c3_port"])
        self.assertTrue(first["connected"])
        self.assertFalse(first["deskFresh"])
        self.open.assert_called_once_with("COM5", 230400, timeout=0, write_timeout=0.05)

    def test_active_ports_survive_delayed_scan(self):
        s = self.start()
        s.command(dict(op="source", name="serial", c3="COM7", s3="COM5"))
        self.state(s)
        self.scan.return_value = []
        s.command(dict(op="ports"))
        self.assertEqual(set(s.view.get_nowait()["available"]), {"COM7", "COM5"})
        s.command(dict(op="source", name="serial", c3="COM7", s3="COM5"))
        self.assertEqual(self.open.call_count, 2)
        self.assertEqual(self.state(s)["s3_port"], "COM5")

    def test_missing_and_busy_do_not_forget_preference(self):
        self.path.write_text(json.dumps(dict(s3_port="COM5", sensor_mounting="-Y Up")))
        self.scan.return_value = [Mock(device="COM7")]
        missing = self.state(self.start())
        self.open.assert_not_called()
        self.scan.return_value = [Mock(device="COM5")]
        self.open.side_effect = SerialException("busy")
        busy = self.state(self.start())
        for state in (missing, busy):
            self.assertEqual(state["source"], "mock")
            self.assertEqual(state["saved_s3_port"], "COM5")
            self.assertEqual(state["sensor_mounting"], "-Y Up")
            self.assertFalse(state["connected"])
            self.assertIsNone(state["s3_port"])

    def test_partial_open_rolls_back_and_capture_locks_changes(self):
        s = self.start()
        port = Mock()
        self.open.side_effect = [port, SerialException("busy")]
        with self.assertRaises(SerialException):
            s.command(dict(op="source", name="serial", c3="COM7", s3="COM5"))
        port.close.assert_called_once()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.state(s)["connected"])
        s.command(dict(op="mount", sensor_mounting="+Z Up"))
        self.assertEqual(self.state(self.start())["sensor_mounting"], "+Z Up")
        s.command(dict(op="start", session="test", label=0, duration=5))
        for command in (
            dict(op="mount", sensor_mounting="-Y Up"),
            dict(op="disconnect"),
        ):
            with self.assertRaises(ValueError):
                s.command(command)
        self.assertEqual(self.state(s)["sensor_mounting"], "+Z Up")
