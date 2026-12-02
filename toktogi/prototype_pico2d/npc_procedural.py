"""Species-specific poses for the seven 2D NPCs."""
from math import cos, hypot, pi, sin, radians

from PIL import ImageDraw

from habitat_npcs import CROSS, FALL, FEED, STRIKE, action_speed
from npc_turn_pose import ease, turn_step

SHAPES={'C212':(18,4,4,'#554337','#8e795e'), 'C213':(13,4,4,'#513929','#a06b41'),
        'C222':(26,2,3,'#514537','#a59571'), 'C231':(13,4,3,'#443d38','#66594a'),
        'C241':(19,3,3,'#445139','#809355'), 'C251':(21,3,3,'#262e34','#465149'),
        'C271':(10,4,4,'#874d36','#b97650')}
REACH={'labium_strike':31, 'bite_hold':18, 'mandible_strike':17}


def contact(code,action):
    return REACH.get(action,22), -SHAPES[code][1]-5


def paint_procedural(frame,actor,camera):
    code,action,age = actor.code,actor.action,actor.age
    length,h,pairs,head,abdomen = SHAPES[code]
    x,y = camera.point(actor.x,actor.y)
    draw=getattr(frame,'rig_draw',None) or ImageDraw.Draw(frame)
    turning = bool(actor.turn.origin)
    origin = actor.turn.origin if turning else actor.direction
    progress = actor.turn.progress if turning else 0.
    angle = pi * ease(progress)
    theta=(angle if origin>0 else pi-angle)+radians(getattr(actor,'camera_yaw',0.))
    facing = cos(theta) if getattr(actor,'camera_yaw',0.) else origin*cos(angle)
    depth = -sin(theta) if getattr(actor,'camera_yaw',0.) else -sin(angle)
    def point(longitudinal, flank, z, yaw=angle):
        theta=(yaw if origin>0 else pi-yaw)+radians(getattr(actor,'camera_yaw',0.))
        along, across = (cos(theta),-sin(theta)) if getattr(actor,'camera_yaw',0.) else (origin*cos(yaw),-sin(yaw))
        return (x+along*longitudinal-across*flank, y+.40*(across*longitudinal+along*flank)-z)

    gait = {'web_rush':26,'roam':17,'surface_walk':20,'scurry':33,'leaf_walk':19,
            'ground_search':16,'fast_run_variant':35,'creep':13,'stalk':12}.get(action,22)
    travel = action_speed(action)*2*pi/gait
    peak = max(0.,1-abs(age-.24)/.19) if action in STRIKE else 0.
    eating = (.5-.5*cos(age*26)) if action in FEED else 0.
    falling = action in FALL
    spanning = action in CROSS
    z = h+4 - 1.3*eating
    if falling:z=max(h, z-age*12)
    if action in ('idle_shelter','hide_in_litter','evade_reset','release_escape'):z-=2
    if action=='evade_or_skimming':z+=abs(sin(age*18))*4
    hanging=code=='C212' and (actor.web in ('ready','damaged') or action in ('build_sheet','repair_web'))
    if hanging:
        if hasattr(draw,'part'):draw.part='web'
        wx,wy=camera.point(actor.web_x,getattr(actor,'web_y',actor.platform.y))
        span=28*(min(1.,age/.75) if action=='build_sheet' else 1.)
        for offset in (0,4,8):
            if actor.web!='damaged' or offset!=4 or action=='repair_web':
                draw.line((wx-span,wy-16+offset,wx,wy-12+offset,wx+span,wy-16+offset),fill='#95aa9f')
        z+=3
    if action=='evade_drop':
        if hasattr(draw,'part'):draw.part='silk'
        z-=min(11,age*25)
        draw.line((x,y-25,x,y-z),fill='#a4afa7')

    for i in range(pairs):
        root=(.5-i/(pairs-1))*length*.65
        for side in (-1,1):
            group=(i+(side==1))%2
            phase=(age*gait/(2*pi)+.5*group)%1
            step=travel*(.25-phase) if phase<.5 else travel*(-.25+.5*(.5-.5*cos(2*pi*(phase-.5))))
            lift=3*sin(2*pi*(phase-.5))**2 if phase>.5 and travel else 0.
            width=side*(h+4)
            foot_x=root*1.5+step
            foot_z=lift
            if spanning and i==0:
                foot_x+=min(7,age*21)
                foot_z+=3
            if falling:width*=.5;foot_z=z*.6
            if action in ('grasp','bite_hold') and i==0:
                foot_x+=9*peak;foot_z+=4*peak;width*=1-.5*peak
            if hanging:
                foot_z=z+3
                if i==0 and action in ('build_sheet','repair_web'):
                    foot_x+=4*sin(age*22+side*pi/2)
                    foot_z+=3*abs(sin(age*22+side*pi/2))
            target_yaw = angle
            if turning:
                goal, swing = turn_step(progress,group)
                target_yaw = pi * ease(goal)
                foot_z += 3*swing
            if hasattr(draw,'part'):
                draw.part=f'leg_{side}_{i}'
                draw.support[draw.part]=not (lift or foot_z or falling or hanging)
            draw.line((point(root,side*2,z),point(root*1.2,width,z+1),
                       point(foot_x,width*1.45,foot_z,target_yaw)),fill=head,width=1)
    if hasattr(draw,'part'):draw.part='body'
    body_x,body_y=point(-length*.13,0,z)
    radius=hypot((length/2-1)*facing,(h+1)*depth)
    draw.ellipse((body_x-radius,body_y-h,body_x+radius,body_y+h),fill=abdomen,outline=head)
    if hasattr(draw,'part'):draw.part='head'
    hx,hy=point(length*.4,0,z)
    draw.ellipse((hx-3,hy-3,hx+3,hy+3),fill=head)
    if hasattr(draw,'part'):draw.part='mouth_labium' if action=='labium_strike' else 'mouth_probe' if code in ('C222','C231','C241') else 'mouth_claw'
    if peak or eating:
        reach,contact_y=contact(code,action)
        radius=(length*.55)*(1-peak)+reach*peak
        tip=point(radius,0,-contact_y)
        if action=='labium_strike':
            bend=point(length*.55,0,z-2*(1-peak))
            draw.line(((hx,hy),bend,tip),fill='#dec19d',width=2)
        elif code in ('C222','C231','C241'):
            draw.line(((hx,hy+1),point(length*.65,0,z-3),tip),fill='#665043',width=2)
        else:
            for side in (-1,1):
                draw.line(((hx,hy+side),point(length*.55,side*(2+3*peak),z),tip),fill=head,width=2)
    if pairs==3:
        for side in (-1,1):
            if hasattr(draw,'part'):draw.part=f'antenna_{side}'
            sweep=sin(age*8+side)*1.8
            draw.line(((hx,hy-2),point(length*.5+5,side*2,z+5),
                       point(length*.5+9+sweep,side*4,z+6)),fill=head)
