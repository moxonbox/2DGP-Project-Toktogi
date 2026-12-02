"""Owned projected 2D mesh buffers on the game's existing D3D11 device."""
from array import array
import ctypes as C
import hashlib,json,math
from pathlib import Path
from threading import Lock,RLock

_skin_cache_budget=32*1024*1024
_skin_cache_reserved=0
_skin_cache_budget_lock=Lock()


def _buffer(value,word=4,kind=None):
    if value is None:return None,0,None
    if isinstance(value,(list,tuple)):
        value=array(kind or ('f' if word==4 else 'h'),value)
    view=memoryview(value)
    if not view.c_contiguous or view.nbytes%word:raise ValueError('Noncontiguous/misaligned rig buffer')
    if isinstance(value,bytes):
        pointer=C.cast(C.c_char_p(value),C.c_void_p);owner=value
    elif view.readonly:
        owner=view.tobytes();pointer=C.cast(C.c_char_p(owner),C.c_void_p)
    else:
        owner=(C.c_ubyte*view.nbytes).from_buffer(view);pointer=C.c_void_p(C.addressof(owner))
        pointer._owner=owner  # Retain the export without cast's owner-to-itself reference cycle.
    return pointer,view.nbytes//word,owner


def bind_rig_api(dll):
    if getattr(dll,'_rig_api_bound',False):return dll
    U,P,F=C.c_uint,C.c_void_p,C.c_float
    dll.gpu_error.restype=C.c_char_p;dll.gpu_error.argtypes=[]
    signatures={
        'gpu_rig_create':(P,[P,C.c_char_p,U,U,P,P,U,P,U,P,U]),
        'gpu_rig_add_view':(C.c_int,[P,P,U]),'gpu_rig_free':(None,[P]),
        'gpu_rig_style':(C.c_int,[P,U]),
        'gpu_rig_gain':(C.c_int,[P,F]),
        'gpu_rig_occlusion':(C.c_int,[P,P,U]),
        'gpu_rig_render':(C.c_int,[P,U,P,U,P,U,F,P,U,P,U,P,U,P]),
        'gpu_rig_read':(C.c_int,[P,U,P,U]),
        'gpu_rig_bounds':(C.c_int,[P,U,P,U]),
        'gpu_rig_read_region':(C.c_int,[P,U,U,U,U,U,P,U]),
        'gpu_rig_composite':(C.c_int,[P,P,U,U,C.c_int,C.c_int,P,U]),
        'gpu_rig_stats':(U,[P,U]),
        'cpu_rig_reconstruct':(C.c_int,[P,U,P,U,P,U,P,P,U,P,U,P,U]),
        'cpu_bloom':(C.c_int,[P,P,U,U,P,U,U,C.c_int,C.c_int,U]),
        'cpu_rig_paint':(C.c_int,[P,P,U,U,P,U,U,C.c_int,C.c_int,P,U,U,C.c_int,C.c_int,U,C.c_int,U]),
        'cpu_rig_materials':(C.c_int,[U,U,P,U,U,P,U,P,U,P,U,P,P,F,P,P,U,P,U,U,P,U]),
        'cpu_rig_materials_ex':(C.c_int,[U,U,P,U,U,P,U,P,U,P,U,P,P,F,P,P,U,P,U,U,U,U,F,P,U]),
        'cpu_rig_skin':(C.c_int,[P,U,P,P,U,P,U,P,U,P,U,P,U,P,U,F,P,U])}
    signatures['cpu_rig_projected_bounds']=(C.c_int,[P,U,P,U,P,U,U,F,P,U,P,U,U,C.c_double,C.c_double,P,U])
    for name,(result,args) in signatures.items():
        function=getattr(dll,name);function.restype=result;function.argtypes=args
    optional={'cpu_rig_skin_cache_create':(P,[U,U,U,U,U]),'cpu_rig_skin_cache_free':(None,[P]),
              'cpu_rig_skin_cached':(C.c_int,[P,*signatures['cpu_rig_skin'][1]])}
    dll._skin_cache_available=all(hasattr(dll,name) for name in optional)
    if dll._skin_cache_available:
        for name,(result,args) in optional.items():
            function=getattr(dll,name);function.restype=result;function.argtypes=args
    dll._rig_api_bound=True
    return dll


