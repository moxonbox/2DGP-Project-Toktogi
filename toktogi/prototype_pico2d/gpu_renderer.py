"""GPU material/Bloom calculations with the same Pillow image boundary as the CPU reference."""
from math import isfinite
from array import array
import ctypes as C
from PIL import Image
from sprite_renderer import SpriteRenderer
from gpu_device import ComputeDevice


class _NativeImage(Image.Image):
    def rgba_source(self):
        if self.im is not self._native_core:return self.tobytes()
        count=self.width*self.height*4
        return (C.c_ubyte*count).from_buffer(self._native_buffer)

    def copy(self):
        if self.im is not self._native_core:return super().copy()
        buffer=C.create_string_buffer(self.width*self.height*4)
        C.memmove(buffer,self._native_buffer,self.width*self.height*4)
        result=_owned_rgba(self.size,buffer)
        result.info=self.info.copy()
        return result

    def close(self):
        super().close()
        self._native_core=None;self._native_buffer=None


def _owned_rgba(size,buffer):
    # Each ctypes buffer is writable and never reused; Pillow 13 retains its exporter.
    # Clearing the conservative readonly flag avoids a full copy on ImageDraw.
    image=Image.frombuffer('RGBA',size,buffer,'raw','RGBA',0,1)
    image.readonly=0
    image.__class__=_NativeImage
    image._native_buffer=buffer;image._native_core=image.im
    return image


def _pixel_source(image):
    # Pillow operations may replace the image core; only the original core aliases this buffer.
    if isinstance(image,_NativeImage):return image.rgba_source()
    return image.tobytes()


