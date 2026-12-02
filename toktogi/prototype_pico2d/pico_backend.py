"""Pinned Pico2D 1.5.1 renderer adapter; importing this module opens no device."""
from collections import OrderedDict
import ctypes
import importlib
from importlib.metadata import version
import math
import os
from game_font import resolve_font
import threading


PLAY_CLEAR = (99, 108, 112)
_active = None


def _nearest_fallback(raw,size,output,outsize,source,destination,*,flatten=False):
    """Owned RGBA fallback with the native pixel-center/tie and flatten rules."""
    sw,sh=size;ow,oh=outsize;sx,sy,w,h=source;dx,dy,dw,dh=destination
    data=memoryview(raw).cast('B');target=memoryview(output).cast('B')
    x0=max(0,dx);x1=min(ow,dx+dw);last=None;row=None
    xs=[sx+((2*(x-dx)+1)*w-1)//(2*dw) for x in range(x0,x1)]
    for y in range(max(0,dy),min(oh,dy+dh)):
        iy=sy+((2*(y-dy)+1)*h-1)//(2*dh)
        if iy!=last:
            row=bytearray(4*len(xs))
            for j,ix in enumerate(xs):
                pixel=data[(iy*sw+ix)*4:(iy*sw+ix)*4+4];alpha=pixel[3]
                if flatten:
                    row[j*4:j*4+4]=bytes((*((pixel[c]*alpha+PLAY_CLEAR[c]*(255-alpha)+127)//255 for c in range(3)),255))
                else:row[j*4:j*4+4]=pixel
            last=iy
        offset=(y*ow+x0)*4;target[offset:offset+len(row)]=row


class Backend:
    TEXT_LIMIT = 512
    TEXT_BYTES = 32 * 1024 * 1024
    FONT_LIMIT = 16

    def __init__(self, width=1280, height=744, font_path=None, *, visible=True, renderer_driver=None):
        if any(type(v) is not int or not 0 < v <= 4096 for v in (width, height)):
            raise ValueError("canvas dimensions must be integers in [1, 4096]")
        self.width, self.height = self.size = width, height
        self.thread = threading.get_ident()
        self.closed = False
        self.canvas_started = False
        self.shown = False
        self.visible = visible
        self.renderer_driver=renderer_driver;self.frame_controller=None
        self.presentation_box=None;self.show_info=False;self.protected_boxes=()
        self.image = None
        self.fonts, self.texts = OrderedDict(), OrderedDict()
        self.text_bytes = 0
        self.text_queue = []
        self.frame_task = None
        self.avrt = None
        self.frame_scheduling = {'task':'Games','enabled':False,'error':0}
        self.font_path = resolve_font(font_path)
        try:
            self._open()
        except BaseException:
            self.close()
            raise

    def begin_frames(self):
        """Register the render thread after loading, then release its task on close."""
        self._alive()
        if self.frame_task is not None:
            return
        try:
            self.avrt = ctypes.WinDLL('avrt',use_last_error=True)
            self.avrt.AvSetMmThreadCharacteristicsW.argtypes = (
                ctypes.c_wchar_p,ctypes.POINTER(ctypes.c_ulong))
            self.avrt.AvSetMmThreadCharacteristicsW.restype = ctypes.c_void_p
            self.avrt.AvRevertMmThreadCharacteristics.argtypes = (ctypes.c_void_p,)
            index = ctypes.c_ulong()
            self.frame_task = self.avrt.AvSetMmThreadCharacteristicsW('Games',ctypes.byref(index))
            self.frame_scheduling.update(enabled=bool(self.frame_task),
                                         error=0 if self.frame_task else ctypes.get_last_error())
        except OSError as error:
            self.frame_scheduling['error'] = str(error)

    def _check(self, result, stage):
        if result < 0:
            error = self.sdl.SDL_GetError().decode("utf-8", "replace")
            raise RuntimeError(f"{stage}: {error}")
        return result

    def _pointer(self, pointer, stage):
        if not pointer:
            self._check(-1, stage)
        return pointer

    def _alive(self):
        if self.closed:
            raise RuntimeError("Pico2D backend is closed")
        if threading.get_ident() != self.thread:
            raise RuntimeError("Pico2D calls must stay on the canvas thread")

    def _open(self):
        global _active
        if _active is not None:
            raise RuntimeError("only one Pico2D canvas may be active")
        if version("pico2d") != "1.5.1":
            raise RuntimeError("this adapter requires pico2d==1.5.1")
        import sdl2dll  # Select the packaged SDL libraries before importing PySDL2.
        import sdl2
        import sdl2.sdlttf as ttf
        self.sdl, self.ttf = sdl2, ttf
        self.pico = importlib.import_module("pico2d.pico2d")
        sdl, pico = self.sdl, self.pico
        native_version = sdl.SDL_version()
        sdl.SDL_GetVersion(ctypes.byref(native_version))
        if native_version.major != 2:
            raise RuntimeError("Pico2D requires SDL2")
        for name in ("SDL_SetTextureScaleMode", "SDL_GetTextureScaleMode",
                     "SDL_LockTexture", "SDL_GetRendererOutputSize"):
            if not callable(getattr(sdl, name, None)):
                raise RuntimeError(f"required SDL function missing: {name}")
        if getattr(pico, "renderer", None) or getattr(pico, "window", None):
            raise RuntimeError("an external Pico2D canvas already exists")
        # Bootstrap hint; create_renderer selects output independently of material compute.
        sdl.SDL_SetHint(b"SDL_RENDER_DRIVER", b"direct3d11")
        if os.name=='nt':
            sdl.SDL_SetHint(sdl.SDL_HINT_WINDOWS_DPI_AWARENESS,b'permonitorv2')
            sdl.SDL_SetHint(sdl.SDL_HINT_WINDOWS_DPI_SCALING,b'1')
        sdl.SDL_SetHint(sdl.SDL_HINT_RENDER_SCALE_QUALITY,b'0')
        _active = self
        pico.renderer, pico.window, pico.audio_on = None, None, False
        names = ("SDL_Init", "IMG_Init", "TTF_Init", "SDL_CreateWindow",
                 "SDL_CreateRenderer", "clear_canvas")
        originals = {name: getattr(pico, name) for name in names}

        def init(flags):
            # Pico2D's mixer handles optional audio failure separately.
            return self._check(originals["SDL_Init"](flags & ~sdl.SDL_INIT_AUDIO), "SDL_Init")

        def image_init(flags):
            result = originals["IMG_Init"](flags)
            if not result & pico.IMG_INIT_PNG:
                self._check(-1, "IMG_Init(PNG)")
            return result

        def create_window(title, x, y, w, h, flags):
            flags = (flags & ~sdl.SDL_WINDOW_SHOWN) | sdl.SDL_WINDOW_HIDDEN | sdl.SDL_WINDOW_ALLOW_HIGHDPI
            return self._pointer(originals["SDL_CreateWindow"](title, x, y, w, h, flags), "SDL_CreateWindow")

        def create_renderer(window, index, flags):
            renderer=None
            if self.renderer_driver:
                requested=self.renderer_driver.encode('ascii')
                info=sdl.SDL_RendererInfo();selected=None
                for number in range(sdl.SDL_GetNumRenderDrivers()):
                    if sdl.SDL_GetRenderDriverInfo(number,ctypes.byref(info))==0 and info.name==requested:selected=number;break
                if selected is None:raise RuntimeError('Requested SDL renderer unavailable: '+self.renderer_driver)
                return self._pointer(originals['SDL_CreateRenderer'](window,selected,flags),'SDL_CreateRenderer(explicit)')
            if sdl.SDL_GetCurrentVideoDriver()==b'windows' and not os.environ.get('SDL_RENDER_DRIVER'):
                available=set();candidate=sdl.SDL_RendererInfo()
                for number in range(sdl.SDL_GetNumRenderDrivers()):
                    if sdl.SDL_GetRenderDriverInfo(number,ctypes.byref(candidate))==0:available.add(candidate.name)
                # Software output avoids the second GPU API's Present stalls; material compute remains D3D11.
                for driver in (b'software',b'opengl',b'direct3d',b'direct3d11'):
                    if driver in available:
                        sdl.SDL_SetHint(b'SDL_RENDER_DRIVER',driver)
                        renderer=originals['SDL_CreateRenderer'](window,index,sdl.SDL_RENDERER_SOFTWARE if driver==b'software' else flags)
                        if renderer:break
            else:
                renderer=originals['SDL_CreateRenderer'](window,index,flags)
            if not renderer:
                if not os.environ.get('SDL_RENDER_DRIVER'):sdl.SDL_SetHint(b'SDL_RENDER_DRIVER',b'software')
                renderer=originals['SDL_CreateRenderer'](window,index,sdl.SDL_RENDERER_SOFTWARE)
            return self._pointer(renderer, "SDL_CreateRenderer")

        def clear():
            self._pointer(pico.renderer, "initial renderer")
            self._check(sdl.SDL_SetRenderDrawColor(pico.renderer, *PLAY_CLEAR, 255), "initial color")
            self._check(sdl.SDL_RenderClear(pico.renderer), "initial clear")

        replacements = dict(SDL_Init=init, IMG_Init=image_init,
                            TTF_Init=lambda: self._check(originals["TTF_Init"](), "TTF_Init"),
                            SDL_CreateWindow=create_window, SDL_CreateRenderer=create_renderer,
                            clear_canvas=clear)
        self.canvas_started = True
        try:
            for name, function in replacements.items():
                setattr(pico, name, function)
            pico.open_canvas(self.width, self.height, sync=False)
            pico.hide_lattice()
        finally:
            for name, function in originals.items():
                setattr(pico, name, function)
        self.window, self.renderer = pico.window, pico.renderer
        self.driver = sdl.SDL_GetCurrentVideoDriver().decode("utf-8", "replace")
        info = sdl.SDL_RendererInfo()
        self._check(sdl.SDL_GetRendererInfo(self.renderer, ctypes.byref(info)), "SDL_GetRendererInfo")
        self.renderer_name = info.name.decode("utf-8", "replace")
        print(f'Toktogi SDL output: {self.renderer_name}; driver: {self.driver}; '
              f'accelerated: {bool(info.flags & sdl.SDL_RENDERER_ACCELERATED)}')
        self.texture_limit = (info.max_texture_width, info.max_texture_height)
        sdl.SDL_SetWindowTitle(self.window, "Toktogi · Pico2D".encode("utf-8"))
        destroy = sdl.SDL_DestroyTexture

        class OwnedImage(pico.Image):
            def close(image):
                texture, image.texture = getattr(image, "texture", None), None
                if texture:
                    destroy(texture)

            __del__ = close

        self.Image = OwnedImage
        self.present_layers={}
        self.frame_upload=None
        if self.renderer_name=='software':
            from gpu_device import FrameUpload
            try:self.frame_upload=FrameUpload(PLAY_CLEAR)
            except (OSError,RuntimeError) as error:print('Native pixel upload unavailable:',error)
        self.nearest_upload=self.frame_upload
        if self.nearest_upload is None and self.renderer_name!='software':
            try:self.nearest_upload=__import__('gpu_device').FrameUpload(PLAY_CLEAR)
            except (OSError,RuntimeError) as error:print('Native Nearest unavailable:',error)
        self.upload_mode='BGRA' if self.frame_upload else 'RGBA'
        self.pixel_format=sdl.SDL_PIXELFORMAT_BGRA32 if self.frame_upload else sdl.SDL_PIXELFORMAT_RGBA32
        texture = self._pointer(sdl.SDL_CreateTexture(self.renderer, self.pixel_format,
                                                    sdl.SDL_TEXTUREACCESS_STREAMING, *self.size),
                                "SDL_CreateTexture(streaming)")
        self.image = OwnedImage(texture)
        fmt, access, w, h = ctypes.c_uint32(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        self._check(sdl.SDL_QueryTexture(texture, ctypes.byref(fmt), ctypes.byref(access),
                                        ctypes.byref(w), ctypes.byref(h)), "SDL_QueryTexture")
        if (fmt.value, access.value, w.value, h.value) != (self.pixel_format,
                                                        sdl.SDL_TEXTUREACCESS_STREAMING, *self.size):
            raise RuntimeError("renderer did not create the requested streaming texture")
        self._texture_settings(texture)
        if self.frame_upload:self._check(sdl.SDL_SetTextureBlendMode(texture,sdl.SDL_BLENDMODE_NONE),'flattened frame blend')
        self.refresh_coordinates()
        self._font(16)

    def _texture_settings(self, texture):
        sdl = self.sdl
        self._check(sdl.SDL_SetTextureScaleMode(texture, sdl.SDL_ScaleModeNearest), "texture Nearest")
        mode = ctypes.c_int()
        self._check(sdl.SDL_GetTextureScaleMode(texture, ctypes.byref(mode)), "query Nearest")
        if mode.value != sdl.SDL_ScaleModeNearest:
            raise RuntimeError("renderer does not support Nearest textures")
        self._check(sdl.SDL_SetTextureBlendMode(texture, sdl.SDL_BLENDMODE_BLEND), "straight alpha")
        self._check(sdl.SDL_SetTextureColorMod(texture, 255, 255, 255), "texture RGB modulation")
        self._check(sdl.SDL_SetTextureAlphaMod(texture, 255), "texture alpha modulation")

    def _mapping(self):
        sdl = self.sdl
        self._check(sdl.SDL_RenderSetScale(self.renderer, 1.0, 1.0), "reset renderer scale")
        rect = sdl.SDL_Rect(*self.viewport)
        self._check(sdl.SDL_RenderSetViewport(self.renderer, ctypes.byref(rect)), "renderer viewport")
        self._check(sdl.SDL_RenderSetScale(self.renderer, self.scale, self.scale), "renderer scale")

    def refresh_coordinates(self):
        self._alive()
        sdl = self.sdl
        ww, wh, ow, oh = (ctypes.c_int() for _ in range(4))
        sdl.SDL_GetWindowSize(self.window, ctypes.byref(ww), ctypes.byref(wh))
        self._check(sdl.SDL_GetRendererOutputSize(self.renderer, ctypes.byref(ow), ctypes.byref(oh)),
                    "renderer output size")
        if min(ww.value, wh.value, ow.value, oh.value) <= 0:
            raise RuntimeError("window/renderer dimensions are not positive")
        self.window_size, self.output_size = (ww.value, wh.value), (ow.value, oh.value)
        self.scale = min(ow.value / self.width, oh.value / self.height)
        vw, vh = round(self.width * self.scale), round(self.height * self.scale)
        self.viewport = ((ow.value - vw) // 2, (oh.value - vh) // 2, vw, vh)
        self._mapping()

    def logical_point(self, point):
        self._alive()
        x, y = point
        if self.presentation_box is not None:
            left,top,w,h=self.presentation_box;dx,dy,dw,dh=self.presentation_destination()
            return (left+(x*self.output_size[0]/self.window_size[0]-dx)*w/dw,
                    top+(y*self.output_size[1]/self.window_size[1]-dy)*h/dh)
        return ((x * self.output_size[0] / self.window_size[0] - self.viewport[0]) / self.scale,
                (y * self.output_size[1] / self.window_size[1] - self.viewport[1]) / self.scale)

    def set_presentation(self,box=None,*,info=False):
        if box is not None:
            box=tuple(box)
            if (len(box)!=4 or any(type(v) is not int for v in box) or min(box[:2])<0
                    or min(box[2:])<=0 or box[0]+box[2]>self.width or box[1]+box[3]>self.height):
                raise ValueError('Presentation box must be inside the logical canvas')
        self.presentation_box=box;self.show_info=bool(info)

    def presentation_destination(self):
        _,_,w,h=self.presentation_box;ow,oh=self.output_size
        scale=min(max(ow/w,oh/h),ow/min(w,224),oh/min(h,224));dw,dh=round(w*scale),round(h*scale)
        return (ow-dw)//2,(oh-dh)//2,dw,dh

    def visible_field(self):
        _,_,w,h=self.presentation_box;ow,oh=self.output_size;dx,dy,dw,dh=self.presentation_destination()
        return max(0.,-dx*w/dw),max(0.,-dy*h/dh),min(float(w),(ow-dx)*w/dw),min(float(h),(oh-dy)*h/dh)

    def information_clips(self,box):
        left,top,w,h=self.presentation_box;dx,dy,dw,dh=self.presentation_destination()
        clips=[box]
        for a,b,c,d in self.protected_boxes:
            px0=math.floor(dx+(a-left)*dw/w);py0=math.floor(dy+(b-top)*dh/h)
            px1=math.ceil(dx+(c-left)*dw/w);py1=math.ceil(dy+(d-top)*dh/h)
            next_clips=[]
            for x,y,cw,ch in clips:
                x1,y1=x+cw,y+ch;a,b,c,d=max(x,px0),max(y,py0),min(x1,px1),min(y1,py1)
                if a>=c or b>=d:next_clips.append((x,y,cw,ch));continue
                for region in ((x,y,cw,b-y),(x,d,cw,y1-d),(x,b,a-x,d-b),(c,b,x1-c,d-b)):
                    if min(region[2:])>0:next_clips.append(region)
            clips=next_clips
        return clips

    def set_text_input(self, active, rect=None):
        self._end_gpu_frame()
        self._alive()
        if active:
            if rect is not None:
                x, y, w, h = rect
                if not all(math.isfinite(v) for v in rect) or min(w, h) <= 0:
                    raise ValueError("text input rectangle must be finite and positive")
                sx, sy = (self.window_size[i] / self.output_size[i] for i in range(2))
                native_rect = self.sdl.SDL_Rect(round((x * self.scale + self.viewport[0]) * sx),
                                               round((y * self.scale + self.viewport[1]) * sy),
                                               max(1, round(w * self.scale * sx)),
                                               max(1, round(h * self.scale * sy)))
                self.sdl.SDL_SetTextInputRect(ctypes.byref(native_rect))
            self.sdl.SDL_StartTextInput()
        else:
            self.sdl.SDL_StopTextInput()

    def _font(self, size):
        if size not in self.fonts:
            font = self.pico.load_font(str(self.font_path), size)
            self.fonts[size] = font
            for character in "톡토기0123456789←→↑↓":
                if not self.ttf.TTF_GlyphIsProvided32(font.font, ord(character)):
                    raise RuntimeError(f"font lacks required glyph {character!r}: {self.font_path}")
            while len(self.fonts) > self.FONT_LIMIT:
                _, old = self.fonts.popitem(last=False)
                self.ttf.TTF_CloseFont(old.font)
                old.font = None
        self.fonts.move_to_end(size)
        return self.fonts[size]

    def draw_text(self, text, x, y, size=16, color=(219, 232, 218), center=False):
        self._alive()
        if not isinstance(text, str) or len(text) > 1000 or "\0" in text:
            raise ValueError("text must contain at most 1000 characters and no NUL")
        if type(size) is not int or not 8 <= size <= 64:
            raise ValueError("font size must be an integer in [8, 64]")
        if not all(math.isfinite(v) for v in (x, y)):
            raise ValueError("text position must be finite")
        color = tuple(color)
        if len(color) != 3 or any(type(v) is not int or not 0 <= v <= 255 for v in color):
            raise ValueError("text color must be three bytes")
        if text:
            self.text_queue.append((text, x, y, size, color, center))

    def _label(self, text, size, color):
        key = (text, size, color)
        if key not in self.texts:
            font = self._font(size)
            surface = self._pointer(self.ttf.TTF_RenderUTF8_Blended(
                font.font, text.encode("utf-8"), self.sdl.SDL_Color(*color, 255)), "TTF_RenderUTF8_Blended")
            try:
                w, h = surface.contents.w, surface.contents.h
                cost = w * h * 4
                if cost > self.TEXT_BYTES or any(limit and actual > limit for actual, limit in
                                                zip((w, h), self.texture_limit)):
                    raise ValueError("text texture exceeds renderer/cache limits")
                texture = self._pointer(self.sdl.SDL_CreateTextureFromSurface(self.renderer, surface),
                                        "SDL_CreateTextureFromSurface(text)")
            finally:
                self.sdl.SDL_FreeSurface(surface)
            image = self.Image(texture)
            try:
                self._texture_settings(texture)
            except BaseException:
                image.close()
                raise
            self.texts[key] = image
            self.text_bytes += cost
            while len(self.texts) > self.TEXT_LIMIT or self.text_bytes > self.TEXT_BYTES:
                _, old = self.texts.popitem(last=False)
                self.text_bytes -= old.w * old.h * 4
                old.close()
        self.texts.move_to_end(key)
        return self.texts[key]

    def _end_gpu_frame(self):
        controller=getattr(self,'frame_controller',None)
        if controller:controller.finish_generation();controller.end_scope()

    def prepare_text(self):
        """Warm queued native labels during loading without displaying a viewer frame."""
        self._alive()
        self._end_gpu_frame()
        for text, _, _, size, color, _ in self.text_queue:
            self._label(text,size,color)
        self.text_queue.clear()

    def _nearest_layer(self,key,raw,rectangles):
        s=self.sdl;size=self.output_size
        old=self.present_layers.get(key)
        if old is None or old[0]!=size:
            if old:s.SDL_DestroyTexture(old[1])
            texture=self._pointer(s.SDL_CreateTexture(self.renderer,s.SDL_PIXELFORMAT_RGBA32,s.SDL_TEXTUREACCESS_STREAMING,*size),'physical layer')
            self._check(s.SDL_SetTextureBlendMode(texture,s.SDL_BLENDMODE_BLEND),'physical layer alpha')
            old=(size,texture,ctypes.create_string_buffer(size[0]*size[1]*4));self.present_layers[key]=old
        size,texture,buffer=old
        if key=='info' or any(dst[0]>0 or dst[1]>0 for _,dst in rectangles):ctypes.memset(buffer,0,len(buffer))
        nearest=self.nearest_upload.nearest if self.nearest_upload else _nearest_fallback
        for src,dst in rectangles:nearest(raw,self.size,buffer,size,src,dst,flatten=key=='world')
        self._check(s.SDL_UpdateTexture(texture,None,buffer,size[0]*4),'physical layer upload')
        return texture

    def present(self, image, capture=False, *, unchanged=False):
        self._alive()
        if image.mode != "RGBA" or image.size != self.size:
            raise ValueError(f"present requires RGBA image of size {self.size}")
        self._end_gpu_frame()
        controller=getattr(self,'frame_controller',None);ui_key=controller.ui_key() if controller else None
        if ui_key is not None:unchanged=ui_key==controller.uploaded_ui_key
        sdl = self.sdl
        if not unchanged or not getattr(self,'uploaded',False):
            raw = image.rgba_source() if hasattr(image,'rgba_source') else image.tobytes()
            row_bytes = self.width * 4
            if len(raw) != row_bytes * self.height:
                raise ValueError("RGBA byte count differs from canvas dimensions")
            pixels, pitch = ctypes.c_void_p(), ctypes.c_int()
            self._check(sdl.SDL_LockTexture(self.image.texture, None, ctypes.byref(pixels),
                                           ctypes.byref(pitch)), "SDL_LockTexture")
            try:
                if not pixels.value or pitch.value < row_bytes:
                    raise RuntimeError(f"invalid locked texture pointer/pitch: {pitch.value}")
                source = ctypes.c_char_p(raw) if isinstance(raw,bytes) else raw
                source_address = ctypes.cast(source, ctypes.c_void_p).value
                if self.frame_upload:
                    self.frame_upload.copy(raw,pixels,pitch.value,self.size)
                elif pitch.value == row_bytes:
                    ctypes.memmove(pixels.value, source_address, len(raw))
                else:
                    for row in range(self.height):
                        ctypes.memmove(pixels.value + row * pitch.value, source_address + row * row_bytes, row_bytes)
            finally:
                sdl.SDL_UnlockTexture(self.image.texture)
            self.uploaded=True
        clip = sdl.SDL_Rect()
        clipped = sdl.SDL_RenderIsClipEnabled(self.renderer)
        sdl.SDL_RenderGetClipRect(self.renderer, ctypes.byref(clip))
        queue, self.text_queue = self.text_queue, []
        try:
            self._check(sdl.SDL_RenderSetClipRect(self.renderer, None), "clear frame clip")
            self._check(sdl.SDL_SetRenderDrawColor(self.renderer, *PLAY_CLEAR, 255), "frame color")
            self._check(sdl.SDL_RenderClear(self.renderer), "frame clear")
            if self.presentation_box is None:
                if not float(self.scale).is_integer():
                    self._check(sdl.SDL_RenderSetScale(self.renderer,1,1),'fractional output scale')
                    self._check(sdl.SDL_RenderSetViewport(self.renderer,None),'fractional output viewport')
                    raw=image.rgba_source() if hasattr(image,'rgba_source') else image.tobytes()
                    texture=self._nearest_layer('world',raw,[((0,0,*self.size),self.viewport)])
                    self._check(sdl.SDL_RenderCopy(self.renderer,texture,None,None),'fractional canonical frame')
                    self._mapping()
                else:self.image.draw_to_origin(0, 0, *self.size)
            else:
                self._check(sdl.SDL_RenderSetScale(self.renderer,1,1),'presentation scale')
                self._check(sdl.SDL_RenderSetViewport(self.renderer,None),'presentation viewport')
                if not controller or controller.pending is None:
                    raw=image.rgba_source() if hasattr(image,'rgba_source') else image.tobytes()
                    texture=self._nearest_layer('world',raw,[(self.presentation_box,self.presentation_destination())])
                    self._check(sdl.SDL_RenderCopy(self.renderer,texture,None,None),'canonical viewport fill')
            if controller:controller.native_pass()
            if self.presentation_box is not None and self.show_info:
                left,top,w,h=self.presentation_box;ow,oh=self.output_size
                rectangles=[]
                for sy,height,dy in ((0,top,0),(top+h,self.height-top-h,None)):
                    if height:
                        dh=round(height*ow/w)
                        rectangles.append(((left,sy,w,height),(0,oh-dh if dy is None else dy,ow,dh)))
                raw=image.rgba_source() if hasattr(image,'rgba_source') else image.tobytes()
                texture=self._nearest_layer('info',raw,rectangles)
                for box in self.information_clips((0,0,ow,oh)):
                    clip_box=sdl.SDL_Rect(*box)
                    self._check(sdl.SDL_RenderSetClipRect(self.renderer,ctypes.byref(clip_box)),'information clip')
                    self._check(sdl.SDL_RenderCopy(self.renderer,texture,None,None),'canonical information overlay')
                self._check(sdl.SDL_RenderSetClipRect(self.renderer,None),'clear information clip')
            for text, x, y, size, color, center in queue:
                label = self._label(text, size, color)
                if center:
                    x -= label.w / 2
                    y -= label.h / 2
                label.draw_to_origin(round(x), self.height - round(y) - label.h)
            result = self._capture() if capture else None
            self.pico.update_canvas()
            if self.visible and not self.shown and self.driver != "dummy":
                sdl.SDL_ShowWindow(self.window)
                self.shown = True
            if controller:controller.uploaded_ui_key=ui_key
            return result
        finally:
            self._mapping()
            self._check(sdl.SDL_RenderSetClipRect(self.renderer, ctypes.byref(clip) if clipped else None),
                        "restore frame clip")

    def _capture(self):
        from PIL import Image
        w, h = self.output_size
        buffer = (ctypes.c_ubyte * (w * h * 4))()
        try:
            self._check(self.sdl.SDL_RenderSetScale(self.renderer, 1, 1), "capture scale")
            self._check(self.sdl.SDL_RenderSetViewport(self.renderer, None), "capture viewport")
            self._check(self.sdl.SDL_RenderReadPixels(self.renderer, None, self.sdl.SDL_PIXELFORMAT_RGBA32,
                                                     buffer, w * 4), "SDL_RenderReadPixels")
            return Image.frombytes("RGBA", (w, h), bytes(buffer))
        finally:
            self._mapping()

    def close(self):
        global _active
        if self.closed:
            return
        if self.frame_task and threading.get_ident() != self.thread:
            raise RuntimeError('Frame scheduling belongs to its creating thread')
        self.closed = True
        try:
            self.text_queue.clear()
            for _,texture,_ in getattr(self,'present_layers',{}).values():self.sdl.SDL_DestroyTexture(texture)
            self.present_layers={}
            self.nearest_upload=None
            self.frame_upload=None
            for image in self.texts.values():
                image.close()
            self.texts.clear()
            self.text_bytes = 0
            if self.image is not None:
                self.image.close()
                self.image = None
            for font in self.fonts.values():
                self.ttf.TTF_CloseFont(font.font)
                font.font = None
            self.fonts.clear()
            if self.canvas_started:
                self.sdl.SDL_StopTextInput()
                try:
                    self.pico.close_canvas()
                finally:
                    # Pico2D omits Mix_Quit when opening the audio device failed.
                    if not self.pico.audio_on:
                        self.pico.Mix_Quit()
                    self.pico.renderer, self.pico.window, self.pico.audio_on = None, None, False
                    self.canvas_started = False
        finally:
            if _active is self:
                _active = None
            if self.frame_task:
                handle,self.frame_task = self.frame_task,None
                if not self.avrt.AvRevertMmThreadCharacteristics(handle):
                    raise ctypes.WinError(ctypes.get_last_error())
                self.frame_scheduling['enabled'] = False
