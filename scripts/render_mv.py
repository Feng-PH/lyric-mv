"""Render a UTF-8 shot list, mixed WAV and Chinese lyric cues to H.264."""
import argparse,bisect,json,subprocess as sp,sys
from pathlib import Path
from functools import lru_cache
import cv2,numpy as np
from PIL import Image,ImageFont,ImageDraw
from scipy.io import wavfile
sys.dont_write_bytecode=True
from _mvfiles import frame_number

def ease(x):
    x=min(1.,max(0.,x))
    return x*x*(3-2*x)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('plan',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--ffmpeg',default='ffmpeg')
    p.add_argument('--crf',type=int,default=17)
    a=p.parse_args()
    if a.output.exists() or a.output.suffix.lower()!='.mp4':p.error('Use a new .mp4 filename')
    cfg=json.loads(a.plan.read_text('utf-8-sig'))
    root=a.plan.parent
    w,h=cfg.get('size',[1920,1080])
    fps=cfg.get('fps',60)
    mix=root/cfg['mix']
    rate,pcm=wavfile.read(mix)
    end=len(pcm)/rate
    total=cfg.get('total_frames',frame_number(end,fps))
    if total<1 or abs(total-end*fps)>.51:p.error('Unexpected frame count for mix length')
    beats=np.load(root/cfg['envelopes'],allow_pickle=False) if 'envelopes' in cfg else np.zeros((total,4))
    if beats.shape!=(total,4):p.error('Regenerate envelopes from mix at the chosen frame rate')
    shots=cfg['shots']; cues=cfg.get('lyrics',[])
    boundaries=[frame_number(s['at'],fps) for s in shots]+[total]
    if not shots or shots[0]['at']!=0 or any(y<=x for x,y in zip(boundaries,boundaries[1:])):p.error('Shots must start at zero and increase within the mix')
    points=[frame/fps for frame in boundaries]
    for i,s in enumerate(shots):
        d=(shots[i+1]['at'] if i+1<len(shots) else end)-s['at']+1/rate
        if not 0<=s.get('blend',0)<=d or min(s.get('zoom',[1,1]))<1:p.error('Invalid blend or zoom')
        if 'after' in s and not (0<=s['change'][0]<s['change'][1]<=d-s.get('lag',0) and s.get('lag',0)>=0):p.error('Check relative change interval')
        if any(not (root/s[k]).is_file() for k in ('image','after') if k in s):p.error('Missing shot plate')
    for c in cues:
        if len(c['on'])!=len(c['text']) or sorted(c['on'])!=c['on'] or not 0<=c['on'][0]<=c['on'][-1]<c['off']<=end+.001:p.error('Check lyric times or number of characters')
    @lru_cache(4)
    def plate(file):
        with Image.open(root/file) as im:return np.asarray(im.convert('RGB')).copy()
    @lru_cache(48)
    def font(file,size):
        f=ImageFont.truetype(str(root/file),size)
        try:
            axes=f.get_variation_axes()
            f.set_variation_by_axes([max(x['minimum'],min(x['maximum'],710)) if x['name'].lower()==b'weight' else x['default'] for x in axes])
        except (ValueError,OSError,AttributeError):pass
        return f
    ink=None
    if any(s.get('draw',cfg.get('draw',False)) for s in shots):
        from inkpass import InkPass
        ink=InkPass(w,h)
    @lru_cache(32)
    def paper_tone(name):
        sample=plate(name)[::32,::32].mean(axis=(0,1))
        return 'cool' if sample.mean()<95 or sample[2]>sample[0]+12 else 'warm'
    def scene(i,t):
        s=shots[i]; dt=t-points[i]
        phase=ease(dt/(points[i+1]-points[i]))
        z0,z1=s.get('zoom',[1,1]); z=z0+(z1-z0)*phase
        fx,fy=s.get('focus',[.5,.5])
        def camera(name):
            pic=plate(name)
            if ink and s.get('draw',cfg.get('draw',False)):
                duration=points[i+1]-points[i]
                if i==len(shots)-1:duration=max(duration*.52,duration-cfg.get('fade',0))
                duration=max(1/fps,duration-1/fps)
                hold=min(duration*.32,.54*s.get('blend',0))
                finish=s.get('complete',cfg.get('complete',.982))
                if not .25<=finish<=1:raise ValueError('complete must be in [0.25,1]')
                q=max(0.,(dt-hold)/max(.0001,(duration-hold)*finish))
                if q<1.:
                    scheme=s.get('paper',cfg.get('paper','auto'))
                    if scheme=='auto':scheme=paper_tone(s['image'])
                    if scheme not in ('warm','cool'):raise ValueError('paper must be auto, warm or cool')
                    return ink.run(name,pic,z,(fx,fy),s.get('origin',[fx,fy]),q,scheme,i,s,plate(s["image"]))
            ph,pw=pic.shape[:2]; k=max(w/pw,h/ph)*z
            mat=np.array([[k,0,(w-pw*k)*fx],[0,k,(h-ph*k)*fy]],'f')
            return cv2.warpAffine(pic,mat,(w,h),borderMode=cv2.BORDER_REPLICATE)
        if 'after' not in s:return camera(s['image'])
        lo,hi=s['change']
        lag=s.get('lag',0)
        if dt<lo:return camera(s['image'])
        if dt>=hi+lag:return camera(s['after'])
        first,last=camera(s['image']),camera(s['after'])
        if not lag:
            v=ease((dt-lo)/(hi-lo))
            return cv2.addWeighted(first,1-v,last,v,0)
        x=np.linspace(0,1,w,dtype='f')
        x=np.clip((x-.35)/.3,0,1)
        v=np.clip((dt-lo-lag*x*x*(3-2*x))/(hi-lo),0,1)
        v=(v*v*(3-2*v))[None,:,None]
        return (first*(1-v)+last*v).astype('uint8')
    def label(frame,t):
        active=[c for c in cues if c['on'][0]<=t<c['off']]
        if not active:return frame
        im=Image.fromarray(frame)
        pen=ImageDraw.Draw(im,'RGBA')
        for c in active:
            base=c.get('px',76); gap=c.get('gap',.12)*base
            _,low,voice,hit=beats[round(t*fps)]
            sz=round(base*(1+c.get('pulse',0)*(.2*low+.55*voice+.25*hit)))
            if c.get('fixed'):sz=base
            face=font(c.get('font') or cfg['font'],sz)
            x,y=c.get('xy',[.5,.81])
            enter=c.get('enter',.13); leave=c.get('leave',.26)
            tail=ease((c['off']-t)/max(.0001,leave))
            for j,(ch,on) in enumerate(zip(c['text'],c['on'])):
                if t<on:continue
                attack=ease((t-on)/enter) if enter else 1
                alpha=round(255*attack*tail)
                dx=(j-(len(c['text'])-1)/2)*(base+gap+base*c.get('spread',0)*(1-tail))
                dy=sz*(.17*(1-attack)+c.get('drop',0)*(1-tail))
                if c.get('fixed'):
                    dx=(j-(len(c['text'])-1)/2)*(base+gap)
                    dy=0
                pen.text((round(w*x+dx),round(h*y+dy)),ch,font=face,anchor='mm',
                         fill=tuple(c.get('rgb',[255,245,222]))+(alpha,),
                         stroke_width=max(1,round(sz*.026)),stroke_fill=(10,17,30,round(alpha*.78)))
        return np.asarray(im)
    cmd=[a.ffmpeg,'-v','error','-n','-f','rawvideo','-pix_fmt','rgb24','-s',f'{w}x{h}','-framerate',str(fps),'-i','-','-i',str(mix),'-map','0:v:0','-map','1:a:0','-vf','scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p','-colorspace','bt709','-color_trc','bt709','-color_primaries','bt709','-c:v','libx264','-preset','fast','-crf',str(a.crf),'-c:a','aac','-b:a','224k','-movflags','+faststart',str(a.output)]
    with sp.Popen(cmd,stdin=sp.PIPE) as proc:
        for n in range(total):
            t=n/fps
            i=bisect.bisect_right(boundaries,n)-1
            frame=scene(i,t)
            blend=shots[i].get('blend',0)
            if i and t-points[i]<blend:
                k=ease((t-points[i])/blend)
                frame=cv2.addWeighted(scene(i-1,points[i]),1-k,frame,k,0)
            frame=label(frame,t)
            fade=cfg.get('fade',0)
            if fade and (total-n-1)/fps<fade:
                frame=cv2.convertScaleAbs(frame,alpha=ease((total-n-1)/(fps*fade)))
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        if proc.wait():raise SystemExit('Encoding failed')
    print(f'{total} frames at {fps} fps')
if __name__=='__main__':main()