class GpuSpriteRenderer(SpriteRenderer):
    def __init__(self,maps,emission_scale,ink=None,*,shared_context=None):
        self.device=ComputeDevice(shared_context=shared_context) if shared_context else ComputeDevice();self.glow_key=None;self.blurred_key=None;self.patch_textures=None
        self.occlusion_texture=None
        self.lit_key=None;self.glow_bytes=None;self.glow_read_key=None
        from gpu_rig import bind_rig_api
        bind_rig_api(self.device.dll)
        self.visibility_pool=None;self.visibility_tiles={}
        try:super().__init__(maps,emission_scale,ink)
        except BaseException:self.device.close();raise

    def render(self,key,mode,origin,light,roughness=None,metallic=None,power=1.,emission=True,*,ambient=.115,flat_normal=False):
        controller=getattr(self.device,'shared_context',None)
        if mode=='lit' and controller and controller.generating:
            self.prepare_lit(key,light[0]-origin[0],origin[1]-light[1],roughness,metallic,power,emission,ambient,flat_normal)
            return controller.texture_image(self.device.output,(128,128))
        return super().render(key,mode,origin,light,roughness,metallic,power,emission,ambient=ambient,flat_normal=flat_normal)

    def set_occlusion(self,mask):
        if not super().set_occlusion(mask):return False
        self.lit_key=None;self.glow_key=None;self.blurred_key=None;self.glow_read_key=None
        if self.occlusion is not None:
            self.device.alive()
            with self.occlusion.convert('RGBA') as image:data=image.tobytes()
            if self.occlusion_texture is None:self.occlusion_texture=self.device.texture((128,128),data,readonly=True)
            else:self.device.check(self.device.dll.gpu_write(self.device.handle,self.occlusion_texture,data,len(data)))
        return True

    def _illuminate(self,key,lx,ly,roughness,metallic,power,emission,ambient,flat_normal):
        maps=self.maps(key)
        material=self.device.material(key,maps,self.ink(key) if self.ink else ())
        parameters=self.device.parameters(lx,ly,roughness if roughness is not None else -1,
            metallic if metallic is not None else -1,power,ambient,self.emission_scale,emission,flat_normal,reserved=2 if self.occlusion is not None else 0)
        self.device.run(0,parameters,a=material,c=self.occlusion_texture if self.occlusion is not None else None,out=self.device.output,extra=self.device.seed)
        self.lit_key=(key,lx,ly,roughness,metallic,power,emission,ambient,flat_normal)
        self.glow_key=(key,lx,ly,power,flat_normal)
        self.blurred_key=None

    def _glow(self,key,lx,ly,power,flat_normal):
        signature=(key,lx,ly,power,flat_normal)
        if self.glow_key!=signature:self._illuminate(key,lx,ly,None,None,power,True,.115,flat_normal)
        if self.blurred_key!=signature:
            params=self.device.parameters()
            self.device.run(1,params,b=self.device.seed,out=self.device.horizontal)
            self.device.run(2,params,b=self.device.horizontal,out=self.device.glow)
            self.blurred_key=signature

    def bloom(self,key,lx,ly,power,flat_normal=False):
        if self.closed:raise RuntimeError('Sprite renderer is closed.')
        if not all(map(isfinite,(lx,ly,power))) or power<0:raise ValueError('Invalid Bloom light.')
        if not power or not self.emission_scale:return None
        with self.maps(key)['emissive'].convert('RGB') as emitter:
            if emitter.getbbox() is None:return None
        self._glow(key,lx,ly,power,flat_normal)
        values=array('f');values.frombytes(self.device.read(self.device.glow,(140,140),floating=True))
        layers=tuple(Image.frombytes('F',(140,140),values[i::4].tobytes()) for i in range(3))
        if not any(layer.getbbox() for layer in layers):
            for layer in layers:layer.close()
            return None
        return layers

    def lit(self,key,lx,ly,roughness,metallic,power,emission,ambient,flat_normal=False):
        self.prepare_lit(key,lx,ly,roughness,metallic,power,emission,ambient,flat_normal)
        return Image.frombytes('RGBA',(128,128),self.device.read(self.device.output,(128,128)))

    def prepare_lit(self,key,lx,ly,roughness=None,metallic=None,power=1.,emission=True,
                    ambient=.115,flat_normal=False,*,bloom=False):
        if self.closed:raise RuntimeError('Sprite renderer is closed.')
        if (not all(isfinite(value) for value in (lx,ly,power,ambient)) or min(power,ambient)<0
                or roughness is not None and (not isfinite(roughness) or not 0<roughness<=1)
                or metallic is not None and (not isfinite(metallic) or not 0<=metallic<=1)):
            raise ValueError('Invalid lighting parameter.')
        before=self.device.dispatches
        signature=(key,lx,ly,roughness,metallic,power,emission,ambient,flat_normal)
        if self.lit_key!=signature:
            self._illuminate(key,lx,ly,roughness,metallic,power,emission,ambient,flat_normal)
        if bloom:self._glow(key,lx,ly,power,flat_normal)
        if self.device.dispatches!=before:
            self.device.stage(self.device.output)
            if bloom:self.device.stage(self.device.glow)
            self.device.flush()

    def composite_bloom(self,background,key,origin,scale=1,*,light=None,power=1.,flat_normal=False,
                        emission=True,clip=None,in_place=False):
        if self.closed:raise RuntimeError('Sprite renderer is closed.')
        if background.mode not in ('RGB','RGBA') or type(scale) is not int or scale not in (1,2,3):
            raise ValueError('Bloom requires an RGB/RGBA image and integer scale 1, 2 or 3.')
        if len(origin)!=2 or not all(map(isfinite,origin)):raise ValueError('Bloom origin must be a finite pair.')
        if clip is not None and (len(clip)!=4 or any(type(value) is not int for value in clip)):
            raise ValueError('Bloom clip must contain four integer bounds.')
        if not isfinite(power) or power<0 or light is not None and (len(light)!=2 or not all(map(isfinite,light))):
            raise ValueError('Bloom requires a finite light position and nonnegative power.')
        if light is None or not power or not emission or not self.emission_scale:return background
        with self.maps(key)['emissive'].convert('RGB') as emitter:
            if emitter.getbbox() is None:return background
        x,y=round(origin[0])-6*scale,round(origin[1])-6*scale
        limits=clip if clip is not None else (0,0,*background.size)
        box=(max(0,x,limits[0]),max(0,y,limits[1]),min(background.width,x+140*scale,limits[2]),min(background.height,y+140*scale,limits[3]))
        if box[0]>=box[2] or box[1]>=box[3]:return background
        lx,ly=(light[0]-origin[0])/scale,(origin[1]-light[1])/scale
        self._glow(key,lx,ly,power,flat_normal)
        if getattr(background,'is_gpu_viewport',False):
            if clip is not None or not in_place:raise ValueError('GPU viewport Bloom requires full in-place composition')
            background.apply_bloom(self.device.glow,background.canvas.texture_revision(self.device.glow),(140,140),(x,y),scale)
            return background
        size=box[2]-box[0],box[3]-box[1]
        # GPU lighting/blur were staged before scene painting. Merge presentation bytes
        # without a late background upload/dispatch/readback that serializes the driver.
        if self.glow_read_key!=self.blurred_key:
            self.glow_bytes=self.device.read(self.device.glow,(140,140),floating=True)
            self.glow_read_key=self.blurred_key
        with background.crop(box) as original:
            with original.convert('RGBA') as rgba:data=rgba.tobytes()
        buffer=C.create_string_buffer(len(data))
        self.device.check(self.device.dll.cpu_bloom(data,buffer,*size,self.glow_bytes,140,140,box[0]-x,box[1]-y,scale))
        output=buffer.raw
        if output==data:return background
        with Image.frombytes('RGBA',size,output) as patch:
            result=background if in_place else background.copy()
            if background.mode=='RGB':
                with patch.convert('RGB') as rgb:result.paste(rgb,box[:2])
            else:result.paste(patch,box[:2])
        return result

    def prepare_landscape(self,far,middle):
        """Capture immutable stage art once; retain at most one 32MiB pair in its view."""
        if far.mode!='RGBA' or middle.mode!='RGBA' or sum(im.width*im.height*4 for im in (far,middle))>32*1024*1024:
            return None
        with far.getchannel('A') as alpha:
            if alpha.getextrema()!=(255,255):return None
        return far.tobytes(),far.size,middle.tobytes(),middle.size

    def compose_landscape(self,data,x,y,px,py,size):
        self.device.alive()
        far,fs,middle,ms=data;fx,fy=-px,-py;w,h=size
        if max(size)>1024 or min(x,y,fx,fy)<0 or x+w>ms[0] or y+h>ms[1] or fx+w>fs[0] or fy+h>fs[1]:
            return None
        output=C.create_string_buffer(w*h*4)
        self.device.check(self.device.dll.cpu_landscape(far,*fs,middle,*ms,output,w,h,fx,fy,x,y))
        return _owned_rgba(size,output)

    def shade_visibility(self,frame,light_pool,pools,baseline):
        """Fuse the CPU reference's byte mask operations; preserve every RGBA byte."""
        self.device.alive()
        if frame.mode!='RGBA' or light_pool.mode!='L' or light_pool.size!=(256,256):
            raise ValueError('Visibility requires RGBA and a 256px L pool.')
        if max(frame.size)>1024 or type(baseline) is not int or not 0<=baseline<=255 or len(pools)>16:
            raise ValueError('Invalid visibility bounds.')
        if any(len(point)!=2 or any(type(v) is not int or abs(v)>1000000 for v in point) or len(table)!=256 for point,table in pools):
            raise ValueError('Invalid visibility pool.')
        positions=(C.c_int*(2*len(pools)))(*(v for point,_ in pools for v in point))
        pool_bytes=light_pool.tobytes()
        if pool_bytes!=self.visibility_pool:
            self.visibility_tiles.clear();self.visibility_pool=pool_bytes
        tiles=[]
        for _,table in pools:
            table=tuple(table)
            if table not in self.visibility_tiles:
                if len(self.visibility_tiles)>=16:self.visibility_tiles.pop(next(iter(self.visibility_tiles)))
                with light_pool.point(table) as tile:self.visibility_tiles[table]=tile.tobytes()
            tiles.append(self.visibility_tiles[table])
        data=b''.join(tiles)
        if getattr(frame,'is_gpu_viewport',False):
            output=C.create_string_buffer(frame.width*frame.height)
            self.device.check(self.device.dll.cpu_visibility_mask(self.device.handle,output,*frame.size,positions,data,len(pools),baseline))
            with Image.frombuffer('L',frame.size,output,'raw','L',0,1) as mask:frame.apply_visibility(mask)
            return frame
        output=C.create_string_buffer(frame.width*frame.height*4)
        self.device.check(self.device.dll.cpu_visibility(self.device.handle,_pixel_source(frame),output,
                          *frame.size,positions,data,len(pools),baseline))
        return _owned_rgba(frame.size,output)

    def close(self):
        if self.closed:return
        self.visibility_tiles.clear();self.visibility_pool=None
        super().close();self.device.close()

    def metadata(self):
        return {'backend':'D3D11 hardware compute','adapter':self.device.adapter,'device_flags':self.device.device_flags,'dispatches':self.device.dispatches,
                'material_textures':len(self.device.materials),'material_texture_limit':128,
                'material_texture_bytes':len(self.device.materials)*128*768*4,'glow_texture_sets':1}
