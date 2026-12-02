"""Opt-in proof adapter. Pico2D retains its only window, renderer and Present."""
from contextlib import contextmanager
from pathlib import Path
from threading import get_ident
import ctypes as C
import hashlib
import json


def _sdl_path():
    kernel=C.WinDLL('kernel32',use_last_error=True)
    kernel.GetModuleHandleW.restype=C.c_void_p;kernel.GetModuleHandleW.argtypes=[C.c_wchar_p]
    kernel.GetModuleFileNameW.restype=C.c_uint;kernel.GetModuleFileNameW.argtypes=[C.c_void_p,C.c_wchar_p,C.c_uint]
    module=kernel.GetModuleHandleW('SDL2.dll')
    if not module:raise RuntimeError('Existing SDL2.dll is required')
    value=C.create_unicode_buffer(32768);count=kernel.GetModuleFileNameW(module,value,len(value))
    if not count or count>=len(value):raise RuntimeError('Cannot resolve loaded SDL2.dll')
    return Path(value.value)


class SingleDeviceProof:
    """A private injected Engine, never a second D3D device.

    All context work occurs inside frame(). Do not call SDL/Pico2D while the
    guard is active. Use physical 1:1 SDL coordinates; blit scales are 1, 2 or 3.
    Close before Backend. There is no finalizer that might release on a GC thread.
    """
    def __init__(self,backend):
        self.backend=backend;self.thread=get_ident();self.handle=None
        self.closed=False;self.active=False;self.engine_closed=False;self._sdl_state=None
        backend._alive()
        if backend.renderer_name!='direct3d11':raise RuntimeError('Existing SDL direct3d11 renderer is required')
        s=backend.sdl
        for name in ('SDL_RenderFlush','SDL_RenderDrawPoint','SDL_GetRenderTarget','SDL_GetRenderDrawColor','SDL_GetRenderDrawBlendMode'):
            if not callable(getattr(s,name,None)):raise RuntimeError('Missing official SDL API: '+name)
        directory=Path(__file__).with_name('gpu')
        record=json.loads((directory/'build.json').read_text(encoding='utf-8-sig'))
        if record.get('schema')!=1 or record.get('architecture')!='x64':raise RuntimeError('Unsupported bridge build')
        self.provenance={}
        names=('native.cpp','rig_native.h','rig.hlsl','toktogi.hlsl','vfx_native.h','vfx_random.h','physics_native.h',
               'single_device_native.h','single_device.hlsl','toktogi_gpu.dll')
        for name in names:
            actual=hashlib.sha256((directory/name).read_bytes()).hexdigest()
            if record['files'].get(name)!=actual:raise RuntimeError('Single-device source/binary mismatch: '+name)
            self.provenance[name]=actual
        path=_sdl_path();self.provenance['SDL2_path']=str(path)
        with path.open('rb') as library:self.provenance['SDL2_sha256']=hashlib.file_digest(library,'sha256').hexdigest()
        self.dll=C.CDLL(str(directory/'toktogi_gpu.dll'));P,U,I=C.c_void_p,C.c_uint,C.c_int
        signatures={
            'single_device_create':(P,[P,C.c_char_p,U,C.c_char_p,U]),
            'single_device_begin':(I,[P,P,U,U]),'single_device_compute':(I,[P]),
            'single_device_blit':(I,[P,I,I,U]),'single_device_end':(I,[P]),
            'single_device_free':(I,[P]),'single_device_close_engine':(I,[P]),
            'single_device_borrowed_engine':(P,[P]),'gpu_flush_checked':(I,[P]),
            'single_device_context_check':(I,[P]),'single_device_stats':(C.c_uint64,[P,U]),
            'gpu_error':(C.c_char_p,[])}
        for name,(result,args) in signatures.items():
            function=getattr(self.dll,name);function.restype=result;function.argtypes=args
        general=(directory/'toktogi.hlsl').read_bytes();source=(directory/'single_device.hlsl').read_bytes()
        self.handle=self._check(self.dll.single_device_create(C.cast(backend.renderer,P),general,len(general),source,len(source)))

    def _check(self,result):
        if not result:raise RuntimeError(self.dll.gpu_error().decode('utf-8','replace'))
        return result

    def _thread(self):
        if get_ident()!=self.thread:raise RuntimeError('Single-device proof belongs to its creating thread')

    def _alive(self):
        self._thread()
        if self.closed or not self.handle or self.engine_closed:raise RuntimeError('Single-device Engine is closed')
        self.backend._alive()

    def borrowed_engine(self):
        """Borrow the existing Engine; retain this Proof and close the borrower first."""
        self._alive()
        return int(self._check(self.dll.single_device_borrowed_engine(self.handle)))

    def begin_frame(self):
        self._alive()
        if self.active:raise RuntimeError('Nested single-device frame guard')
        b=self.backend;s=b.sdl;r=b.renderer
        if s.SDL_GetRenderTarget(r):raise RuntimeError('Single-device proof requires default SDL target')
        w,h=C.c_int(),C.c_int();b._check(s.SDL_GetRendererOutputSize(r,C.byref(w),C.byref(h)),'single-device output')
        sx,sy=C.c_float(),C.c_float();viewport=s.SDL_Rect()
        s.SDL_RenderGetScale(r,C.byref(sx),C.byref(sy));s.SDL_RenderGetViewport(r,C.byref(viewport))
        if (sx.value,sy.value)!=(1.,1.) or (viewport.x,viewport.y,viewport.w,viewport.h)!=(0,0,w.value,h.value):
            raise RuntimeError('Single-device proof requires physical 1:1 full viewport')
        if not 0<w.value<=4096 or not 0<h.value<=4096:raise RuntimeError('Single-device output exceeds proof cap')
        color=[C.c_uint8() for _ in range(4)];blend=C.c_int();clip=s.SDL_Rect()
        b._check(s.SDL_GetRenderDrawColor(r,*[C.byref(v) for v in color]),'save SDL draw color')
        b._check(s.SDL_GetRenderDrawBlendMode(r,C.byref(blend)),'save SDL blend')
        clipped=bool(s.SDL_RenderIsClipEnabled(r));s.SDL_RenderGetClipRect(r,C.byref(clip))
        self._sdl_state=([v.value for v in color],blend.value,clipped,clip)
        try:
            b._check(s.SDL_RenderFlush(r),'flush previous SDL work')
            b._check(s.SDL_RenderSetClipRect(r,None),'bind point clip')
            b._check(s.SDL_SetRenderDrawBlendMode(r,s.SDL_BLENDMODE_BLEND),'bind point blend')
            b._check(s.SDL_SetRenderDrawColor(r,0,0,0,0),'bind point color')
            b._check(s.SDL_RenderDrawPoint(r,0,0),'bind current SDL target')
            b._check(s.SDL_RenderFlush(r),'flush target-binding point')
            self._check(self.dll.single_device_begin(self.handle,C.cast(r,C.c_void_p),w.value,h.value))
            self.active=True
        except BaseException:
            self._restore_sdl_state();raise
        return self

    def _restore_sdl_state(self):
        saved=self._sdl_state;self._sdl_state=None
        if saved is None:return
        b=self.backend;s=b.sdl;r=b.renderer;color,blend,clipped,clip=saved
        failures=[]
        for call,label in ((lambda:s.SDL_RenderSetClipRect(r,C.byref(clip) if clipped else None),'restore SDL clip'),
                           (lambda:s.SDL_SetRenderDrawColor(r,*color),'restore SDL draw color'),
                           (lambda:s.SDL_SetRenderDrawBlendMode(r,blend),'restore SDL blend')):
            try:b._check(call(),label)
            except Exception as exc:failures.append(exc)
        if failures:raise RuntimeError('SDL logical state restoration failed') from failures[0]

    def end_frame(self):
        self._alive()
        if not self.active:raise RuntimeError('Single-device frame guard is not active')
        try:self._check(self.dll.single_device_end(self.handle))
        finally:
            self.active=False
            self._restore_sdl_state()

    @contextmanager
    def frame(self):
        self.begin_frame()
        try:yield self
        finally:self.end_frame()

    def compute(self):
        self._alive()
        if not self.active:raise RuntimeError('Single-device compute requires frame guard')
        self._check(self.dll.single_device_compute(self.handle))

    def blit(self,origin,scale=1):
        self._alive()
        if not self.active:raise RuntimeError('Single-device blit requires frame guard')
        if len(origin)!=2 or any(type(v) is not int or abs(v)>1000000 for v in origin):raise ValueError('Expected bounded integer origin')
        if type(scale) is not int or scale not in (1,2,3):raise ValueError('Expected integer scale 1..3')
        self._check(self.dll.single_device_blit(self.handle,*origin,scale))

    def metadata(self):
        self._alive()
        names=('texture_bytes','constant_bytes','native_staging_readback_bytes','begins','ends','dispatches','blits','active',
               'target_restore_matches','poisoned','target_format','feature_level','device_flags','compiled_bytecode_bytes','native_object_payload_bytes')
        result={name:int(self.dll.single_device_stats(self.handle,i)) for i,name in enumerate(names)}
        if (1<<64)-1 in result.values():self._check(0)
        return result

    def close_engine(self):
        self._thread()
        if self.closed:raise RuntimeError('Single-device proof is closed')
        if self.active:raise RuntimeError('Cannot close injected Engine during frame')
        self._check(self.dll.single_device_close_engine(self.handle));self.engine_closed=True

    def close(self):
        self._thread()
        if self.closed:return
        if self.active:raise RuntimeError('End single-device frame before close')
        if self.handle:self._check(self.dll.single_device_free(self.handle));self.handle=None
        self.closed=True

    def __enter__(self):self._alive();return self
    def __exit__(self,*exc):self.close()
