"""Pymunk capsule CCD, controlled character bodies and shared surface dynamics.

World pixels use +Y down. Character integration happens in move_character only;
Space.step integrates environment bodies and constraints, never characters twice.
"""
from dataclasses import dataclass, replace
from math import isfinite, sin, cos, hypot, inf, ceil
import pymunk
from pymunk._chipmunk import ffi, lib
from physics import CAP_HEIGHT, CAP_RADIUS, GRAVITY, STEP

BLOCK, HURT, WORK, SENSE, CHARACTER = 1, 2, 4, 8, 16
EPS = 1e-8

def _observed_sensor_storage(name):
    def get(self):
        self._raw_shape_observer=True
        self.materialize_shapes()
        return getattr(self,'_'+name)
    def set_value(self,value):
        self._raw_shape_observer=True
        self.materialize_shapes()
        setattr(self,'_'+name,value)
    return property(get,set_value)


@ffi.callback('void(cpShape *, cpContactPointSet *, void *)')
def _contact_normal(shape, points, data):
    # Pymunk 7.2 is pinned; avoid allocating unused ContactPointSet/point objects.
    identities, rows = ffi.from_handle(data)
    identity = identities.get(shape)
    if identity is not None:
        rows.append((identity, (-points.normal.x, -points.normal.y)))


def _hull(points):
    points = sorted(set(tuple(p) for p in points))
    def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    lower,upper=[],[]
    for p in points:
        while len(lower)>1 and cross(lower[-2],lower[-1],p)<=0:lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper)>1 and cross(upper[-2],upper[-1],p)<=0:upper.pop()
        upper.append(p)
    return lower[:-1]+upper[:-1]


@dataclass
class SurfacePose:
    id: str
    platform: object
    body: object
    shapes: list
    walkable_edges: tuple
    revision: int = 0
    last_pose: tuple = ()

    def to_world(self, local_point):
        point=lib.cpBodyLocalToWorld(self.body._body,local_point);return point.x,point.y
    def from_world(self, point):
        local=lib.cpBodyWorldToLocal(self.body._body,point);return local.x,local.y
    def velocity_at(self, local_point):
        velocity=lib.cpBodyGetVelocityAtLocalPoint(self.body._body,local_point);return velocity.x,velocity.y

    @property
    def translation(self):
        point=lib.cpBodyGetPosition(self.body._body)
        return point.x-self.platform.x0,point.y-self.platform.y
    @property
    def angle(self):return self.body.angle
    @property
    def normal(self):return sin(self.angle),-cos(self.angle)
    @property
    def bounds(self):
        self._refresh_geometry()
        return self._world_bounds

    def _refresh_geometry(self):
        position=lib.cpBodyGetPosition(self.body._body)
        key=(position.x,position.y,lib.cpBodyGetAngle(self.body._body),self.revision,self.walkable_edges)
        if key!=getattr(self,'_geometry_key',None):
            edges=[]
            for local_a,local_b in self.walkable_edges:
                a,b=self.to_world(local_a),self.to_world(local_b)
                dx,dy=b[0]-a[0],b[1]-a[1]
                if abs(dx)<EPS:continue
                length=hypot(dx,dy);normal=(dy/length,-dx/length)
                if normal[1]>0:normal=(-normal[0],-normal[1])
                if normal[1]<=-.5:edges.append((a,b,dx,dy,normal))
            self._world_edges=tuple(edges)
            boxes=[s.cache_bb() for s in self.shapes]
            self._world_bounds=(min(b.left for b in boxes),min(b.bottom for b in boxes),max(b.right for b in boxes),max(b.top for b in boxes))
            self._geometry_key=key

    def _surface_geometry(self,x):
        self._refresh_geometry()
        best=None
        for a,b,dx,dy,normal in self._world_edges:
            if not min(a[0],b[0])<=x<=max(a[0],b[0]):continue
            u=(x-a[0])/dx
            height=a[1]+dy*u
            if best is None or height<best[0]:best=(height,normal)
        return best

    def surface_at(self,x):
        hit=self._surface_geometry(x)
        if hit is None:return None
        return (*hit,self.velocity_at(self.from_world((x,hit[0]))))

    def height_at(self,x):
        hit=self._surface_geometry(x)
        return hit[0] if hit is not None else None

    def support_height(self,x):
        hit=self._surface_geometry(x)
        return None if hit is None else hit[0]+CAP_RADIUS-CAP_RADIUS/abs(hit[1][1])

    def contains_foot(self,x,y=None,tolerance=.5):
        height=self.height_at(x)
        return height is not None and (y is None or abs(y-height)<=tolerance)


@dataclass(frozen=True)
class SupportRef:
    id: str
    platform: object
    local_point: tuple
    pose: object = None

    @property
    def normal(self):return self.pose.normal if self.pose else (0.,-1.)
    @property
    def velocity(self):return self.pose.velocity_at(self.local_point) if self.pose else (0.,0.)
    def to_world(self):
        if self.pose:return self.pose.to_world(self.local_point)
        return self.platform.x0+self.local_point[0],self.platform.y+self.local_point[1]


@dataclass(frozen=True)
class MotionResult:
    x: float
    y: float
    vx: float
    vy: float
    contact: object = None
    impact: float = 0.
    support_lost: bool = False
    support_ref: object = None
    normal: tuple = (0.,0.)

    @property
    def position(self):return self.x,self.y
    @property
    def velocity(self):return self.vx,self.vy


@dataclass(frozen=True)
class ContactEvent:
    actor: str
    part: str
    surface: str
    phase: str
    tick: int
    normal: tuple
    impulse: object = None
    target_actor: str = 'world'


