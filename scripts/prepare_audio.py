"""Line up an original-speed excerpt, optional ambience and an instrumental lead-in."""
import argparse, subprocess
from pathlib import Path
import numpy as np
from scipy.io import wavfile

SR=48000
def decode(ff,path,channels,start,length):
    args=[ff,'-loglevel','error','-nostdin','-protocol_whitelist','file,pipe','-i',str(path),'-ss',str(start),'-t',str(length),'-map','0:a:0','-ar',str(SR),'-ac',str(channels),'-f','f32le','-']
    return np.frombuffer(subprocess.check_output(args),'<f4').reshape(-1,channels)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--ffmpeg',default='ffmpeg')
    p.add_argument('--start',type=float,required=True,help='source anchor in seconds')
    p.add_argument('--end',type=float,required=True)
    p.add_argument('--intro',type=float,default=0,help='timeline position of source anchor')
    p.add_argument('--pre',type=float,default=0,help='audible source lead before the anchor')
    p.add_argument('--ambient',type=Path)
    p.add_argument('--ambient-gain',type=float,default=-6)
    p.add_argument('--gain',type=float,default=-1.4)
    p.add_argument('--outfade',type=float,default=.6)
    p.add_argument('--channels',type=int,choices=[1,2],default=2)
    a=p.parse_args()
    if a.output.exists() or a.output.suffix.lower()!='.wav':p.error('Choose a fresh .wav output')
    if not (0<=a.pre<=min(a.start,a.intro) and a.end>a.start and 0<=a.outfade<=a.end-a.start):p.error('Invalid time range')
    n=round(SR*(a.end-a.start+a.intro))
    offset=round((a.intro-a.pre)*SR)
    song=decode(a.ffmpeg,a.source,a.channels,a.start-a.pre,a.end-a.start+a.pre)
    if len(song)<n-offset-2: p.error('The requested end extends beyond the source')
    mix=np.zeros((n,a.channels))
    take=min(len(song),n-offset)
    mix[offset:offset+take]=song[:take]
    k=min(take,round((a.pre or .012)*SR))
    mix[offset:offset+k]*=np.sin(np.linspace(0,np.pi/2,k))[:,None]**2
    if a.ambient:
        bed=decode(a.ffmpeg,a.ambient,a.channels,0,n/SR)
        b=min(len(bed),n)
        fade=min(b,round(.48*SR))
        env=np.ones(b)
        env[b-fade:]=np.cos(np.linspace(0,np.pi/2,fade))**2
        mix[:b]+=bed[:b]*env[:,None]*10**(a.ambient_gain/20)
    k=round(a.outfade*SR)
    if k: mix[-k:]*=np.cos(np.linspace(0,np.pi/2,k))[:,None]**2
    mix*=10**(a.gain/20)
    peak=np.max(np.abs(mix))
    if peak>.995:mix*=.995/peak
    wavfile.write(a.output,SR,mix.astype('f'))
    print(f'{n/SR:.6f} s | {n} samples/channel | source {a.start}s = output {a.intro}s | peak {np.max(np.abs(mix)):.4f}')
if __name__=='__main__':main()
