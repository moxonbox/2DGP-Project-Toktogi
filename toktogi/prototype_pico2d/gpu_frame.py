"""Typed viewport operations over GPUCanvas; CPU pixel access is explicit QA only."""
from dataclasses import dataclass
from math import floor,ceil
from PIL import Image,ImageDraw,ImageChops
from gpu_renderer import _pixel_source

@dataclass
class TextureImage:
    owner: object
    texture: int
    revision: int
    size: tuple
    source: tuple = (0,0)
    add_rgb: tuple = (0,0,0)
    closed: bool = False
    mode='RGBA'
    @property
    def width(self):return self.size[0]
    @property
    def height(self):return self.size[1]
    def close(self):self.closed=True
    def __enter__(self):
        if self.closed:raise RuntimeError('GPU texture view is closed')
        return self
    def __exit__(self,*args):self.close()

@dataclass
class OwnedTextureImage(TextureImage):
    """Owned immutable upload; cropped views borrow it until the cache retires it."""
    accounting: object = None
    def region(self,box):
        if self.closed or getattr(self.owner,'closed',False):raise RuntimeError('GPU cached texture is closed')
        box=tuple(box)
        if len(box)!=4 or any(type(v) is not int for v in box) or not (0<=box[0]<box[2]<=self.width and 0<=box[1]<box[3]<=self.height):
            raise ValueError('GPU cached texture crop is outside its source')
        return TextureImage(self.owner,self.texture,self.revision,(box[2]-box[0],box[3]-box[1]),
                            (self.source[0]+box[0],self.source[1]+box[1]),self.add_rgb)
    def close(self):
        if not self.closed:
            self.owner.release(self.texture)
            if self.accounting is not None:self.accounting.owned_textures.pop(self.texture,None)
            self.closed=True

@dataclass(frozen=True)
class Region:
    frame: object
    box: tuple
    revision: int
    mode='RGBA'
    @property
    def size(self):return self.box[2]-self.box[0],self.box[3]-self.box[1]
    @property
    def width(self):return self.size[0]
    @property
    def height(self):return self.size[1]
    def close(self):pass
    def __enter__(self):return self
    def __exit__(self,*args):pass

@dataclass
class LinearPatch:
    region: Region
    texture: object = None
    coefficients: object = None
    def close(self):self.coefficients=None
    def __enter__(self):return self
    def __exit__(self,*args):self.close()

