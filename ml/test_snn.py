"""checks numpy scalar inputs dont overflow before widening"""

import unittest

from ml.snn import encode_deltas, lif_leak, lif_neuron_step

try:
    import numpy as np
except ImportError:
    np = None


@unittest.skipIf(np is None, "NumPy is optional")
class FixedWidthScalarTests(unittest.TestCase):
    def test_leak_widens_both_operands(self):
        self.assertEqual(lif_leak(np.int16(-32768), 4), -30720)
        self.assertEqual(lif_leak(32767, np.int16(4)), 30719)

    def test_synapse_sum_widens_before_saturation(self):
        self.assertEqual(lif_neuron_step(32767, np.int16(10000), 3), (28671, 32767, 1, 0))
        self.assertEqual(lif_neuron_step(-32768, np.int16(-10000), 4), (-30720, -32768, 0, -32768))

    def test_unsigned_delta_threshold(self):
        xyz = np.zeros((128, 3), dtype=np.int16)
        self.assertEqual(encode_deltas(xyz, np.uint16(1)), [0] * 128)
        xyz[0] = (-32768, 32767, 0)
        xyz[1] = (32767, -32768, 0)
        self.assertEqual(encode_deltas(xyz, np.uint16(65535))[:3], [0, 0x09, 0])
