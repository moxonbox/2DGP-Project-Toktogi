"""Small owned Direct3D 11 hardware-compute bridge; no window or SDL ownership."""
from collections import OrderedDict
import ctypes as C
from pathlib import Path
import struct
import threading
import hashlib,json


def native_library():
    root=Path(__file__).with_name('gpu')
    record=json.loads((root/'build.json').read_text(encoding='utf-8-sig'))
    if record['schema']!=1 or record['architecture']!='x64':raise RuntimeError('Unsupported GPU bridge build.')
    for name in ('native.cpp','combat_native.h','PYTHON_math_LICENSE.txt','presentation_native.h','core_hurt_native.h','vfx_native.h','vfx_random.h','physics_native.h','water_native.h','water_math_LICENSE.txt','vfx_linear_native.h','single_device_native.h','single_device.hlsl','canvas_native.h','canvas.hlsl','toktogi.hlsl','toktogi_gpu.dll','rig_native.h','rig.hlsl'):
        if hashlib.sha256((root/name).read_bytes()).hexdigest()!=record['files'][name]:
            raise RuntimeError('GPU bridge source/binary mismatch; run gpu/build.ps1: '+name)
    return C.CDLL(str(root/'toktogi_gpu.dll'))


class ComputeDevice:
    def __init__(self,shared_context=None):
        root=Path(__file__).with_name('gpu')
        previous=getattr(shared_context,'device',None)
        if previous is not None and not previous.closed:raise RuntimeError('Shared context already has a compute owner')
        self.shared_context=shared_context;self.canvas_driver=shared_context;self._shared_closing=False
        self.dll=shared_context.proof.dll if shared_context else native_library()
        if shared_context:shared_context.device=self
        self.handle=None;self.textures=set();self.materials=OrderedDict();self.dispatches=0
        self.thread=threading.get_ident();self.closed=False
        signatures={
            'cpu_water_composite':(C.c_int,[C.c_void_p,C.c_void_p,C.c_void_p,C.c_uint,C.c_uint,C.c_uint]),
            'cpu_landscape':(C.c_int,[C.c_void_p,C.c_uint,C.c_uint,C.c_void_p,C.c_uint,C.c_uint,C.c_void_p,C.c_uint,C.c_uint,C.c_int,C.c_int,C.c_int,C.c_int]),
            'cpu_visibility_mask':(C.c_int,[C.c_void_p,C.c_void_p,C.c_uint,C.c_uint,C.c_void_p,C.c_void_p,C.c_uint,C.c_uint]),
            'cpu_visibility':(C.c_int,[C.c_void_p,C.c_void_p,C.c_void_p,C.c_uint,C.c_uint,C.c_void_p,C.c_void_p,C.c_uint,C.c_uint]),
            'gpu_open':(C.c_void_p,[C.c_char_p]),'gpu_close':(None,[C.c_void_p]),
            'gpu_error':(C.c_char_p,[]),'gpu_adapter':(C.c_char_p,[C.c_void_p]),
            'gpu_flags':(C.c_uint,[C.c_void_p]),
            'gpu_texture':(C.c_void_p,[C.c_void_p,C.c_uint,C.c_uint,C.c_uint,C.c_void_p,C.c_uint]),
            'gpu_free':(None,[C.c_void_p]),
            'gpu_flush':(None,[C.c_void_p]),
            'gpu_stage':(C.c_int,[C.c_void_p,C.c_void_p]),
            'gpu_write':(C.c_int,[C.c_void_p,C.c_void_p,C.c_void_p,C.c_uint]),
            'gpu_read':(C.c_int,[C.c_void_p,C.c_void_p,C.c_void_p,C.c_uint]),
            'gpu_run':(C.c_int,[C.c_void_p,C.c_uint,*([C.c_void_p]*6)])}
        for name,(result,args) in signatures.items():
            method=getattr(self.dll,name);method.restype=result;method.argtypes=args
        try:
            self.handle=(shared_context.proof.borrowed_engine() if shared_context else self.check(self.dll.gpu_open((root/'toktogi.hlsl').read_bytes())))
            self.adapter=self.dll.gpu_adapter(self.handle).decode('utf-8')
            self.device_flags=self.dll.gpu_flags(self.handle)
            self.output=self.texture((128,128))
            self.seed,self.horizontal,self.glow=[self.texture((140,140),floating=True) for _ in range(3)]
        except BaseException:self.close();raise

    def check(self,result):
        if not result:raise RuntimeError(self.dll.gpu_error().decode('utf-8','replace'))
        return result

    def alive(self):
        if self.closed:raise RuntimeError('GPU compute device is closed.')
        if threading.get_ident()!=self.thread:raise RuntimeError('GPU compute belongs to its creating thread.')
        if self.shared_context and not self._shared_closing:self.shared_context.begin_scope()

    def texture(self,size,data=None,*,floating=False,readonly=False):
        self.alive()
        texture=self.check(self.dll.gpu_texture(self.handle,*size,int(floating)|2*int(readonly),data,len(data) if data else 0))
        self.textures.add(texture)
        return texture

    def release(self,texture):
        if texture in self.textures:self.dll.gpu_free(texture);self.textures.remove(texture)

    def material(self,key,maps,ink):
        self.alive()
        if key not in self.materials:
            base=maps['base'].copy()
            try:
                for xy in ink:base.putpixel(xy,maps['sprite'].getpixel(xy))
                data=b''.join(image.tobytes() for image in (maps['sprite'],base,maps['normal'],maps['rm'],maps['emissive'],maps['base']))
            finally:base.close()
            self.materials[key]=self.texture((128,768),data,readonly=True)
            while len(self.materials)>128:self.release(self.materials.popitem(last=False)[1])
        self.materials.move_to_end(key)
        return self.materials[key]

    def run(self,entry,parameters,*,a=None,b=None,c=None,out=None,extra=None):
        self.alive()
        self.check(self.dll.gpu_run(self.handle,entry,a,b,c,out,extra,parameters));self.dispatches+=1

    def read(self,texture,size,*,floating=False):
        self.alive();buffer=C.create_string_buffer(size[0]*size[1]*(16 if floating else 4))
        self.check(self.dll.gpu_read(self.handle,texture,buffer,len(buffer)))
        return buffer.raw

    def stage(self,texture):
        self.alive()
        self.check(self.dll.gpu_stage(self.handle,texture))

    def water_composite(self,source,size,material,offset,pitch):
        self.alive();w,h=size
        if (len(source)!=w*h*4 or not 0<w<=64 or not 0<h<=64 or pitch<w or pitch>1024 or offset<0 or offset%16 or
            len(material)<offset+((h-1)*pitch+w)*16):raise ValueError('Invalid E01 composition buffers')
        output=C.create_string_buffer(w*h*4)
        pointer=C.cast(C.c_char_p(material),C.c_void_p).value+offset
        self.check(self.dll.cpu_water_composite(source,output,pointer,w,h,pitch))
        return output.raw

    def flush(self):
        self.alive()
        self.dll.gpu_flush(self.handle)

    @staticmethod
    def parameters(lx=0,ly=0,rough=-1,metal=-1,power=1,ambient=.115,emission_scale=1,emission=True,
                   flat=False,scale=1,offset=(0,0),size=(128,128),palette=True,reserved=0):
        return struct.pack('=8f8i',lx,ly,rough,metal,power,ambient,emission_scale,emission,
                           flat,scale,*offset,*size,palette,reserved)

    def close(self):
        if self.closed:return
        if self.shared_context:self.shared_context.close();self._shared_closing=True
        if self.handle:self.alive()
        for rig in list(getattr(self,'rigs',())):rig.close()
        for texture in list(self.textures):self.release(texture)
        self.materials.clear()
        if self.handle:
            if self.shared_context:self.shared_context.proof.close_engine();self.shared_context.proof.close()
            else:self.dll.gpu_close(self.handle)
            self.handle=None
        self.closed=True

