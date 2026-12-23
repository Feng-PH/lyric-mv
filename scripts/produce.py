"""Codex supplies story.json. Build the illustration queue or render and audit a versioned MV."""
import argparse,os,sys,subprocess as sp,shutil
from fractions import Fraction
from pathlib import Path
from difflib import SequenceMatcher
import numpy as np
from PIL import Image, ImageFont
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _mvfiles import load_json as read, dump_json as write, fingerprint, frame_number

def require(b,msg):
    if not b:raise SystemExit(msg)


def check_image(path, aspect=None):
    require(path.is_file(), "Missing still image: " + str(path))
    try:
        with Image.open(path) as im:
            im.verify()
        # A complete decode catches truncated JPEGs and damaged compressed data.
        with Image.open(path) as im:
            require(getattr(im, "n_frames", 1) == 1, "Expected a still image: " + str(path))
            im.load()
            require(min(im.size) >= 2, "Invalid image dimensions: " + str(path))
            if "A" in im.getbands():
                require(im.getchannel("A").getextrema()[1] > 0, "Transparent image: " + str(path))
            if aspect is not None and abs(im.width / im.height / aspect - 1) > .06:
                print("Inspect crop:", path.name)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise SystemExit(f"Unreadable image: {path} ({exc})") from exc


def next_version(root):
    for n in range(1, 100000):
        path = root / f"v{n:03}"
        try:
            path.mkdir()
        except FileExistsError:
            continue
        return path
    raise SystemExit("No free version number")


def fontpath(font,root):
    if font:
        path=(root/font).resolve()
        if path.is_file():return str(path)
        raise SystemExit('Missing font '+str(path))
    windows = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts"
    for name in (windows/'NotoSerifSC-VF.ttf', windows/'msyh.ttc', windows/'simsun.ttc',
                 '/System/Library/Fonts/PingFang.ttc',
                 '/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc',
                 '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
                 '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'):
        if Path(name).is_file():return str(name)
    raise SystemExit('Set font in story.json')
