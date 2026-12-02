"""One viewport controller. SDL/Pico2D retain window, UI, input and final present."""
import ctypes as C
from contextlib import contextmanager
from PIL import Image
from gpu_renderer import _pixel_source
from gpu_frame import GpuViewport,TextureImage

class CanvasDriver:
    def __init__(self,proof,device):
        self.proof=proof;self.device=device;self.application=None;self.canvas=None
        self.generating=False;self.pending=None;self.current=None;self.closed=False;self._mapping=None
        self.suspended=False;self.last_gpu_modes={}
        self.uploaded_ui_key=None;self.ready=False;self._core_bytes=None;self.qa_staging_bytes=0
        self.landscape_textures=();self.landscape_key=None;self.landscape_bytes=0
        function=proof.dll.gpu_canvas_window;function.restype=C.c_int
        function.argtypes=[C.c_void_p,C.c_void_p,C.c_void_p,C.c_uint,C.c_uint,C.c_uint,C.c_int,C.c_int]
    def begin_scope(self):
        if self.proof.active:return
        b=self.proof.backend;b._alive();s=b.sdl;r=b.renderer
        sx,sy=C.c_float(),C.c_float();viewport=s.SDL_Rect();clip=s.SDL_Rect()
        s.SDL_RenderGetScale(r,C.byref(sx),C.byref(sy));s.SDL_RenderGetViewport(r,C.byref(viewport))
        clipped=bool(s.SDL_RenderIsClipEnabled(r));s.SDL_RenderGetClipRect(r,C.byref(clip))
        expected=tuple(int(v/b.scale) for v in b.viewport)
        standard=(sx.value,sy.value)==(b.scale,b.scale) and (viewport.x,viewport.y,viewport.w,viewport.h)==expected
        self._mapping=(sx.value,sy.value,viewport,clipped,clip,standard)
        b._check(s.SDL_RenderFlush(r),'flush before GPU mapping')
        try:
            b._check(s.SDL_RenderSetScale(r,1,1),'GPU physical scale')
            b._check(s.SDL_RenderSetViewport(r,None),'GPU physical viewport')
            b._check(s.SDL_RenderSetClipRect(r,None),'GPU physical clip')
            self.proof.begin_frame()
        except BaseException:self._restore_mapping();raise
    def _restore_mapping(self):
        saved=self._mapping;self._mapping=None
        if saved is None:return
        sx,sy,viewport,clipped,clip,standard=saved;b=self.proof.backend;s=b.sdl;r=b.renderer
        if standard:b._mapping() # Its physical rectangle preserves odd letterbox offsets lost by SDL's integer logical getter.
        else:
            b._check(s.SDL_RenderSetScale(r,sx,sy),'restore GPU scale')
            b._check(s.SDL_RenderSetViewport(r,C.byref(viewport)),'restore GPU viewport')
        b._check(s.SDL_RenderSetClipRect(r,C.byref(clip) if clipped else None),'restore GPU clip')
    def end_scope(self):
        try:
            if self.proof.active:self.proof.end_frame()
        finally:self._restore_mapping()
    def eligible(self,view,game):
        app=self.application;b=self.proof.backend
        fx_terminal=getattr(game,'presentation_fx',None) is not None and game.run in ('Cleared','Paused','Failed')
        if self.suspended or not app or app.scene!='game' or app.stage_menu.visible or (game.run!='Playing' and not fx_terminal) or getattr(view,'verify_fx_visibility',False):return False
        if b.presentation_box is None and b.scale not in (1.,2.,3.):return False
        story=getattr(view,'story',None)
        # Initial blackout owns a whole-screen Pause label outside the cached HUD pieces.
        if story and story.active and story.time<1.2:return False
        return True
    def view_mode(self,view,gpu):
        previous=self.last_gpu_modes.get(id(view))
        if previous is not None and previous!=gpu:
            for _,image in getattr(view,'water_leaf_cache',{}).values():image.close()
            if hasattr(view,'water_leaf_cache'):view.water_leaf_cache.clear()
            painter=view.water_painter
            painter.material_cache.clear();painter.frame_materials.clear();painter.material_pending=None
            for image in painter.composites.values():image.close()
            painter.composites.clear();painter.leaf_slots.clear()
        self.last_gpu_modes[id(view)]=gpu
    def begin(self,size):
        if self.closed or self.generating:raise RuntimeError('GPU viewport generation state is invalid')
        from gpu_canvas import GpuCanvas
        if self.canvas is None:
            self.end_scope()
            self.canvas=GpuCanvas(self.proof,tuple(size))
        elif self.canvas.size!=tuple(size):raise ValueError('GPU viewport size changed without reset')
        self.begin_scope()
        self.canvas.begin_frame();self.generating=True;self.pending=None
    def viewport(self,background,qa=False):
        if not self.generating:raise RuntimeError('GPU generation must start before scene preparation')
        self.canvas.upload_rgba(_pixel_source(background),background.size)
        self.current=GpuViewport(self.canvas,background.size,qa_allowed=qa);return self.current
    def release_landscape(self):
        for texture in self.landscape_textures:self.device.release(texture)
        self.landscape_textures=();self.landscape_key=None;self.landscape_bytes=0
    def release_optional_memory(self):
        if self.current is not None or self.pending is not None:return 0
        size=self.landscape_bytes
        self.release_landscape()
        return size
    def landscape_view(self,data,x,y,px,py,size):
        if not self.generating:raise RuntimeError('GPU landscape requires active generation')
        far,fs,middle,ms=data;w,h=size;fx,fy=-px,-py
        if min(x,y,fx,fy)<0 or x+w>ms[0] or y+h>ms[1] or fx+w>fs[0] or fy+h>fs[1]:return None
        if any(type(blob) is not bytes or len(blob)!=shape[0]*shape[1]*4 for blob,shape in ((far,fs),(middle,ms))):raise ValueError('Immutable landscape byte count')
        if sum(map(len,(far,middle)))>32*1024*1024:raise ValueError('Immutable landscape source budget')
        if not self.landscape_textures:
            painter=getattr(getattr(self.application,'play_view',None),'water_painter',None)
            cost=w*h*8
            if painter:
                from water_physics import WaterFatal
                try:painter.memory_guard(cost)
                except WaterFatal as error:
                    if str(error)=='E01 render memory budget':return None
                    raise
            allocated=[]
            try:
                for _ in range(2):allocated.append(self.device.texture(size,readonly=True))
            except BaseException:
                for texture in allocated:self.device.release(texture)
                raise
            self.landscape_textures=tuple(allocated);self.landscape_bytes=cost
        key=(data,x,y,px,py,tuple(size))
        if key!=self.landscape_key:
            for texture,blob,shape,origin in zip(self.landscape_textures,(far,middle),(fs,ms),((fx,fy),(x,y))):
                self.device.check(self.proof.dll.gpu_canvas_window(self.canvas.handle,texture,blob,len(blob),*shape,*origin))
            self.landscape_key=key
        first,second=self.landscape_textures
        self.canvas.initialize_texture(first,self.canvas.texture_revision(first))
        self.canvas.source_over_texture(second,self.canvas.texture_revision(second),size)
        self.current=GpuViewport(self.canvas,size);return self.current
    def texture_image(self,texture,size,source=(0,0),add_rgb=(0,0,0)):
        if not self.generating:raise RuntimeError('GPU texture view requires active generation')
        return TextureImage(self.device,texture,self.canvas.texture_revision(texture),tuple(size),tuple(source),tuple(add_rgb))
    def finish_view(self,frame,screen,view):
        if frame is not self.current or not self.generating:raise RuntimeError('Mismatched GPU viewport')
        frame.flush()
        self.pending=(screen,view);self.current=None
    def finish_generation(self):
        if not self.generating:return
        if self.current is not None:raise RuntimeError('GPU viewport did not finish')
        if self.pending is None:raise RuntimeError('GPU viewport has no display owner')
        screen,view=self.pending
        from play_view import FIELD
        story=getattr(view,'story',None)
        parts=(getattr(view,'overlay_parts',()) if story and story.active else getattr(view,'hud_parts',None))
        # Current stage/story overlays expose their owned immutable pieces. Scan only pieces crossing FIELD.
        if parts is not None:
            for image,at in parts:
                box=(max(FIELD.x,at[0]),max(FIELD.y,at[1]),min(FIELD.right,at[0]+image.width),min(FIELD.bottom,at[1]+image.height))
                if box[0]>=box[2] or box[1]>=box[3]:continue
                with image.crop((box[0]-at[0],box[1]-at[1],box[2]-at[0],box[3]-at[1])) as tile:
                    self.canvas.copy(tile.tobytes(),tile.size,(box[0]-FIELD.x,box[1]-FIELD.y),binary_alpha=True)
        else:
            with screen.crop((FIELD.x,FIELD.y,FIELD.right,FIELD.bottom)) as overlay:
                box=overlay.getbbox()
                if box:
                    with overlay.crop(box) as tile:self.canvas.copy(tile.tobytes(),tile.size,box[:2],binary_alpha=True)
        screen.paste((0,0,0,0),(FIELD.x,FIELD.y,FIELD.right,FIELD.bottom))
        self.canvas.end_frame();self.generating=False
    def ui_key(self):
        if not self.pending:return None
        screen,view=self.pending;story=getattr(view,'story',None)
        if story and story.active:stamp=('story',getattr(view,'overlay_key',None))
        elif hasattr(view,'hud_key'):stamp=('stage',view.hud_key)
        else:return None
        return id(screen),id(view),screen.size,stamp
    def native_pass(self):
        if self.pending is None:return
        from play_view import FIELD
        b=self.proof.backend;scale=int(b.scale)
        origin=(b.viewport[0]+FIELD.x*scale,b.viewport[1]+FIELD.y*scale)
        self.begin_scope()
        try:
            if b.presentation_box is not None:
                x,y,w,h=b.presentation_destination();self.canvas.present_rect((x,y),(w,h))
            else:self.canvas.present(origin,scale)
        finally:self.end_scope()
        self.pending=None;self.ready=True
    @contextmanager
    def suspend(self):
        previous=self.suspended;self.suspended=True;self.ready=False
        try:yield
        finally:self.finish_generation();self.end_scope();self.suspended=previous;self.pending=None
    def owned_memory(self):
        if self.canvas is None:return 0
        if self._core_bytes is None:
            m=self.canvas.metadata();p=self.proof.metadata()
            self._core_bytes=(m['framebuffer_gpu_bytes']+m['upload_coefficient_gpu_bytes']+m['lut_constant_gpu_bytes']+
                m['native_cpu_owned_bytes']+4*self.canvas.width*self.canvas.height+m['compiled_bytecode_bytes']+
                p['native_object_payload_bytes']+p['compiled_bytecode_bytes'])
            if self._core_bytes>32*1024*1024:raise RuntimeError('GPU common frame memory budget')
        return self._core_bytes+self.qa_staging_bytes+self.landscape_bytes
    def upload_scratch(self):
        return 0 if self.canvas is None else max(4*1024*1024,8*self.canvas.width*self.canvas.height+256*1024)
    @contextmanager
    def capture_reservation(self,screen_size):
        # Disposable upload cache is not needed by the completed framebuffer snapshot.
        self.release_landscape()
        painter=getattr(getattr(self.application,'play_view',None),'water_painter',None)
        if painter:
            pixels=self.canvas.width*self.canvas.height
            # Caller-owned output + native read/immutable bytes + lazy GPU staging; checked before allocation.
            extra=8*pixels+4*screen_size[0]*screen_size[1]+(4*pixels+4 if not self.qa_staging_bytes else 0)
            painter.memory_guard(extra)
        try:yield
        finally:
            if painter:painter.memory_guard()
    def capture_viewport(self):
        if self.canvas is None or self.generating:raise RuntimeError('No completed GPU viewport to capture')
        self.begin_scope()
        try:
            raw=self.canvas.read_qa();self.qa_staging_bytes=4*self.canvas.width*self.canvas.height+4
            return Image.frombytes('RGBA',self.canvas.size,raw)
        finally:self.end_scope()
    def close(self):
        if self.closed:return
        if self.generating:
            if self.current:self.current.close();self.current=None
            self.canvas.end_frame();self.generating=False
        self.end_scope()
        self.release_landscape()
        if self.canvas:self.canvas.close();self.canvas=None
        self.closed=True;self.application=None;self.pending=None
