"""Reusable 2D primitive parts for the seven authored procedural species."""
from array import array
from types import SimpleNamespace
from math import cos,sin,pi,hypot,sqrt
from PIL import ImageColor


class PartRecorder:
    def __init__(self):self.part='body';self.counts={};self.commands={};self.support={}

    def add(self,kind,points,color,width=1):
        i=self.counts.get(self.part,0);self.counts[self.part]=i+1
        self.commands[f'{self.part}/{i}']=(kind,points,ImageColor.getrgb(color) if isinstance(color,str) else tuple(color[:3]),width)

    def line(self,xy,fill=None,width=1):
        if xy and isinstance(xy[0],(int,float)):xy=list(zip(xy[::2],xy[1::2]))
        self.add('line',list(xy),fill,width)

    def ellipse(self,box,fill=None,outline=None,width=1):
        if outline:
            self.add('ellipse',tuple(box),outline)
            box=(box[0]+width,box[1]+width,box[2]-width,box[3]-width)
        if fill:self.add('ellipse',tuple(box),fill)


def capture_pose(actor):
    from npc_procedural import paint_procedural
    recorder=PartRecorder();frame=SimpleNamespace(rig_draw=recorder)
    paint_procedural(frame,actor,SimpleNamespace(point=lambda x,y:(96+x-actor.x,128+y-actor.y)))
    return recorder


def capture(actor):return capture_pose(actor).commands


