"""Preloaded UI/background/combat artwork and VFX material fields; no draw-time file reads."""
from array import array
from dataclasses import dataclass
from math import exp, sqrt
from pathlib import Path
from PIL import Image, ImageOps

ROOT=Path(__file__).resolve().parents[2]/'asset'
VFX_BLOOM_RADIUS=6
_BLOOM_W=tuple(0.55*exp(-x*x/6.0)+0.45*exp(-x*x/22.0) for x in range(-VFX_BLOOM_RADIUS,VFX_BLOOM_RADIUS+1))
VFX_BLOOM_KERNEL=tuple(v/sum(_BLOOM_W) for v in _BLOOM_W)
_SRGB_LIN=tuple((v/255.0/12.92 if v/255.0<=0.04045 else ((v/255.0+0.055)/1.055)**2.4) for v in range(256))


@dataclass(frozen=True)
class VfxSprite:
    """Preloaded 2.5D VFX frame: linear albedo, tangent normals, emissive, and Gaussian bloom."""
    size: tuple
    pad: int
    bloom_size: tuple
    active: tuple
    bloom_r: array
    bloom_g: array
    bloom_b: array
    bloom_active: tuple


def load(folder,name,revision='polish-r01'):
    with Image.open(ROOT/folder/'2D'/revision/name) as source:return source.convert('RGBA')


def _load_rgb(folder,name,revision='polish-r02'):
    with Image.open(ROOT/folder/'2D'/revision/name) as source:return source.convert('RGB')


def _blur_channel(grid,w,h):
    r=VFX_BLOOM_RADIUS;k=VFX_BLOOM_KERNEL
    tmp=array('f',[0.0])*(w*h)
    for y in range(h):
        row=y*w
        for x in range(w):
            acc=0.0
            for dx,weight in zip(range(-r,r+1),k):
                sx=x+dx
                if 0<=sx<w:acc+=grid[row+sx]*weight
            tmp[row+x]=acc
    out=array('f',[0.0])*(w*h)
    for y in range(h):
        row=y*w
        for x in range(w):
            acc=0.0
            for dy,weight in zip(range(-r,r+1),k):
                sy=y+dy
                if 0<=sy<h:acc+=tmp[sy*w+x]*weight
            out[row+x]=acc
    return out


def _build_vfx_sprite(base,normal,emissive,*,flip_x=False,scatter_bloom=False):
    if flip_x:
        base=ImageOps.mirror(base);normal=ImageOps.mirror(normal);emissive=ImageOps.mirror(emissive)
    w,h=base.size;pad=VFX_BLOOM_RADIUS;bw,bh=w+2*pad,h+2*pad
    braw=base.tobytes();nraw=normal.tobytes();eraw=emissive.tobytes()
    seed_r=array('f',[0.0])*(bw*bh)
    seed_g=array('f',[0.0])*(bw*bh)
    seed_b=array('f',[0.0])*(bw*bh)
    active=[]
    for y in range(h):
        py=y+pad
        for x in range(w):
            i=y*w+x;a=braw[i*4+3]
            if a==0:continue
            px=x+pad;pidx=py*bw+px
            af=a/255.0
            br,bg,bb=_SRGB_LIN[braw[i*4]],_SRGB_LIN[braw[i*4+1]],_SRGB_LIN[braw[i*4+2]]
            nx=nraw[i*3]*(2.0/255.0)-1.0
            if flip_x:nx=-nx
            ny=nraw[i*3+1]*(2.0/255.0)-1.0
            nz=nraw[i*3+2]*(2.0/255.0)-1.0
            inv=1.0/max(1e-6,sqrt(nx*nx+ny*ny+nz*nz))
            nx*=inv;ny*=inv;nz*=inv
            er,eg,eb=eraw[i*3]/255.0,eraw[i*3+1]/255.0,eraw[i*3+2]/255.0
            active.append((pidx,px,py,af,br,bg,bb,nx,ny,nz,er,eg,eb))
            if scatter_bloom:
                # Dust scatter halo follows lit cloud density softly when near a light source.
                lum=0.2126*br+0.7152*bg+0.0722*bb
                s=af*(0.28*lum+0.35*max(er,eg,eb))
                seed_r[pidx]=br*s+er*0.45
                seed_g[pidx]=bg*s+eg*0.45
                seed_b[pidx]=bb*s+eb*0.45
            else:
                lum=0.2126*er+0.7152*eg+0.0722*eb
                thresh=min(1.0,max(0.0,(lum-0.08)/0.12))
                seed_r[pidx]=er*thresh;seed_g[pidx]=eg*thresh;seed_b[pidx]=eb*thresh
    bloom_r=_blur_channel(seed_r,bw,bh)
    bloom_g=_blur_channel(seed_g,bw,bh)
    bloom_b=_blur_channel(seed_b,bw,bh)
    mid_x,mid_y=bw//2,bh//2;max_x,max_y=bw-1,bh-1
    bloom_active=[]
    for y in range(bh):
        row=y*bw
        ry=1 if y>mid_y else (-1 if y<mid_y else 0)
        ry_i=min(max_y,max(0,y-ry));by_i=min(max_y,max(0,y+ry))
        for x in range(bw):
            idx=row+x
            gr,gg,gb=bloom_r[idx],bloom_g[idx],bloom_b[idx]
            if gr>1e-4 or gg>1e-4 or gb>1e-4:
                rx=1 if x>mid_x else (-1 if x<mid_x else 0)
                rx_i=min(max_x,max(0,x-rx));bx_i=min(max_x,max(0,x+rx))
                bloom_active.append((x,y,gr,gg,gb,bloom_r[ry_i*bw+rx_i],bloom_b[by_i*bw+bx_i]))
    return VfxSprite((w,h),pad,(bw,bh),tuple(active),bloom_r,bloom_g,bloom_b,tuple(bloom_active))


