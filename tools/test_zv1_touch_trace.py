import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from vm_touch import report_words
from zv1_touch_trace import (DIGESTS, LIB, VIEW, CheckedSocket, Probe, TraceCamera,
                             calibrated_xy, calibration, check, guest_images, summarize,
                             validate_points, verify)


def config():
    data = bytearray(0x88)
    data[0x30:0x33] = b"\x01\x01\x01"
    struct.pack_into("<ii", data, 0x58, 640, 480)
    struct.pack_into("<iiii", data, 0x78, 255, 255, 642, 481)
    return calibration(data)


def sample(state, prev):
    down = int(state != 0)
    aux = 0x01000000 | (down << 13)
    words = [0x01000000, 0x000a0085, down, aux]
    payload = [0x06000001, 0x001900f9, state, aux]
    event = [0x11013001, 0x001900f9, state, prev, aux, 0]
    hits = {
        "tp_main": words.copy(), "calibration": config(),
        "tp_send": {"queue": 0x007a0020, "size": 16, "words": payload.copy()},
        "input_recv": payload.copy(),
        "input_send": {"queue": 0x007a804c, "size": 24, "words": payload + [413, 0]},
        "callback_tp": event, "create_event": 0x11013008,
        "copy_event": {"size": 24, "words": event.copy()},
        "mouse_move": [0, 25, 249] if down else [0, 32767, 32767],
    }
    if state in (0, 1):
        hits["mouse_press" if down else "mouse_release"] = [0, 0]
    return {"requested": [26, 249], "words": words, "hits": hits, "missing": []}


