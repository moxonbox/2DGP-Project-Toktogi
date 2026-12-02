"""Bounded typed immediate GPU Canvas; captures are explicit QA operations."""
from pathlib import Path
from threading import get_ident
import ctypes as C
import hashlib,json


class GpuCanvas:
    DOUBLE_TILE_MAX=(64,64)
    DOUBLE_SCRATCH_BYTES=128*1024
    def __init__(self,proof,size):
        self.proof=proof;self.dll=proof.dll;self.thread=get_ident();self.handle=None;self.closed=False
        self.size=self._size(size);self.width,self.height=self.size;self.python_peak_copy=0
        proof._alive();P,U,I,Q=C.c_void_p,C.c_uint,C.c_int,C.c_uint64
        signatures={
            'gpu_canvas_presentation':(I,[P,U,C.c_double,U]),
            'gpu_canvas_create':(P,[P,C.c_char_p,U,U,U]),'gpu_canvas_begin':(I,[P]),'gpu_canvas_end':(I,[P]),
            'gpu_canvas_reset':(I,[P]),'gpu_canvas_clear':(I,[P,U]),'gpu_canvas_free':(I,[P]),
            'gpu_canvas_initialize_texture':(I,[P,P,Q]),
            'gpu_canvas_rgba':(I,[P,P,U,U,U,I,I,U,U,U]),
            'gpu_canvas_rgba_texture':(I,[P,P,Q,U,U,I,I,U,U,U,U,U,U,U,U]),
            'gpu_canvas_extract':(I,[P,P,Q,I,I,U,U]),
            'gpu_canvas_linear':(I,[P,P,U,U,U,I,I]),'gpu_canvas_material':(I,[P,P,Q,U,U,I,I,U,U]),
            'gpu_canvas_visibility':(I,[P,P,U,U,U,I,I]),'gpu_canvas_bloom':(I,[P,P,Q,U,U,I,I,U,U,U]),
            'gpu_canvas_rig':(I,[P,P,Q,I,I,U,I,U]),'gpu_canvas_present':(I,[P,I,I,U]),
            'gpu_canvas_present_rect':(I,[P,I,I,U,U]),
            'gpu_canvas_read_qa':(I,[P,P,U]),'gpu_canvas_texture_revision':(Q,[P,P]),
            'gpu_canvas_rig_revision':(Q,[P,P]),'gpu_canvas_stats':(Q,[P,U])}
        for name,(result,args) in signatures.items():
            function=getattr(self.dll,name);function.restype=result;function.argtypes=args
        directory=Path(__file__).with_name('gpu');record=json.loads((directory/'build.json').read_text(encoding='utf-8-sig'))
        self.provenance={}
        for name in ('canvas_native.h','canvas.hlsl','vfx_linear_native.h'):
            actual=hashlib.sha256((directory/name).read_bytes()).hexdigest()
            if record['files'].get(name)!=actual:raise RuntimeError('Canvas source/binary mismatch: '+name)
            self.provenance[name]=actual
        source=(directory/'canvas.hlsl').read_bytes()
        self.handle=self._check(self.dll.gpu_canvas_create(proof.handle,source,len(source),*self.size))

    @staticmethod
    def _size(size,limit=1024):
        size=tuple(size)
        if len(size)!=2 or any(type(x) is not int or not 0<x<=limit for x in size):raise ValueError('Invalid Canvas size')
        return size

    @staticmethod
    def _origin(origin):
        origin=tuple(origin)
        if len(origin)!=2 or any(type(x) is not int or abs(x)>1000000 for x in origin):raise ValueError('Canvas origin requires bounded integer pixels')
        return origin

    @staticmethod
    def _source(source):
        source=tuple(source)
        if len(source)!=2 or any(type(x) is not int or not 0<=x<=8192 for x in source):raise ValueError('Invalid Canvas source offset')
        return source

    @staticmethod
    def _scale(scale):
        if type(scale) is not int or scale not in (1,2,3):raise ValueError('Canvas Nearest scale must be 1, 2 or 3')
        return scale

    def _alive(self):
        if get_ident()!=self.thread:raise RuntimeError('Canvas belongs to its creating thread')
        if self.closed or not self.handle:raise RuntimeError('Canvas is closed')
        self.proof._alive()

    def _check(self,result):return self.proof._check(result)

    def _buffer(self,data,n):
        view=memoryview(data)
        if not view.c_contiguous or view.nbytes!=n:raise ValueError('Canvas input must be contiguous with exact byte count')
        view=view.cast('B')
        if view.readonly:
            blob=data if type(data) is bytes else view.tobytes()
            if blob is not data:self.python_peak_copy=max(self.python_peak_copy,n)
            pointer=C.c_char_p(blob);return (view,blob,pointer),C.cast(pointer,C.c_void_p)
        native=(C.c_ubyte*n).from_buffer(view);pointer=C.c_void_p(C.addressof(native));pointer._owner=native
        return (view,native),pointer

    def begin_frame(self):self._alive();self._check(self.dll.gpu_canvas_begin(self.handle))
    def end_frame(self):
        if get_ident()!=self.thread or not self.handle:raise RuntimeError('Canvas end requires its creating thread and live owner')
        self._check(self.dll.gpu_canvas_end(self.handle))
    def reset(self):self._alive();self._check(self.dll.gpu_canvas_reset(self.handle))

    def clear(self,rgba=(0,0,0,0)):
        self._alive();rgba=tuple(rgba)
        if len(rgba)==3:rgba=(*rgba,255)
        if len(rgba)!=4 or any(type(x) is not int or not 0<=x<=255 for x in rgba):raise ValueError('Canvas clear requires RGB(A) bytes')
        self._check(self.dll.gpu_canvas_clear(self.handle,sum(v<<(8*i) for i,v in enumerate(rgba))))

    def _rgba(self,data,size,origin,scale,copy,binary):
        self._alive();w,h=self._size(size);x,y=self._origin(origin);scale=self._scale(scale)
        keep,pointer=self._buffer(data,w*h*4)
        self._check(self.dll.gpu_canvas_rgba(self.handle,pointer,w*h*4,w,h,x,y,scale,copy,int(binary)))

    def upload_rgba(self,data,size,origin=(0,0),scale=1):self._rgba(data,size,origin,scale,1,False)
    def source_over(self,data,size,origin=(0,0),scale=1):self._rgba(data,size,origin,scale,0,False)
    def copy(self,data,size,origin=(0,0),scale=1,*,binary_alpha=False):
        if type(binary_alpha) is not bool:raise ValueError('binary_alpha must be bool')
        self._rgba(data,size,origin,scale,1,binary_alpha)

    @staticmethod
    def _revision(value):
        if type(value) is not int or not 0<value<(1<<64)-1:raise ValueError('Invalid Canvas resource revision')
        return value

    def texture_revision(self,texture):
        self._alive();value=int(self.dll.gpu_canvas_texture_revision(self.handle,texture))
        if value==(1<<64)-1:self._check(0)
        return self._revision(value)

    def source_over_texture(self,texture,revision,size,origin=(0,0),*,source=(0,0),scale=1,add_rgb=(0,0,0)):
        self._alive();w,h=self._size(size);x,y=self._origin(origin);sx,sy=self._source(source);scale=self._scale(scale)
        add_rgb=tuple(add_rgb)
        if len(add_rgb)!=3 or any(type(v) is not int or not 0<=v<=255 for v in add_rgb):raise ValueError('Invalid Canvas additive byte flash')
        self._check(self.dll.gpu_canvas_rgba_texture(self.handle,texture,self._revision(revision),w,h,x,y,sx,sy,scale,0,0,*add_rgb))

    def presentation(self,tint=None,opacity=255):
        from math import isfinite
        colour,k=tint if tint is not None else ((0,0,0),0.)
        if (len(colour)!=3 or any(type(v) is not int or not 0<=v<=255 for v in colour)
                or type(k) not in (int,float) or not isfinite(k) or not 0<=k<=.2
                or type(opacity) is not int or not 0<=opacity<=255):raise ValueError('Invalid presentation tint')
        self._alive();packed=sum(v<<(8*c) for c,v in enumerate(colour))
        self._check(self.dll.gpu_canvas_presentation(self.handle,packed,k,opacity))

    def copy_texture(self,texture,revision,size,origin=(0,0),*,source=(0,0),scale=1,binary_alpha=False):
        self._alive();w,h=self._size(size);x,y=self._origin(origin);sx,sy=self._source(source);scale=self._scale(scale)
        if type(binary_alpha) is not bool:raise ValueError('binary_alpha must be bool')
        self._check(self.dll.gpu_canvas_rgba_texture(self.handle,texture,self._revision(revision),w,h,x,y,sx,sy,scale,1,int(binary_alpha),0,0,0))

    def initialize_texture(self,texture,revision):
        self._alive()
        self._check(self.dll.gpu_canvas_initialize_texture(self.handle,texture,self._revision(revision)))

    def copy_region_to_texture(self,texture,targetRevision,origin,size):
        self._alive();w,h=self._size(size,64);x,y=self._origin(origin)
        self._check(self.dll.gpu_canvas_extract(self.handle,texture,self._revision(targetRevision),x,y,w,h))
        return self.texture_revision(texture)

    def linear_double_patch(self,coeffTRGB,size,origin=(0,0)):
        self._alive();w,h=self._size(size,64);x,y=self._origin(origin)
        keep,pointer=self._buffer(coeffTRGB,w*h*32)
        self._check(self.dll.gpu_canvas_linear(self.handle,pointer,w*h*32,w,h,x,y))

    def linear_gpu_material(self,texture,revision,size,origin=(0,0),*,source=(0,0)):
        self._alive();w,h=self._size(size);x,y=self._origin(origin);sx,sy=self._source(source)
        self._check(self.dll.gpu_canvas_material(self.handle,texture,self._revision(revision),w,h,x,y,sx,sy))

    def visibility(self,mask,size,origin=(0,0)):
        self._alive();w,h=self._size(size);x,y=self._origin(origin);keep,pointer=self._buffer(mask,w*h)
        self._check(self.dll.gpu_canvas_visibility(self.handle,pointer,w*h,w,h,x,y))

    def bloom(self,texture,revision,size,origin=(0,0),scale=1,*,source=(0,0)):
        self._alive();w,h=self._size(size,1036);x,y=self._origin(origin);sx,sy=self._source(source);scale=self._scale(scale)
        self._check(self.dll.gpu_canvas_bloom(self.handle,texture,self._revision(revision),w,h,x,y,sx,sy,scale))

    def rig(self,gpuRig,origin,scale=1,*,waterline=1000000,water_opacity=255):
        self._alive();gpuRig.alive();x,y=self._origin(origin);scale=self._scale(scale)
        if type(waterline) is not int or abs(waterline)>1000000 or type(water_opacity) is not int or not 0<=water_opacity<=255:raise ValueError('Invalid Canvas water mask')
        revision=int(self.dll.gpu_canvas_rig_revision(self.handle,gpuRig.handle))
        if revision==(1<<64)-1:self._check(0)
        self._check(self.dll.gpu_canvas_rig(self.handle,gpuRig.handle,revision,x,y,scale,waterline,water_opacity))

    def present(self,origin=(0,0),scale=1):
        self._alive();x,y=self._origin(origin);self._check(self.dll.gpu_canvas_present(self.handle,x,y,self._scale(scale)))

    def present_rect(self,origin,size):
        self._alive();x,y=self._origin(origin);w,h=self._size(size,limit=16384)
        self._check(self.dll.gpu_canvas_present_rect(self.handle,x,y,w,h))

    def read_qa(self):
        self._alive();data=C.create_string_buffer(self.width*self.height*4)
        self._check(self.dll.gpu_canvas_read_qa(self.handle,data,len(data)));return data.raw

    def metadata(self):
        self._alive();names=('framebuffer_gpu_bytes','upload_coefficient_gpu_bytes','lut_constant_gpu_bytes','native_cpu_owned_bytes',
            'qa_staging_bytes','frame_operations','frame_upload_bytes','dispatches','qa_readbacks','presents','compiled_bytecode_bytes','generating','initialized','poisoned',
            'gpu_texture_extracts','gpu_texture_copies','gpu_texture_transfer_bytes','suppressible_flushes_submitted','suppressible_flushes_skipped')
        result={name:int(self.dll.gpu_canvas_stats(self.handle,i)) for i,name in enumerate(names)}
        if (1<<64)-1 in result.values():self._check(0)
        result.update(python_input_copy_bytes_peak=self.python_peak_copy,double_coefficient_cap_bytes=self.DOUBLE_SCRATCH_BYTES,
            per_frame_upload_cap_bytes=32*1024*1024,per_frame_operation_cap=1024)
        return result

    def close(self):
        if get_ident()!=self.thread:raise RuntimeError('Close Canvas on its creating thread')
        if self.closed:return
        if self.handle:self._check(self.dll.gpu_canvas_free(self.handle));self.handle=None
        self.closed=True

    def __enter__(self):self._alive();return self
    def __exit__(self,*args):self.close()