def _load_vfx_set(prefix,*,flip_x=False,scatter_bloom=False):
    frames=[]
    for i in range(4):
        base=load('E/E02_fx_combat',f'{prefix}_{i}.png','polish-r02')
        normal=_load_rgb('E/E02_fx_combat',f'{prefix}_{i}_normal.png','polish-r02')
        emissive=_load_rgb('E/E02_fx_combat',f'{prefix}_{i}_emissive.png','polish-r02')
        try:frames.append(_build_vfx_sprite(base,normal,emissive,flip_x=flip_x,scatter_bloom=scatter_bloom))
        finally:base.close();normal.close();emissive.close()
    return tuple(frames)


def _load_native_dll():
    try:
        from gpu_device import native_library
        from presentation_native import api
        return api(native_library())
    except Exception:
        return None


HP=load('D/D02_ui_status_panel','hp_backplate.png')
IMPACTS=tuple(load('E/E02_fx_combat',f'impact_{i}.png','polish-r02') for i in range(4))
DUST=tuple(load('E/E02_fx_combat',f'dust_{i}.png','polish-r02') for i in range(4))
IMPACT_FX=_load_vfx_set('impact',flip_x=False,scatter_bloom=False)
DUST_FX_RIGHT=_load_vfx_set('dust',flip_x=False,scatter_bloom=True)
DUST_FX_LEFT=_load_vfx_set('dust',flip_x=True,scatter_bloom=True)
VFX_NATIVE_DLL=_load_native_dll()
def paint_backdrop(layer, asset_root):
    """Assemble reusable silhouettes in the bottom landscape layer at startup."""
    import json
    from contextlib import ExitStack
    from PIL import ImageChops, ImageOps
    from scene_atmosphere import profile_at

    folder = asset_root / 'B/B23_forest_backdrop/2D/polish-r02'
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    with ExitStack() as resources:
        sky = resources.enter_context(Image.open(folder / 'sky.png'))
        with sky.resize(layer.size, Image.Resampling.NEAREST) as stretched:
            layer.alpha_composite(stretched)
        parts = {name: resources.enter_context(Image.open(folder / f'{name}.png'))
                 for name in manifest['parts']}

        for depth, placements in manifest['layout'].items():
            for name, x, base, width, mirror in placements:
                if x >= layer.width or x + width <= 0:
                    continue
                source = parts[name]
                height = round(width * source.height / source.width)
                with source.resize((width, height), Image.Resampling.NEAREST) as tile:
                    oriented = ImageOps.mirror(tile) if mirror else tile.copy()
                    with oriented:
                        # The baked plane scrolls at 85% of the camera's world travel.
                        _, _, region_haze = profile_at((x + width/2) / .85)
                        haze = (.35 if depth == 'distant' else .13) + .019*region_haze
                        target = (82, 105, 105, 255)
                        with Image.new('RGBA', oriented.size, target) as fog, Image.blend(oriented, fog, haze) as shaded:
                            fade_height = max(1, min(28, height//4))
                            row_alpha = bytes(round(255*min(1., (height-y-1)/fade_height)) for y in range(height))
                            with Image.frombytes('L',(1,height),row_alpha) as ramp, ramp.resize(oriented.size, Image.Resampling.NEAREST) as fade, oriented.getchannel('A') as alpha:
                                with ImageChops.multiply(alpha, fade) as coverage:
                                    shaded.putalpha(coverage)
                                layer.alpha_composite(shaded, (x,base-height))
