"""A registered ink-to-cel animation pass for the music-video renderer."""
from pathlib import Path
import numpy as np
from brush_paths import StrokeMap

class InkPass:
    def __init__(self,width,height):
        try:
            import moderngl as gl
            try:
                self.ctx=gl.create_standalone_context(require=330)
            except Exception:
                # Headless Linux hosts may offer only EGL, without an X server.
                self.ctx=gl.create_standalone_context(require=330, backend="egl")
        except Exception as exc:
            raise RuntimeError("The progressive drawing pass needs moderngl and OpenGL 3.3 or Mesa.") from exc
        self.gl=gl
        self.output=self.ctx.simple_framebuffer((width,height),components=3)
        self.width,self.height=width,height
        self.cache={}
        self.routes=StrokeMap()
        core=Path(__file__).with_name('ink.glsl').read_text('utf-8-sig')
        self.prog=self.ctx.program(vertex_shader="""#version 330
        out vec2 uv;
        void main(){
            uv=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
            gl_Position=vec4(uv*2.-1.,0.,1.);
        }""",fragment_shader="""#version 330
        in vec2 uv;
        uniform sampler2D plate;
        uniform vec4 crop;
        out vec4 result;
        """+core+"""
        void main(){
            vec2 p=uv*crop.xy+crop.zw;
            vec3 art=textureLod(plate,p,0.).rgb;
            result=vec4(paint(plate,p,art),1.);
        }""")
        self.quad=self.ctx.vertex_array(self.prog,[])
    def run(self,name,pic,z,focal,origin,progress,scheme,seed,shot,subject_pic):
        h,w=pic.shape[:2]
        if name not in self.cache:
            if len(self.cache)>=4:self.cache.pop(next(iter(self.cache))).release()
            tex=self.ctx.texture((w,h),3,pic.tobytes(),alignment=1)
            tex.repeat_x=tex.repeat_y=False
            tex.build_mipmaps()
            tex.filter=(self.gl.LINEAR_MIPMAP_LINEAR,self.gl.LINEAR)
            self.cache[name]=tex
        self.cache[name].use(0)
        k=max(self.width/w,self.height/h)*z
        a,b=self.width/(w*k),self.height/(h*k)
        fx,fy=focal
        # Preserve the half-pixel convention of warpAffine at the transition to full color.
        self.prog['crop'].value=(a,b,(1-a)*fx+(.5-.5/k)/w,(1-b)*fy+(.5-.5/k)/h)
        self.prog['progress'].value=progress
        self.prog['origin'].value=tuple(origin)
        self.prog['night'].value=1. if scheme=='cool' else 0.
        self.prog['seed'].value=float(seed)
        self.routes.bind(self.ctx,self.prog,subject_pic,origin,shot,seed)
        self.output.use()
        self.quad.render(self.gl.TRIANGLES,vertices=3)
        return np.frombuffer(self.output.read(components=3,alignment=1),np.uint8).reshape(self.height,self.width,3)