def clean(s):return ''.join(c.lower() for c in s if c.isalnum())
def guess(c,letters):
    start,end=c['at'],c['off']
    target=c['text']
    nearby=[(ch,t) for ch,t,_ in letters if start-.15<=t<end]
    marks={0:start,len(target):end}
    for i,j,n in SequenceMatcher(None,target.lower(),''.join(x[0] for x in nearby),autojunk=False).get_matching_blocks():
        for k in range(n):
            t=nearby[j+k][1]
            if i+k and start<t<end-.06:marks[i+k]=t
    xs=sorted(marks)
    return np.interp(range(len(target)),xs,[marks[x] for x in xs]).round(4).tolist()
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('project',type=Path);p.add_argument('action',choices=['plan','finish'])
    p.add_argument('--ffmpeg');p.add_argument('--ffprobe')
    a=p.parse_args();root=a.project.resolve()
    src=read(root/'input.json'); story=read(root/'story.json')
    ff=a.ffmpeg or src.get('ffmpeg','ffmpeg')
    ff=shutil.which(ff) or (shutil.which('ffmpeg') if not a.ffmpeg else None)
    if a.action=='finish':
        require(ff, "Specify --ffmpeg or put FFmpeg on PATH")
        ff=str(Path(ff).resolve())
        if a.ffprobe:
            probe=shutil.which(a.ffprobe)
            require(probe, "ffprobe not found")
            a.ffprobe=str(Path(probe).resolve())
    song=(root/src['song']).resolve()
    require(song.is_file(), 'Missing project song: '+str(song))
    if src.get('song_sha256'):
        require(fingerprint(song)==src['song_sha256'], 'Source song has changed. Start a new project.')
    for i,ref in enumerate(src['refs']):
        check_image(root/ref)
        if src.get('refs_sha256'):
            require(fingerprint(root/ref)==src['refs_sha256'][i], 'Reference changed: '+str(ref))
    size=story.get('size',[1920,1080]);w,h=size
    fps=story.get('fps',60)
    start,end=story['start'],story['end']
    intro=story.get('intro',0);pre=story.get('pre',intro)
    dur=float(Fraction(str(end))-Fraction(str(start))+Fraction(str(intro)))
    require(0<=start<end<=src['duration']+.00001 and 0<=pre<=min(start,intro),'Check source interval, intro or pre')
    require(all(type(x) is int for x in (w,h,fps)) and w%2==h%2==0 and min(w,h)>0 and 1<=fps<=240,'Invalid dimensions or frame rate')
    style=story['style']; cast=story['cast']; shots=story['shots']
    require(shots and shots[0]['at']==0 and style.strip() and cast,'Missing opening, style or cast')
    boundaries=[frame_number(s['at'],fps) for s in shots]+[frame_number(dur,fps)]
    require(all(b>a for a,b in zip(boundaries,boundaries[1:])), 'Each shot must occupy at least one frame')
    queue=[]; visual=[]; allrefs=set()
    for i,s in enumerate(shots):
        length=(shots[i+1]['at'] if i+1<len(shots) else dur)-s['at']
        require(0<=s.get('blend',0)<=length+1e-9,'Shot length or blend at '+str(i+1))
        zoom=s.get('zoom',[1,1])
        require(len(zoom)==2 and min(zoom)>=1,'Use two zoom factors >= 1 at shot '+str(i+1))
        require(s['meaning'].strip() and s['frame'].strip(),'Describe the lyric connection and composition')
        refs=[]; identities=[]
        for role in s['roles']:
            data=cast[role]
            identities.append(role+' '+data['identity'])
            for j in data['refs']:
                require(1<=j<=len(src['refs']),'Reference number out of range')
                refs.append(src['refs'][j-1]);allrefs.add(j)
        base=f"Single cinematic frame, {w}:{h}. {style}. "+' / '.join(identities)
        if not identities:base+=' No people.'
        base+=' '+s['frame']+' No lettering, logos, borders, watermarks or panels.'
        plate='plates/%03d.png'%(i+1)
        if 'reuse' in s:
            require(1<=s['reuse']<=i and s.get('reason'),'Intentional reprise needs earlier shot number and reason')
            plate=visual[s['reuse']-1]['image']
        else:
            if s.get('match'):
                require(1<=s['match']<=i,'Match must point to an earlier shot')
                refs.insert(0,visual[s['match']-1]['image'])
            queue.append(dict(output=plate,refs=list(dict.fromkeys(refs)),prompt=base))
        v={k:s[k] for k in ('at','zoom','focus','blend','change','lag','draw','paper','origin','complete','subjects','exclude','accents','subject_end','objects_only') if k in s}
        v['image']=plate
        if 'alternate' in s:
            lo,hi=s['change'];lag=s.get('lag',0)
            require(0<=lo<hi<=length-lag and lag>=0,'Invalid matched transition')
            v['after']='plates/%03db.png'%(i+1)
            queue.append(dict(output=v['after'],refs=[plate],prompt='Keep the exact framing, architecture, perspective, palette and object positions. '+s['alternate']+' No text.'))
        visual.append(v)
    require(allrefs,'The story does not use any supplied character reference')
    letters=[]
    if (root/'matches.json').exists():
        letters=[(ch,t-start+intro,e-start+intro) for ch,t,e in read(root/'matches.json')['chars']]
    font=fontpath(story.get('font'),root)
    cues=[]
    for raw in story['lines']:
        c=raw.copy()
        if 'on' not in c:c['on']=guess(c,letters)
        times=c['on'];txt=c['text']
        require(txt and len(times)==len(txt) and 0<=times[0]<=times[-1]<c['off']<=dur+.0001 and times==sorted(times),'Check cue '+txt)
        if c.get('font'):c['font']=fontpath(c['font'],root)
        x,y=c.setdefault('xy',[.5,.81])
        c.setdefault('gap',.10);c.setdefault('pulse',.028)
        if c.get('fixed'):c.update(pulse=0,drop=0,spread=0)
        room=2*min((min(x,1-x)-.045)*w,(min(y,1-y)-.045)*h*len(txt))
        maxpx=int(room/(len(txt)*(1+c['gap']+abs(c.get('spread',0)))+c['pulse']))
        require(maxpx>=max(16,min(w,h)*.029),'Split long line or move it into safe area: '+txt)
        c['px']=min(c.get('px',round(min(w,h)*.073)),maxpx)
        require(c['px']>0,'Invalid type size')
        ImageFont.truetype(c.get('font',font),c['px'])
        cues.append(c)
    require(cues,'Missing lyric cues')
    sung=clean(''.join(c['text'] for c in sorted(cues,key=lambda c:c['on'][0]) if not c.get('title')))
    for key in ('first','last','lyrics'):
        if src.get(key) and clean(src[key]) not in sung:
            print('Check lyric coverage:',key)
    plan=dict(size=size,fps=fps,font=font,mix='mix.wav',envelopes='pulse.npy',shots=visual,lyrics=cues,fade=story.get('fade',min(.6,dur*.1)))
    plan['draw']=story.get('draw',True)
    plan['paper']=story.get('paper','auto')
    plan['complete']=story.get('complete',.982)
    plan['total_frames']=boundaries[-1]
    if a.action=='finish':
        for job in queue:
            check_image(root / job['output'], w/h)
    write(root/'jobs.json',queue);write(root/'plan.json',plan)
    print(len(queue),'illustrations,',len(cues),'cues,',round(dur,4),'seconds')
    if a.action=='plan':return
    b=next_version(root)
    print('Rendering in',b,flush=True)
    for nm, data in [('input.json',src),('story.json',story),('jobs.json',queue)]:
        write(b/nm, data)
    for shot in visual:
        for k in ('image','after'):
            if k in shot:
                f=shot[k];(b/f).parent.mkdir(exist_ok=True)
                if not (b/f).exists():shutil.copy2(root/f,b/f)
    write(b/'plan.json',plan)
    def run(script,*args):
        sp.run([sys.executable,'-B',str(Path(__file__).with_name(script+'.py').resolve()),*map(str,args),'--ffmpeg',ff],cwd=b,check=True)
    ambience=['--ambient',root/story['ambient'],'--ambient-gain',story.get('ambient_gain',-6)] if story.get('ambient') else []
    run('prepare_audio',song,'mix.wav','--start',start,'--end',end,'--intro',intro,'--pre',pre,'--outfade',story.get('outfade',min(.45,(end-start)*.1)),*ambience)
    run('envelopes','mix.wav','pulse.npy','--fps',fps,'--frames',boundaries[-1])
    run('render_mv','plan.json','MV.pending.mp4')
    last=(boundaries[-1]-1)/fps
    times=[0,last]+[(s['at']+t)/2 for s,t in zip(visual,[s['at'] for s in visual[1:]]+[dur])]+story.get('check',[])
    if plan['draw'] or any(v.get('draw') for v in visual):
        for v,nxt in zip(visual,[x['at'] for x in visual[1:]]+[dur]):
            if not v.get('draw',plan['draw']):continue
            length=nxt-v['at']
            times.extend([v['at']+min(.30*length,.84*v.get('blend',0)), v['at']+.90*length, nxt-1/fps])
    run('review_mv','MV.pending.mp4','review.jpg','--size',f'{w}x{h}','--fps',fps,'--duration',dur,'--mix','mix.wav',*(['--ffprobe',a.ffprobe] if a.ffprobe else []),'--times',*[min(last,max(0,x)) for x in times])
    check_image(b/'review.jpg')
    (b/'MV.pending.mp4').rename(b/'MV.mp4')
    print('Review',b/'review.jpg','and listen to',b/'MV.mp4')
if __name__=='__main__':main()
