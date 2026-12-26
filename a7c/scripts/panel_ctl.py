"""Local QMP client for A7C. Times use the EVSEL 1 MHz virtual counter."""
import sys,os,socket,json,time,hashlib,struct
from pathlib import Path
from PIL import Image, ImageChops
os.chdir(Path(__file__).resolve().parents[1])
class Panel:
 def __init__(self,name):
    self.out=Path('out')/name
    self.sock=socket.socket(socket.AF_UNIX)
    self.sock.settimeout(15)
    self.sock.connect(str(self.out/'qmp.sock'))
    self.f=self.sock.makefile('rwb')
    self.reply()
    self.cmd('qmp_capabilities')
 def reply(self):
    while True:
        doc=json.loads(self.f.readline())
        if 'error' in doc: raise RuntimeError(doc)
        if 'event' not in doc:return doc.get('return',doc)
 def cmd(self,op,**args):
    self.f.write(json.dumps(dict(execute=op,arguments=args)).encode()+b'\n')
    self.f.flush()
    return self.reply()
 def hmp(self,line):
    return self.cmd('human-monitor-command',**{'command-line':line})
 def now(self):
    return int(self.hmp('xp /1wx 0xf3c300e0').strip().split()[-1],16)/1e6
 def wait(self,dt):
    due=self.now()+dt
    timeout=time.monotonic()+max(60,dt*22)
    while self.now()<due:
        if time.monotonic()>timeout: raise TimeoutError('guest clock')
        time.sleep(max(.05,min(1,(due-self.now())*.6)))
 def log(self,what):
    line=f'{self.now():.4f} {what}'
    print(line,flush=True)
    with (self.out/'steps.log').open('a') as f: print(line,file=f)
 def key(self,key):
    self.log('press '+key)
    for down in (True,False):
        self.cmd('input-send-event',events=[{'type':'key','data':{'down':down,'key':{'type':'qcode','data':key}}}])
 def grab(self,name=None,device='vph'):
    path=self.out/'cur.ppm'
    self.cmd('screendump',filename=str(path),device=device,head=0)
    im=Image.open(path).convert('RGB')
    if im.size!=(640,480):raise ValueError(im.size)
    if name:
        im.save(self.out/(name+'.png'))
        self.log(name+' '+hashlib.sha256(im.tobytes()).hexdigest()[:16])
    return im
 def bt(self):
    path=self.out/'boot.bin'
    self.cmd('pmemsave',val=0x3585000,size=0x20000,filename=str(path))
    data=path.read_bytes()
    magic,_,_,end,n,total=struct.unpack_from('<6I',data)
    if magic!=0x4e554357 or not 0<n<512:return []
    return [data[i+8:i+8+n].split(b'\0')[0].decode(errors='replace') for i in range(24,end,8+n) if data[i+8]]
 def run(self,items):
    for arg in items:
        if arg=='bt': print(self.bt()[-6:])
        elif arg.startswith('#'): self.grab(arg[1:])
        elif arg.startswith('+'): self.wait(float(arg[1:]))
        elif arg=='quit': self.log('QMP quit');print(self.cmd('quit'))
        elif arg=='time': print(self.now())
        elif arg.startswith('hmp='): print(self.hmp(arg[4:]))
        else:self.key(arg)
if __name__=='__main__': Panel(sys.argv[1]).run(sys.argv[2:])
