"""Report actual Sony panel output. Coordinates are specific to the 640 x 480 OSD."""
from hashlib import sha256
from pathlib import Path
import sys

def pixels(path):
    magic, size, limit, data = Path(path).read_bytes().split(b"\n", 3)
    if (magic, size, limit, len(data)) != (b"P6", b"640 480", b"255", 640*480*3):
        raise ValueError(f"Unexpected panel format in {path}")
    return data

def highlight(data):
    # Full-width orange row, excluding the tab icons and footer.
    rows = []
    for y in range(120, 430):
        row = data[y*1920:(y+1)*1920]
        if sum(1 for r,g,b in zip(row[::3],row[1::3],row[2::3])
               if r > 100 and r > g*1.4 and g > b*1.6) > 350:
            rows.append(y)
    if len(rows) < 20:
        return None
    return 1 + (rows[len(rows)//2]-125)//51

def describe(path):
    data = pixels(path)
    print(path, sha256(data).hexdigest()[:16], 'row', highlight(data),
          'nonblack', sum(data[i:i+3]!=bytes(3) for i in range(0,len(data),3)))

if __name__ == '__main__':
    for path in sys.argv[1:]:
        describe(path)
