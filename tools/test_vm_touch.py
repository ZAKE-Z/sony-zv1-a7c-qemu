import unittest
from unittest.mock import Mock, call, patch

from vm_touch import Camera
from vm_photo import Viewport


class TouchTests(unittest.TestCase):
    def setUp(self):
        self.cam = Camera.__new__(Camera)
        self.cam.shell = Mock()

    @patch("vm_touch.time.monotonic", return_value=0)
    def test_edges_and_slot(self, _):
        self.cam.report(639, 479, 1, 1)
        self.cam.shell.assert_called_once_with(
            "/usr/bin/sndcmd.elf 0x007b0026 d:0x01000000 d:16711935 d:1 d:8193")

    def test_validate_entire_trace_before_press(self):
        for trace in [[], [(0, 0), (640, 0)], [(1, 1, 2, 480)],
                      [(1, 2), (1, 2, 3, 4)], [(-1, 0)]]:
            with self.assertRaises(ValueError):
                self.cam.touch(trace)
        self.cam.shell.assert_not_called()

    @patch("vm_touch.time.sleep")
    def test_two_slots(self, _):
        self.cam.report = Mock()
        self.cam.touch([(100, 200, 300, 200), (50, 200, 350, 200)])
        self.assertEqual(self.cam.report.call_args_list, [
            call(100, 200, 0, 1), call(300, 200, 1, 1),
            call(50, 200, 0, 1), call(350, 200, 1, 1),
            call(350, 200, 1, 0), call(50, 200, 0, 0)])

    def test_cleanup_on_error(self):
        self.cam.report = Mock(side_effect=[None, TimeoutError(), EOFError(), None])
        with self.assertRaises(EOFError):
            self.cam.touch([(100, 200, 300, 200)])
        self.assertEqual(self.cam.report.call_args_list[-2:], [
            call(300, 200, 1, 0), call(100, 200, 0, 0)])

    def test_viewport_pinch_pan_and_fit(self):
        v = Viewport(640, 480)
        v.gesture([(220, 240, 420, 240), (120, 240, 520, 240)])
        self.assertEqual((v.scale, v.x, v.y), (2, -320, -240))
        v.gesture([(300, 200), (350, 240)])
        self.assertEqual((v.x, v.y), (-270, -200))
        v.gesture([(120, 240, 520, 240), (300, 240, 340, 240)])
        self.assertEqual((v.scale, v.x, v.y), (1, 0, 0))