class GpuViewport:
    mode='RGBA'
    is_gpu_viewport=True
    def __init__(self,canvas,size,*,qa_allowed=False):
        self.canvas=canvas;self.size=tuple(size);self.width,self.height=self.size
        self.revision=0;self.closed=False;self.qa_allowed=qa_allowed;self._drawing=None
    def _alive(self):
        if self.closed:raise RuntimeError('GPU viewport is closed')
    def _changed(self):self.revision+=1
    def flush(self):
        self._alive()
        if self._drawing:self._drawing.flush()
    def alpha_composite(self,image,dest=(0,0)):
        self.flush()
        if isinstance(image,TextureImage):
            if image.closed:raise RuntimeError('GPU texture view is closed')
            self.canvas.source_over_texture(image.texture,image.revision,image.size,tuple(dest),
                source=image.source,add_rgb=image.add_rgb)
        else:
            if image.mode!='RGBA':raise ValueError('GPU source-over requires RGBA')
            self.canvas.source_over(_pixel_source(image),image.size,tuple(dest))
        self._changed()
    def paste(self,image,box=None,mask=None):
        self.flush()
        if isinstance(image,LinearPatch):
            region=image.region
            if region.frame is not self or region.revision!=self.revision:
                raise RuntimeError('GPU linear patch background changed')
            if box is not None and tuple(box[:2])!=region.box[:2]:raise ValueError('GPU patch destination differs')
            if mask is not None:raise ValueError('GPU linear patch cannot use a paste mask')
            if image.texture is not None:
                view=image.texture
                self.canvas.linear_gpu_material(view.texture,view.revision,region.size,region.box[:2],source=view.source)
            elif image.coefficients is not None:
                self.canvas.linear_double_patch(image.coefficients,region.size,region.box[:2])
            else:raise ValueError('GPU linear patch has no material')
        elif isinstance(image,TextureImage):
            if image.closed or mask is not None:raise ValueError('Invalid GPU texture copy')
            self.canvas.copy_texture(image.texture,image.revision,image.size,
                tuple(box[:2]) if box else (0,0),source=image.source)
        elif isinstance(image,Image.Image):
            if image.mode!='RGBA':raise ValueError('GPU paste requires RGBA')
            binary=False
            if mask is not None:
                if mask.mode!='L' or mask.size!=image.size:raise ValueError('GPU copy mask must match the image')
                # Normal drawing uses binary alpha coverage. Other masks remain explicit unsupported operations.
                with mask.point([0]+[255]*255) as binary_mask:
                    if binary_mask.tobytes()!=mask.tobytes():raise ValueError('GPU copy requires a binary mask')
                with image.getchannel('A').point([0]+[255]*255) as alpha:
                    if alpha.tobytes()!=mask.tobytes():raise ValueError('GPU binary mask must match image coverage')
                binary=True
            self.canvas.copy(_pixel_source(image),image.size,tuple(box[:2]) if box else (0,0),binary_alpha=binary)
        else:raise TypeError('Unsupported GPU paste source')
        self._changed()
    def crop(self,box):
        self.flush();box=tuple(box)
        if len(box)!=4 or any(type(v) is not int for v in box) or not (0<=box[0]<box[2]<=self.width and 0<=box[1]<box[3]<=self.height):
            raise ValueError('GPU crop must be a nonempty in-bounds integer region')
        return Region(self,box,self.revision)
    def paint_rig(self,rig,origin,scale=1,*,waterline=None,water_opacity=89):
        self.flush();self.canvas.rig(rig,tuple(map(round,origin)),scale,
            waterline=1000000 if waterline is None else round(waterline),water_opacity=water_opacity)
        self._changed()
    def apply_visibility(self,mask):
        self.flush()
        if mask.mode!='L' or mask.size!=self.size:raise ValueError('GPU visibility requires viewport L data')
        self.canvas.visibility(mask.tobytes(),mask.size,(0,0));self._changed()
    def apply_bloom(self,texture,revision,size,origin,scale=1):
        self.flush();self.canvas.bloom(texture,revision,size,tuple(map(round,origin)),scale);self._changed()
    def read_qa(self):
        self.flush()
        if not self.qa_allowed:raise RuntimeError('CPU pixel readback is disabled in normal GPU play')
        return Image.frombytes('RGBA',self.size,self.canvas.read_qa())
    def copy(self):return self.read_qa()
    def draw(self):
        self._alive()
        if self._drawing is None:self._drawing=ViewportDraw(self)
        return self._drawing
    def close(self):
        if self.closed:return
        if self._drawing:self._drawing.close()
        self._drawing=None
        self.closed=True