class ProceduralRig:
    def __init__(self,actor):
        self.code=actor.code;self.gpu=None;self.prepared=None;self.pose_key=None;self.geometry_key=None;self.targets={};self.knees={}
        self.commands={};self.parts=[];self.geometry_parts={};self.stats={'renderer':'CPU authored primitive rig','view_changes':0,'draw_file_reads':0,'draw_png_decodes':0}
        probe=SimpleNamespace(**actor.__dict__);probe.turn=SimpleNamespace(origin=0,progress=0.);probe.camera_yaw=0.
        from npc_procedural import SHAPES
        from habitat_npcs import STRIKE,FEED,FALL,CROSS
        for action in sorted({*STRIKE,*FEED,*FALL,*CROSS,'build_sheet','repair_web','evade_drop','idle_shelter','evade_or_skimming','idle','wait'}):
            probe.action=action
            for age in (0.,.24,.6):
                probe.age=age
                for key,row in capture(probe).items():
                    previous=self.commands.get(key)
                    if previous and (previous[0],previous[2],previous[3])!=(row[0],row[2],row[3]):raise ValueError('Unstable procedural part material: '+key)
                    self.commands[key]=row
        rank={'web':0,'silk':1,'leg':2,'body':3,'head':4,'mouth':5,'antenna':6}
        self.commands=dict(sorted(self.commands.items(),key=lambda item:(rank.get(item[0].split('_')[0].split('/')[0],2),item[0])))
        palette=list(dict.fromkeys(row[2] for row in self.commands.values()));self.palette=palette
        self.base=bytes(v for color in palette for v in (*color,255))
        self.static=array('f');self.indices=array('I');self.ranges=array('I');self.templates={};self.coeff=array('f');self.positions=array('f')
        for key,row in self.commands.items():
            kind,points,color,width=row;start=len(self.positions)//3;first=len(self.indices)
            if kind=='ellipse':
                coords=[(0.,0.)]+[(cos(i*2*pi/32),sin(i*2*pi/32)) for i in range(33)]
                triangles=[(0,i+1,i+2) for i in range(32)]
                normals=[(x*.65,-y*.65,sqrt(max(0.,1-(x*x+y*y)*.65**2))) for x,y in coords]
            else:
                # Three centres, two strips. Degenerate missing segments stay transparent.
                coords=[(i,j) for i in range(2) for j in range(4)];triangles=[(i*4,i*4+1,i*4+2) for i in range(2)]+[(i*4+2,i*4+1,i*4+3) for i in range(2)]
                normals=[(0.,0.,1.)]*len(coords)
            for normal in normals:self.static.extend((palette.index(color)/max(1,len(palette)-1),0.,*normal,.8,-1.));self.positions.extend((0.,0.,0.))
            for tri in triangles:self.indices.extend(start+i for i in tri)
            self.ranges.extend((start,len(coords),first,len(triangles)*3));self.parts.append(key);self.templates[key]=(start,coords,kind,width)
            self.coeff.extend((1,0,0,0,0,1,0,0,1,0,0,0,1,0,0,0,1,0,0,1,0))

    def enable_gpu(self,device):
        from gpu_rig import GpuRig
        self.gpu=GpuRig(device,(192,192),self.base,(len(self.palette),1),self.static,self.indices,self.ranges)
        self.stats['renderer']='D3D11 primitive 2D rig';self.prepared=None

    def update_pose(self,actor):
        generation=getattr(actor,'pose_generation',0)
        if generation!=getattr(self,'actor_generation',None):
            self.targets.clear();self.knees.clear();self.pose_key=None;self.prepared=None;self.actor_generation=generation;self.last_root=None
        if self.last_root is not None and hypot(actor.x-self.last_root[0],actor.y-self.last_root[1])>4.:
            self.targets.clear();self.knees.clear()
        self.last_root=(actor.x,actor.y)
        pose_key=(actor.action,actor.age,actor.direction,actor.x,actor.y,actor.turn.origin,actor.turn.progress,getattr(actor,'camera_yaw',0.),getattr(actor,'web',None),getattr(actor,'web_x',None))
        if pose_key==self.pose_key:return
        recorder=capture_pose(actor);commands=recorder.commands
        physics=getattr(getattr(actor,'world',None),'physics',None)
        supported=physics and not getattr(actor,'vy',0) and not getattr(actor,'in_water',False)
        active={part for part,yes in recorder.support.items() if yes} if supported else set()
        for name in list(self.targets):
            if name not in active:self.targets.pop(name,None)
        if supported:
            from rig2d import solve_two_bone
            import math
            surface=physics._surface(actor.platform)
            for part in active:
                key=part+'/0';row=commands[key];root,knee,tip=row[1]
                if part not in self.targets:
                    self.targets[part]=(actor.platform,surface.from_world((actor.x+tip[0]-96,actor.y+tip[1]-128)))
                platform,local=self.targets[part]
                if platform is not actor.platform:self.targets.pop(part,None);continue
                world=surface.to_world(local);target=(world[0]-actor.x+96,world[1]-actor.y+128)
                l1,l2=math.dist(root,knee),math.dist(knee,tip)
                if min(l1,l2)<1e-6:continue
                new_knee,new_tip,clamped=solve_two_bone(root,target,l1,l2,previous_knee=self.knees.get(part,knee))
                commands[key]=(row[0],[root,new_knee,new_tip],row[2],row[3]);self.knees[part]=new_knee
                if clamped:self.targets.pop(part,None)
        self.current=commands
        self.pose_key=pose_key;self.geometry_key=None

    def prepare_geometry(self):
        if self.geometry_key==self.pose_key:return
        commands=self.current
        for order,name in enumerate(self.parts):
            start,coords,kind,width=self.templates[name];row=commands.get(name)
            if row is not None and (row[0]!=kind or row[2]!=self.commands[name][2]):raise ValueError('Procedural topology changed')
            signature=None if row is None else tuple(map(int,row[1])) if kind=='ellipse' else tuple((int(p[0]),int(p[1])) for p in row[1])
            if name in self.geometry_parts and self.geometry_parts[name]==signature:continue
            self.geometry_parts[name]=signature
            if row is None:
                for i in range(len(coords)):
                    offset=(start+i)*3
                    self.positions[offset]=-1000.;self.positions[offset+1]=-1000.;self.positions[offset+2]=float(order)*.001
                continue
            points=row[1];z=float(order)*.001
            if kind=='ellipse':
                x0,y0,x1,y1=points;x0,y0,x1,y1=int(x0),int(y0),int(x1)+1,int(y1)+1;cx,cy=(x0+x1)/2,(y0+y1)/2;rx,ry=max(0.,(x1-x0)/2),max(0.,(y1-y0)/2)
                for i,(x,y) in enumerate(coords):
                    offset=(start+i)*3
                    self.positions[offset]=cx+x*rx;self.positions[offset+1]=cy+y*ry;self.positions[offset+2]=z
            else:
                segments={}
                for segment,_ in coords:
                    if segment in segments:continue
                    if segment+1>=len(points):a=b=points[-1]
                    else:a,b=points[segment:segment+2]
                    a=(int(a[0])+.5,int(a[1])+.5);b=(int(b[0])+.5,int(b[1])+.5)
                    dx,dy=b[0]-a[0],b[1]-a[1];length=max(1e-8,hypot(dx,dy));nx,ny=-dy/length*width/2,dx/length*width/2
                    corners=[]
                    for corner in range(4):
                        extension=(-.5 if corner<2 else .5)
                        source=a if corner<2 else b;point=(source[0]+dx/length*extension,source[1]+dy/length*extension);sign=1 if corner%2 else -1
                        corners.append((point[0]+sign*nx,point[1]+sign*ny))
                    segments[segment]=corners
                for i,(segment,corner) in enumerate(coords):
                    x,y=segments[segment][corner]
                    offset=(start+i)*3
                    self.positions[offset]=x;self.positions[offset+1]=y;self.positions[offset+2]=z
        self.geometry_key=self.pose_key

    def prepare(self,actor,*,light=(-45.,87.),power=1.15,ambient=.25):
        key=(getattr(actor,'pose_generation',0),actor.action,actor.age,actor.direction,actor.x,actor.y,actor.turn.origin,actor.turn.progress,getattr(actor,'camera_yaw',0.),light,power,ambient)
        if key==self.prepared:return
        self.update_pose(actor)
        if self.gpu:
            self.prepare_geometry()
            self.gpu.prepare(0,self.positions,self.positions,0.,self.coeff,self.coeff,
                light=(light[0]+96,light[1]-128),power=power,ambient=ambient,outline=0,bloom=False)
        self.prepared=key

    def paint(self,frame,actor,camera):
        if not self.gpu:
            from PIL import ImageDraw
            draw=ImageDraw.Draw(frame);x,y=camera.point(actor.x,actor.y)
            for kind,points,color,width in (getattr(self,'current',None) or capture(actor)).values():
                if kind=='line':draw.line([(x+a-96,y+b-128) for a,b in points],fill=color,width=width)
                else:draw.ellipse((x+points[0]-96,y+points[1]-128,x+points[2]-96,y+points[3]-128),fill=color)
            return
        if self.prepared is None:raise RuntimeError('Procedural rig must be prepared before draw')
        x,y=camera.point(actor.x,actor.y);self.gpu.paint(frame,(x-96,y-128))

    def collision_rows(self,actor):
        rows=[]
        for name,row in (getattr(self,'current',None) or capture(actor)).items():
            kind,points,color,width=row
            if name.startswith(('web','silk')):continue
            if kind=='line':
                for i,(a,b) in enumerate(zip(points,points[1:])):
                    rows.append({'part_id':name+':'+str(i),'role':'Work' if name.startswith('mouth') else 'Sense','kind':'capsule',
                        'a':(a[0]-96,a[1]-128),'b':(b[0]-96,b[1]-128),'radius':max(.5,width/2)})
            elif name.startswith(('body','head')):
                x0,y0,x1,y1=points;cx=(x0+x1)/2-96;cy=(y0+y1)/2-128;rx=(x1-x0)/2;ry=(y1-y0)/2
                if min(rx,ry)>0:rows.append({'part_id':name,'role':'Sense','kind':'poly','vertices':[(cx-rx,cy-ry),(cx+rx,cy-ry),(cx+rx,cy+ry),(cx-rx,cy+ry)]})
        if len(rows)>44:raise ValueError('Procedural collision budget exceeded')
        return rows

    def close(self):
        if self.gpu:self.gpu.close();self.gpu=None
