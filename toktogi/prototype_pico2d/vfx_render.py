"""Small CPU coverage patches with shared linear lighting; water uses existing CPU/GPU BRDF."""
from array import array
from math import ceil,floor,sqrt,sin,pi
from dataclasses import dataclass
from PIL import Image,ImageChops
from vfx import PRESETS,render_id
from water_render import linear,display,drop_box,group_layout

BUDGET=393216

def box_for(p,size,camera,viewport):
    x,y=camera.point(*p);rx,ry=size[0]/2,size[1]/2
    return max(0,floor(x-rx)),max(0,floor(y-ry)),min(viewport[0],ceil(x+rx)+1),min(viewport[1],ceil(y+ry)+1)

def area(box):return max(0,box[2]-box[0])*max(0,box[3]-box[1])

@dataclass(frozen=True)
class FramePlan:
    skipped: frozenset
    pixels: int
    evaluations: tuple

def bundle_box(b,camera,size):
    r,c,T,A=b.params;radius=r+c*b.age
    return box_for(b.point,(2*radius+4,2*radius*.3+2*A+4),camera,size)

def splash_shapes(b):
    if b.kind in ('exit','reentry') and b.age<.2:
        for diameter,vx,vy in zip((1,2,2,1),(-30,-15,15,30),(-45,-60,-60,-45)):
            yield (b.point[0]+vx*b.age,b.point[1]+vy*b.age+120*b.age*b.age),diameter

def physical_visual(ripple):
    from types import SimpleNamespace
    from water_geometry import clamp
    return SimpleNamespace(id=ripple.impact_id,owner=None,kind='impact',water=ripple.water_id,
        point=(ripple.x,ripple.y),age=ripple.age,params=(ripple.r,40,.6,clamp(ripple.r*ripple.speed/300,.5,3)))

def physical_splashes(ripple):
    if ripple.speed>=180 and ripple.age<.12:
        for j in range(4):yield (ripple.x+(j-1.5)*ripple.age*45,ripple.y-sin(ripple.age/.12*pi)*(2+j%2))

def frame_plan(water,camera,size,leaf_boxes=()):
    """Reserve each actual tile rectangle for material evaluation and linear composition.

    Cached/empty tiles retain their reservation. This bounds every backend without
    depending on cache history or counting only covered fragments of a dispatch.
    """
    rows=[];optional={}
    def add(identifier,boxes,passes,priority=None):
        if priority is not None:optional[identifier]=priority
        for box in boxes:
            for tile in _tiles(box):
                if area(tile):rows.append((identifier,tile,passes))
    # At most 96 water highlight strips, width <=19, material plus composition.
    add('water_surface',((0,0,19,96),),2)
    for index,box in enumerate(leaf_boxes):add('leaf/'+str(index),(box,),2)
    for supported in (True,False):
        boxes=[drop_box(d,camera,size,water.tick) for d in water.drops.values() if bool(d.ref)==supported]
        for i,(_,box) in enumerate(group_layout(boxes)):add('drop/'+str(supported)+'/'+str(i),(box,),2)
    for ripple in water.ripples:
        add(render_id('physical_ripple',ripple.impact_id),(bundle_box(physical_visual(ripple),camera,size),),2)
        add(render_id('physical_splash',ripple.impact_id),(box_for(p,(2,2),camera,size) for p in physical_splashes(ripple)),2,0)
    for b in water.fx.bundles:
        add(render_id('surface',b.id),(bundle_box(b,camera,size),),2)
        add(render_id('splash',b.id),(box_for(p,(d+2,d+2),camera,size) for p,d in splash_shapes(b)),2,0)
    priorities={'pollen_v2':1,'organic_air_v2':2,'organic_water_v2':2,'mist_v2':3,'turbidity_v2':4}
    from vfx import base_preset
    for p in water.fx.particles:add(render_id('environment',p.id),(box_for(p.p,p.size,camera,size),),1,priorities[base_preset(p.preset)])
    costs={}
    for identifier,box,passes in rows:costs[identifier]=costs.get(identifier,0)+area(box)*passes
    mandatory=sum(cost for identifier,cost in costs.items() if identifier not in optional)
    if mandatory>BUDGET:raise RuntimeError('E01 mandatory shading budget exceeded before dispatch')
    total=sum(costs.values());skipped=set()
    for priority in range(5):
        for identifier in sorted((k for k,v in optional.items() if v==priority),reverse=True):
            if total<=BUDGET:break
            total-=costs.get(identifier,0);skipped.add(identifier)
    return FramePlan(frozenset(skipped),total,tuple(row for row in rows if row[0] not in skipped))