class FrameUpload:
    """CPU upload helper; loading the DLL creates no graphics device."""
    def __init__(self,clear):
        if len(clear)!=3 or any(type(v) is not int or not 0<=v<=255 for v in clear):raise ValueError('Invalid upload clear color.')
        self.clear=clear[0]|clear[1]<<8|clear[2]<<16
        self.dll=native_library()
        self.dll.gpu_error.restype=C.c_char_p
        self.dll.gpu_error.argtypes=()
        self.dll.cpu_frame_upload.restype=C.c_int
        self.dll.cpu_frame_upload.argtypes=(C.c_void_p,C.c_void_p,C.c_uint,C.c_uint,C.c_uint,C.c_uint)

    def copy(self,raw,pixels,pitch,size):
        w,h=size
        if len(raw)!=w*h*4 or not 0<w<=4096 or not 0<h<=4096 or pitch<w*4:
            raise ValueError('Invalid frame upload dimensions.')
        result=self.dll.cpu_frame_upload(raw,pixels,w,h,pitch,self.clear)
        if not result:raise RuntimeError(self.dll.gpu_error().decode('utf8'))


    def nearest(self,raw,size,output,outsize,source,destination,*,flatten=False):
        sw,sh=size;ow,oh=outsize;sx,sy,w,h=source;dx,dy,dw,dh=destination
        if not isinstance(output,C.Array) or C.sizeof(output)!=ow*oh*4:raise ValueError('Nearest output must be owned writable bytes')
        if len(raw)!=sw*sh*4 or len(output)!=ow*oh*4 or min(sw,sh,ow,oh,w,h,dw,dh)<=0 or min(sx,sy)<0 or sx+w>sw or sy+h>sh:
            raise ValueError('Invalid Nearest presentation buffers')
        f=self.dll.cpu_present_nearest;f.restype=C.c_int
        f.argtypes=[C.c_void_p,C.c_void_p,*([C.c_uint]*4),*([C.c_int]*8),C.c_uint]
        if not f(raw,output,sw,sh,ow,oh,sx,sy,w,h,dx,dy,dw,dh,int(flatten)):
            raise ValueError('Invalid Nearest presentation rectangle')
