"""Check a finished MV and save a time-labelled contact sheet."""
import argparse,json,shutil,subprocess as sp,sys
from fractions import Fraction
from pathlib import Path
import cv2,numpy as np
sys.dont_write_bytecode=True
from _mvfiles import frame_number

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('movie',type=Path)
    p.add_argument('sheet',type=Path)
    p.add_argument('--ffmpeg',default='ffmpeg')
    p.add_argument('--ffprobe')
    p.add_argument('--size',default='1920x1080')
    p.add_argument('--fps',type=int,default=60)
    p.add_argument('--duration',type=float)
    p.add_argument('--times',type=float,nargs='+')
    p.add_argument('--mix',help='Optional final reference mix, same start time')
    a=p.parse_args()
    if a.sheet.exists() or a.sheet.suffix.lower() not in ['.png','.jpg','.jpeg']:p.error('Supply a fresh contact sheet filename')
    ff=Path(shutil.which(a.ffmpeg) or a.ffmpeg)
    probe=a.ffprobe or ff.with_name('ffprobe'+ff.suffix)
    streams=json.loads(sp.check_output([str(probe),'-v','error','-show_streams','-of','json',str(a.movie)]))['streams']
    v,sound=[next(s for s in streams if s['codec_type']==k) for k in ('video','audio')]
    w,h=map(int,a.size.split('x'))
    fps=Fraction(v['avg_frame_rate'])
    dur=float(v['duration'])
    target=a.duration if a.duration is not None else dur
    n=frame_number(target,a.fps)
    errors=[]
    if (v['width'],v['height'])!=(w,h) or fps!=a.fps or Fraction(v['r_frame_rate'])!=a.fps: errors.append('format or frame rate')
    if abs(dur-target)>1/a.fps or abs(float(sound['duration'])-dur)>max(.035,1/a.fps):errors.append('duration')
    if abs(float(v.get('start_time',0))-float(sound.get('start_time',0)))>.035:errors.append('start times')
    times=a.times or np.linspace(0,(n-1)/a.fps,16)
    marks={round(x*a.fps) for x in times}
    if min(marks)<0 or max(marks)>=n:p.error('Review times must fall inside the film')
    cap=cv2.VideoCapture(str(a.movie))
    frames=[]; i=0
    while True:
        ok,frame=cap.read()
        if not ok:break
        if i in marks:
            thumb=cv2.resize(frame,(400,round(400*h/w)),interpolation=cv2.INTER_AREA)
            for width,color in [(3,(0,0,0)),(1,(245,255,255))]:
                cv2.putText(thumb,f'{i/a.fps:.3f}s  #{i}',(8,21),0,.53,color,width,cv2.LINE_AA)
            frames.append(thumb)
        i+=1
    cap.release()
    if i!=n or len(frames)!=len(marks):errors.append('decoded frame count or missing samples')
    if frames:
        cols=min(4,len(frames))
        while len(frames)%cols:frames.append(np.zeros_like(frames[0]))
        sheet=np.vstack([np.hstack(frames[j:j+cols]) for j in range(0,len(frames),cols)])
        ok, encoded = cv2.imencode(a.sheet.suffix,sheet)
        if not ok:
            raise SystemExit('Unable to encode review sheet')
        with a.sheet.open('xb') as out:
            out.write(encoded.tobytes())
    def audio(path):
        return np.frombuffer(sp.check_output([str(ff),'-v','error','-xerror','-i',str(path),'-map','0:a:0','-ar','48000','-ac','1','-f','f32le','-']),'<f4')
    signal=audio(a.movie)
    if len(signal)<(dur-.04)*48000 or np.max(np.abs(signal),initial=0)<1e-5:errors.append('short or silent audio')
    if a.mix:
        ref=audio(a.mix)
        L=min(len(signal),len(ref))
        if abs(len(ref)-len(signal))>2400:errors.append('reference duration')
        corrs=[]
        for start in range(0,L,48000):
            x,y=(arr[start:min(start+48000,L)] for arr in (ref,signal))
            if len(x)>4800 and np.std(x)>.0005:
                corrs.append(float(np.corrcoef(x,y)[0,1]) if np.std(y)>1e-6 else 0.)
        if not corrs or min(corrs)<.95:errors.append('mix alignment')
        print('Minimum 1s mix correlation',min(corrs,default=None))
    print(f"{v['width']}x{v['height']} {fps} fps | {i} frames | video {dur:.3f}s | audio {sound['duration']}s | {len(marks)} requested views")
    if errors:raise SystemExit(', '.join(errors))
if __name__=='__main__':main()