def cpu_rig_materials(dll,size,base_rgba,base_size,static_vertices,indices,parts,pose_a,pose_b,u,coeff_a,coeff_b,*,post_xy=None,outline=1,style=0,highlight_gain=1.):
    """Return six packed RGBA planes using the shared 24.8/top-left raster; no GPU device required.

    This reference fallback provides authored NPR sprite/material maps. Dynamic light and Bloom
    remain the GPU path; callers must label an unlit CPU preview explicitly.
    """
    dll=bind_rig_api(dll);width,height=map(int,size);bw,bh=map(int,base_size)
    if len(base_rgba)!=bw*bh*4:raise ValueError('Invalid CPU rig Base texture size')
    if not math.isfinite(u) or not 0<=u<=1:raise ValueError('Invalid CPU rig interpolation fraction')
    static,nv,k1=_buffer(static_vertices);ii,ni,k2=_buffer(indices,kind='I');pp,np,k3=_buffer(parts,kind='I')
    a,na,k4=_buffer(pose_a);b,nb,k5=_buffer(pose_b);ca,nca,k6=_buffer(coeff_a);cb,ncb,k7=_buffer(coeff_b)
    post,npost,k8=_buffer(post_xy)
    vertices=nv//7;stride=na//max(1,vertices)
    if nv%7 or np%4 or stride not in (3,6) or na!=vertices*stride or nb!=na or nca!=ncb:raise ValueError('Invalid CPU rig topology/pose strides')
    if width<1 or height<1 or width>1024 or height>1024:raise ValueError('Invalid CPU rig canvas')
    output=C.create_string_buffer(width*height*24)
    if not dll.cpu_rig_materials_ex(width,height,base_rgba,bw,bh,static,nv//7,ii,ni,pp,np//4,a,b,float(u),ca,cb,nca,post,npost,int(outline),stride,int(style),float(highlight_gain),output,len(output)):
        raise ValueError(dll.gpu_error().decode('utf8'))
    return output.raw


class NativeSkin:
    def __init__(self,dll,bind,bones,weights,bone_count,face_offsets,face_indices,source_index,xy_bu):
        self._skin_handle=None;self._skin_reserved=0;self._skin_closed=False;self._skin_lock=RLock()
        self.dll=bind_rig_api(dll);self.keep=[]
        def buffer(value,word=4):
            p,n,k=_buffer(value,word);self.keep.append(k);return p,n
        self.bind,nb=buffer(bind);self.bones,ni=buffer(bones,2);self.weights,nw=buffer(weights,2)
        self.offsets,no=buffer(face_offsets);self.faces,nf=buffer(face_indices);self.mapping,nv=buffer(source_index)
        self.source_n=nb//3;self.bone_n=int(bone_count);self.face_n=no-1;self.face_index_n=nf;self.vertex_n=nv;self.xy_bu=float(xy_bu)
        if nb%3 or ni!=self.source_n*4 or nw!=ni:raise ValueError('Invalid weighted rig topology')
    def __call__(self,coefficients,residual=None,out=None):
        with self._skin_lock:return self._call(coefficients,residual,out)
    def _call(self,coefficients,residual,out):
        if self._skin_closed:raise RuntimeError('Weighted rig skin is closed')
        cp,nc,k1=_buffer(coefficients);rp,nr,k2=_buffer(residual,2)
        if out is None:out=array('f',[0.])*(self.vertex_n*6)
        if memoryview(out).readonly:raise ValueError('Weighted rig output must be writable')
        output,no,k3=_buffer(out)
        if no!=self.vertex_n*6:raise ValueError('Invalid weighted rig output size')
        cache_input=(nc==self.bone_n*12 and nr in (0,self.source_n*3) and math.isfinite(self.xy_bu) and self.xy_bu>0)
        if cache_input and self._cache_ready():
            # Snapshot actual bytes, not pointers: caller-visible arrays may change between calls.
            source=self.source_n;faces=self.face_n;corners=self.face_index_n;vertices=self.vertex_n
            bind=C.string_at(self.bind,source*12);bones=C.string_at(self.bones,source*8);weights=C.string_at(self.weights,source*8)
            offsets=C.string_at(self.offsets,(faces+1)*4);indices=C.string_at(self.faces,corners*4);mapping=C.string_at(self.mapping,vertices*4)
            coeff=C.string_at(cp,nc*4);res=C.string_at(rp,nr*2) if nr else b''
            # These exact immutable snapshots own all inputs through the native call.
            values=(bind,source,bones,weights,self.bone_n,coeff,nc,offsets,faces,indices,corners,mapping,vertices,res,nr,self.xy_bu,output,no)
            if not self.dll.cpu_rig_skin_cached(self._skin_handle,*values):raise ValueError(self.dll.gpu_error().decode('utf8'))
            return out
        if not self.dll.cpu_rig_skin(self.bind,self.source_n,self.bones,self.weights,self.bone_n,cp,nc,
                self.offsets,self.face_n,self.faces,self.face_index_n,self.mapping,self.vertex_n,rp,nr,self.xy_bu,output,no):
            raise ValueError(self.dll.gpu_error().decode('utf8'))
        return out
    def _cache_ready(self):
        global _skin_cache_reserved
        if self._skin_handle:return True
        if not getattr(self.dll,'_skin_cache_available',False):return False
        n,b,f,i,v=self.source_n,self.bone_n,self.face_n,self.face_index_n,self.vertex_n
        if not (0<n<=250000 and 0<b<=256 and 0<f<=250000 and 0<=i<=1500000 and 0<v<=250000):return False
        static=n*28+(f+1)*4+i*4+v*4
        # Two previous states plus atomic work/output and worst-case owned Python input snapshots.
        reservation=3*(n*12+f*24+i*9)+static+n*24+v*24+static+b*48+n*6+65536
        with _skin_cache_budget_lock:
            if _skin_cache_reserved+reservation>_skin_cache_budget:return False
            _skin_cache_reserved+=reservation;self._skin_reserved=reservation
        try:
            handle=self.dll.cpu_rig_skin_cache_create(n,b,f,i,v)
            if handle:self._skin_handle=handle;return True
        except BaseException:
            with _skin_cache_budget_lock:_skin_cache_reserved-=self._skin_reserved;self._skin_reserved=0
            raise
        with _skin_cache_budget_lock:_skin_cache_reserved-=self._skin_reserved;self._skin_reserved=0
        return False
    def close(self):
        global _skin_cache_reserved
        with self._skin_lock:
            if self._skin_closed:return
            self._skin_closed=True
            try:
                if self._skin_handle:self.dll.cpu_rig_skin_cache_free(self._skin_handle)
            finally:
                self._skin_handle=None
                with _skin_cache_budget_lock:_skin_cache_reserved-=self._skin_reserved;self._skin_reserved=0
                if hasattr(self,'keep'):self.keep.clear()
    def __del__(self):
        try:self.close()
        except Exception:pass


class NativeReconstructor:
    """Reusable native projection for raw binary pose records; no video context required."""
    def __init__(self,dll,bind_source,parts,source_index):
        self.dll=bind_rig_api(dll)
        self.bind,self.bind_n,self._bind=_buffer(bind_source)
        self.parts,self.parts_n,self._parts=_buffer(parts,kind='I')
        self.mapping,self.vertex_n,self._mapping=_buffer(source_index,kind='I')
        if self.bind_n%3 or self.parts_n%4:raise ValueError('Invalid rig topology strides')
        self.source_n=self.bind_n//3;self.part_n=self.parts_n//4

    def __call__(self,coefficients,offsets=None,residual=None,out=None):
        coeff,nc,keep1=_buffer(coefficients);off,no,keep2=_buffer(offsets,kind='i');res,nr,keep3=_buffer(residual,2)
        if nc not in (self.part_n*19,self.part_n*21) or nc==self.part_n*19 and no!=self.part_n:
            raise ValueError('Invalid rig coefficient/offset strides')
        if out is None:out=array('f',[0.])*(self.vertex_n*3)
        if memoryview(out).readonly:raise ValueError('Rig reconstruction output must be writable')
        pointer,output_n,keep4=_buffer(out)
        if output_n!=self.vertex_n*3:raise ValueError('Invalid rig reconstruction output size')
        if not self.dll.cpu_rig_reconstruct(self.bind,self.source_n,self.parts,self.part_n,coeff,nc,off,res,nr,
                                             self.mapping,self.vertex_n,pointer,output_n):
            raise ValueError(self.dll.gpu_error().decode('utf8'))
        return out


class GpuRig:
    def __init__(self,device,size,base_rgba,base_size,static_vertices,indices,parts,*,shader_path=None,style=0):
        self.device=device;self.dll=bind_rig_api(device.dll);self.handle=None;self.closed=False;self.base=None
        self.width,self.height=map(int,size);self.size=(self.width,self.height)
        self.light=None;self.prepared=False;self._occlusion=None;self._revision=0
        self._paint_buffers={};self._paint_versions={};self._paint_color_image=None
        self._paint_bounds={};self._paint_bound_versions={};self._bounds_buffer=(C.c_int*4)()
        self._paint_output=None;self._paint_output_capacity=0;self._paint_output_image=None
        shader=Path(shader_path) if shader_path else Path(__file__).with_name('gpu')/'rig.hlsl'
        if not shader.is_file():shader=Path(__file__).with_name('rig.hlsl')
        record=json.loads((shader.parent/'build.json').read_text(encoding='utf-8-sig'))
        for name in ('rig.hlsl','rig_native.h'):
            expected=record['files'].get(name)
            if expected is None or hashlib.sha256((shader.parent/name).read_bytes()).hexdigest()!=expected:
                raise RuntimeError('GPU rig source/binary build mismatch: '+name)
        sv,nv,keep1=_buffer(static_vertices);ii,ni,keep2=_buffer(indices,kind='I');pp,np,keep3=_buffer(parts,kind='I')
        if nv%7 or np%4:raise ValueError('Invalid rig topology stride')
        self.vertices=nv//7;self.part_count=np//4
        try:
            self.base=device.texture(base_size,base_rgba,readonly=True)
            self.handle=device.check(self.dll.gpu_rig_create(device.handle,shader.read_bytes(),self.width,self.height,
                                                            self.base,sv,self.vertices,ii,ni,pp,self.part_count))
            device.check(self.dll.gpu_rig_style(self.handle,int(style)))
            if not hasattr(device,'rigs'):device.rigs=set()
            device.rigs.add(self)
        except BaseException:self.close();raise

    def alive(self):
        if self.closed or not self.handle:raise RuntimeError('GPU rig is closed')
        self.device.alive()

    def add_view(self,static_vertices):
        self.alive();pointer,count,keep=_buffer(static_vertices)
        index=self.dll.gpu_rig_add_view(self.handle,pointer,count)
        if index<0:raise ValueError(self.dll.gpu_error().decode('utf8'))
        return index

    def set_occlusion(self,mask):
        """Set actor-local foreground alpha before prepare; zero means unoccluded."""
        self.alive();data=None if mask is None else bytes(mask)
        if data is not None and len(data)!=self.width*self.height:raise ValueError('Invalid rig occlusion mask size')
        if data==self._occlusion:return
        pointer,count,keep=_buffer(data,1)
        self.device.check(self.dll.gpu_rig_occlusion(self.handle,pointer,count));self._occlusion=data;self.prepared=False

    def requires_emission_mask(self):
        """Return the current pose/light's unoccluded seed threshold, before mask gating."""
        self.alive()
        if not self.prepared:raise RuntimeError('Rig pose is not prepared')
        return bool(self.dll.gpu_rig_stats(self.handle,17))

    def prepare(self,view,pose_a,pose_b,u,coeff_a,coeff_b,*,post_xy=None,light=(0.,0.),power=1.,ambient=.115,
                lit=True,emission=True,emission_scale=1.,outline=1,palette=True,bloom=True,emissive_rgb=(0.,0.,0.),roughness=-1.,metallic=-1.,highlight_gain=1.,flat_normal=False):
        self.alive();self.prepared=False
        if not math.isfinite(u) or not 0<=u<=1:raise ValueError('Invalid rig interpolation fraction')
        a,na,keep1=_buffer(pose_a);b,nb,keep2=_buffer(pose_b);ca,nca,keep3=_buffer(coeff_a);cb,ncb,keep4=_buffer(coeff_b)
        post,npost,keep5=_buffer(post_xy)
        values=(*map(float,light),float(power),float(ambient),float(emission_scale),float(emission),float(outline),float(lit),
                float(roughness),float(metallic),float(palette),float(bloom),*map(float,emissive_rgb),3. if flat_normal else 1.)
        if len(values)!=16 or not all(map(math.isfinite,values)):raise ValueError('Invalid rig lighting parameters')
        params=array('f',values);lp,_,keep6=_buffer(params)
        self.device.check(self.dll.gpu_rig_gain(self.handle,float(highlight_gain)))
        status=self.dll.gpu_rig_render(self.handle,int(view),a,na,b,nb,u,ca,nca,cb,ncb,post,npost,lp)
        self.device.check(status)
        self.prepared=True;self.light=values
        if status!=2:self._revision+=1

    def _paint_region(self,index):
        if self._paint_bound_versions.get(index)!=self._revision:
            self.device.check(self.dll.gpu_rig_bounds(self.handle,index,self._bounds_buffer,4))
            self._paint_bounds[index]=tuple(self._bounds_buffer);self._paint_bound_versions[index]=self._revision
        return self._paint_bounds[index]

    def _paint_read(self,index):
        """Private conservative ROI readback; public read() returns full owned bytes."""
        left,top,width,height=self._paint_region(index)
        if not width or not height:return None
        if index not in self._paint_buffers:
            size=(self.width+12,self.height+12) if index==3 else self.size
            buffer=C.create_string_buffer(size[0]*size[1]*(16 if index==3 else 4))
            self._paint_buffers[index]=buffer
        buffer=self._paint_buffers[index]
        if self._paint_versions.get(index)!=self._revision:
            count=width*height*(16 if index==3 else 4)
            self.device.check(self.dll.gpu_rig_read_region(self.handle,index,left,top,width,height,buffer,count))
            self._paint_versions[index]=self._revision
        return buffer

    def read(self,target='color'):
        self.alive()
        if not self.prepared:raise RuntimeError('Rig pose is not prepared')
        index={'color':0,'materials':1,'raw':2,'glow':3}[target]
        size=(self.width+12,self.height+12) if index==3 else (self.width,self.height*(1 if index==0 else 6))
        buffer=C.create_string_buffer(size[0]*size[1]*(16 if index==3 else 4))
        self.device.check(self.dll.gpu_rig_read(self.handle,index,buffer,len(buffer)))
        return buffer.raw

    def materials(self,raw=False):
        from PIL import Image
        image=Image.frombytes('RGBA',(self.width,self.height*6),self.read('raw' if raw else 'materials'))
        try:return {name:image.crop((0,i*self.height,self.width,(i+1)*self.height)) for i,name in enumerate(('sprite','base','normal','rm','emissive','original_base'))}
        finally:image.close()

    def paint(self,frame,origin,scale=1,*,waterline=None,water_opacity=89):
        from PIL import Image
        self.alive()
        if not self.prepared:raise RuntimeError('Rig pose is not prepared')
        if scale not in (1,2,3):raise ValueError('Rig paint scale must be integer1..3')
        if waterline is not None and not math.isfinite(waterline):raise ValueError('Nonfinite rig waterline')
        if not isinstance(water_opacity,int) or not 0<=water_opacity<=255:raise ValueError('Invalid rig water opacity')
        scale=int(scale)
        x,y=map(round,origin)
        if getattr(frame,'is_gpu_viewport',False):return frame.paint_rig(self,(x,y),scale,waterline=waterline,water_opacity=int(water_opacity))
        cx,cy,cw,ch=self._paint_region(0)
        if not cw or not ch:return
        color_x,color_y=x+cx*scale,y+cy*scale
        left,top= color_x,color_y;right,bottom=color_x+cw*scale,color_y+ch*scale
        bloom=bool(self.dll.gpu_rig_stats(self.handle,3));gx=gy=gw=gh=0
        if bloom:
            gx,gy,gw,gh=self._paint_region(3);glow_x,glow_y=x+(gx-6)*scale,y+(gy-6)*scale
            left,top=min(left,glow_x),min(top,glow_y);right,bottom=max(right,glow_x+gw*scale),max(bottom,glow_y+gh*scale)
        left,top=max(0,left),max(0,top);right,bottom=min(frame.width,right),min(frame.height,bottom)
        if left>=right or top>=bottom:return
        color=self._paint_read(0);glow=self._paint_read(3) if bloom else None
        if getattr(frame,'presentation_tint',None):
            from presentation_native import tint
            with Image.frombytes('RGBA',(cw,ch),color) as source:
                with tint(self.dll,source,frame.presentation_tint) as tinted:color=tinted.tobytes()
        with frame.crop((left,top,right,bottom)) as old:
            raw=old.tobytes()
            if len(raw)>self._paint_output_capacity:
                if self._paint_output_image:self._paint_output_image.close();self._paint_output_image=None
                self._paint_output_capacity=min(frame.width,(self.width+12)*scale)*min(frame.height,(self.height+12)*scale)*4
                self._paint_output=C.create_string_buffer(self._paint_output_capacity)
            if self._paint_output_image is None or self._paint_output_image.size!=old.size:
                if self._paint_output_image:self._paint_output_image.close()
                self._paint_output_image=Image.frombuffer('RGBA',old.size,self._paint_output,'raw','RGBA',0,1)
            self.device.check(self.dll.cpu_rig_paint(raw,self._paint_output,old.width,old.height,color,cw,ch,color_x-left,color_y-top,
                glow,gw,gh,(glow_x-left) if bloom else 0,(glow_y-top) if bloom else 0,scale,round(waterline)-top if waterline is not None else 1000000000,water_opacity))
            frame.paste(self._paint_output_image,(left,top))

    def metadata(self):
        self.alive()
        return dict(zip(('draws','dispatches','resident_views','bloom_active','resource_bytes','staging_bytes','shared_shader_cache_entries','shared_shader_cache_bytes'),
                        (self.dll.gpu_rig_stats(self.handle,i) for i in range(8))))

    def close(self):
        if self.closed:return
        if self.handle:self.dll.gpu_rig_free(self.handle);self.handle=None
        if self.base is not None:self.device.release(self.base);self.base=None
        if hasattr(self.device,'rigs'):self.device.rigs.discard(self)
        if self._paint_color_image:self._paint_color_image.close();self._paint_color_image=None
        if self._paint_output_image:self._paint_output_image.close();self._paint_output_image=None
        self._paint_buffers.clear();self._paint_versions.clear();self._paint_output=None;self._paint_output_capacity=0
        self._paint_bounds.clear();self._paint_bound_versions.clear()
        self._occlusion=None
        self.closed=True
