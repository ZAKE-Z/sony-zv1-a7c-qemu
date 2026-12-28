import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

import isp
import filter_example


class TestInput(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"chart"
        self.meta = isp.generate(self.root)

    def test_hash(self):
        other = self.root.with_name("other")
        self.assertEqual(isp.generate(other), self.meta)
        for f in self.root.iterdir():
            self.assertEqual(f.read_bytes(), (other/f.name).read_bytes())
        self.assertEqual(self.meta["sha256"]["input.bin"],
                         "dd43dd38b63e07881681cfbe1235cb9fa03fc24bcb70fba8474a1b918feae6bd")
        self.assertEqual(len(self.meta["patches"]), 24)
        self.assertRaises(FileExistsError, isp.generate, self.root)

    def test_primary_and_borders(self):
        for color in [[0, 0, 0], [1, 1, 1], [1, 0, 0], [0, 1, 0], [0, 0, 1]]:
            x = np.full((480, 640, 3), np.array(color) * 65535, dtype="<u2")
            raw = isp.mosaic(x)
            r, g, b = np.array(color) * 4031 + 64
            np.testing.assert_array_equal(raw[:2, :2], [[r, g], [g, b]])
            np.testing.assert_array_equal(isp.demosaic(raw), x)

    def test_color(self):
        sample = np.array([[0, 0, 0], [1, 1, 1], [1, 0, 0]])
        expected = [[0, 0, 0], [100, 0, 0], [53.2408, 80.0925, 67.2032]]
        np.testing.assert_allclose(isp.lab(sample), expected, atol=.0002)
        x = np.arange(256, dtype=np.uint8)
        np.testing.assert_allclose(isp.encode(isp.linear(x)), x, atol=1e-10)

    def test_filter(self):
        for gain in (1, .9):
            out = self.root.with_name("demo"+str(gain))
            filter_example.render(self.root, out, gain)
            r = isp.compare(self.root, self.root/"linear.rgb16", out/"actual.rgb16")
            if gain == 1:
                self.assertEqual(r["changed_pixels"], 0)
                self.assertEqual(r["deltaE76_max"], 0)
            else:
                self.assertGreater(r["deltaE76_mean"], 0)
                self.assertEqual(r["rgb16_mae"][1:], [0, 0])
                self.assertEqual(r["patches"][6]["rgb16_bias"], [-6553, 0, 0])
                self.assertEqual(r["patches"][7]["deltaE76_mean"], 0)

    def test_corruption(self):
        p = self.root/"manifest.json"
        self.meta["raw"]["offset"] = 0
        p.write_text(json.dumps(self.meta))
        self.assertRaises(ValueError, isp.verify, self.root)
        self.meta["raw"]["offset"] = isp.HEADER
        p.write_text(json.dumps(self.meta))
        raw = self.root/"sensor.raw12"
        raw.write_bytes(raw.read_bytes()[:-1])
        self.assertRaises(ValueError, isp.verify, self.root)

    def test_cube(self):
        out = self.root.with_name("cube")
        isp.generate(out, cube=True)
        ref = out/"linear.rgb16"
        values = isp.cube_samples(isp.read_image(ref))
        self.assertEqual(len(np.unique(values, axis=0)), 4913)
        np.testing.assert_allclose(values[[0, 1, 17, 289, -1]],
                                   [[0, 0, 0], [.0625, 0, 0], [0, .0625, 0],
                                    [0, 0, .0625], [1, 1, 1]], atol=.00014)
        r = isp.compare(out, ref, ref)
        self.assertEqual(r["cube"]["deltaE76_max"], 0)
        stream = io.StringIO()
        isp.sample_csv(out, ref, ref, stream)
        self.assertEqual(len(stream.getvalue().splitlines()), 4914)
        self.assertRaises(ValueError, isp.sample_csv, self.root, ref, ref, stream)

    def test_input_validation(self):
        out = self.root.with_name("custom")
        self.assertEqual(isp.generate(out, self.root/"preview.png")["patches"], [])
        isp.verify(out)
        for mode, dims in [("RGBA", (640, 480)), ("RGB", (320, 240)), ("L", (640, 480))]:
            Image.new(mode, dims).save(out/"invalid.png")
            self.assertRaises(ValueError, isp.read_image, out/"invalid.png")
        (out/"bad.rgb16").write_bytes(b"abc")
        self.assertRaises(ValueError, isp.read_image, out/"bad.rgb16")


if __name__ == "__main__":
    unittest.main()
