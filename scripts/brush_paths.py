"""Generate time coordinates for a contour-following reveal. No RGB pixels are painted here."""
import cv2,numpy as np

def edge_snap(rgb,selection):
    h,w=rgb.shape[:2]
    sel=cv2.resize(selection.astype('uint8'),(w,h),interpolation=cv2.INTER_NEAREST)
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY).astype('f')/255.
    a=sel.astype('f')
    def avg(t):return cv2.boxFilter(t,-1,(17,17))
    mu=avg(gray); var=avg(gray**2)-mu**2
    for _ in range(2):
        ya=avg(a)
        slope=(avg(a*gray)-mu*ya)/(var+.00062)
        a=avg(slope)*gray+avg(ya-mu*slope)
    return (a>.495).astype('uint8')

def cdf(scores):
    # Equalize time by actual occupied screen area, not by the bounding box.
    bins=np.clip((scores*11000).astype(np.int32),0,65535)
    count=np.bincount(bins.ravel())
    return ((count.cumsum()-.5*count)[bins]/max(1,bins.size)).astype('f')

def make_map(rgb,selection,focus,secondary=(),split=None,special=None):
    h0,w0=rgb.shape[:2]
    h,w=round(h0*min(1,1440/max(w0,h0))),round(w0*min(1,1440/max(w0,h0)))
    src=cv2.resize(rgb,(w,h),interpolation=cv2.INTER_AREA)
    fg=edge_snap(src,selection)
    # Canny centerlines and their successive contour-parallel insets.
    lum=cv2.cvtColor(src,cv2.COLOR_RGB2GRAY)
    softened=cv2.GaussianBlur(lum,(0,0),1.32)
    edges=cv2.Canny(softened,30,68,L2gradient=True)
    boundary=cv2.morphologyEx(fg,cv2.MORPH_GRADIENT,np.ones((3,3),np.uint8))
    edges[boundary!=0]=255
    if not edges.any():edges[:,w//2]=255
    dist=cv2.distanceTransform(255-edges,cv2.DIST_L2,5)
    # Each path carries a start point, a direction, arc length and a pressure profile.
    trace=np.full((h,w),255,'uint8')
    code=np.zeros((h,w),'f')
    rank=np.zeros((h,w),'f')
    count=0
    for layer,level in enumerate(np.arange(.25,min(dist.max(),8.2),3.05)):
        contours,_=cv2.findContours(np.uint8(dist>level),cv2.RETR_LIST,cv2.CHAIN_APPROX_NONE)
        paths=[c[:,0] for c in contours if len(c)>5]
        if not paths:continue
        lengths=np.array([len(c) for c in paths])
        xy=np.concatenate(paths)
        x=xy[:,0];y=xy[:,1]
        curve_id=np.repeat(np.arange(len(paths)),lengths)
        along=np.arange(len(x))-np.repeat(lengths.cumsum()-lengths,lengths)
        # Split long turns into deposits about 90–170px long, with the tip traveling along the outline.
        steps=np.maximum(1,np.ceil(lengths/109)).astype(np.int32)
        f=along*steps[curve_id]/lengths[curve_id]
        group=np.repeat(steps.cumsum()-steps,lengths)+f.astype('int32')
        local=(f%1).astype('f')
        wave=(np.sin((np.arange(steps.sum())+count)*76.4173+2.7)*16926.51)%1.
        count+=int(steps.sum())
        key=wave[group].astype('f')
        local=np.where(key>.5,local,1-local)
        trace[y,x]=0
        code[y,x]=key*.42+local*.58
        rank[y,x]=layer
    if not count:trace[edges!=0]=0
    signed,idx=cv2.distanceTransformWithLabels(trace,cv2.DIST_L2,5,labelType=cv2.DIST_LABEL_PIXEL)
    where=trace==0
    lookup=np.zeros(idx.max()+1,'f');lookup[idx[where]]=code[where]
    flow=lookup[idx]
    lookup[idx[where]]=rank[where]
    inset=lookup[idx]
    # Follow edge normals from each drawn contour to its next parallel stroke.
    y,x=np.indices((h,w),dtype='f')
    x/=w;y/=h
    sx=w/h
    def r(spot):return np.hypot((x-spot[0])*sx,(y-spot[1])*.88)
    pri=r(focus)
    for sec in secondary:pri=np.minimum(pri,r(sec[:2])+sec[2])
    if special is not None:pri+=special(x,y)
    # On open paper, turn the hatching flow gradually away from the last
    # contour tangent instead of repeating closed loops in the sky or on skin.
    field=cv2.GaussianBlur(np.minimum(12.,dist),(0,0),3.4)
    xt=x*w; yt=y*h
    theta=focus[0]*7.2-.77
    u=xt*np.cos(theta)+yt*np.sin(theta)
    v=-xt*np.sin(theta)+yt*np.cos(theta)
    index=(v+6.*np.sin(u*.019+v*.012)+13.*np.sin(u*.009+v*.002)+.43*field)/3.25
    part=np.floor(index)
    sweep=.5+.5*np.sin(part*13.711+u*.019+np.sin(part*53.26)*3)
    stroke=.34*((np.sin(part*12.743)*1314.765)%1)+.66*sweep
    band=np.clip((dist-2)/7.,0,1)
    guided=(.105*flow+.009*np.minimum(2.,signed)+.0075*inset)
    fine=.044+.044*stroke+.005*(index-part)
    curve=guided*(1.-band)+fine*band+.0035*np.minimum(7.,dist)
    curve=.57*curve+.43*cv2.GaussianBlur(curve,(0,0),2.2)

    front=pri*.55+curve*1.29
    back=(.225*r(focus)+.225*y+.091*abs(x-focus[0])+curve*1.29+.047*np.sin(11.*x+6.*y)+.04*np.cos(11.*y-7.*x))
    if split is None:split=np.clip(.24+.63*fg.mean(),.28,.68)
    onset=np.zeros((h,w),'f')
    for region,score,t0,t1 in [(fg==1,front,.023,split-.051),(fg==0,back,split+.001,.963)]:
        if region.any():onset[region]=t0+cdf(score[region])*(t1-t0)
    if not fg.any() or fg.all():onset=.024+.94*cdf(front)
    return np.stack([onset,np.clip((.135*signed+.67*flow)*(1.-band)+band*stroke,0.,1.)],axis=-1).astype('f2')


from pathlib import Path
import os

def isnet_path():
    return Path(os.environ.get('LYRIC_MV_ISNET', Path.home()/'.u2net/isnet-general-use.onnx')).expanduser()

class Foreground:
 def __init__(self,weights=None):
    import onnxruntime as ort
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=6
    self.model=ort.InferenceSession(str(weights or isnet_path()),opts,providers=['CPUExecutionProvider'])
 def predict(self,rgb):
    x=cv2.resize(rgb,(1024,1024),interpolation=cv2.INTER_AREA).astype('f')/255.-.5
    out=self.model.run([self.model.get_outputs()[0].name],{self.model.get_inputs()[0].name:x.transpose(2,0,1)[None]})[0][0,0]
    return np.uint8(255*np.clip(out,0.,1.))

class StrokeMap:
    def __init__(self):
        self.model=None
        self.key=None
        self.tex=None
    def bind(self,ctx,prog,pic,origin,shot,seed):
        if self.key!=seed:
            weights=isnet_path()
            polygons=shot.get('subjects',[])
            # Explicit silhouettes override automatic segmentation for occlusion, reflections etc.
            if polygons or shot.get('objects_only',False):
                selection=np.zeros(pic.shape[:2],np.uint8)
            else:
                if not weights.is_file():
                    raise ValueError('Set LYRIC_MV_ISNET to a local model, use normalized subjects polygons or objects_only for shot '+str(seed+1))
                if self.model is None:self.model=Foreground(weights)
                selection=np.uint8(self.model.predict(pic)>100)
            if polygons or shot.get('exclude'):
                selection=cv2.resize(selection,(pic.shape[1],pic.shape[0]),interpolation=cv2.INTER_NEAREST)
                for value,regions in [(1,polygons),(0,shot.get('exclude',[]))]:
                    for poly in regions:
                        xy=np.asarray(poly,dtype='f')
                        if xy.ndim!=2 or xy.shape[1]!=2 or len(xy)<3 or np.any((xy<0)|(xy>1)):raise ValueError('Use normalized subject polygons')
                        cv2.fillPoly(selection,[np.int32(xy*[pic.shape[1],pic.shape[0]])],value)
            split=shot.get('subject_end')
            if split is not None and not .13<=split<=.85:raise ValueError('subject_end must be between .13 and .85')
            if not selection.any() and not shot.get('objects_only'):raise ValueError('Check subjects for shot '+str(seed+1))
            data=make_map(pic,selection,origin,shot.get('accents',[]),split)
            h,w,_=data.shape
            if self.tex is not None:self.tex.release()
            self.tex=ctx.texture((w,h),2,data.tobytes(),dtype='f2')
            self.tex.repeat_x=self.tex.repeat_y=False
            self.key=seed
        self.tex.use(1)
        prog['inkRoute'].value=1