class TouchTraceTests(unittest.TestCase):
    def test_coordinates_and_direction(self):
        with patch("vm_touch.time.monotonic", return_value=0.256):
            self.assertEqual(list(report_words(26, 249, 0, 1)), sample(1, 0)["words"])
        conf = config()
        self.assertEqual(calibrated_xy(0x000a0085, conf), [25, 249])
        self.assertEqual(calibrated_xy(0x00ff00ff, conf), [639, 479])
        conf["direction"] = [0, 0]
        self.assertEqual(calibrated_xy(0x000a0085, conf), [615, 231])
        self.assertEqual(calibrated_xy(0, conf), [639, 479])
        conf.update(direction=[1, 1], offset=[2, 3], origin=[11, 134])
        self.assertEqual(calibrated_xy(0x000a0085, conf), [0, 1])

    def test_validate_before_sending(self):
        for points in ([], [(640, 0)], [(0, -1)], [(1, 2, 3, 4)], [(0, 0), (1, 0)]):
            with self.subTest(points=points), self.assertRaises(ValueError):
                validate_points(points)
        validate_points([(0, 0), (26, 249), (639, 479)])

    def test_mapping_and_version(self):
        hashes = "\n".join(f"{digest}  /usr/lib/{name}" for name, digest in DIGESTS.items())
        maps = ("05dbc000-0711c000 r-xp 00000000 fc:0f 54674 /usr/lib/libObj.so\n"
                "13000000-13ade000 r-xp 00000000 fc:0f 26403 /usr/lib/viewUnified2.so\n")
        cam = Mock()
        cam.shell.side_effect = ["/ # busybox pidof im.elf\n153\n", hashes, maps]
        self.assertEqual(guest_images(cam), {LIB: 0x05dbc000, VIEW: 0x13000000})
        for pid, sums, regions in (("153 154", hashes, maps), ("153", hashes[2:], maps),
                                   ("153", hashes, maps * 2), ("153", hashes, ""),
                                   ("153", hashes, maps.replace("0711c000", "05dbd000"))):
            cam.shell.side_effect = [pid, sums, regions]
            with self.assertRaises(RuntimeError):
                guest_images(cam)

    def test_full_sequence(self):
        previous = None
        for state, prev in [(1, 0x7fffffff), (0x80000001, 1), (0, 0x80000001)]:
            s = sample(state, prev)
            self.assertEqual(check(s["words"], s["hits"], previous), [])
            previous = s["hits"]["callback_tp"]

    def test_missing_stages(self):
        for key in ("tp_main", "calibration", "tp_send", "input_recv", "input_send",
                    "callback_tp", "create_event", "copy_event", "mouse_move", "mouse_press"):
            s = sample(1, 0)
            del s["hits"][key]
            with self.subTest(key=key):
                self.assertTrue(check(s["words"], s["hits"]))

    def test_mixed_or_bad_events(self):
        s = sample(1, 0)
        h = s["hits"]
        h["input_send"]["words"].pop()
        h["callback_tp"][4] ^= 1
        h["callback_tp"][5] = 1
        self.assertEqual(check(s["words"], h), ["input_send", "callback_tp", "event"])
        s = sample(0, 0)
        h = s["hits"]
        h["mouse_move"] = [0, 25, 249]
        h["callback_tp"][5] = 1
        self.assertEqual(check(s["words"], h, sample(1, 0)["hits"]["callback_tp"]),
                         ["previous_state", "repeat", "event", "mouse_clear"])

    def test_separate_widget_and_shooting_evidence(self):
        samples = [sample(1, 0), sample(0, 1)]
        press, release = (s["hits"] for s in samples)
        press.update(capture=[123, 0, 1], button_push=[123, 1], shoot_branch=7,
                     panel_detect=1, branch_7=0, init_done=0, init_false=0,
                     shoot_allowed=0, shoot_return=0)
        release.update(capture=[123, 0, 0], button_push=[123, 0])
        self.assertTrue(all(summarize(samples).values()))
        release["button_push"][0] = 124
        del press["init_false"]
        self.assertEqual(summarize(samples), {"dispatch_ok": True, "button_capture_pair": False,
                                              "observed_shoot_init_block": False})

    def test_offline_rechecks_pixels_and_reports(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test-trace.json"
            im = Image.new("RGB", (640, 480))
            samples = [sample(1, 0), sample(0, 1)]
            frames = {}
            for stage in ("before", "pressed", "after"):
                frames[stage] = hashlib.sha256(im.tobytes()).hexdigest()[:16]
                im.save(path.with_name(f"test-{stage}.png"))
            trace = dict(images=DIGESTS, samples=samples, frames=frames, frames_identical=True,
                         **summarize(samples))
            path.write_text(json.dumps(trace))
            self.assertTrue(verify(path)["frames_identical"])
            samples[-1]["words"][3] ^= 0x10000
            path.write_text(json.dumps(trace))
            with self.assertRaisesRegex(ValueError, "sample 1"):
                verify(path)
            samples[-1]["words"][3] ^= 0x10000
            path.write_text(json.dumps(trace))
            im.putpixel((5, 5), (0, 0, 1))
            im.save(path.with_name("test-pressed.png"))
            with self.assertRaisesRegex(ValueError, "frame hashes"):
                verify(path)

    def test_probe_cleanup_on_partial_install(self):
        sock = Mock()
        probe = Probe(sock, {LIB: 0x100000})
        probe.handshake = Mock()
        probe.cmd = Mock(side_effect=["T05", "OK", "E01", "OK", "OK"])
        send = Mock()
        with self.assertRaisesRegex(RuntimeError, "cannot set Z1"):
            probe.collect(send)
        cmds = [c.args[0] for c in probe.cmd.call_args_list]
        self.assertEqual(cmds[-2:], [cmds[1].lower(), "D"])
        send.assert_not_called()
        sock.close.assert_called_once()

    def test_eof_and_short_reads(self):
        sock = Mock()
        sock.recv.return_value = b""
        with self.assertRaises(EOFError):
            CheckedSocket(sock).recv(1)
        probe = Probe(sock, {})
        probe.cmd = Mock(return_value="")
        with self.assertRaisesRegex(RuntimeError, "short"):
            probe.read_mem(0, 24)

    @patch("zv1_touch_trace.time.sleep")
    def test_release_only_for_pending_contact(self, _):
        for fail_at, expected in (("before_press", []), ("before_release", [1, 0]),
                                  ("after_release", [1, 0])):
            cam = TraceCamera.__new__(TraceCamera)
            cam.samples, cam.frames, cam.bases = [], {}, {}
            cam.name, cam.prefix, cam.contact_active = "test", "", False
            cam.connect, cam.frame, cam.send_report = Mock(), Mock(), Mock()

            def collect(send):
                if (not cam.samples and fail_at == "before_press") or (
                        cam.samples and fail_at == "before_release"):
                    raise RuntimeError("probe")
                send()
                if cam.samples:
                    raise RuntimeError("probe")
                return {}

            with patch("zv1_touch_trace.Probe") as probe, self.assertRaisesRegex(RuntimeError, "probe"):
                probe.return_value.collect.side_effect = collect
                cam.touch([(26, 249)])
            self.assertEqual([c.args[0][2] for c in cam.send_report.call_args_list], expected)


if __name__ == "__main__":
    unittest.main()
