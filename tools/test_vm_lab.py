import base64
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from vm_lab import Lab, lab_camera


class LabTests(unittest.TestCase):
    def setUp(self):
        self.camera = Mock()
        self.camera.model = "zv1"
        self.camera.execute.side_effect = ["zv1.lab", ""]
        self.lab = Lab(self.camera)

    def test_a7c_target(self):
        self.camera.model = "a7c"
        with patch("vm_lab.Camera") as connect:
            with self.assertRaises(ValueError):
                lab_camera(Path("a7c-lab-7420"), "a7c", "7421")
            connect.assert_not_called()
        self.camera.execute.side_effect = ["zv1.lab"]
        with self.assertRaises(RuntimeError):
            Lab(self.camera)
        self.camera.execute.side_effect = ["a7c.lab", "nic0"]
        with self.assertRaises(RuntimeError):
            Lab(self.camera)
        self.camera.execute.side_effect = ["a7c.lab camera.isp.input", ""]
        self.assertTrue(Lab(self.camera).has_isp)
        self.camera.shell.assert_not_called()

    def test_requires_isolation(self):
        for replies in (["camera.isp.input"], ["zv1.lab", "nic0"]):
            self.camera.execute.side_effect = replies
            with self.assertRaises(RuntimeError):
                Lab(self.camera)
        self.camera.shell.assert_not_called()

    def test_command_validation(self):
        for args in ((), ("load",), ("input",), ("dump",), ("bt;id",), ("bt", "a\nb")):
            with self.assertRaises(ValueError):
                self.lab.command(*args)
        with self.assertRaisesRegex(RuntimeError, "CAMERA_ISP_INPUT"):
            self.lab.command("isp")
        self.camera.shell.assert_not_called()

    def test_negative_value_and_last_error(self):
        self.camera.shell.return_value = (
            "/ # echo LAB_EXIT=$?\nLAB1 seq=9 op=39 rc=1 wifi=0 bt=1 frame=2 ry=-3\n"
            "LAB_EXIT=0\n")
        state = self.lab.command("status")
        self.assertEqual((state["ry"], state["rc"], state["exit"]), (-3, 1, 0))
        self.camera.shell.return_value = "LAB1 seq=9 op=39 rc=1\nLAB_EXIT=0\n"
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            self.lab.command("status")

    def test_scan(self):
        self.camera.shell.return_value = (
            "AP id=3 Lab-Guest\nLAB1 seq=4 op=2 rc=0 wifi=1 bt=0 frame=0\nLAB_EXIT=0\n")
        self.assertEqual(self.lab.command("wifi", "scan")["ap_3"], "Lab-Guest")

    def test_frame_integrity(self):
        for size in (19199, 19201):
            with self.assertRaises(ValueError):
                self.lab.load(bytes(size))
        self.camera.shell.assert_not_called()
        data = bytes(range(256)) * 75
        prefix = hashlib.sha256(data).hexdigest() + "  /mnt/lab.out\n"
        self.camera.shell.return_value = prefix + base64.encodebytes(data).decode()
        self.assertEqual(self.lab.read_frame("dump"), data)
        self.camera.shell.return_value = prefix + base64.encodebytes(data[1:]).decode()
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            self.lab.read_frame("dump")


if __name__ == "__main__":
    unittest.main()
