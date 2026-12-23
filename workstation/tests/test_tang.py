"""tests tang protocol and fallback without hardware"""

import unittest
from unittest.mock import patch
from workstation.bridge import tang
from workstation.bridge.signals import analyze, fixture


class TangInference(unittest.TestCase):
    def make(self, hybrid=True):
        device = tang.Tang(hybrid)
        port = tang.wire.FakeTang([0] * 160)
        with patch.object(tang, "find_device", return_value="COM99"), patch(
            "serial.Serial", return_value=port
        ):
            device.check()
        self.assertIs(device.port, port)
        self.assertFalse(device.state()["verified"])
        xyz = fixture(0, True)[0]
        _, trace = analyze(xyz, tang.PRIMARY, tang.WEIGHTS)
        device.preview(xyz, trace)
        self.assertTrue(device.state()["verified"])
        self.addCleanup(device.close)
        return device

    def test_readout_replays_two_passes_and_recovers_on_corruption(self):
        dev = self.make()
        xyz = fixture(6, True)[0]
        result = dev.classify(xyz)
        self.assertEqual(result["origin"], "SNN")
        self.assertEqual(len(result["passes"]), 2)
        with patch.object(
            dev, "exchange", side_effect=[tang.wire.pack_telem_req()]
        ):
            fallback = dev.classify(xyz)
        self.assertFalse(dev.state()["verified"])
        self.assertEqual(fallback["origin"], "Extra Trees")
        self.assertEqual(fallback["pred"], int(dev.fallback.scores(xyz).argmax()))
        self.assertEqual(fallback["counts"], [])
        self.assertIsNone(fallback["cycles"])

    def test_direct_abstention_and_mismatch(self):
        dev = self.make(False)
        xyz = [[0, 0, 256]] * 128
        result = dev.classify(xyz)
        self.assertIsNone(result["pred"])
        self.assertEqual(result["cycles"], 2945)
        self.assertFalse(result["attack"])
        dev.preview(xyz, dict(counts=[0] * 4, status=0))
        self.assertFalse(dev.state()["verified"])

    def test_slide_check_motion_context(self):
        from pathlib import Path
        import json

        paths = sorted(
            (Path(__file__).resolve().parents[1] / "captures/checks/slide-check").glob(
                "*.json"
            )
        )
        if not paths:
            self.skipTest("Local slide diagnostics absent")
        dev = self.make()
        for path in paths:
            clip = json.loads(path.read_text())
            self.assertEqual(clip["label"], 1)
            event = dev.classify(clip["xyz"])
            self.assertEqual(event["name"], "Slide")
            self.assertFalse(event["attack"])

    def test_motion_context_is_finite_at_rest(self):
        import numpy as np
        from workstation.bridge.slide import motion_context, decision

        self.assertTrue(np.isfinite(motion_context([[0, 0, 256]] * 128)).all())
        self.assertEqual(decision([0, 0.20, 0.65, 0.1, 0.05]), 2)
        self.assertEqual(decision([0, 0.20, 0.1, 0.65, 0.05]), 3)

    def test_pc_never_opens_serial(self):
        dev = tang.Tang(False, pc=True)
        with patch.object(tang, "find_device", side_effect=AssertionError):
            dev.check()
        self.assertFalse(dev.state()["verified"])
        self.assertEqual(dev.classify(fixture(0, True)[0])["origin"], "Extra Trees")

    def test_force_pc_and_restore(self):
        dev = self.make()
        dev.select_pc(True)
        self.assertTrue(dev.state()["pcOnly"])
        self.assertFalse(dev.state()["verified"])
        self.assertEqual(dev.classify(fixture(0, True)[0])["origin"], "Extra Trees")
        port = tang.wire.FakeTang([0] * 160)
        with patch.object(tang, "find_device", return_value="COM99"), patch(
            "serial.Serial", return_value=port
        ):
            dev.select_pc(False)
        xyz = fixture(0, True)[0]
        dev.preview(xyz, analyze(xyz, tang.PRIMARY, tang.WEIGHTS)[1])
        self.assertTrue(dev.state()["verified"])
        self.assertFalse(dev.state()["pcOnly"])
