"""Immediate GPU composition adapters. Material arithmetic and depth order stay unchanged."""
from dataclasses import dataclass
from collections import OrderedDict
from gpu_frame import GpuViewport,LinearPatch,visibility_mask

@dataclass(frozen=True)
class DeferredMaterial:
    reserved_bytes:int

def generating(renderer):
    controller=getattr(getattr(renderer,'device',None),'canvas_driver',None)
    return bool(controller and controller.generating)

def water_compose(painter,region,normals,light,power,ambient):
    device=painter.renderer.device;controller=device.canvas_driver;canvas=region.frame.canvas
    if not controller.generating:raise RuntimeError('GPU water composition requires generation')
    size=region.size;raw=normals.tobytes();key=(size,raw,light,power,ambient)
    if painter.material_pending is not None:painter.finish_materials()
    pool=getattr(painter,'canvas_tiles',None)
    if pool is None:pool=painter.canvas_tiles=OrderedDict()
    if size not in pool:
        while len(pool)>=8:
            for texture in pool.popitem(last=False)[1]:device.release(texture)
        pool[size]=(painter.allocate_texture(device,size,floating=True,readonly=True),
                    painter.allocate_texture(device,size),painter.allocate_texture(device,size),
                    painter.allocate_texture(device,size,floating=True))
    pool.move_to_end(size);normal,source,target,material=pool[size]
    device.check(device.dll.gpu_write(device.handle,normal,raw,len(raw)))
    if key in painter.frame_materials:
        # Same shader6 float material, then the original double CPU merge on the GPU.
        device.run(6,device.parameters(*light,power=power,ambient=ambient,size=size),a=normal,out=material)
        return LinearPatch(region,texture=controller.texture_image(material,size))
    # Water4 has fused float arithmetic. Retain it for the original non-prepared path.
    canvas.copy_region_to_texture(source,canvas.texture_revision(source),region.box[:2],size)
    device.run(4,device.parameters(*light,power=power,ambient=ambient,size=size),a=normal,c=source,out=target)
    return controller.texture_image(target,size)

def paint_particle(frame,p,fx,camera,light,power,ambient,protect=None):
    from gpu_frame import LinearPatch
    from vfx_linear import coefficients
    from vfx_render import PRESETS,linear,_tiles,box_for
    if protect is not None and not isinstance(protect,tuple):raise TypeError('GPU VFX requires an owned A8 protection mask')
    alpha=p.alpha()
    if alpha<=0:return
    preset=PRESETS[p.preset];base=tuple(linear(v) for v in preset[7]);x,y=camera.point(*p.p)
    params=(x+.5,y+.5,p.size[0]/2,p.size[1]/2,alpha,*p.p,*light,power,ambient,*base,int(p.preset in ('mist_v2','mist_wind_v3','turbidity_v2')))
    for box in _tiles(box_for(p.p,p.size,camera,frame.size)):
        data=coefficients(frame.canvas.dll,box,params,fx.media[p.medium],protect)
        with frame.crop(box) as region,LinearPatch(region,coefficients=data) as output:frame.paste(output,box[:2])

def frame_plan(reference):
    from vfx_render import FramePlan,BUDGET,area
    rows=tuple((identifier,box,2 if identifier.startswith(('leaf/','environment')) else 3) for identifier,box,_ in reference.evaluations)
    cost=sum(area(box)*passes for _,box,passes in rows)
    if cost>BUDGET:raise RuntimeError('GPU E01 transfer budget exceeded before dispatch')
    return FramePlan(reference.skipped,cost,rows)
