// Drawing pass. Evaluate in illustration coordinates to keep paper, hatch and contour registered.
uniform float progress, night, seed;
uniform vec2 origin;
float iHash(vec2 a){
 vec3 q=fract(vec3(a.xyx)*vec3(.1031,.103,.0973));
 q+=dot(q,q.yxz+33.33);return fract((q.x+q.y)*q.z);
}
float wool(vec2 a){
 vec2 i=floor(a),f=fract(a);f=f*f*(3.-2.*f);
 return mix(mix(iHash(i),iHash(i+vec2(1,0)),f.x),
            mix(iHash(i+vec2(0,1)),iHash(i+vec2(1)),f.x),f.y);
}
float lum(vec3 c){return dot(c,vec3(.268,.633,.099));}
float tone(sampler2D im,vec2 p,float lod){return lum(textureLod(im,p,lod).rgb);}
uniform sampler2D inkRoute;
vec2 marks(vec2 p,float t,float wash,float tooth,float grain){
    vec2 timing=textureLod(inkRoute,p,0.).rg;
    float play=t-timing.r;
    float pressure=timing.g-.5;
    play+=.0048*grain-.005*pressure+.002*(wash-.5);
    float lay=smoothstep(-.015,.027,play);
    float dry=smoothstep(.004,.036,play);
    return vec2(lay,dry);
}
vec3 paint(sampler2D im,vec2 p,vec3 beauty){
 if(progress>=1.)return beauty;
 vec2 size=vec2(textureSize(im,0)),px=1./size;
 vec2 paper=p*size;
 vec2 v=(p-origin)*vec2(size.x/size.y,1.);
 float radius=length(max(origin,1.-origin)*vec2(size.x/size.y,1.));
 vec2 off=vec2(seed*2.17,seed*9.72);
 vec2 P=paper/150.+off;
 vec2 R=vec2(P.x*.78+P.y*.625,P.y*.78-P.x*.625);
 float wash=.51*wool(P)+.26*wool(2.37*P)+.14*wool(P*5.93)+.09*wool(P*16.11);
 float brush=.6*wool(R*vec2(1.78,23.))+.4*wool(R*vec2(3.1,75.));
 float grain=iHash(floor(paper))-.5;
 float base=tone(im,p,0.);
 float small=tone(im,p,1.0);
 float med=tone(im,p,2.15);
 float big=tone(im,p,3.8);
 float area=tone(im,p,5.);
 float Dx=tone(im,p+px*vec2(1.35,0),.55)-tone(im,p-px*vec2(1.35,0),.55);
 float Dy=tone(im,p+px*vec2(0,1.35),.55)-tone(im,p-px*vec2(0,1.35),.55);
 float contrast=length(vec2(Dx,Dy));
 float fine=smoothstep(.008,.095,(small-base)*.8+(med-base)*.54+.17*contrast);
 float outline=smoothstep(.029,.148,(med-base)*.58+(big-base)*.28+.25*contrast);
 float weight=clamp((.22+area)*1.11,.39,1.);
 float dist=length(v)/radius;
 // The pigment advances through connected tonal regions, with a broken dry-brush edge.
 float map=clamp(.94*pow(dist,.85)+.41*(wash-.49)+.12*(brush-.5)+.12*(big-med)+.09*(.5-med)+.014*grain,0.,1.);
 float q=progress*(.81+.19*progress*progress*progress);
 float detail=smoothstep(.012,.235,q-.19*map);
 float shading=smoothstep(.05,.33,q-.30*map);
 vec2 paintTimes=marks(p,progress,wash,brush,grain);

 float basecoat=paintTimes.x;
 float full=paintTimes.y;
 float stroke=dot(paper,vec2(.79,.614))+.58*wool(P*13.)+1.2*wash;
 float hatch=pow(max(0.,sin(stroke*.909)),5.);
 float crossline=pow(max(0.,sin(dot(paper,vec2(-.72,.692))*.832+1.9*wash)),6.);
 float deep=1.-smoothstep(.12,.48,med);
 float ink=mix(outline,fine,detail*.8);
 ink=clamp(ink*(.965+.16*grain)+deep*.055,0.,1.);
 float halfTone=(1.-smoothstep(.29,.76,med))*(.083+.143*shading)+deep*(.074+.22*shading);
 halfTone+=(hatch*.27+crossline*.155*deep)*deep*(.13+.87*detail);
 vec3 stock=mix(vec3(.985,.939,.838),vec3(.742,.8,.841),night);
 vec3 lead=mix(vec3(.145,.089,.093),vec3(.028,.061,.132),night);
 vec3 ground=stock*(1.-halfTone)+(.053*grain+.039*(wash-.5)+.013*(brush-.5));
 ground*=mix(1.,.635+.33*smoothstep(.008,.48,med),night);
 vec3 drawn=mix(ground,lead,ink);
 drawn+=night*vec3(.56,.76,.92)*smoothstep(.07,.34,base-med)*(1.-weight)*.64;
 // First color blocking, then the original painting with highlights, rain and glints.
 vec3 broad=mix(textureLod(im,p,2.6).rgb,textureLod(im,p,1.0).rgb,.52);
 float y=lum(broad);
 vec3 pigment=mix(vec3(y),broad,1.17);
 pigment=mix(pigment,stock,.115+.086*(1.-y));
 pigment=mix(pigment,lead,.7*ink);
 vec3 state=mix(drawn,pigment,basecoat);
 state=mix(state,beauty,full);
 return state;
}
