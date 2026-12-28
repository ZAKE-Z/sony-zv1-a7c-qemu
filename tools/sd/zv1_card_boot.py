"""Summarize storage and recording events in a stock ZV-1 G4 boot trace."""
import argparse
import json
from pathlib import Path
import re
import struct


def summarize(data):
    if len(data) < 24:
        raise ValueError("truncated boot trace header")
    magic, start, end, limit, width, count = struct.unpack_from("<6I", data)
    if (magic != 0x4e554357 or start != 24 or width != 64
            or end > min(limit, len(data)) or end != start + count * (8 + width)):
        raise ValueError("expected an unwrapped ZV-1 G4 boot trace")
    events = []
    for pos in range(start, end, width + 8):
        text = data[pos + 8:pos + 8 + width].split(b"\0", 1)[0].decode("ascii", "replace")
        match = re.match(r"^\d+:\s+\d+\s+([BEM])\s+(.+?)\s*$", text)
        if not match:
            continue
        phase, label = match.groups()
        if re.match(r"(?:(?:MediaMount|FsysMount) /dev/mmca$|EV CMP .* /dev/mmca$|"
                    r"Vn (?:010|0BC)_viewUnified|Tc (?:0E3|05E)$|M[aidt] (?:0DC|F00_F00|F00_010)_|"
                    r"00B : modelCamera (?:ActionSetInit|DEACTIVE)|"
                    r"00F : (?:modelStillRec InitLOOP|SetContentTarget)|EEStart$)", label):
            events.append(dict(ns=struct.unpack_from("<Q", data, pos)[0], phase=phase,
                               label=" ".join(label.split())))

    def seen(phase, label):
        return any(e["phase"] == phase and e["label"] == label for e in events)

    return dict(fsys_mount_end=seen("E", "FsysMount /dev/mmca"),
                auto_repair_view=seen("B", "Vn 010_viewUnified8.so"),
                repair_tree_request=seen("B", "Tc 05E"),
                recording_model_init=seen("E", "Mi F00_F00_libObj.so"),
                content_target_end=seen("E", "00F : SetContentTarget"),
                camera_deactivated=seen("M", "00B : modelCamera DEACTIVE"),
                events=events)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, help="G4 boot buffer captured from PA 0x03585000")
    print(json.dumps(summarize(parser.parse_args().trace.read_bytes()), indent=2))