def plan(water,camera,size):
    ready=frame_plan(water,camera,size)
    return ready.skipped,ready.pixels

def _tiles(box):
    for y in range(box[1],box[3],64):
        for x in range(box[0],box[2],64):yield (x,y,min(x+64,box[2]),min(y+64,box[3]))

def visibility_probe(frame,items,identifiers,finalize=lambda image:image):
    """Optional QA only: causal pixel difference after all later foreground draws.

    Paint commands must read committed state; this never advances a clock or FX.
    The caller streams the per-frame result instead of retaining an ID history.
    """
    from depth import DrawItem,draw_items
    identifiers=tuple(sorted(identifiers));painted=[];visible=[];reasons={}
    def finished(image):
        try:result=finalize(image)
        except Exception:image.close();raise
        if result is not image:image.close()
        return result
    def changed(a,b):
        with ImageChops.difference(a,b) as difference:
            with difference.convert('RGB') as rgb:return rgb.getbbox() is not None
    def measured(item):
        with frame.copy() as before:
            item.paint()
            if changed(before,frame):painted.append(item.identifier)
    with frame.copy() as base:
        draw_items([DrawItem(i.identifier,i.depth,lambda i=i:measured(i)) if i.identifier in identifiers else i for i in items])
        with frame.copy() as full:
            completed=finished(full.copy())
            try:
                for identifier in identifiers:
                    if identifier not in painted:reasons[identifier]='no_painted_pixels';continue
                    frame.paste(base)
                    draw_items([i for i in items if i.identifier!=identifier])
                    reference=finished(frame.copy())
                    try:
                        if changed(completed,reference):visible.append(identifier)
                        else:reasons[identifier]='occluded_or_finally_masked'
                    finally:reference.close()
            finally:
                completed.close();frame.paste(full)
    return {'painted_ids':painted,'rendered_ids':visible,'rendered_frames':{k:1 for k in visible},'visibility_skip_reason':reasons,'visibility_status':'verified_world_foreground_and_common_effects'}

def paint_particle(frame,p,fx,camera,light,power,ambient,protect=None):
    if getattr(frame,'is_gpu_viewport',False):
        from canvas_render import paint_particle as paint_gpu_particle
        return paint_gpu_particle(frame,p,fx,camera,light,power,ambient,protect)
    alpha=p.alpha()
    if alpha<=0:return
    preset=PRESETS[p.preset];base=tuple(linear(v) for v in preset[7]);x,y=camera.point(*p.p)
    x+=.5;y+=.5
    medium=fx.media[p.medium];rx,ry=p.size[0]/2,p.size[1]/2
    for box in _tiles(box_for(p.p,p.size,camera,frame.size)):
        if protect is None or isinstance(protect,tuple):
            from vfx_native import particle
            params=(x,y,rx,ry,alpha,*p.p,*light,power,ambient,*base,int(p.preset in ('mist_v2','mist_wind_v3','turbidity_v2')))
            with frame.crop(box) as patch:
                raw=particle(patch,box,params,medium,protect)
                with Image.frombytes('RGBA',patch.size,raw) as output:frame.paste(output,box[:2])
            continue
        with frame.crop(box) as patch:
            out=bytearray(patch.tobytes())
            for py in range(box[1],box[3]):
                for px in range(box[0],box[2]):
                    dx,dy=(px+.5-x)/rx,(py+.5-y)/ry;rho=dx*dx+dy*dy
                    if rho>1:continue
                    wp=(p.p[0]+px+.5-x,p.p[1]+py+.5-y)
                    if not medium.contains(wp) or protect and protect(px,py):continue
                    coverage=max(0.,1-rho)**2 if p.preset in ('mist_v2','mist_wind_v3','turbidity_v2') else 1.
                    a=floor(255*coverage*alpha+.5)/255
                    d2=(light[0]-px)**2+(light[1]-py)**2+116**2
                    diffuse=ambient+power*1.32/(1+d2/32000)*116/sqrt(d2)*.88
                    off=((py-box[1])*(box[2]-box[0])+px-box[0])*4
                    for k in range(3):out[off+k]=display((1-a)*linear(out[off+k])+a*base[k]*diffuse)
            with Image.frombytes('RGBA',patch.size,bytes(out)) as output:frame.paste(output,box[:2])

