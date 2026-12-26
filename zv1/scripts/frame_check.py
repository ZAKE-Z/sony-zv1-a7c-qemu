import sys,struct,zlib,hashlib,pathlib
def chunk(tag,data):
    return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
for f in sys.argv[1:]:
    name=pathlib.Path(f)
    magic,dimensions,limit,raw=name.read_bytes().split(b'\n',3)
    w,h=map(int,dimensions.split())
    assert magic==b'P6' and limit==b'255' and len(raw)==w*h*3
    pixels=[raw[i:i+3] for i in range(0,len(raw),3)]
    print(f,'nonblack',len(pixels)-pixels.count(bytes(3)),'colors',len(set(pixels)),hashlib.sha256(raw).hexdigest()[:16])
    data=b''.join(b'\x00'+raw[y*3*w:(y+1)*3*w] for y in range(h))
    name.with_suffix('.png').write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(data))+chunk(b'IEND',b''))
