"""Test the ILCE-7C VPH output via the actual emulated camera controls."""
from panel_ctl import Panel
from pathlib import Path
from PIL import Image,ImageChops
import sys,time,hashlib,os
def row(im):
    # The Sony focus bar extends across almost the entire screen.
    r,g,b=im.crop((22,125,618,430)).split()
    mask=ImageChops.subtract(r,g).point(lambda x:255 if x>65 else 0)
    for n in range(6):
        if mask.crop((0,n*51+8,596,n*51+38)).histogram()[255]>12500:return n+1
    return None
def signature(im):
    return hashlib.sha256(im.tobytes()).hexdigest()[:16]
def screen(im):
    if signature(im)=='2a78ecc09c6a278e':return 'camera-error'
    if not im.getbbox():return 'blank'
    bright=sum(im.crop((20,124,620,430)).convert('L').histogram()[125:])
    if row(im) and bright>1200 and sum(im.crop((25,3,535,60)).convert('L').histogram()[125:])>750:
        return 'menu'
    return 'panel'
def capture(p,name,im=None):
    im=im if im is not None else p.grab()
    im.save(p.out/(name+'.png'))
    p.log(f'{name} {signature(im)} {screen(im)} row={row(im)}')
    return im
def wait_ready(p):
    cutoff=time.monotonic()+540
    while time.monotonic()<cutoff:
        msgs=p.bt()
        if any("Entering Exception Monitor" in s for s in msgs):raise RuntimeError('kernel exception')
        if any('E  00F : SetContentTarget' in s for s in msgs):return
        time.sleep(.55)
    raise RuntimeError('content initialization timeout')
def open_ui(p,mode):
    wait_ready(p)
    p.log('content ready')
    p.wait(2.25)
    capture(p,'shoot')
    if mode=='play':
        p.key('p')
        p.wait(2)
        capture(p,'play')
    p.key('m')
    deadline=p.now()+10
    last=None
    n=0
    while p.now()<deadline:
        im=p.grab()
        kind=screen(im)
        if kind=='camera-error':
            capture(p,'failure',im)
            raise RuntimeError('camera error')
        if kind=='menu' and im==last:
            if any('E  Vo 00000034' in s for s in p.bt()):
                return capture(p,'menu',im)
        if im!=last:
            capture(p,f'open-{n:02}',im)
            n+=1
        last=im
        time.sleep(.35)
    p.bt()
    raise RuntimeError('menu did not settle')
def trial(p,mode):
    menu=open_ui(p,mode)
    p.key('down')
    p.wait(.65)
    down=capture(p,'down')
    p.key('up')
    p.wait(.65)
    up=capture(p,'up')
    p.log(f'down moved={row(menu)!=row(down)}, up restored={up==menu}')
    p.key('right')
    p.wait(1)
    capture(p,'right')
    p.key('left')
    p.wait(1)
    capture(p,'left')
    p.bt()
if __name__=='__main__':trial(Panel(sys.argv[1]),sys.argv[2])
