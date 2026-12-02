"""Opt-in read-only outlines of active physics shapes and sampled preview parts."""
from math import hypot,atan2,degrees
from collision_primitives import compact_rows
from PIL import Image,ImageDraw

COLORS={'Block':(100,230,155,255),'Character':(255,235,110,255),
        'Hurt':(255,125,145,255),'Sense':(95,205,255,255),'Work':(255,190,85,255),'Foot':(195,155,255,255)}

def capsule(draw,a,b,r,color):
    dx,dy=b[0]-a[0],b[1]-a[1];length=hypot(dx,dy)
    if length:
        nx,ny=-dy*r/length,dx*r/length
        draw.line((a[0]+nx,a[1]+ny,b[0]+nx,b[1]+ny),fill=color,width=1)
        draw.line((a[0]-nx,a[1]-ny,b[0]-nx,b[1]-ny),fill=color,width=1)
        angle=degrees(atan2(dy,dx))
        draw.arc((a[0]-r,a[1]-r,a[0]+r,a[1]+r),angle+90,angle+270,fill=color,width=1)
        draw.arc((b[0]-r,b[1]-r,b[0]+r,b[1]+r),angle-90,angle+90,fill=color,width=1)
    else:
        draw.ellipse((a[0]-r,a[1]-r,a[0]+r,a[1]+r),outline=color,width=1)

def rows(draw,parts,point,scale=1):
    for row in compact_rows(parts):
        color=COLORS.get(row['role'],COLORS['Sense'])
        if row['kind']=='poly':
            points=[point(p) for p in row['vertices']]
            if points:draw.line(points+[points[0]],fill=color,width=1)
        elif row['kind']=='capsule':capsule(draw,point(row['a']),point(row['b']),max(.5,row['radius']*scale),color)
        elif row['kind']=='circle':
            p=point(row.get('center',(0,0)));capsule(draw,p,p,row['radius']*scale,color)

def game_overlay(game,camera,size):
    import pymunk
    image=Image.new('RGBA',size);draw=ImageDraw.Draw(image)
    physics=game.physics
    if callable(getattr(physics,'debug_geometry',None)):
        geometry=physics.debug_geometry()
    else:
        geometry=[]
        raw=(physics.debug_shapes() if callable(getattr(physics,'debug_shapes',None)) else
             ((shape,physics.identities.get(shape,('','','Character'))) for shape in physics.space.shapes))
        for shape,identity in raw:
            box=shape.cache_bb()
            if isinstance(shape,pymunk.Poly):kind='poly';points=tuple(tuple(shape.body.local_to_world(p)) for p in shape.get_vertices());radius=0.
            elif isinstance(shape,pymunk.Segment):kind='capsule';points=tuple(tuple(shape.body.local_to_world(p)) for p in (shape.a,shape.b));radius=shape.radius
            else:kind='circle';points=(tuple(shape.body.local_to_world(shape.offset)),);radius=shape.radius
            geometry.append((identity,kind,points,radius,(box.left,box.bottom,box.right,box.top)))
    for identity,kind,points,radius,box in geometry:
        a=camera.point(box[0],box[1]);b=camera.point(box[2],box[3])
        if b[0]<0 or a[0]>size[0] or b[1]<0 or a[1]>size[1]:continue
        color=COLORS.get(identity[2],COLORS['Character'])
        if identity[2]=='Work':color=(130,145,160,255)
        if identity[2]=='Hurt':
            active=True
            if identity[0]=='C011':active=game.time>=game.hit_until
            elif identity[0]=='C261':active=game.pond.phase=='attack' and not game.pond.repelled
            elif game.npcs and identity[0] in game.npcs.actors:active=game.time>=game.npcs.actors[identity[0]].hurt_until
            if not active:color=(130,145,160,255)
        points=[camera.point(*point) for point in points]
        if kind=='poly':draw.line(points+[points[0]],fill=color,width=1)
        elif kind=='capsule':capsule(draw,*points,radius,color)
        else:
            point=points[0];draw.ellipse((point[0]-radius,point[1]-radius,point[0]+radius,point[1]+radius),outline=(255,0,255,255),width=1)
    controller=getattr(game,'fungal_launch',None)
    if controller:
        for bounds,eligible,pending in controller.debug_sensors(game):
            left,top,right,bottom=bounds
            color=COLORS['Work'] if pending else COLORS['Sense'] if eligible else (130,145,160,255)
            draw.rectangle((*camera.point(left,top),*camera.point(right,bottom)),outline=color,width=1)
    for probe in getattr(game,'collision_probes',()):
        if isinstance(probe,dict):
            a,b,radius=probe['a'],probe['b'],probe['radius'];color=(255,235,110,255) if probe['hit'] else COLORS['Work']
            for row in probe['rows']:
                if row['kind']=='capsule':capsule(draw,camera.point(*row['a']),camera.point(*row['b']),row['radius'],color)
                else:
                    points=[camera.point(*v) for v in row['vertices']];draw.line(points+[points[0]],fill=color,width=1)
        else:a,b,radius=probe;color=COLORS['Work']
        capsule(draw,camera.point(*a),camera.point(*b),radius,color)
    return image

def preview_overlay(frame,assets,rig_preview,key,origin,scale):
    if key[0].startswith('rig/'):
        code=rig_preview.catalog[key[0]]['code'];player=rig_preview.player(code)
        sample=rig_preview.collision_samples.get(code);pivot=rig_preview.pivot(code);parts=[]
        if sample is None:return
        if not hasattr(sample,'metadata'):parts=player.collision_rows(sample)
        elif code=='C261':
            from rig_collision import RigSensors
            from vfx_native import skin_xy
            if not hasattr(player,'collision_sensors'):player.collision_sensors=RigSensors(player.rig,player.dll)
            ca,cb=player.coefficient_corrections or (sample.first.coefficients,sample.second.coefficients)
            streams=[]
            for source,c in ((sample.first,ca),(sample.second,cb)):
                streams.append(skin_xy(player.rig.bind[sample.view],player.rig.bone_ids,player.rig.weights,player.rig.bone_count,c,player.rig.source_index,source.residuals))
            parts=player.collision_sensors.rows(*streams,sample.blend,pivot)
        else:
            for tag,leg in sample.metadata.get('legs',{}).items():
                for a,b in (('root','knee'),('knee','tip')):
                    parts.append({'kind':'capsule','role':'Sense','a':leg[a],'b':leg[b],'radius':1.})
            ca,cb=sample.first.coefficients,sample.second.coefficients;u=sample.blend
            for segment in player.rig.manifest.get('bone_segments',{}).values():
                off=segment['bone_index']*12;c=[ca[off+i]*(1-u)+cb[off+i]*u for i in range(12)]
                def point(p):return (sum(c[i]*p[i] for i in range(3))+c[3]-pivot[0],sum(c[4+i]*p[i] for i in range(3))+c[7]-pivot[1])
                parts.append({'kind':'capsule','role':'Sense','a':point(segment['a']),'b':point(segment['b']),'radius':max(.5,segment['radius_px'])})
    else:
        pivot=assets.pivot;parts=assets.collision_profiles.get(':'.join(map(str,key)),())
    def screen(p):return tuple(round(origin[i]+(pivot[i]+p[i])*scale) for i in (0,1))
    rows(ImageDraw.Draw(frame),parts,screen,scale)