class PhysicsBackend:
    """Native cast controller with immutable Platform identities.

    Controlled dynamic character bodies use no-op native integration callbacks:
    CCD commits once, while the shared Space integrates dynamic leaf bodies.
    """
    surface_shapes=_observed_sensor_storage('surface_shapes')
    constraints=_observed_sensor_storage('constraints')
    snapshots=_observed_sensor_storage('snapshots')
    surfaces=_observed_sensor_storage('surfaces')
    hit_boxes=_observed_sensor_storage('hit_boxes')
    space=_observed_sensor_storage('space')
    bodies=_observed_sensor_storage('bodies')
    parts=_observed_sensor_storage('parts')
    identities=_observed_sensor_storage('identities')
    part_keys=_observed_sensor_storage('part_keys')
    part_values=_observed_sensor_storage('part_values')
    root_shapes=_observed_sensor_storage('root_shapes')
    def __init__(self,platforms,platform_ids=None,*,mode='pymunk'):
        if mode not in ('legacy','pymunk'):raise ValueError('Unknown physics backend')
        self.mode=mode
        self.reset(platforms,platform_ids)

    @staticmethod
    def _controlled_position(body,dt):pass
    @staticmethod
    def _controlled_velocity(body,gravity,damping,dt):pass

    def reset(self,platforms=None,platform_ids=None):
        if getattr(self,'_native_contacts',None):self._native_contacts.close()
        self._native_contacts=None
        self.deferred_combat=False;self._raw_shape_observer=False
        self._deferred_shapes={};self._pending_shape_providers={};self.combat_input_revision=0
        self.combat_deferred=0;self.combat_materialized=0
        self.platforms=tuple(platforms if platforms is not None else self.platforms)
        self._space=pymunk.Space();self._space.gravity=(0,0);self._space.iterations=10
        self.tick=0;self.events=();self.previous={};self.commands={}
        self._identities={};self._bodies={};self._parts={};self._part_keys={};self._part_values={};self.supports={}
        self._query_ids=None
        self._distance_cache={}
        self._point_query_info=ffi.new('cpPointQueryInfo *')
        self._surfaces={};self._surface_shapes={};self.groups={};self.next_group=1
        self._hit_boxes={};self._root_shapes={};self._snapshots={};self.cast_cache={};self._constraints=[];self.impulse_tokens=set()
        self.external_impulse_tokens=set()
        self._cast_body=pymunk.Body(body_type=pymunk.Body.STATIC)
        self.cast_count=0;self.cast_fallbacks=0
        # Character response is the continuous cast controller, not discrete solver slop.
        self._space.on_collision(101,100,pre_solve=lambda arb,space,data:setattr(arb,'process_collision',False))
        self._standard_handlers=self._handler_signature()
        for index,p in enumerate(self.platforms):
            key=str(platform_ids[id(p)]) if platform_ids and id(p) in platform_ids else f'platform:{index}'
            body=pymunk.Body(body_type=pymunk.Body.KINEMATIC);body.position=(p.x0,p.y)
            self._space.add(body)
            width,height=p.x1-p.x0,p.bottom-p.y
            shape=pymunk.Poly(body,[(0,0),(width,0),(width,height),(0,height)])
            shape.filter=pymunk.ShapeFilter(categories=BLOCK,mask=BLOCK|HURT|WORK|SENSE|CHARACTER)
            shape.collision_type=100;shape.elasticity=0.;shape.friction=0.
            self._space.add(shape);self._identities[shape]=('world',key,'Block')
            pose=SurfacePose(key,p,body,[shape],(((0.,0.),(float(width),0.)),))
            self._surfaces[id(p)]=pose;self._surface_shapes[shape]=pose;self.supports[id(p)]=key

    def surface(self,platform):
        self._raw_shape_observer=True
        self.materialize_shapes()
        return self._surface_value(platform)

    def _surface(self,platform):
        if getattr(self.surface,'__func__',None) is not _SURFACE_DEFAULT:return self.surface(platform)
        return self._surface_value(platform)

    def _surface_value(self,platform):
        pose=self._surfaces.get(id(platform))
        if pose is not None:return pose
        # Legacy test injections may clone a frozen Platform to test identity changes.
        pose=next((v for v in self._surfaces.values() if v.platform==platform),None)
        if pose is None:raise ValueError('Unknown support identity')
        return replace(pose,platform=platform)

    def support_ref(self,platform,x,y):
        self._raw_shape_observer=True;self.materialize_shapes()
        return self._support_ref_value(platform,x,y)

    def _support_ref(self,platform,x,y):
        if getattr(self.support_ref,'__func__',None) is not _SUPPORT_REF_DEFAULT:return self.support_ref(platform,x,y)
        return self._support_ref_value(platform,x,y)

    def _support_ref_value(self,platform,x,y):
        pose=self._surface(platform)
        return SupportRef(pose.id,platform,pose.from_world((x,y)),pose)

    def set_surface_pose(self,platform,*,translation=(0.,0.),angle=0.,velocity=(0.,0.),angular_velocity=0.):
        self._raw_shape_observer=True;self.materialize_shapes()
        return self._set_surface_pose_value(platform,translation=translation,angle=angle,velocity=velocity,angular_velocity=angular_velocity)

    def _set_surface_pose(self,*args,**kwargs):
        if getattr(self.set_surface_pose,'__func__',None) is not _SET_SURFACE_POSE_DEFAULT:return self.set_surface_pose(*args,**kwargs)
        return self._set_surface_pose_value(*args,**kwargs)

    def _set_surface_pose_value(self,platform,*,translation=(0.,0.),angle=0.,velocity=(0.,0.),angular_velocity=0.):
        if not all(isfinite(v) for v in (*translation,angle,*velocity,angular_velocity)):raise ValueError('Nonfinite surface pose')
        pose=self._surface(platform)
        pose.body.position=(platform.x0+translation[0],platform.y+translation[1])
        pose.body.angle=angle;pose.body.velocity=velocity;pose.body.angular_velocity=angular_velocity
        pose.revision+=1
        self._space.reindex_shapes_for_body(pose.body)
        self.cast_cache.clear()
        return pose

    def set_surface_geometry(self,platform,polygons,*,walkable_edges=None):
        """Convex local polygons; topology replacement keeps the Platform/surface ID."""
        from collision_assets import validate_shapes
        rows=[{'shape_id':str(i),'part_id':'terrain','role':'Block','kind':'poly','vertices':p} for i,p in enumerate(polygons)]
        validate_shapes(rows)
        if not 1<=len(rows)<=8:raise ValueError('Terrain needs one to eight convex pieces')
        pose=self._surface(platform)
        self._query_ids=None
        for old in pose.shapes:
            self._space.remove(old);self._identities.pop(old,None);self._surface_shapes.pop(old,None)
        built=[]
        for row in rows:
            shape=pymunk.Poly(pose.body,row['vertices']);shape.elasticity=0;shape.friction=0
            shape.filter=pymunk.ShapeFilter(categories=BLOCK,mask=BLOCK|HURT|WORK|SENSE|CHARACTER);shape.collision_type=100
            self._space.add(shape);self._identities[shape]=('world',pose.id,'Block');self._surface_shapes[shape]=pose;built.append(shape)
        pose.shapes=built
        if walkable_edges is not None:pose.walkable_edges=tuple(tuple(tuple(p) for p in e) for e in walkable_edges)
        pose.revision+=1;self.cast_cache.clear();self._space.reindex_shapes_for_body(pose.body)

    def enable_leaf_dynamics(self,platform,*,mass=20.,stiffness=10000.,damping=4000.,max_angle=.0174532925199433):
        self._raw_shape_observer=True;self.materialize_shapes()
        return self._enable_leaf_dynamics_value(platform,mass=mass,stiffness=stiffness,damping=damping,max_angle=max_angle)

    def _enable_leaf_dynamics(self,*args,**kwargs):
        if getattr(self.enable_leaf_dynamics,'__func__',None) is not _ENABLE_LEAF_DYNAMICS_DEFAULT:return self.enable_leaf_dynamics(*args,**kwargs)
        return self._enable_leaf_dynamics_value(*args,**kwargs)

    def _enable_leaf_dynamics_value(self,platform,*,mass=20.,stiffness=10000.,damping=4000.,max_angle=.0174532925199433):
        if not all(isfinite(v) and v>0 for v in (mass,stiffness,damping,max_angle)):raise ValueError('Invalid leaf dynamics')
        pose=self._surface(platform)
        if pose.body.body_type==pymunk.Body.DYNAMIC:return pose
        width,height=platform.x1-platform.x0,platform.bottom-platform.y
        body=pose.body;origin=tuple(body.position);body.body_type=pymunk.Body.DYNAMIC;body.mass=mass
        body.moment=pymunk.moment_for_box(mass,(width,height));body.center_of_gravity=(width/2,height/2)
        body.position=origin
        anchor=body.local_to_world((width/2,0))
        pivot=pymunk.PivotJoint(self._space.static_body,body,anchor)
        spring=pymunk.DampedRotarySpring(self._space.static_body,body,body.angle,stiffness,damping)
        limit=pymunk.RotaryLimitJoint(self._space.static_body,body,body.angle-max_angle,body.angle+max_angle)
        self._space.add(pivot,spring,limit);self._constraints.extend((pivot,spring,limit))
        return pose

    def landing_impulse(self,platform,point,impact,*,actor='C011',mass=1.,token=None):
        if not all(isfinite(v) for v in (*point,impact,mass)) or mass<=0:raise ValueError('Invalid landing impulse')
        pose=self._surface(platform)
        key=(self.tick,actor,pose.id) if token is None else token
        if key in self.impulse_tokens:return False
        self.impulse_tokens.add(key)
        if pose.body.body_type!=pymunk.Body.DYNAMIC or impact<=0:return False
        pose.body.apply_impulse_at_world_point((0.,mass*impact),point)
        return True

    def _expanded(self,shape,position=None,angle=None,*,height=CAP_HEIGHT,radius=CAP_RADIUS):
        body=shape.body
        p=tuple(body.position) if position is None else tuple(position)
        a=body.angle if angle is None else angle
        key=(shape,p,a,height,radius)
        if key not in self.cast_cache:
            c,s=cos(a),sin(a)
            world=[(p[0]+c*v.x-s*v.y,p[1]+s*v.x+c*v.y) for v in shape.get_vertices()]
            points=[(x,y-end) for x,y in world for end in (-height+radius,-radius)]
            polygon=pymunk.Poly(self._cast_body,_hull(points));polygon.cache_bb()
            self.cast_cache[key]=polygon
        return self.cast_cache[key]

    def _candidates(self,start,end,*,dt=0.,exclude=None,height=CAP_HEIGHT,radius=CAP_RADIUS):
        # BB is swept over the complete capsule, never just the endpoints.
        left=min(start[0],end[0])-radius;right=max(start[0],end[0])+radius
        top=min(start[1],end[1])-height;bottom=max(start[1],end[1])
        pad=0.
        if dt:
            speed=0.
            for pose in self._surfaces.values():
                velocity=lib.cpBodyGetVelocity(pose.body._body)
                speed=max(speed,hypot(velocity.x,velocity.y)+abs(lib.cpBodyGetAngularVelocity(pose.body._body))*(pose.platform.x1-pose.platform.x0))
            pad=speed*dt
        found=self._space.bb_query(pymunk.BB(left-pad,top-pad,right+pad,bottom+pad),pymunk.ShapeFilter(mask=BLOCK))
        return sorted((s for s in found if exclude is None or id(self._surface_shapes[s].platform) not in exclude),
                      key=lambda s:(self._surface_shapes[s].id,self._surface_shapes[s].shapes.index(s)))

    def cast_capsule(self,start,end,*,dt=0.,exclude=None,include_end=True,ascending=False,height=CAP_HEIGHT,radius=CAP_RADIUS):
        """Return earliest native swept-capsule hit (alpha, normal, original Platform).

        Translating obstacles use relative casts. Rotation gets conservative arc
        inflation per interval (<=.25px), not unprotected discrete sampling.
        """
        dx,dy=end[0]-start[0],end[1]-start[1]
        if abs(dx)+abs(dy)<1e-14:return None
        hits=[]
        for shape in self._candidates(start,end,dt=dt,exclude=exclude,height=height,radius=radius):
            pose=self._surface_shapes[shape];body=pose.body
            surface_radius=max(hypot(v.x,v.y) for v in shape.get_vertices())
            angle_step=body.angular_velocity*dt
            intervals=max(1,ceil(abs(angle_step)*surface_radius/.25))
            if intervals>256:
                raise RuntimeError('Surface angular CCD budget exceeded; movement was not committed')
            centre=body.local_to_world(body.center_of_gravity)
            cog=body.center_of_gravity
            def origin(u):
                theta=body.angle+angle_step*u;c,s=cos(theta),sin(theta)
                return (centre.x+body.velocity.x*dt*u-c*cog.x+s*cog.y,
                        centre.y+body.velocity.y*dt*u-s*cog.x-c*cog.y)
            for i in range(intervals):
                lo,hi=i/intervals,(i+1)/intervals
                position=origin(lo);end_position=origin(hi)
                angle=body.angle+angle_step*lo
                polygon=self._expanded(shape,position,angle,height=height,radius=radius)
                p=(start[0]+dx*lo,start[1]+dy*lo)
                q=(start[0]+dx*hi-(end_position[0]-position[0]),start[1]+dy*hi-(end_position[1]-position[1]))
                margin=2*surface_radius*sin(abs(angle_step)/(2*intervals))
                cast_radius=radius+shape.radius+margin
                initial=polygon.point_query(p)
                # Existing overlapping state is handled by explicit recovery, not a fake TOI.
                if initial.distance<radius+shape.radius-EPS:continue
                info=polygon.segment_query(p,q,cast_radius)
                self.cast_count+=1
                if info is None:continue
                if ascending and info.normal.y<-.5 and info.alpha<1e-6:continue
                relative=(q[0]-p[0],q[1]-p[1])
                if info.normal.x*relative[0]+info.normal.y*relative[1]>=-1e-12:continue
                alpha=lo+(hi-lo)*info.alpha
                if not include_end and alpha>=1.-1e-12:continue
                hits.append((alpha,tuple(info.normal),pose.platform))
                break
        return min(hits,key=lambda hit:hit[0]) if hits else None

    def horizontal(self,x,y,vx,dt,*,exclude=None,ascending=False):
        if self.mode=='legacy':
            from physics import sweep_x
            return sweep_x(self.platforms,x,y,vx,dt)
        end=x+vx*dt
        hit=self.cast_capsule((x,y),(end,y),dt=dt,exclude=exclude,include_end=False,ascending=ascending)
        return (x+(end-x)*hit[0],0.) if hit else (end,vx)

    def vertical(self,x,y,vy,dt):
        if self.mode=='legacy':
            from physics import sweep_y
            return sweep_y(self.platforms,x,y,vy,dt)
        velocity=min(660.,vy+GRAVITY*dt);end=y+velocity*dt
        hit=self.cast_capsule((x,y),(x,end),dt=dt)
        return (y+(end-y)*hit[0],velocity,hit[2]) if hit else (end,velocity,None)

    def move_character(self,actor,*,position,velocity,grounded=None,dt=STEP):
        self._raw_shape_observer=True;self.materialize_shapes()
        return self._move_character_value(actor,position=position,velocity=velocity,grounded=grounded,dt=dt)

    def _move_character(self,*args,**kwargs):
        if getattr(self.move_character,'__func__',None) is not _MOVE_CHARACTER_DEFAULT:return self.move_character(*args,**kwargs)
        return self._move_character_value(*args,**kwargs)

    def _move_character_value(self,actor,*,position,velocity,grounded=None,dt=STEP):
        if len(position)!=2 or len(velocity)!=2 or not all(isfinite(v) for v in (*position,*velocity,dt)) or dt<=0:
            raise ValueError('Invalid character command')
        x,y=position;vx,vy=velocity
        support=grounded if grounded is not True else (self._snapshots.get(actor).support_ref.platform if actor in self._snapshots and self._snapshots[actor].support_ref else None)
        if support is False:support=None
        previous=self._snapshots.get(actor)
        if support is not None and previous and previous.support_ref and previous.support_ref.platform is support:
            carried=previous.support_ref.to_world()
            x+=carried[0]-previous.x;y+=carried[1]-previous.y
        nx,vx=self.horizontal(x,y,vx,dt,exclude={id(support)} if support is not None else None,ascending=vy<0)
        lost=support is not None and not self._surface(support).contains_foot(nx)
        contact=None;impact=0.;normal=(0.,0.);ref=None
        if support is not None and not lost:
            y=self._surface(support).support_height(nx);vy=0.;ref=self._support_ref(support,nx,y);normal=ref.normal
        else:
            y,vy,contact=self.vertical(nx,y,vy,dt)
            if contact is not None:
                impact=vy
                pose=self._surface(contact)
                if impact<0:vy=0.
                elif pose.contains_foot(nx):
                    y=pose.support_height(nx);vy=0.;ref=self._support_ref(contact,nx,y);normal=ref.normal
                else:
                    centre=(pose.bounds[0]+pose.bounds[2])/2
                    vx=(1 if nx>=centre else -1)*max(40.,abs(vx))
        result=MotionResult(nx,y,vx,vy,contact,impact,lost,ref,normal)
        self._snapshots[actor]=result
        self._register(actor,result.position,None)
        self._bodies[actor].velocity=result.velocity
        return result

    def move_npc(self,actor,*,position,velocity,dt,grounded=None,gravity=350.):
        self._raw_shape_observer=True;self.materialize_shapes()
        return self._move_npc_value(actor,position=position,velocity=velocity,dt=dt,grounded=grounded,gravity=gravity)

    def _move_npc(self,*args,**kwargs):
        if getattr(self.move_npc,'__func__',None) is not _MOVE_NPC_DEFAULT:return self.move_npc(*args,**kwargs)
        return self._move_npc_value(*args,**kwargs)

    def _move_npc_value(self,actor,*,position,velocity,dt,grounded=None,gravity=350.):
        """Preserve authored NPC foot-origin paths with a native point motor.

        Detailed body/limb sensors are separate from this zero-radius movement
        origin; they must not inflate existing narrow ledge and water routes.
        """
        if not all(isfinite(v) for v in (*position,*velocity,dt,gravity)) or dt<=0:raise ValueError('Invalid NPC motor command')
        x,y=position;vx,vy=velocity;nx=x+vx*dt
        hit=self.cast_capsule((x,y),(nx,y),dt=dt,exclude={id(grounded)} if grounded else None,height=0.,radius=0.,ascending=vy<0)
        if hit:nx=x+(nx-x)*hit[0];vx=0.
        height=self._surface(grounded).height_at(nx) if grounded else None
        if grounded is not None and height is not None:
            y=height;vy=0.;contact=grounded;ref=self._support_ref(grounded,nx,y)
        else:
            vy+=gravity*dt;ny=y+vy*dt
            hit=self.cast_capsule((nx,y),(nx,ny),dt=dt,height=0.,radius=0.)
            contact=hit[2] if hit and vy>=0 and hit[1][1]<-.5 else None
            y=y+(ny-y)*hit[0] if contact else ny
            if contact:vy=0.
            ref=self._support_ref(contact,nx,y) if contact else None
        result=MotionResult(nx,y,vx,vy,contact,support_lost=grounded is not None and height is None,support_ref=ref)
        self._register(actor,result.position,None);self._snapshots[actor]=result
        self._bodies[actor].velocity=(0.,0.)
        return result

    def snapshot(self,actor):
        self._raw_shape_observer=True;self.materialize_shapes()
        return self._snapshots[actor]

    def _snapshot(self,actor):
        if getattr(self.snapshot,'__func__',None) is not _SNAPSHOT_DEFAULT:return self.snapshot(actor)
        return self._snapshots[actor]

    def external_velocity(self,actor,velocity,token):
        """Commit one external impulse without integrating the character twice."""
        if token in self.external_impulse_tokens:return False
        if actor not in self._bodies or actor not in self._snapshots or len(velocity)!=2 or not all(isfinite(v) for v in velocity):
            raise ValueError('Invalid external character velocity')
        old=self._snapshots[actor]
        self._bodies[actor].velocity=velocity
        self._snapshots[actor]=replace(old,vx=velocity[0],vy=velocity[1],support_ref=None,contact=None,impact=0.)
        self.submit_commands(actor,position=old.position,velocity=velocity)
        self.external_impulse_tokens.add(token)
        return True

    def submit_commands(self,actor,*,position=None,velocity=None,shapes=None):
        if position is None:
            if actor not in self._snapshots:raise ValueError('A new actor needs an initial position')
            position=self._snapshots[actor].position
        if velocity is None:velocity=self._snapshots[actor].velocity if actor in self._snapshots else (0.,0.)
        if len(position)!=2 or len(velocity)!=2 or not all(isfinite(v) for v in (*position,*velocity)):raise ValueError('Nonfinite physics command')
        self.commands[actor]=(tuple(position),tuple(velocity),shapes)
        self._pending_shape_providers.pop(actor,None)

    def _handler_signature(self):
        return tuple((key,tuple(id(getattr(handler,name,None)) for name in ('begin','pre_solve','post_solve','separate')))
                     for key,handler in self._space._handlers.items())

    @property
    def can_defer_shapes(self):
        return (self.deferred_combat and type(self) is PhysicsBackend and not self._raw_shape_observer
                and not self._space._post_step_callbacks and self._handler_signature()==self._standard_handlers
                and all(getattr(getattr(self,name),'__func__',None) is expected for name,expected in _RAW_METHODS_DEFAULT))

    def submit_deferred_shapes(self,actor,provider,*,position,velocity=(0.,0.)):
        if not callable(provider):raise ValueError('A deferred sensor snapshot must be callable')
        if not self.can_defer_shapes:return self.submit_commands(actor,position=position,velocity=velocity,shapes=provider())
        self.submit_commands(actor,position=position,velocity=velocity)
        self._pending_shape_providers[actor]=provider;self.combat_deferred+=1

    def materialize_shapes(self,actor=None):
        pending=getattr(self,'_deferred_shapes',{})
        keys=tuple(pending) if actor is None else ((actor,) if actor in pending else ())
        if keys and self._space._locked:raise RuntimeError('Observe deferred sensors before the Space step')
        for key in keys:
            rows=pending[key]()
            body=self._bodies.get(key)
            if body is not None:
                position=lib.cpBodyGetPosition(body._body)
                self._register(key,(position.x,position.y),rows)
            pending.pop(key,None);self.combat_materialized+=1

    def debug_shapes(self):
        # Raw shapes may outlive this observation; retain eager compatibility.
        self._raw_shape_observer=True
        self.materialize_shapes()
        return tuple((shape,self._identities.get(shape,('','','Character'))) for shape in self._space.shapes)

    def debug_geometry(self):
        """Own immutable world geometry; F2 cannot retain or mutate live Space shapes."""
        self.materialize_shapes()
        result=[]
        for shape in self._space.shapes:
            identity=self._identities.get(shape,('','','Character'));box=shape.cache_bb()
            if isinstance(shape,pymunk.Poly):
                kind='poly';points=tuple(tuple(shape.body.local_to_world(p)) for p in shape.get_vertices());radius=0.
            elif isinstance(shape,pymunk.Segment):
                kind='capsule';points=tuple(tuple(shape.body.local_to_world(p)) for p in (shape.a,shape.b));radius=shape.radius
            else:
                kind='circle';points=(tuple(shape.body.local_to_world(shape.offset)),);radius=shape.radius
            result.append((identity,kind,points,radius,(box.left,box.bottom,box.right,box.top)))
        return tuple(result)

    def reindex_actor(self,actor,position):
        body=self._bodies.get(actor)
        if body is not None and body.position!=position:
            body.position=position;self._space.reindex_shapes_for_body(body)

    def _register(self,actor,position,shapes):
        if shapes is not None:
            from collision_assets import validate_shapes
            if len(shapes)>48:raise ValueError('Actor shape budget exceeded')
            values=tuple((row['part_id'],row['role'],row['kind'],
                tuple(tuple(p) for p in row['vertices']) if row['kind']=='poly' else (tuple(row['a']),tuple(row['b']),row['radius'])) for row in shapes)
            if self._part_values.get(actor)==values:shapes=None
            else:
                validate_shapes([dict(row,shape_id=f"{row['part_id']}:{i}") for i,row in enumerate(shapes)])
                layout=tuple((row['part_id'],row['role'],row['kind'],len(row.get('vertices',()))) for row in shapes)
        body=self._bodies.get(actor)
        if shapes is None and body is not None and actor in self._parts:
            point=lib.cpBodyGetPosition(body._body)
            if (not lib.cpBodyGetAngle(body._body) and not lib.cpBodyGetAngularVelocity(body._body)
                    and (point.x,point.y)==tuple(position)):return
        if body is None:
            self._query_ids=None
            controlled=actor=='C011' or actor in self._snapshots
            body=self._bodies[actor]=(pymunk.Body(1.,inf) if controlled else pymunk.Body(body_type=pymunk.Body.KINEMATIC))
            body.position_func=self._controlled_position;body.velocity_func=self._controlled_velocity
            self._space.add(body)
            if actor not in self.groups:self.groups[actor]=self.next_group;self.next_group+=1
            if controlled:
                root=pymunk.Segment(body,(0,-CAP_HEIGHT+CAP_RADIUS),(0,-CAP_RADIUS),CAP_RADIUS)
                root.filter=pymunk.ShapeFilter(group=self.groups[actor],categories=CHARACTER,mask=BLOCK)
                root.collision_type=101;root.elasticity=0.;root.friction=0.
                self._space.add(root);self._root_shapes[actor]=root;self._identities[root]=(actor,'movement','Movement')
        if shapes is not None:
            self._distance_cache.clear()
            if self._part_keys.get(actor)==layout:
                old_values=self._part_values.get(actor,())
                for index,(shape,row) in enumerate(zip(self._parts[actor],shapes)):
                    if index<len(old_values) and old_values[index]==values[index]:continue
                    if row['kind']=='capsule':
                        shape.unsafe_set_endpoints(row['a'],row['b']);shape.unsafe_set_radius(row['radius'])
                    else:shape.unsafe_set_vertices(row['vertices'])
            else:
                self._query_ids=None
                previous={}
                for key,shape in zip(self._part_keys.get(actor,()),self._parts.get(actor,())):
                    previous.setdefault(key,[]).append(shape)
                built=[]
                for key,row in zip(layout,shapes):
                    available=previous.get(key)
                    if available:
                        shape=available.pop(0)
                        if row['kind']=='capsule':
                            shape.unsafe_set_endpoints(row['a'],row['b']);shape.unsafe_set_radius(row['radius'])
                        else:shape.unsafe_set_vertices(row['vertices'])
                    else:
                        shape=(pymunk.Segment(body,row['a'],row['b'],row['radius']) if row['kind']=='capsule' else pymunk.Poly(body,row['vertices']))
                        shape.sensor=True
                        category={'Hurt':HURT,'Work':WORK,'Sense':SENSE}.get(row['role'],SENSE)
                        shape.filter=pymunk.ShapeFilter(group=self.groups[actor],categories=category,mask=BLOCK|WORK|HURT|SENSE)
                        self._space.add(shape);self._identities[shape]=(actor,row['part_id'],row['role'])
                    built.append(shape)
                for available in previous.values():
                    for old in available:self._space.remove(old);self._identities.pop(old,None)
                self._parts[actor]=built
                self._part_keys[actor]=layout
            self._part_values[actor]=values
        elif actor not in self._parts and actor=='C011':
            self._query_ids=None
            shape=pymunk.Segment(body,(0,-CAP_HEIGHT+CAP_RADIUS),(0,-CAP_RADIUS),CAP_RADIUS)
            shape.sensor=True;shape.filter=pymunk.ShapeFilter(group=self.groups[actor],categories=HURT,mask=BLOCK|WORK)
            self._space.add(shape);self._parts[actor]=[shape];self._identities[shape]=(actor,'root','Hurt')
        if body.body_type==pymunk.Body.DYNAMIC:body.mass=1.;body.moment=inf;body.center_of_gravity=(0,0)
        body.position=position;body.angle=0.;body.angular_velocity=0.
        self._space.reindex_shapes_for_body(body)

    @property
    def events(self):
        if self._event_data is not None:
            tick,current,previous=self._event_data
            self._events=tuple(ContactEvent(a,p,s,'stay' if key in previous else 'begin',tick,n,target_actor=t)
                              for key,n in sorted(current.items()) for a,p,t,s in (key,))+tuple(
                ContactEvent(a,p,s,'end',tick,n,target_actor=t) for key,n in sorted(previous.items()) if key not in current for a,p,t,s in (key,))
            self._event_data=None
        return self._events

    @events.setter
    def events(self,value):
        self._events=value;self._event_data=None

    def step_world(self,dt=STEP,*,collect_events=True,contact_actors=None):
        """Advance physics; contact_actors=None queries all, () skips optional events."""
        if not isfinite(dt) or dt<=0:raise ValueError('Invalid physics step')
        self._distance_cache.clear()
        eager=contact_actors!=() or not self.can_defer_shapes
        for actor,(position,velocity,shapes) in self.commands.items():
            provider=self._pending_shape_providers.pop(actor,None)
            if provider:
                if eager:shapes=provider();self._deferred_shapes.pop(actor,None)
                else:self._deferred_shapes[actor]=provider
            elif shapes is not None:self._deferred_shapes.pop(actor,None)
            self._register(actor,position,shapes)
            self._bodies[actor].velocity=velocity
            old=self._snapshots.get(actor)
            self._snapshots[actor]=(replace(old,x=position[0],y=position[1],vx=velocity[0],vy=velocity[1]) if old else MotionResult(*position,*velocity))
        self.commands.clear();self._pending_shape_providers.clear()
        if eager:self.materialize_shapes()
        self._space.step(dt);self.tick+=1
        # Cache keys contain the complete surface transform; static hulls survive fixed ticks.
        if len(self.cast_cache)>256:self.cast_cache.clear()
        for pose in self._surfaces.values():
            state=(*pose.body.position,pose.body.angle)
            if state!=pose.last_pose:
                pose.revision+=1;pose.last_pose=state
                self._space.reindex_shapes_for_body(pose.body)
        # Carry planted characters with the newly integrated support transform.
        for actor,state in list(self._snapshots.items()):
            if state.support_ref is None:continue
            point=state.support_ref.to_world()
            if point!=state.position:
                hit=self.cast_capsule(state.position,point,exclude={id(state.support_ref.platform)},height=CAP_HEIGHT if actor=='C011' else 0.,radius=CAP_RADIUS if actor=='C011' else 0.)
                alpha=hit[0] if hit else 1.
                target=(state.x+(point[0]-state.x)*alpha,state.y+(point[1]-state.y)*alpha)
                self._snapshots[actor]=replace(state,x=target[0],y=target[1],support_ref=None if hit else state.support_ref)
                self._bodies[actor].position=target;self._space.reindex_shapes_for_body(self._bodies[actor])
        current={}
        if self.mode=='pymunk':
            sources=self._parts.items() if contact_actors is None else ((a,self._parts.get(a,())) for a in contact_actors)
            queries=[(actor,self._identities[shape][1],shape) for actor,shapes in sources for shape in shapes]
            current=self._contact_map(queries)
        # Own both maps so delayed reads retain this tick after mutation/removal.
        self._event_data=(self.tick,current.copy(),self.previous.copy())
        self._events=()
        self.previous=current
        # Landing dedupe tokens only need to survive their fixed tick.
        self.impulse_tokens={key for key in self.impulse_tokens if not isinstance(key,tuple) or key and key[0]>=self.tick-1}
        return self.events if collect_events else None

    def query_self(self,actor,allowed_pairs):
        if self.mode=='legacy':return ()
        self.materialize_shapes()
        allowed=set(allowed_pairs);sources={a for a,b in allowed};result=[]
        if not allowed:return ()
        for shape in self._parts.get(actor,()):
            part=self._identities[shape][1]
            if part not in sources:continue
            original=shape.filter
            try:
                shape.filter=pymunk.ShapeFilter(categories=original.categories,mask=WORK|SENSE)
                for other,normal in self._query_normals(shape):
                    if other and other[0]==actor and (part,other[1]) in allowed:
                        result.append((part,other[1],normal))
            finally:shape.filter=original
        return tuple(result)

    def _query_normals(self,shape):
        self.materialize_shapes()
        if self._query_ids is None:
            self._query_ids={source._shape:identity for source,identity in self._identities.items()}
        rows=[];data=ffi.new_handle((self._query_ids,rows))
        lib.cpSpaceShapeQuery(self._space._space,shape._shape,_contact_normal,data)
        return rows

    def _query_normals_many(self,shapes):
        if not shapes:return ()
        self.materialize_shapes()
        if (type(self) is not PhysicsBackend or
                getattr(self._query_normals,'__func__',None) is not _QUERY_NORMALS_DEFAULT or self._space._post_step_callbacks):
            return [(index,other,normal) for index,shape in enumerate(shapes) for other,normal in self._query_normals(shape)]
        if self._query_ids is None:self._query_ids={source._shape:identity for source,identity in self._identities.items()}
        if self._native_contacts is None:
            from physics_native import NativeContacts
            self._native_contacts=NativeContacts()
        return self._native_contacts.contacts(self._space,shapes,self._query_ids)

    def _contact_map(self,queries):
        if (type(self) is PhysicsBackend and not self._space._post_step_callbacks and
                getattr(self._query_normals,'__func__',None) is _QUERY_NORMALS_DEFAULT and
                getattr(self._query_normals_many,'__func__',None) is _QUERY_NORMALS_MANY_DEFAULT):
            if not queries:return {}
            from physics_native import NativeContacts,_CONTACTS_DEFAULT
            if self._query_ids is None:self._query_ids={source._shape:identity for source,identity in self._identities.items()}
            if self._native_contacts is None:self._native_contacts=NativeContacts()
            native=self._native_contacts
            if type(native) is NativeContacts and getattr(native.contacts,'__func__',None) is _CONTACTS_DEFAULT:
                return native.contact_map(self._space,queries,self._query_ids)
        current={}
        for index,other,normal in self._query_normals_many([row[2] for row in queries]):
            actor,part,_=queries[index]
            if other and other[0]!=actor:current[(actor,part,other[0],other[1])]=normal
        return current

    def point_distance(self,actor,point,*,position=None,mask=HURT):
        if len(point)!=2 or not all(map(isfinite,point)):raise ValueError('Invalid distance query point')
        self.materialize_shapes(actor)
        if position is not None:self._register(actor,position,None)
        body=self._bodies.get(actor)
        if body:
            current=lib.cpBodyGetPosition(body._body);position=(current.x,current.y);angle=lib.cpBodyGetAngle(body._body)
        else:position=None;angle=0.
        key=(actor,tuple(point),position,angle,mask)
        if key not in self._distance_cache:
            shapes=(s for s in self._parts.get(actor,()) if self._identities[s][2]=='Hurt') if mask==HURT else (s for s in self._parts.get(actor,()) if s.filter.categories&mask)
            distance=inf
            for shape in shapes:
                lib.cpShapePointQuery(shape._shape,point,self._point_query_info)
                distance=min(distance,max(0.,self._point_query_info.distance))
            if len(self._distance_cache)>=128:self._distance_cache.clear()
            self._distance_cache[key]=distance
        return self._distance_cache[key]

    def actor_box_hit(self,actor,position,a,b,box,*,include_end=True):
        self._register(actor,position,None)
        key=(actor,tuple(box))
        if key not in self._hit_boxes:
            self._hit_boxes[key]=pymunk.Poly(self._bodies[actor],[(box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])])
        shape=self._hit_boxes[key];shape.cache_bb()
        if shape.point_query(a).distance<=0:return True
        q=shape.segment_query(a,b,0.)
        return q is not None and (include_end or q.alpha<1.-1e-12)

    def actor_rows_hit(self,actor,position,a,b,rows,*,include_end=True,radius=0.):
        """Query the same Hurt primitives as registration; no transient Space mutation."""
        self._register(actor,position,None)
        for row in rows:
            if row['role']!='Hurt':continue
            value=(row['kind'],tuple(row.get('vertices',())),tuple(row.get('a',())),tuple(row.get('b',())),row.get('radius',0.))
            key=(actor,row['part_id'])
            old=self._hit_boxes.get(key)
            if not isinstance(old,tuple) or old[0]!=value:
                shape=(pymunk.Segment(self._bodies[actor],row['a'],row['b'],row['radius']) if row['kind']=='capsule'
                       else pymunk.Poly(self._bodies[actor],row['vertices']))
                self._hit_boxes[key]=(value,shape)
            shape=self._hit_boxes[key][1];shape.cache_bb()
            if shape.point_query(a).distance<=radius:return True
            q=shape.segment_query(a,b,radius)
            if q is not None and (include_end or q.alpha<1.-1e-12):return True
        return False

    def query_segment(self,a,b,radius=0.,mask=BLOCK):
        if mask&(HURT|WORK|SENSE):self.materialize_shapes()
        return tuple((self._identities[q.shape],tuple(q.point),tuple(q.normal),q.alpha)
                     for q in sorted(self._space.segment_query(a,b,radius,pymunk.ShapeFilter(mask=mask)),key=lambda q:q.alpha))

    def remove(self,actor):
        self._deferred_shapes.pop(actor,None);self._pending_shape_providers.pop(actor,None)
        self._query_ids=None
        self._distance_cache.clear()
        self.commands.pop(actor,None);self._snapshots.pop(actor,None);self._part_keys.pop(actor,None);self._part_values.pop(actor,None)
        self._hit_boxes={k:v for k,v in self._hit_boxes.items() if k[0]!=actor}
        for shape in (*self._parts.pop(actor,()),self._root_shapes.pop(actor,None)):
            if shape is not None:self._space.remove(shape);self._identities.pop(shape,None)
        if actor in self._bodies:self._space.remove(self._bodies.pop(actor))
        self.previous={k:v for k,v in self.previous.items() if k[0]!=actor and k[2]!=actor}

    def close(self):
        if self._native_contacts:self._native_contacts.close();self._native_contacts=None
        self._query_ids=None
        self._deferred_shapes.clear();self._pending_shape_providers.clear()
        self._distance_cache.clear()
        self.commands.clear();self.previous.clear();self.events=();self._part_keys.clear();self._part_values.clear();self._parts.clear();self._bodies.clear();self._identities.clear()
        self._hit_boxes.clear();self._root_shapes.clear();self._snapshots.clear();self.cast_cache.clear();self._surfaces.clear();self._surface_shapes.clear();self._constraints.clear()
        self._space=None

_QUERY_NORMALS_DEFAULT=PhysicsBackend._query_normals
_QUERY_NORMALS_MANY_DEFAULT=PhysicsBackend._query_normals_many

_SURFACE_DEFAULT=PhysicsBackend.surface
_SUPPORT_REF_DEFAULT=PhysicsBackend.support_ref
_SNAPSHOT_DEFAULT=PhysicsBackend.snapshot

_SET_SURFACE_POSE_DEFAULT=PhysicsBackend.set_surface_pose

_ENABLE_LEAF_DYNAMICS_DEFAULT=PhysicsBackend.enable_leaf_dynamics

_MOVE_CHARACTER_DEFAULT=PhysicsBackend.move_character

_MOVE_NPC_DEFAULT=PhysicsBackend.move_npc

_RAW_METHODS_DEFAULT=tuple((name,getattr(PhysicsBackend,name)) for name in ('surface','support_ref','snapshot','move_character','move_npc','set_surface_pose','enable_leaf_dynamics'))
