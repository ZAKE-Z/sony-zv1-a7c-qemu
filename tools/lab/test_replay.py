# SPDX-License-Identifier: GPL-2.0-or-later
import contextlib
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lab_replay as replay
from isp.isp import generate


class ReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source, self.out = root / "source", root / "out"
        self.csv = root / "shake.csv"

    def run_cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            replay.main([str(self.source), str(self.out), *args])
        report = json.loads((self.out / "verified.json").read_text())
        with (self.out / "frames.csv").open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(report["backend"], "host-c")
        self.assertEqual(report["frames"], len(rows))
        self.assertEqual(report["pixels"], 19200 * len(rows))
        self.assertEqual(report["mismatches"], 0)
        for row in rows:
            image = self.out / f"{row['mode']}-{int(row['frame']):04}.y8"
            self.assertEqual(row["sha256"], replay.sha(image.read_bytes()))
        return report, rows

    def test_chart_and_modes(self):
        generate(self.source)
        report, rows = self.run_cli()
        self.assertEqual(report["y8_sha256"],
                         "33eada6b0a276e6a4afa755b2822743bbcce23ad9ba35830d47ad52b2bfc70c6")
        self.assertEqual(len(rows), 24)
        self.assertEqual([(r["rx"], r["ry"]) for r in rows if r["frame"] == "2"],
                         [("6", "-5"), ("3", "-3"), ("0", "0")])
        self.assertEqual([r["focus"] for r in rows[:6]], ["1", "2", "2", "2", "3", "2"])
        self.assertEqual(rows[-1]["sha256"], report["y8_sha256"])
        self.assertRaises(FileExistsError, self.run_cli)

    def test_single_af_hold(self):
        self.source.write_bytes(bytes((0, 255)) * 9600)
        _, rows = self.run_cli("--af", "s", "--stab", "active")
        self.assertEqual(rows[-1]["target"], "100")
        self.assertEqual(rows[-1]["lens"], "200")
        self.assertEqual(rows[-1]["focus"], "2")
        self.assertEqual(rows[-1]["blur"], "1")

    def test_manual_extremes(self):
        self.source.write_bytes(bytes(range(256)) * 75)
        self.csv.write_text("dx,dy,target\n-32,32,0\n32,-32,1000\n-1,-3,874\n")
        _, rows = self.run_cli("--point", "159", "119", "--af", "mf",
                               "--lens", "1000", "--sequence", str(self.csv))
        self.assertEqual({r["lens"] for r in rows}, {"1000"})
        self.assertEqual([r["blur"] for r in rows], ["8", "0", "2"] * 3)
        self.assertEqual((rows[5]["rx"], rows[5]["ry"]), ("-1", "-2"))

    def test_preflight_before_vm(self):
        self.source.write_bytes(bytes(19200))
        for s in ("", "dx,dy,target\n", "y,x,z\n0,0,0", "dx,dy,target\n1,0,0\n-33,0,0",
                  "dx,dy,target\n0,0,1001", "dx,dy,target\n1,,0"):
            self.csv.write_text(s)
            with self.assertRaises(ValueError):
                self.run_cli("--dir", "unused", "--run", "12", "--sequence", str(self.csv))
            self.assertFalse(self.out.exists())
        self.source.write_bytes(bytes(19199))
        self.assertRaises(ValueError, self.run_cli)
        self.assertFalse(self.out.exists())

    def test_corrupt_isp(self):
        generate(self.source)
        (self.source / "linear.rgb16").write_bytes(bytes(1843200))
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.run_cli()
        self.assertFalse(self.out.exists())

    def test_incorrect_pixel_writes_no_success(self):
        self.source.write_bytes(bytes(19200))
        def faulty(*args):
            state, image = next(replay.reference(*args[1:]))
            yield state, image[:-1] + b"\x01"
        with patch.object(replay, "host_frames", faulty):
            with self.assertRaisesRegex(RuntimeError, "1 pixel mismatches"):
                self.run_cli()
        self.assertFalse((self.out / "verified.json").exists())
        self.assertTrue((self.out / "off-0001.y8").is_file())

    def test_state_mismatch(self):
        row = ({"frame": 1}, bytes(19200))
        other = ({"frame": 2}, bytes(19200))
        with self.assertRaisesRegex(RuntimeError, "state mismatch"):
            replay.compare(self.out.parent, [row], [other], "off", None)

    def test_guest_rejects_unmapped_and_interleaved_commands(self):
        lab = Mock()
        lab.monitor.return_value = ""
        args = (lab, True, bytes(19200), 0, (0, 0), 0, 0, replay.DEFAULT)
        with self.assertRaisesRegex(RuntimeError, "missing CAMERA_ISP_INPUT"):
            next(replay.guest_frames(*args))
        lab.command.assert_not_called()
        lab.monitor.return_value = "camera.isp.input"
        status = dict.fromkeys(replay.RADIO, 0) | {"seq": 4, "exit": 0, "rc": 0}
        for changed, error in [({"seq": 6}, "exclusivity"), ({"seq": 5, "bt": 1}, "radio")]:
            lab.command.side_effect = [status, status | changed]
            with self.assertRaisesRegex(RuntimeError, error):
                next(replay.guest_frames(*args))

    def test_guest_protocol_and_final_status(self):
        data = bytes(19200)
        args = (data, 1, (105, 38), 0, 2, [(6, -5, 0)])
        state, image = next(replay.reference(*args))
        lab = Mock()
        lab.monitor.return_value = "camera.isp.input"
        lab.read_frame.side_effect = [data, image]
        base = dict.fromkeys(replay.RADIO, 0) | {"ap": 2, "wifi": 1, "exit": 0, "rc": 0}
        lab.command.side_effect = [base | state | {"seq": i} for i in
                                   (0xffffffff, 0, 0, 1, 2, 3, 4, 5, 6, 6)]
        self.assertEqual(list(replay.guest_frames(lab, True, *args)), [(state, image)])
        self.assertEqual([call.args for call in lab.command.call_args_list], [
            ("status",), ("optics", "reset"), ("isp",), ("af", "c"),
            ("point", "105", "38"), ("lens", "0"), ("stab", "active"),
            ("target", "0"), ("step", "6", "-5"), ("status",),
        ])
        lab.load.assert_not_called()
        lab.read_frame.side_effect = [data, image]
        lab.load.return_value = {"exit": 0}
        lab.command.side_effect = [base | state | {"seq": i} for i in
                                   (0, 1, 2, 3, 4, 5, 6, 7, 8)]
        with self.assertRaisesRegex(RuntimeError, "state changed during readback"):
            list(replay.guest_frames(lab, False, *args))
        lab.load.assert_called_once_with(data)


if __name__ == "__main__":
    unittest.main()
