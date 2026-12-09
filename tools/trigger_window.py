#!/usr/bin/env python3
"""How the cameras answer a trigger, measured: the regimes and the long run.

  trigger_window.py gap [exposures]      two pulses a chosen gap apart, 8 200 to 10 320 us in 20 us
                                         steps: when does the second exposure start?
  trigger_window.py run SECONDS PERIOD [SLOW [FAST]]   a long stream; SLOW of every 64 pulses are 1 us longer,
                                         and with FAST the firmware switches between the two to hold the delay: delay from trigger to exposure over time,
                                         missed exposures, re-timing jumps, and suspect pairs

Cameras are taken from DURBIN_LEFT and DURBIN_RIGHT. A bench experiment that prints what it
saw; it grades nothing.
"""
import os
import bisect
import glob
import subprocess
import sys
import time

import serial

sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..'))
from durbin.cleanup import on_exit
from durbin.protocol import parse_line,edge_of,lost_messages
from durbin.timing import trigger_rises,exposures
cams=[os.environ['DURBIN_LEFT'],os.environ['DURBIN_RIGHT']]
def c(d,*a): subprocess.run(['v4l2-ctl','-d',d,*a],capture_output=True)
for d in cams:
    c(d,'--set-fmt-video=width=1280,height=720,pixelformat=MJPG','-p','120'); c(d,'-c','auto_exposure=1'); c(d,'-c','backlight_compensation=2')
sp=[subprocess.Popen(['v4l2-ctl','-d',d,'--stream-mmap','--stream-count=1000000'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for d in cams]
on_exit(sp,cams)
time.sleep(1)
l=serial.Serial(glob.glob('/dev/serial/by-id/usb-Espressif*')[0],115200,timeout=0.02); l.write(b'\n'); time.sleep(.2); l.reset_input_buffer()
def edges(cmd,wait):
    l.write(cmd); data=b''; end=time.monotonic()+wait
    while time.monotonic()<end: data+=l.read(8192)
    r=[x for x in map(parse_line,data.split(b'\n')) if x]
    return [e for e in map(edge_of,r) if e], r
edges(b'PULSE 1 20 33333 3200\n',1.2)
mode=sys.argv[1]
if mode=='gap':
    for exp in map(int,sys.argv[2].split(',')):
        for d in cams: c(d,'-c','sharpness=%d'%exp)
        edges(b'PULSE 2 5 33333 3200\n',0.6); out=[]
        lo,hi,step=(list(map(int,sys.argv[3:6]))+[8200,10320,20][len(sys.argv[3:6]):])
        for n,g in enumerate(range(lo,hi+1,step),3):
            ed,_=edges(b'PULSE %d 2 %d 3200\n'%(n,g),0.33); tr=trigger_rises(ed)
            res=[]
            for ch in 'LR':
                sh=exposures(ed,ch); second=[s.start_us-tr[1] for s in sh if s.start_us>tr[1]-2000 and s.start_us-tr[0]>3000] if len(tr)==2 else []
                res.append(str(second[0]) if second else '-')
            out.append((g,res[0],res[1]))
        print('exposure',exp,'| gap: second exposure delay after its trigger, L (R shown where different)')
        print(' '.join('%d:%s%s'%(g,a,'' if a==b else '/'+b) for g,a,b in out))
else:
    for d in cams: c(d,'-c','sharpness=%d'%int(os.environ.get('DURBIN_EXPOSURE','600')))
    secs=float(sys.argv[2]); period=int(sys.argv[3]); extra=' '.join(sys.argv[4:6])
    l.write(('STREAM 9 %d 3200 %s'%(period,extra)).strip().encode()+b'\n'); data=b''; t0=k=time.monotonic()
    while time.monotonic()-t0<secs:
        data+=l.read(16384); n=time.monotonic()
        if n-k>.25: l.write(b'KEEP 9\n'); k=n
    l.write(b'STOP 9\n'); time.sleep(.5); data+=l.read(1<<20)
    r=[x for x in map(parse_line,data.split(b'\n')) if x]; ed=[e for e in map(edge_of,r) if e]
    tr=trigger_rises(ed); print('period',period,'triggers',len(tr),'lost messages',lost_messages(r[5:]))
    gaps=[b-a for a,b in zip(tr,tr[1:])]; print('trigger interval min',min(gaps),'max',max(gaps))
    locks=[x.fields for x in r if x.kind=='EVENT' and x.fields[:1]==('lock',)]; print('lock switches',len(locks),locks[:8])
    for ch in 'LR':
        sh=exposures(ed,ch); starts=[s.start_us for s in sh]; dl=[]; miss=0
        for t in tr:
            i=bisect.bisect_left(starts,t)
            if i<len(starts) and starts[i]-t<period: dl.append(starts[i]-t)
            else: miss+=1; dl.append(None)
        v=[x for x in dl if x is not None]
        N=24; print(ch,'exposures',len(sh),'triggers without one',miss,'delay every %d s:'%(secs/N),' '.join(str(dl[int(i*len(dl)/N)]) for i in range(N)),'min',min(v),'max',max(v))
        jumps=[(round((tr[i]-tr[0])/1e6,1),dl[i-1],dl[i]) for i in range(1,len(dl)) if dl[i] is None or dl[i-1] is None or abs(dl[i]-dl[i-1])>50]
        print(ch,'discontinuities (s, delay before, after):',jumps[:12])
        w=[x.width_us for x in sh]; print(ch,'width min',min(w),'max',max(w))
    L=exposures(ed,'L'); R=exposures(ed,'R')
    if len(L)==len(R):
        bad=[i for i,(a,b) in enumerate(zip(L,R)) if abs(b.start_us-a.start_us)>5 or abs(a.width_us-b.width_us)>5 or a.width_us<590]
        print('pairs with skew over 5 us or a short exposure:',len(bad),'of',len(L))
        for i in bad[:1]:
            for j in range(i-3,i+5):
                t=max(x for x in tr if x<=L[j].start_us+10)
                print('  pair',j,'L delay',L[j].start_us-t,'width',L[j].width_us,'| R delay',R[j].start_us-max(x for x in tr if x<=R[j].start_us+10),'width',R[j].width_us,'| R-L',R[j].start_us-L[j].start_us,'| L period',L[j].start_us-L[j-1].start_us)
    if len(L)==len(R): d=[b.start_us-a.start_us for a,b in zip(L,R)]; print('R-L min',min(d),'max',max(d))
for s in sp: s.terminate()
for d in cams: c(d,'-c','backlight_compensation=0')
