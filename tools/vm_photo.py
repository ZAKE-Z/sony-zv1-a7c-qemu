"""Offline 640x480 viewport for testing LCD gesture traces without a card reader."""
import argparse
from math import hypot


class Viewport:
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.fit = self.scale = min(640 / width, 480 / height)
        self.x = (640 - width * self.fit) / 2
        self.y = (480 - height * self.fit) / 2

    def gesture(self, samples):
        previous = None
        for p in samples:
            if len(p) not in (2, 4) or any(not 0 <= v < (640, 480)[i % 2]
                                           for i, v in enumerate(p)):
                raise ValueError("expected one or two LCD points")
            x, y = p[:2]
            span = None
            if len(p) == 4:
                span = hypot(x - p[2], y - p[3])
                x, y = (x + p[2]) / 2, (y + p[3]) / 2
                if span < 4:
                    previous = None
                    continue
            if previous and (span is None) == (previous[2] is None):
                px, py, old = previous
                scale = self.scale if span is None else self.scale * span / old
                scale = max(self.fit, min(16 * self.fit, scale))
                ratio = scale / self.scale
                self.x = self.limit(x + (self.x - px) * ratio, 640 - self.width * scale)
                self.y = self.limit(y + (self.y - py) * ratio, 480 - self.height * scale)
                self.scale = scale
            previous = x, y, span

    @staticmethod
    def limit(position, remaining):
        return remaining / 2 if remaining >= 0 else min(0, max(remaining, position))

    def render(self, image):
        from PIL import Image
        k = 1 / self.scale
        return image.transform((640, 480), Image.Transform.AFFINE,
                               (k, 0, -self.x * k, 0, k, -self.y * k),
                               Image.Resampling.BICUBIC)


if __name__ == "__main__":
    from PIL import Image, ImageOps
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo")
    parser.add_argument("output")
    parser.add_argument("gestures", nargs="+", help="x,y:x,y or x1,y1,x2,y2:x1,y1,x2,y2")
    args = parser.parse_args()
    with Image.open(args.photo) as source:
        photo = ImageOps.exif_transpose(source).convert("RGB")
    viewport = Viewport(*photo.size)
    for gesture in args.gestures:
        viewport.gesture([tuple(map(int, p.split(","))) for p in gesture.split(":")])
    viewport.render(photo).save(args.output)
