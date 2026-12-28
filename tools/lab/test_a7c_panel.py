# SPDX-License-Identifier: GPL-2.0-or-later
import unittest
from unittest.mock import Mock, patch

import numpy as np

from check_a7c_panel import panel_reference, wake_panel


class A7CPanelTests(unittest.TestCase):
    def test_geometry(self):
        source = np.arange(19200, dtype=np.uint8).reshape(120, 160)
        for h in (570, 684):
            expected = np.repeat(np.repeat(source, 4, axis=0), 4, axis=1)
            actual = panel_reference(source.tobytes(), 1024, h)
            # Cell centers survive both nearest-neighbour stages. Boundaries
            # differ from a naive direct 4x upscale.
            np.testing.assert_array_equal(actual[2::4, 2::4], source)
            self.assertFalse(np.array_equal(actual, expected))
        with self.assertRaises(ValueError):
            panel_reference(source.tobytes(), 1024, 685)

    def test_no_key_when_lit(self):
        for layers in (1, 2, 3):
            lab = Mock()
            lab.monitor.return_value = f"00000000f3440144: 0x0100023{layers}"
            self.assertFalse(wake_panel(lab))
            lab.cam.execute.assert_not_called()

    @patch("check_a7c_panel.time.sleep")
    def test_half_press(self, sleep):
        lab = Mock()
        lab.monitor.side_effect = ["0x03000230", "0x01000232", "0x01000233"]
        self.assertTrue(wake_panel(lab))
        events = [c.kwargs["events"][0]["data"] for c in lab.cam.execute.call_args_list]
        self.assertEqual([(e["key"]["data"], e["down"]) for e in events],
                         [("h", True), ("h", False)])

    @patch("check_a7c_panel.time.sleep", side_effect=KeyboardInterrupt)
    def test_release_on_interrupt(self, sleep):
        lab = Mock()
        lab.monitor.return_value = "0x03000230"
        with self.assertRaises(KeyboardInterrupt):
            wake_panel(lab)
        self.assertFalse(lab.cam.execute.call_args.kwargs["events"][0]["data"]["down"])


if __name__ == "__main__":
    unittest.main()
