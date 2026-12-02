from PIL import Image, ImageDraw, ImageFont, ImageChops
from pathlib import Path
from math import ceil, hypot, sin
from functools import lru_cache
from camera import Camera
from gpu_frame import paint_over
from world import World
from health_ui import draw_hp_bars
from geometry import Rect,bounds,circle_bounds,crop_box
"""Playfield renderer. Physics supplies world positions; the renderer owns lighting."""
SCREEN = (1280, 744)
FIELD = Rect(0, 0, 960, 560)
FIELD.center = (SCREEN[0] // 2, SCREEN[1] // 2)
PLAY_CLEAR = (99, 108, 112)
TINT = (240, 246, 223)
LIME = (212, 238, 163)

@lru_cache(maxsize=2)
def _jump_gauge_font(size=24):
    from game_font import resolve_font
    return ImageFont.truetype(str(resolve_font()),size)


def hurt_flash_active(g,presentation=None):
    return g.time<g.hurt_until and not (presentation and presentation.actor_tint('C011'))


def draw_player(frame, image, origin, game):
    from death_runtime import paint_sprite
    if not paint_sprite(frame, image, origin, game):
        frame.alpha_composite(image, origin)


def jump_gauge_bounds(g,camera,*,local=False):
    width,height=172,60
    left,top,right,bottom=(0,0,*FIELD.size) if local else (FIELD.x,FIELD.y,FIELD.right,FIELD.bottom)
    vl,vt,vr,vb=getattr(camera,'visible',(0,0,*FIELD.size))
    left+=ceil(vl);top+=ceil(vt)
    right-=ceil(FIELD.w-vr);bottom-=ceil(FIELD.h-vb)
    width=min(width,max(1,right-left-16))
    height=min(height,max(1,bottom-top-16))
    x,y=camera.point(g.x,g.y)
    if not local:x+=FIELD.x;y+=FIELD.y
    if getattr(g,'water',None):y+=round(g.water.player_offset)
    x=max(left+8,min(right-width-8,round(x-width/2)))
    y=round(y+12)
    y=max(top+8,min(bottom-height-8,y))
    return x,y,x+width,y+height


def dialog_bounds(camera):
    l,t,r,b=getattr(camera,'visible',(0,0,*FIELD.size));width=min(510,max(1,int(r-l)-16));height=105
    x=FIELD.x+round((l+r-width)/2);y=FIELD.y+round(max(t+8,min(b-height-8,160)))
    return x,y,x+width+1,y+height+1


def draw_jump_gauge(frame,g,camera,*,local=False):
    power=g.jump_gauge_power
    if power is None:return None
    from growth import JUMP_GAUGE_MIN
    font=_jump_gauge_font(18)
    x,y,right,bottom=jump_gauge_bounds(g,camera,local=local)
    width,height=right-x,bottom-y
    if width<30 or height<23:return None
    value=max(0.,min(1.,(power-JUMP_GAUGE_MIN)/(1-JUMP_GAUGE_MIN)))
    with Image.new('RGBA',(width,height)) as panel:
        draw=ImageDraw.Draw(panel)
        draw.fontmode='1'
        outline=(18,25,23,240)
        def text(at,label):
            draw.text(at,label,anchor='mt',font=font,fill=(250,253,240,255),
                      stroke_width=1,stroke_fill=outline)

        wind=getattr(g,'wind',None)
        wind_label=f'{wind.strength:.1f}' if wind else ''
        wind_width=ceil(draw.textlength(wind_label,font=font))+4
        show_wind=wind is not None and width>=30+wind_width
        bar_width=min(83,width-4-(wind_width+4 if show_wind else 0))
        bar_left=2 if show_wind else (width-bar_width)//2
        bar_y=23
        filled=round(bar_width*value)
        draw.rounded_rectangle((bar_left-2,bar_y-2,bar_left+bar_width+1,bar_y+10),
                               radius=3,fill=(25,44,51,204),outline=(144,201,202,230))
        if filled:
            draw.rounded_rectangle((bar_left,bar_y,bar_left+filled-1,bar_y+8),
                                   radius=2,fill=(129,209,215,204))
            if filled>=6:
                draw.line((bar_left+2,bar_y+1,bar_left+filled-3,bar_y+1),fill=(240,249,214,160))

        if show_wind:
            cx=bar_left+bar_width+3+wind_width//2
            cy=bar_y+4
            text((cx,1),wind_label)
            if wind.strength:
                ux,uy=(v/wind.strength for v in wind.acceleration)
                tail=(round(cx-ux*5),round(cy-uy*5))
                tip=(round(cx+ux*5),round(cy+uy*5))
                stem=max(1,(wind.arrow_width+1)//2)
                bx,by=cx+ux,cy+uy
                head=(tip,(round(bx-uy*3),round(by+ux*3)),(round(bx+uy*3),round(by-ux*3)))
                draw.line((tail,tip),fill=outline,width=stem+2)
                draw.line((tail,tip),fill=(*TINT,204),width=stem)
                draw.polygon(head,fill=(*TINT,204),outline=outline)
            else:
                draw.line((cx-3,cy,cx+3,cy),fill=outline,width=3)
                draw.line((cx-3,cy,cx+3,cy),fill=(*TINT,204))

        percent=f'{round(power*100)}%'
        label=f'Lv.{g.growth_level}  {percent}'
        if draw.textlength(label,font=font)>width-4:label=percent
        half=ceil(draw.textlength(label,font=font)/2)+1
        text((max(half,min(width-half,bar_left+bar_width//2)),40),label)
        frame.alpha_composite(panel,(x,y))
    return x,y,right,bottom


def draw_jump_preview(frame, game, camera, *, local=False):
    power=getattr(game,'jump_gauge_power',None)
    support=getattr(game,'support',None)
    if power is None or support is None or getattr(game,'run','Playing')!='Playing':
        return None
    from gpu_frame import draw as draw_frame
    from growth import launch_velocity
    from physics import GRAVITY
    held=getattr(game,'held',())
    direction=int('right' in held)-int('left' in held)
    if not direction:
        direction=-1 if getattr(game,'view','right')=='left' else 1
    aim=int('up' in held)-int('down' in held)
    if not aim and 'up' not in held and 'down' not in held:
        aim=max(-1,min(1,int(getattr(game,'aim',0))))
    offer=getattr(game,'offer',None)
    now=float(getattr(game,'time',0.))
    bonus=offer is not None and offer[0] is support and now-offer[1]<=.165
    recovery=float(getattr(game,'recovery',0.))>0 and not bonus
    level=int(getattr(game,'growth_level',1))
    speed=float(getattr(game,'vx',0.))
    vx,vy=launch_velocity(level,speed,bonus,recovery,aim,direction,strength=float(power))
    wind=getattr(game,'wind',None)
    ax,ay=wind.acceleration if wind is not None else (0.,0.)
    x0=float(getattr(game,'x',0.))
    y0=float(getattr(game,'y',0.))+float(getattr(getattr(game,'water',None),'player_offset',0.))
    vl,vt,vr,vb=getattr(camera,'visible',(0,0,*FIELD.size))
    ox,oy=(0,0) if local else FIELD.topleft
    brush=draw_frame(frame)
    count=14
    step_dt=.035
    drawn=0
    for i in range(1,count+1):
        t=i*step_dt
        wx=x0+vx*t+.5*ax*t*t
        wy=y0+vy*t+.5*(GRAVITY+ay)*t*t
        px,py=camera.point(wx,wy)
        r=3 if i<=5 else 2
        if not (vl+r<=px<=vr-r and vt+r<=py<=vb-r):
            continue
        u=(i-1)/(count-1)
        alpha=round(206*(1.-u)**1.6+26)
        sx,sy=round(px)+ox,round(py)+oy
        paint_over(frame,'ellipse',(sx-r,sy-r,sx+r,sy+r),fill=(*LIME,alpha))
        drawn+=1
    return drawn


def draw_wayfinding(frame, game, camera, *, local=False):
    if getattr(game,'run','Playing')!='Playing':
        return None
    world=getattr(game,'world',None)
    if world is None or getattr(world,'legacy',True):
        return None
    vl,vt,vr,vb=getattr(camera,'visible',(0,0,*FIELD.size))
    candidates=[]
    pond=getattr(game,'pond',None)
    if pond is not None and not getattr(pond,'dead',False) and getattr(pond,'phase',None)=='warn':
        mouth=getattr(pond,'mouth',None)
        if mouth is not None:
            candidates.append((mouth,'threat'))
    states=getattr(world,'states',{})
    project=getattr(world,'project_entity',None)
    for entity in getattr(world,'entities',()):
        if entity.kind=='beacon' and not states.get(entity.key,False):
            pt=project(entity).point if project else entity.point
            candidates.append((pt,'beacon'))
    goal_ready=getattr(world,'goal_ready',None)
    if callable(goal_ready) and goal_ready():
        course=getattr(world,'course',None)
        if course is not None:
            goal_p=next((p for p in course.platforms if p.kind=='goal'),None)
            if goal_p is not None:
                candidates.append(((course.goal_span[1]-33,goal_p.y),'goal'))
    gx,gy=float(getattr(game,'x',0.)),float(getattr(game,'y',0.))
    offscreen=[]
    for (wx,wy),kind in candidates:
        px,py=camera.point(wx,wy)
        if not (vl<=px<=vr and vt<=py<=vb):
            offscreen.append((hypot(wx-gx,wy-gy),px,py,kind))
    if not offscreen:
        return None
    _,px,py,kind=min(offscreen,key=lambda item:item[0])
    inset=10.
    cx_min,cy_min=vl+inset,vt+inset
    cx_max,cy_max=vr-inset,vb-inset
    if cx_min>=cx_max or cy_min>=cy_max:
        return None
    vcx,vcy=(vl+vr)/2.,(vt+vb)/2.
    dx,dy=px-vcx,py-vcy
    dist=hypot(dx,dy)
    if dist<1e-6:
        return None
    ux,uy=dx/dist,dy/dist
    tx=((cx_max-vcx)/ux if ux>0 else (cx_min-vcx)/ux) if abs(ux)>1e-6 else float('inf')
    ty=((cy_max-vcy)/uy if uy>0 else (cy_min-vcy)/uy) if abs(uy)>1e-6 else float('inf')
    t=min(tx,ty)
    ox,oy=(0,0) if local else FIELD.topleft
    sx,sy=vcx+ux*t+ox,vcy+uy*t+oy
    pts=[
        (round(sx+ux*6),round(sy+uy*6)),
        (round(sx-ux*5-uy*5),round(sy-uy*5+ux*5)),
        (round(sx-ux*2),round(sy-uy*2)),
        (round(sx-ux*5+uy*5),round(sy-uy*5-ux*5)),
    ]
    from gpu_frame import draw as draw_frame
    color=(245,186,92,235) if kind=='threat' else (*LIME,235) if kind=='beacon' else (*TINT,235)
    paint_over(frame,'polygon',pts,fill=color,outline=(24,34,29,220))
    return round(sx),round(sy),kind


def platforms(level):
    scenery = Image.new('RGBA', FIELD.size)
    for p in level:
        leaf = p.kind in ('elastic', 'goal')
        base = (97, 125, 62) if leaf else (95, 75, 51)
        shadow = (49, 73, 46) if leaf else (54, 48, 37)
        edge = (166, 193, 104) if leaf else (132, 138, 84)
        x0, x1, y = (p.x0, p.x1, p.y)
        ImageDraw.Draw(scenery).polygon([(x0, y + 5), (x1, y + 4), (x1 - 8, p.bottom), (x0 + 19, p.bottom), (x0 + 7, y + 16)], fill=shadow)
        ImageDraw.Draw(scenery).polygon([(x0 + 6, y - 14), (x1 - 6, y - 14), (x1, y + 6), (x1 - 8, y + 11), (x0 + 7, y + 11), (x0, y + 5)], fill=base)
        ImageDraw.Draw(scenery).line(((x0 + 6, y - 14), (x1 - 6, y - 14)), fill=edge, width=2)
    return scenery

class PlayView:

    def __init__(self, assets, course, *, world=None, asset_root=None):
        self.assets = assets
        self.world=world or World(course)
        self.camera=Camera(self.world)
        self.environment=None
        self.distant_leaves=None
        if not self.world.legacy:
            from environment import DistantLeaves, Environment
            self.environment=Environment(asset_root)
            self.environment.terrain(self.world)
            self.distant_leaves=DistantLeaves(tuple(self.environment.variants.values()),(
                (24,394,62),(72,401,39),(338,319,69),(392,333,44),(627,255,52),
                (808,180,69),(861,187,45),(1115,99,70),(1171,108,41),
                (1325,-10,59),(1506,-93,68),(1560,-84,38)))
        self.terrain = platforms(course.platforms)
        self.goal = (course.goal_span[1] - 33, next((p.y for p in course.platforms if p.kind == 'goal')))

    def step(self,g,dt):
        self.camera.step(g,dt)

    def point(self,x,y):
        px,py=self.camera.point(x,y)
        return FIELD.x+px,FIELD.y+py

    def light_at(self, x, y):
        drift = 2 * round(24 * max(0.0, min(1.0, x / FIELD.width))) - 24
        px,py=self.point(x,y)
        return px-45+drift,py-87

    def draw(self, screen, g):
        if not self.world.legacy:
            return self.draw_world(screen,g)
        course = g.course
        screen.paste(PLAY_CLEAR, (0, 0, *screen.size))
        x, y = self.point(0,0)
        ready = g.ready_work()
        light = self.light_at(g.x, g.y)
        screen.alpha_composite(self.terrain, (x,y))
        if g.offer and g.support and (g.prep is None):
            p = g.support
            ImageDraw.Draw(screen).line(((x + p.x0 + 6, y + p.y - 14), (x + p.x1 - 6, y + p.y - 14)), fill=LIME, width=2)
        floor = min((p.y for p in course.platforms if p.x0 <= g.x <= p.x1 and p.y >= g.y - 0.1), default=None)
        if floor is not None:
            lift = max(0, floor - g.y)
            shadow = Image.new('RGBA', (74, 18))
            alpha = max(0, 116 - round(lift * 1.6))
            ImageDraw.Draw(shadow).ellipse(bounds((4, 3, 60, 7)), fill=(10, 16, 14, alpha))
            shift = int((x + g.x - light[0]) * 0.035 * min(1, lift / 30))
            screen.alpha_composite(shadow, tuple(map(round, (x + round(g.x) - 33 + shift, y + floor - 4))))
        for i in range(g.food):
            px = x + course.food_touch[0] + i * 5 - 7
            py = y + course.food_touch[1] + 3
            ImageDraw.Draw(screen).line(((px + 3, py), (px + 3, y + course.food[1])), fill=(118, 141, 83), width=1)
            ImageDraw.Draw(screen).polygon([(px, py - 2), (px + 2, py - 7), (px + 6, py - 3), (px + 3, py)], fill=LIME if 'food' in ready else (214, 190, 123))
        for point, active in ((course.beacon, g.beacon), (self.goal, g.beacon)):
            px, py = (x + point[0], y + point[1])
            ImageDraw.Draw(screen).line(((px, py), (px, py - 24)), fill=(113, 147, 103), width=3)
            ImageDraw.Draw(screen).polygon([(px, py - 33), (px + 8, py - 24), (px, py - 15), (px - 8, py - 24)], fill=(212, 238, 163) if active else (145, 149, 124))
            if point == course.beacon:
                ImageDraw.Draw(screen).ellipse(bounds((x + course.beacon_touch[0] - 4, y + course.beacon_touch[1] - 2, 9, 4)), fill=LIME if active or 'beacon' in ready else (178, 164, 117))
            if point != course.beacon and g.run == 'Cleared':
                ImageDraw.Draw(screen).polygon([(px, py - 33), (px + 8, py - 24), (px, py - 15), (px - 8, py - 24)], fill=TINT)
        if g.checkpoint:
            px, py = (x + course.checkpoint[0], y + course.checkpoint[1])
            ImageDraw.Draw(screen).line(((px, py), (px, py - 18)), fill=(184, 214, 151), width=2)
            ImageDraw.Draw(screen).polygon([(px, py - 18), (px + 13, py - 15), (px, py - 9)], fill=LIME)
        if g.shell:
            px, py = (x + course.shell[0], y + course.shell[1])
            ImageDraw.Draw(screen).polygon([(px - 16, py), (px - 12, py - 10), (px - 6, py - 7), (px, py - 15), (px + 6, py - 7), (px + 12, py - 10), (px + 16, py)], fill=(196, 126, 94))
        if not g.collected:
            px, py = (x + course.collect_touch[0], y + course.collect_touch[1])
            ImageDraw.Draw(screen).ellipse(bounds((px - 4, py - 3, 9, 6)), fill=LIME if 'collect' in ready else (220, 188, 115))
            ImageDraw.Draw(screen).line(((px - 2, py), (px + 2, py - 2)), fill=(102, 124, 69), width=1)
        key = g.visual()
        pivot_x, pivot_y = self.assets.pivot
        origin = (x + round(g.x) - pivot_x, y + round(g.y) - pivot_y)
        image = self.assets.render(key, 'lit', origin, light, power=0.82, ambient=0.34)
        if hurt_flash_active(g):
            image = image.copy()
            image = ImageChops.add(image, Image.new('RGBA', image.size, (30, 6, 0, 0)))
        draw_player(screen, image, tuple(map(round, origin)), g)
        draw_hp_bars(screen,g,self.camera)
        draw_jump_gauge(screen,g,self.camera)

    def draw_world(self,screen,g):
        screen.paste((*PLAY_CLEAR,255),(0,0,*screen.size))
        frame=Image.new('RGBA',SCREEN,(*PLAY_CLEAR,255));draw=ImageDraw.Draw(frame)
        if self.environment:
            self.distant_leaves.draw(frame,self.camera,FIELD.topleft)
            # Crop before alpha composition so offscreen terrain does not allocate a world-sized scratch image.
            x,y=self.point(*self.environment.origin)
            visible=self.environment.image.crop((FIELD.x-x,FIELD.y-y,FIELD.right-x,FIELD.bottom-y))
            frame.alpha_composite(visible,FIELD.topleft)
            visible.close()
        else:
            for p in g.course.platforms:
                x0,y=self.point(p.x0,p.y);x1,bottom=self.point(p.x1,p.bottom)
                draw.polygon(((x0,y-14),(x1,y-14),(x1-8,bottom),(x0+8,bottom)),fill=(97,125,62))
                draw.line(((x0+6,y-14),(x1-6,y-14)),fill=(166,193,104),width=2)
        ready=g.ready_work()
        for e in g.world.entities:
            value=g.world.states[e.key];px,py=self.point(*e.point);tx,ty=self.point(*e.touch)
            color=LIME if e.key in ready else (214,190,123)
            if e.kind=='food':
                for i in range(value):
                    x=tx+i*5-7
                    draw.line(((x+3,ty+3),(x+3,py)),fill=(118,141,83))
                    draw.polygon(((x,ty+1),(x+2,ty-4),(x+6,ty),(x+3,ty+3)),fill=color)
            elif e.kind=='beacon':
                draw.line(((px,py),(px,py-24)),fill=(113,147,103),width=3)
                draw.polygon(((px,py-33),(px+8,py-24),(px,py-15),(px-8,py-24)),fill=LIME if value else (145,149,124))
                draw.ellipse((tx-4,ty-2,tx+4,ty+1),fill=LIME if value else color)
            elif e.kind=='collect' and not value:
                draw.ellipse((tx-4,ty-3,tx+4,ty+2),fill=color)
            elif e.kind=='shell' and value:
                draw.polygon(((px-16,py),(px-12,py-10),(px-6,py-7),(px,py-15),(px+6,py-7),(px+12,py-10),(px+16,py)),fill=(196,126,94))
        px,py=self.point(*self.goal)
        draw.line(((px,py),(px,py-24)),fill=(113,147,103),width=3)
        draw.polygon(((px,py-33),(px+8,py-24),(px,py-15),(px-8,py-24)),fill=TINT if g.run=='Cleared' else LIME if g.world.goal_ready() else (145,149,124))
        if g.checkpoint:
            cp=next(c for c in g.world.checkpoints if c.checkpoint_id==g.world.checkpoint_id)
            px,py=self.point(*cp.point)
            draw.line(((px,py),(px,py-18)),fill=LIME,width=2)
            draw.polygon(((px,py-18),(px+13,py-15),(px,py-9)),fill=LIME)
        if g.offer and g.support and g.prep is None:
            p=g.support;draw.line((self.point(p.x0+6,p.y-14),self.point(p.x1-6,p.y-14)),fill=LIME,width=2)
        light=self.light_at(g.x,g.y)
        floor=min((p.y for p in g.course.platforms if p.x0<=g.x<=p.x1 and p.y>=g.y-.1),default=None)
        if floor is not None:
            shadow=Image.new('RGBA',(74,18));lift=max(0,floor-g.y)
            ImageDraw.Draw(shadow).ellipse((4,3,63,9),fill=(10,16,14,max(0,116-round(lift*1.6))))
            sx,sy=self.point(g.x,floor)
            shift=int((self.point(g.x,g.y)[0]-light[0])*.035*min(1,lift/30))
            frame.alpha_composite(shadow,(sx-33+shift,sy-4))
        px,py=self.point(g.x,g.y);origin=(px-self.assets.pivot[0],py-self.assets.pivot[1])
        sprite=self.assets.render(g.visual(),'lit',origin,light,power=.82,ambient=.34)
        if hurt_flash_active(g):sprite=ImageChops.add(sprite,Image.new('RGBA',sprite.size,(30,6,0,0)))
        draw_player(frame, sprite, origin, g)
        screen.paste(frame.crop(crop_box(FIELD)),FIELD.topleft)
        draw_jump_preview(screen,g,self.camera)
        draw_hp_bars(screen,g,self.camera)
        draw_jump_gauge(screen,g,self.camera)
        draw_wayfinding(screen,g,self.camera)

    def close(self):
        if self.distant_leaves:self.distant_leaves.close()
        self.terrain.close()