def _water_patch(frame,camera,box,painter,light,power,ambient,normal_at):
    for tile in _tiles(box):
        normals=array('f')
        for y in range(tile[1],tile[3]):
            for x in range(tile[0],tile[2]):normals.extend(normal_at(x+.5,y+.5))
        if not any(normals[3::4]):continue
        with frame.crop(tile) as bg:
            with painter.compose(bg,normals,(light[0]-tile[0],tile[1]-light[1]),power,ambient) as out:frame.paste(out,tile[:2])

def paint_bundle(frame,b,fx,camera,painter,light,power,ambient,skip_splash=False):
    water=fx.waters[__import__('vfx').canonical(b.water)];left=camera.point(water[1],water[3])[0];right=camera.point(water[2],water[3])[0]
    x,y=camera.point(*b.point);x+=.5;y+=.5;r,c,T,A=b.params;radius=r+c*b.age;amplitude=A*(1-b.age/T)
    box=bundle_box(b,camera,frame.size)
    def ripple(px,py):
        if not left<=px<=right:return (0.,0.,1.,0.)
        dx,dy=px-x,(py-y)/.3;distance=sqrt(dx*dx+dy*dy)
        if abs(distance-radius)>.65:return (0.,0.,1.,0.)
        slope=(distance-radius)*amplitude;inv=1/sqrt(1+slope*slope)
        return (0.,slope*inv,inv,max(0.,1-b.age/T))
    _water_patch(frame,camera,box,painter,light,power,ambient,ripple)
    if skip_splash or b.kind not in ('exit','reentry') or b.age>=.2:return
    for position,diameter in splash_shapes(b):
        cx,cy=camera.point(*position);cx+=.5;cy+=.5;radius=diameter/2
        box=box_for(position,(diameter+2,diameter+2),camera,frame.size)
        def sphere(px,py):
            dx,dy=px-cx,py-cy;v=radius*radius-dx*dx-dy*dy
            if v<=0 or not left<=px<=right:return (0.,0.,1.,0.)
            return (dx/radius,-dy/radius,sqrt(v)/radius,floor(255*max(0.,1-b.age/.2)+.5)/255)
        _water_patch(frame,camera,box,painter,light,power,ambient,sphere)

def paint_physical_ripples(frame,world,camera,painter,light,power,ambient):
    fx=world.fx
    for ripple in world.ripples:
        visual=physical_visual(ripple)
        paint_bundle(frame,visual,fx,camera,painter,light,power,ambient,True)
        if render_id('physical_splash',ripple.impact_id) not in getattr(getattr(painter,'frame_plan',None),'skipped',()):
            water=next(w for w in world.waters if w[0]==ripple.water_id)
            for position in physical_splashes(ripple):
                cx,cy=camera.point(*position);cx+=.5;cy+=.5
                left=camera.point(water[1],water[3])[0];right=camera.point(water[2],water[3])[0]
                def pixel(x,y):
                    if not left<=x<=right or abs(x-cx)>.5 or abs(y-cy)>.5:return (0.,0.,1.,0.)
                    return (0.,0.,1.,floor(255*max(0.,1-ripple.age/.12)+.5)/255)
                _water_patch(frame,camera,box_for(position,(2,2),camera,frame.size),painter,light,power,ambient,pixel)
