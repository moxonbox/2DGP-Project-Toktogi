"""Commit-only fungal marks; bounded tiles share lighting and water material helpers."""
from array import array
from dataclasses import dataclass
from math import cos, sin, floor, isfinite, sqrt
from PIL import Image, ImageDraw
from water_render import linear
from vfx_render import _tiles, area

REVISION = 'fungal_commit_material_r02'
EXTRA_PIXELS = 65536  # Shared with optional presentation, separate from the E01 core quota.
RESERVED_BYTES = 512 * 1024  # Owned plan, masks, coefficients, normals and simultaneous tile copies.
KINDS = ('fungus_spore_puff_release', 'fungus_peridiole_release')


@dataclass(frozen=True)
class Mark:
    identifier: tuple
    puff: bool
    alpha: int
    origin: tuple
    world_point: tuple
    centres: tuple
    boxes: tuple


@dataclass(frozen=True)
class Plan:
    marks: tuple
    pixels: int
    skipped: tuple
    evaluations: tuple


def prepare(controller, now, camera, size, *, available=EXTRA_PIXELS, surface_boxes=None):
    if (not isfinite(now) or len(size)!=2 or any(type(v) is not int or v<=0 for v in size)
            or type(available) is not int or not 0<=available<=EXTRA_PIXELS):
        raise ValueError('Invalid fungal frame context')
    if len(controller.presentation)>8:raise ValueError('Fungal committed receipt cap')
    marks=[];skipped=[];rows=[];used=0;seen={}
    for event in controller.presentation:
        if (event['kind'] not in KINDS or not isinstance(event['source_id'],str)
                or any(type(event[k]) is not int or event[k]<0 for k in ('generation','event_id'))
                or len(event['point'])!=2 or not all(map(isfinite,(*event['point'],event['at'])))):
            raise ValueError('Invalid fungal committed receipt')
        identifier=(event['source_id'],event['generation'],event['event_id'],event['actor_id'])
        snapshot=(event['kind'],tuple(event['point']),event['at'],event['episode_id'])
        if identifier in seen:
            if seen[identifier]!=snapshot:raise ValueError('Conflicting fungal committed receipt')
            continue
        seen[identifier]=snapshot
        age=now-event['at']
        if not 0<=age<.75:continue
        alpha=max(0,round(245*(1-age/.75)))
        if not alpha:continue
        puff=event['kind']==KINDS[0];seed=event['event_id']+event['generation']*17
        centres=[]
        for index in range(9 if puff else 5):
            angle=(seed+index*2.399963)%6.283185
            centres.append((32+cos(angle)*(3+age*32),80-age*(85 if puff else 55)+sin(angle)*(3+age*15)))
        x,y=camera.point(*event['point']);origin=(x-32,y-80)
        box=(max(0,origin[0]),max(0,origin[1]),min(size[0],origin[0]+64),min(size[1],origin[1]+96))
        boxes=tuple(_tiles(box)) if area(box) else ()
        # Occlusion/material evaluation, linear composition and conservative transfer.
        extra=tuple(b for tile in boxes for b in (surface_boxes(tile) if surface_boxes else ()))
        if any(len(b)!=4 or any(type(v) is not int for v in b) or not area(b) for b in extra):
            raise ValueError('Invalid fungal surface evaluation target')
        cost=sum(area(tile)*4 for tile in boxes)+sum(area(b) for b in extra)
        if used+cost>available:skipped.append((identifier,'shading_budget'));continue
        marks.append(Mark(identifier,puff,alpha,origin,tuple(event['point']),tuple(centres),boxes))
        rows.extend((identifier,tile,4) for tile in boxes)
        rows.extend((identifier,b,1) for b in extra);used+=cost
    return Plan(tuple(marks),used,tuple(skipped),tuple(rows))


def coverage(mark):
    """Keep the bounded 64x96 tile and 9/5 grains, with readable plume coverage."""
    image=Image.new('L',(64,96));draw=ImageDraw.Draw(image)
    radius=3 if mark.puff else 2
    for x,y in mark.centres:
        draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=255)
    return image


def paint(frame, plan, painter, light, power, ambient, *, protection=None, occlusion=None, waters=()):
    if (len(light)!=2 or not all(map(isfinite,(*light,power,ambient))) or power<0 or ambient<0):
        raise ValueError('Invalid fungal lighting')
    if protection is not None:
        raw,size=protection
        if type(raw) is not bytes or tuple(size)!=frame.size or len(raw)!=size[0]*size[1]:
            raise ValueError('Invalid fungal owned protection mask')
    for mark in plan.marks:
        if not mark.boxes:continue
        with coverage(mark) as covered:
            mask=covered.tobytes()
        for box in mark.boxes:
            w,h=box[2]-box[0],box[3]-box[1]
            # Reuse actual static/bent surface coverage; final foreground remains drawn once.
            hidden=occlusion(box) if occlusion else Image.new('L',(w,h))
            try:
                if hidden.mode!='L' or hidden.size!=(w,h):raise ValueError('Invalid fungal surface coverage')
                hidden_bytes=hidden.tobytes()
            finally:hidden.close()
            values=array('d' if mark.puff else 'f',[0.])*(w*h*4);any_covered=False
            for py in range(box[1],box[3]):
                for px in range(box[0],box[2]):
                    i=((py-box[1])*w+px-box[0])*4
                    if mark.puff:values[i]=1.
                    lx,ly=px-mark.origin[0],py-mark.origin[1]
                    if not mask[ly*64+lx] or hidden_bytes[i//4]:continue
                    if protection and protection[0][py*frame.width+px]:continue
                    wx=mark.world_point[0]+lx-32+.5;wy=mark.world_point[1]+ly-80+.5
                    if any(left<=wx<=right and wy>=y for _,left,right,y in waters):continue
                    any_covered=True;a=mark.alpha/255
                    if mark.puff:
                        d2=(light[0]-px)**2+(light[1]-py)**2+116**2
                        diffuse=max(.85,ambient+power*1.32/(1+d2/32000)*116/sqrt(d2)*.88)
                        values[i]=1-a
                        for k,v in enumerate((247,228,161)):values[i+k+1]=a*linear(v)*diffuse
                    else:
                        cx,cy=min(mark.centres,key=lambda p:(lx+.5-p[0])**2+(ly+.5-p[1])**2)
                        dx,dy=(lx+.5-cx)/2.5,-(ly+.5-cy)/2.5
                        nz=sqrt(max(.01,1-dx*dx-dy*dy));inv=1/sqrt(dx*dx+dy*dy+nz*nz)
                        values[i:i+4]=array('f',(dx*inv,dy*inv,nz*inv,a))
            if not any_covered:continue
            if mark.puff:
                if getattr(frame,'is_gpu_viewport',False):
                    frame.flush();frame.canvas.linear_double_patch(values,(w,h),box[:2]);frame._changed()
                else:
                    from presentation_native import merge
                    from gpu_device import native_library
                    dll=getattr(getattr(painter.renderer,'device',None),'dll',None) or getattr(painter,'fungal_dll',None)
                    if dll is None:painter.fungal_dll=dll=native_library()
                    with frame.crop(box) as background,merge(dll,background,values) as output:frame.paste(output,box[:2])
            else:
                with frame.crop(box) as background:
                    with painter.compose(background,values,(light[0]-box[0],box[1]-light[1]),power,max(.65,ambient)) as output:
                        frame.paste(output,box[:2])
