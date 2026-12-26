"""Strict regression for the local ZV-1 dump and its Chinese Settings 1 default."""
import hashlib, re, struct, sys
from pathlib import Path
from menu_pixels import pixels

def require(ok, message):
    if not ok:
        raise SystemExit("FAIL: " + message)

def verify(n):
    serial=Path(f"serial-{n}.log").read_text(errors="replace")
    gpu=Path(f"gpu-{n}.log").read_bytes()
    table=Path(f"table-{n}.bin").read_bytes()
    boot=Path(f"bt_{n}.bin").read_bytes()
    require("CAP ready" in serial and not re.search(r"cap_rc=\d+",serial),"Capture ID service")
    require(len(table)==65536 and struct.unpack_from("<5I", table)==(1024,1023,1023,1023,0)
            and table[:0x4014]==table[0x8000:0xc014],"Capture ID table")
    ops=re.findall(r"CAP req \w+ \w+ \w+ (\w+)",serial.rsplit("CAP ready",1)[-1])
    require(ops.count("00001000")>=5 and ops.count("00001001")==ops.count("00001002")>0,"incomplete transactions")
    require(b"E  Vo 00000034" in boot and b"E  00F : SetContentTarget" in boot,"layout")
    require(b"p3d-draw" in gpu and b"ppf-transfer" in gpu,"GPU submissions")
    data=pixels(f"menu_{n}.ppm")
    require(data!=pixels(f"pre_menu_{n}.ppm"),"unchanged panel")
    require(hashlib.sha256(data).hexdigest()=="2872e77fd0780612cf9bdfa166e149f0803ac0c91e28b8a6c9c34255057dcb5d","unexpected menu pixels")
    print("PASS: Capture ID, application layout, GPU and Chinese Settings 1 pixels")
if __name__=="__main__":
    verify(int(sys.argv[1]))