class ViewportDraw:
    """Keep Pillow's full-coordinate raster, upload only the changed coverage rectangle."""
    def __init__(self,frame):
        self.frame=frame;self.overlay=Image.new('RGBA',frame.size);self.dirty=None
        self._draw=ImageDraw.Draw(self.overlay)
    def _paint(self,name,*args,**kwargs):
        if self.frame is None:raise RuntimeError('GPU draw frame is closed')
        self.frame._alive()
        # Transparent erase requires a separate geometry mask; no current Playing primitive uses it.
        for key in ('fill','outline'):
            color=kwargs.get(key)
            if isinstance(color,(tuple,list)) and len(color)==4 and color[3]==0:
                raise ValueError('Transparent GPU drawing requires an explicit copy mask')
        getattr(self._draw,name)(*args,**kwargs)
        def numbers(value):
            for entry in value:
                if isinstance(entry,(tuple,list)):yield from numbers(entry)
                else:yield entry
        xy=list(numbers(args[0]));xs,ys=xy[::2],xy[1::2];pad=kwargs.get('width',1)+2
        box=(max(0,floor(min(xs))-pad),max(0,floor(min(ys))-pad),
             min(self.frame.width,ceil(max(xs))+pad+1),min(self.frame.height,ceil(max(ys))+pad+1))
        if box[0]>=box[2] or box[1]>=box[3]:return
        if self.dirty:
            old=self.dirty;box=(min(old[0],box[0]),min(old[1],box[1]),max(old[2],box[2]),max(old[3],box[3]))
        self.dirty=box
    def flush(self):
        box=self.dirty
        if box is None:return
        with self.overlay.crop(box) as image:
            bounds=image.getbbox()
            if bounds:
                with image.crop(bounds) as tile:
                    self.frame.canvas.copy(tile.tobytes(),tile.size,(box[0]+bounds[0],box[1]+bounds[1]),binary_alpha=True)
        self.overlay.paste((0,0,0,0),box);self.dirty=None
        self.frame._changed()
    def ellipse(self,*args,**kwargs):return self._paint('ellipse',*args,**kwargs)
    def rectangle(self,*args,**kwargs):return self._paint('rectangle',*args,**kwargs)
    def rounded_rectangle(self,*args,**kwargs):return self._paint('rounded_rectangle',*args,**kwargs)
    def line(self,*args,**kwargs):return self._paint('line',*args,**kwargs)
    def polygon(self,*args,**kwargs):return self._paint('polygon',*args,**kwargs)
    def point(self,*args,**kwargs):return self._paint('point',*args,**kwargs)
    def close(self):
        self._draw=None;self.overlay.close();self.frame=None;self.dirty=None

def draw(frame):
    return frame.draw() if isinstance(frame,GpuViewport) else ImageDraw.Draw(frame)

def visibility_mask(renderer,size,light_pool,pools,baseline):
    """The existing max-A8 pool union, independent of background pixels."""
    if light_pool.mode!='L' or light_pool.size!=(256,256) or type(baseline) is not int or not 0<=baseline<=255 or len(pools)>16:
        raise ValueError('Invalid GPU visibility inputs')
    mask=Image.new('L',size,baseline)
    try:
        for (x,y),table in pools:
            if type(x) is not int or type(y) is not int or len(table)!=256:raise ValueError('Invalid visibility pool')
            box=max(0,x-128),max(0,y-128),min(size[0],x+128),min(size[1],y+128)
            if box[0]>=box[2] or box[1]>=box[3]:continue
            with light_pool.point(table) as tile, tile.crop((box[0]-x+128,box[1]-y+128,box[2]-x+128,box[3]-y+128)) as region,mask.crop(box) as previous,ImageChops.lighter(previous,region) as merged:
                mask.paste(merged,box[:2])
        return mask
    except BaseException:mask.close();raise


def paint_over(frame,method,xy,**kwargs):
 """Composite a bounded translucent primitive instead of replacing destination alpha."""
 polygon=isinstance(xy[0],(tuple,list))
 points=xy if polygon else tuple(zip(xy[::2],xy[1::2]))
 pad=kwargs.get('width',1)+2
 left=max(0,floor(min(p[0] for p in points))-pad);top=max(0,floor(min(p[1] for p in points))-pad)
 right=min(frame.width,ceil(max(p[0] for p in points))+pad+1);bottom=min(frame.height,ceil(max(p[1] for p in points))+pad+1)
 if right<=left or bottom<=top:return
 local=tuple((x-left,y-top) for x,y in points)
 if not polygon:local=tuple(v for p in local for v in p)
 with Image.new('RGBA',(right-left,bottom-top)) as tile:
  getattr(ImageDraw.Draw(tile),method)(local,**kwargs)
  frame.alpha_composite(tile,(left,top))
