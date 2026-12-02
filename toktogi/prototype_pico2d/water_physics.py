"""Deterministic E01 volume, surface flow, swept contacts and bounded water events."""
from dataclasses import dataclass,field
from copy import deepcopy
from math import pi,sqrt,hypot,exp,acos,isfinite,ceil,cos,sin
from water_geometry import Shape,GeneratedSurface,add,sub,mul,dot,unit,clamp

STEP=1/120
MAX_VOLUME=4*pi*8**3/3
MATERIALS={'leaf':(90.,8.,120.),'stone':(65.,20.,180.),'wood':(75.,14.,150.)}
_FX_TRANSACTION_COPY=object()

class WaterFatal(RuntimeError):pass

@dataclass
class Drop:
    id:int
    p:tuple
    v:tuple
    volume:float
    ref:object=None
    theta:float=90.
    generation:int=0
    age:float=0.
    merge_tick:int=-1000
    lobes:tuple=()
    layer:int=0

    def __deepcopy__(self,memo):
        if type(self) is Drop:
            clone=Drop.__new__(Drop);clone.__dict__=self.__dict__.copy()
        else:
            from copy import copy
            clone=copy(self)
        memo[id(self)]=clone;return clone

    @property
    def shape(self):return Shape(self.volume,self.theta,self.ref is not None)
    @property
    def state(self):return 'supported' if self.ref else 'airborne'

@dataclass
class Ripple:
    impact_id:tuple
    x:float
    y:float
    r:float
    speed:float
    water_id:tuple
    age:float=0.

    def __deepcopy__(self,memo):
        if type(self) is Ripple:
            clone=Ripple.__new__(Ripple);clone.__dict__=self.__dict__.copy()
        else:
            from copy import copy
            clone=copy(self)
        memo[id(self)]=clone;return clone

def silhouette(drop,source=None,t=1.):
    shape=drop.shape
    if drop.ref:
        c=source.sample(drop.ref,t);a,h,R,z=shape.cap
        center=add(drop.p,mul(c.normal,h-R-z))
        angle=acos(clamp((R-h)/R,-1,1))
        return [add(center,add(mul(c.tangent,R*sin(v)),mul(c.normal,R*cos(v))))
                for v in (-angle+2*angle*i/16 for i in range(17))]
    return [add(drop.p,(shape.r*cos(i*2*pi/16),shape.r*sin(i*2*pi/16))) for i in range(16)]

def pair_toi(a,b,pa,pb,delta_a,delta_b):
    """Continuous SAT for two convex physical silhouettes over this remaining segment."""
    if not a.ref and not b.ref:
        p=sub(b.p,a.p);v=sub(delta_b,delta_a);r=a.shape.r+b.shape.r
        C=dot(p,p)-r*r
        if C<=.01:return 0.
        A=dot(v,v);B=2*dot(p,v);disc=B*B-4*A*C
        if A<1e-18 or B>=0 or disc<0:return None
        u=(-B-sqrt(disc))/(2*A)
        return u if 0<=u<=1 else None
    enter,leave=0.,1.;relative=sub(delta_b,delta_a)
    for poly in (pa,pb):
        for p,q in zip(poly,poly[1:]+poly[:1]):
            axis=unit((q[1]-p[1],p[0]-q[0]))
            aa=[dot(p,axis) for p in pa];bb=[dot(p,axis) for p in pb]
            lo=min(aa)-max(bb);hi=max(aa)-min(bb);v=dot(relative,axis)
            if abs(v)<1e-12:
                if lo>.01 or hi<-.01:return None
            else:
                t0,t1=sorted((lo/v,hi/v));enter=max(enter,t0);leave=min(leave,t1)
                if enter>leave+1e-9:return None
    return clamp(enter,0,1) if leave>=0 and enter<=1 else None

class WaterSystem:
    """One generated-default owner. Future precise providers implement ContactSource, not Game physics."""
    profile='e01-r2'
    def __deepcopy__(self,memo):
        transaction=memo.pop(_FX_TRANSACTION_COPY,False)
        clone=type(self).__new__(type(self));memo[id(self)]=clone
        clone.__dict__=self.__dict__.copy()
        # IDs, event tuples and pose records are immutable; only owned simulation containers branch.
        clone.sources={key:deepcopy(value,memo) for key,value in self.sources.items()}
        clone.motion_sources={key:deepcopy(value,memo) for key,value in self.motion_sources.items()}
        clone.drops={key:deepcopy(value,memo) for key,value in self.drops.items()}
        clone.pending={key:deepcopy(value,memo) for key,value in self.pending.items()}
        clone.ripples=[deepcopy(value,memo) for value in self.ripples]
        clone.events=self.events[:];clone.event_counts=self.event_counts.copy()
        clone.landings=self.landings.copy();clone.retry=deepcopy(self.retry,memo)
        clone.removals=self.removals.copy()
        if transaction:
            from vfx import _transaction_copy
            clone.fx=_transaction_copy(self.fx,memo)
        else:clone.fx=deepcopy(self.fx,memo)
        clone.external=deepcopy(self.external,memo);clone.last_external=deepcopy(self.last_external,memo)
        return clone
    def __init__(self,sources,waters,bounds,*,epoch=0,mode='generated'):
        if mode not in ('generated','auto','precise'):raise ValueError('Unknown E01 provider mode')
        self.mode=mode;self.sources={s.instance_id:s for s in sources}
        # Authored leaf motion survives a query-provider replacement; precise geometry uses this same pose.
        self.motion_sources={k:s for k,s in self.sources.items() if s.provider_kind=='generated'}
        self.profile_id=self.profile
        if len(self.sources)!=len(sources) or len(sources)>32:raise ValueError('Invalid E01 sources')
        for s in sources:self._validate_source(s)
        self.waters=tuple(waters);self.bounds=tuple(bounds);self.epoch=epoch
        if (len(self.bounds)!=3 or not all(map(isfinite,self.bounds)) or self.bounds[0]>=self.bounds[1] or
            any(len(w)!=4 or not all(map(isfinite,w[1:])) or w[1]>=w[2] for w in self.waters) or
            len({w[0] for w in self.waters})!=len(self.waters)):
            raise ValueError('Invalid E01 world bounds/water region')
        self.drops={};self.ripples=[];self.tick=0;self.next_id=0
        self.initial=self.created=self.absorbed=self.removed=0.
        self.events=[];self.event_counts={};self.pending={};self.retry={};self.landings={}
        self.external=None;self.last_external=None;self.player_offset=0.;self.last_support=None
        self.release_offset=0.;self.release_age=1.
        self.consumed_landing_seq=0
        self.removals=set()
        from vfx import Effects
        self.fx=Effects(epoch,str(waters[0][0][0]) if waters else "fixture",waters)

    def _validate_source(self,s):
        needed={'bounds','sample','project','sweep','overlaps','advance','occluded'}
        if (s.provider_kind not in ('generated','precise') or not s.valid or not needed<=s.capabilities or
            not ({'open_surface','solid_volume'}&s.capabilities)):raise ValueError('E01 unsupported contact provider')
        if self.mode in ('generated','precise') and s.provider_kind!=self.mode:raise ValueError('E01 forced provider unavailable')
        if s.material not in MATERIALS:raise ValueError('E01 material missing')

    @classmethod
    def for_world(cls,world):
        habitat=world.revision.startswith('habitat')
        pond=world.revision.startswith('pond-test')
        if not habitat and not pond:return None
        sources=[]
        for p in world.course.platforms:
            key=world.platform_ids[id(p)];binding=getattr(world,'surface_art',{}).get(key,{})
            code=binding.get('asset','A01')
            material='leaf' if code in ('A01','A08','A13','A14','A15') else 'wood' if code=='A04' else 'stone'
            sources.append(GeneratedSurface(key,p.x0,p.x1,p.y,elastic=code=='A01',material=material))
        if habitat:
            from stage_world import POND_SPAN, WATER_Y
            water=((world.revision,'water'),POND_SPAN[0],POND_SPAN[1],int(WATER_Y))
            s=next((src for src in sources if src.left>=POND_SPAN[0]),sources[0])
        else:
            water=((world.revision,'water'),-68,1328,380)
            s=sources[0]
        system=cls(sources,(water,),world.course.fail_bounds,epoch=world.run_epoch)
        mid=(s.left+s.right)/2
        for dx in (-20,20):system.spawn((mid+dx,s.y),2,support=s.instance_id,initial=True)
        system.spawn((s.right+25 if habitat else 225,300),2,initial=True)
        if getattr(world,'fx_gape',False):system.fx.register_source('C261',world.run_epoch,'fish',gape=True)
        for medium in getattr(world,'fx_media',()):system.fx.add_medium(medium)
        for emitter in getattr(world,'fx_emitters',()):
            if system.fx.register_emitter(emitter,system.sources.values())!='OK':raise ValueError('FX profile reservation exceeded')
        return system

    def emit_surface_fx(self,request):
        try:return self.fx.emit_surface_fx(request)
        except Exception as error:raise WaterFatal('E01_FATAL: '+str(error)) from error

    def spawn(self,p,r,velocity=(0.,0.),support=None,*,initial=False,layer=0):
        if not all(map(isfinite,(*p,*velocity,r))) or not 0<r<=8:raise ValueError('Invalid E01 emitter input')
        volume=4*pi*r**3/3
        if len(self.drops)>=128 or sum(d.volume for d in self.drops.values())+volume>MAX_VOLUME+1e-9:return None
        ref=None;theta=90.
        if support is not None:
            s=self.sources[support];theta=MATERIALS[s.material][0]
            if s.physics_layer!=layer:raise ValueError('E01 emitter/support layer mismatch')
            c=s.project(Shape(volume,theta,True),p)
            if c is None:raise ValueError('E01 emitter has no valid support')
            p=c.center(Shape(volume,theta,True));ref=c.ref
        d=Drop(self.next_id,tuple(p),tuple(velocity),volume,ref,theta,layer=layer)
        self.next_id+=1;self.drops[d.id]=d
        if initial:self.initial+=volume
        else:self.created+=volume
        return d.id

    def _event(self,kind,payload):
        self.event_counts[kind]=self.event_counts.get(kind,0)+1
        self.events.append((self.tick,kind,payload));self.events=self.events[-128:]

    def landing(self,key,x,impact,seq):
        if seq>self.consumed_landing_seq and seq>self.landings.get(key,(0,0,0))[2]:
            self.landings[key]=(x,impact,seq)

    def snapshot(self):
        from vfx_memory import guard
        guard(self)
        return deepcopy({k:v for k,v in self.__dict__.items() if k not in ('_render_reservation','_memory_measurement')})

    def restore(self,data,external):
        if data['profile_id']!=self.profile_id or data['external']!=external or data['mode']!=self.mode:raise ValueError('E01 external pose/profile mismatch')
        if data['waters']!=self.waters or data['fx'].waters!=self.fx.waters or data['fx'].water_revisions!=self.fx.water_revisions:raise ValueError('E01 water revision mismatch')
        if {k:(s.geometry_id,s.topology_id) for k,s in data['sources'].items()}!={k:(s.geometry_id,s.topology_id) for k,s in self.sources.items()}:
            raise ValueError('E01 geometry mismatch')
        if {k:m.revision for k,m in data['fx'].media.items()}!={k:m.revision for k,m in self.fx.media.items()}:raise ValueError('FX medium snapshot mismatch')
        if data['fx'].wind_profile!=self.fx.wind_profile:raise ValueError('FX environmental wind snapshot mismatch')
        if data['fx'].queue:raise ValueError('FX snapshot has uncommitted requests')
        from vfx_memory import guard
        try:guard(self,held=(data,))
        except WaterFatal as error:raise ValueError(str(error)) from error
        candidate=deepcopy(self);candidate.__dict__=deepcopy(data)
        if hasattr(self,'_render_reservation'):candidate._render_reservation=self._render_reservation
        try:candidate.check_volume()
        except WaterFatal as error:raise ValueError(str(error)) from error
        for s in candidate.sources.values():candidate._validate_source(s)
        for key,d in candidate.drops.items():
            if key!=d.id or d.id<0 or d.id>=candidate.next_id:raise ValueError('E01 invalid drop ID')
            if d.ref:
                source=candidate.sources[d.ref.instance_id]
                if source.physics_layer!=d.layer:raise ValueError('E01 snapshot layer mismatch')
                source.sample(d.ref)
        candidate.fx.validate(candidate.sources,candidate.tick)
        try:guard(self,candidate,held=(data,))
        except WaterFatal as error:raise ValueError(str(error)) from error
        candidate.fx.delivery_epoch=self.fx.delivery_epoch+1
        self.__dict__=candidate.__dict__

    def request_provider(self,source):
        if self.mode!='auto':raise ValueError('E01 runtime switching requires auto mode')
        if source.instance_id not in self.sources:raise ValueError('E01 unknown provider object')
        self._validate_source(source);self.pending[source.instance_id]=deepcopy(source)

    def remove_source(self,key):
        """Queue a logical support deletion, distinct from a broken active query provider."""
        if key not in self.sources:raise ValueError('E01 unknown deleted support')
        self.removals.add(key)

    def _switch(self):
        if not self.pending:return
        signature=tuple((key,s.geometry_id,s.topology_id,s.pose_stamp) for key,s in sorted(self.pending.items()))
        if 'bounds_signature' in self.retry and (self.retry['bounds_signature']==signature or self.tick<self.retry['at']):return
        active_bounds=[(self.sources[key].physics_layer,self.sources[key].bounds()) for key in self.pending]
        try:boxes=active_bounds+[(s.physics_layer,s.bounds()) for s in self.pending.values()]
        except Exception as error:
            self.retry={'signature':(signature,()),'at':self.tick+30,'bounds_signature':signature,'reason':str(error)};return
        occupied=tuple((d.id,d.generation,d.p,d.v,d.volume,d.theta,d.ref,d.layer) for d in sorted(self.drops.values(),key=lambda d:d.id)
                       if d.ref and d.ref.instance_id in self.pending or any(
                           d.layer==layer and max(d.p[0],d.p[0]+d.v[0]*STEP)+d.shape.radius>=b[0] and min(d.p[0],d.p[0]+d.v[0]*STEP)-d.shape.radius<=b[2] and
                           max(d.p[1],d.p[1]+d.v[1]*STEP)+d.shape.radius>=b[1] and min(d.p[1],d.p[1]+d.v[1]*STEP)-d.shape.radius<=b[3] for layer,b in boxes))
        previous=self.retry.get('signature')
        became_free=bool(previous and previous[1] and not occupied)
        if previous==(signature,occupied) or self.tick<self.retry.get('at',0) and not became_free:return
        old_contacts={d.id:self.sources[d.ref.instance_id].sample(d.ref) for d in self.drops.values() if d.ref and d.ref.instance_id in self.pending}
        sources={**self.sources,**self.pending};drops=deepcopy(self.drops);fx=deepcopy(self.fx)
        try:
            for key,s in self.pending.items():
                old=self.sources[key]
                if s.support_id!=old.support_id or s.physics_layer!=old.physics_layer or ({'open_surface','solid_volume'}&s.capabilities)!=({'open_surface','solid_volume'}&old.capabilities):
                    raise ValueError('E01 migration required contract mismatch')
            for d in drops.values():
                if d.ref and d.ref.instance_id in self.pending:
                    old=old_contacts[d.id]
                    source=sources[d.ref.instance_id];shape=Shape(d.volume,MATERIALS[source.material][0],True)
                    new=source.project(shape,d.p,max_distance=1.)
                    if new is None or dot(old.normal,new.normal)<.8660254:raise ValueError('E01 migration distance/normal')
                    if new.ref.part_id!=d.ref.part_id:raise ValueError('E01 migration part mismatch')
                    d.p=new.center(shape);d.ref=new.ref;d.theta=shape.theta
                    ct=new.velocity(shape);d.v=add(ct,mul(new.tangent,dot(sub(d.v,ct),new.tangent)))
                elif not d.ref:
                    for s in self.pending.values():
                        if s.overlaps(d.shape,d.p,filter=d.layer):raise ValueError('E01 airborne migration overlap')
            fx.migrate(self.sources,sources)
            merge_events=self._merge_contacts(drops,sources)
            for d in drops.values():
                for key,s in sources.items():
                    if s.physics_layer==d.layer and (not d.ref or key!=d.ref.instance_id) and s.overlaps(d.shape,d.p):
                        raise ValueError('E01 migration final overlap')
        except Exception as error:
            self.retry={'signature':(signature,occupied),'at':self.tick+30,'reason':str(error)};return
        self.sources,self.drops,self.fx=sources,drops,fx;self.pending={};self.retry={}
        for event in merge_events:self._event('merge',event)

    def _flow(self,d,dt,foot_t):
        if not d.ref:return
        s=self.sources.get(d.ref.instance_id)
        if s is None or not s.valid:raise WaterFatal('E01 invalid active support')
        c=s.sample(d.ref,0.);shape=d.shape
        ct=c.velocity(shape);acc=c.acceleration(shape)
        pin,adh=MATERIALS[s.material][1:];pin/=max(shape.r,1);adh/=max(shape.r,1)
        relative=dot(sub(d.v,ct),c.tangent);drive=dot(sub((0,900),acc),c.tangent)
        normal_demand=dot(sub(acc,(0,900)),c.normal)-c.curvature*relative*relative
        if normal_demand < -adh:
            return c.center(shape),add(ct,mul(c.tangent,relative)),c,0.
        if abs(relative)<.5 and abs(drive)<=pin:relative=0.
        else:
            relative=(relative+drive*dt)*exp(-4*dt)
            relative=(1 if relative>0 else -1)*max(0,abs(relative)-pin*dt)
        contact,used,left=s.advance(shape,d.ref,relative*dt,foot_t,t0=0.)
        if contact is None or contact.toi<foot_t-1e-10 or abs(left)>1e-5:
            contact=contact or c
            velocity=add(contact.velocity(shape),mul(contact.tangent,relative))
            return contact.center(shape),velocity,contact,contact.toi/foot_t if foot_t else 0.
        dest=contact.center(shape)
        d.v=mul(sub(dest,d.p),1/dt) if dt else (0.,0.)
        return dest,add(contact.velocity(shape),mul(contact.tangent,relative)),contact.ref

    def _merge_contacts(self,drops,sources,t=1.):
        # Connected components contain only contacts at the current event time.
        merged=[]
        ids=sorted(drops);parent={i:i for i in ids}
        def root(i):
            while parent[i]!=i:i=parent[i]
            return i
        polygons={i:silhouette(drops[i],sources[drops[i].ref.instance_id] if drops[i].ref else None,t) for i in ids}
        for j,a in enumerate(ids):
            for b in ids[j+1:]:
                if root(a)==root(b):continue
                da,db=drops[a],drops[b]
                if da.layer!=db.layer:continue
                if hypot(*sub(da.p,db.p))>da.shape.radius+db.shape.radius+.02:continue
                if any(s.occluded((da.p,db.p),t,filter=da.layer) for s in sources.values()):continue
                if pair_toi(da,db,polygons[a],polygons[b],(0,0),(0,0)) is not None:
                    x,y=root(a),root(b);parent[max(x,y)]=min(x,y)
        groups={}
        for i in ids:groups.setdefault(root(i),[]).append(i)
        for group in groups.values():
            if len(group)<2:continue
            old=[drops[i] for i in group];volume=sum(d.volume for d in old)
            p=tuple(sum(d.p[k]*d.volume for d in old)/volume for k in (0,1))
            v=tuple(sum(d.v[k]*d.volume for d in old)/volume for k in (0,1))
            d=Drop(min(group),p,v,volume,generation=max(d.generation for d in old)+1,merge_tick=self.tick,layer=old[0].layer)
            lobes=[]
            for q in old:
                entries=[((0.,0.),q.shape.r)]
                age=(self.tick-q.merge_tick)/120;tau=clamp(sqrt(q.shape.r**3/556),.10,.48)
                if q.lobes and 0<=age<.075+tau:
                    amount=1. if age<.075 else max(0.,1-(age-.075)/tau)
                    entries.extend((mul(offset,amount),r) for offset,r in q.lobes)
                weight=sum(r**3 for _,r in entries)
                for offset,r in entries:
                    pos=sub(add(q.p,offset),p);lobe_volume=q.volume*r**3/weight
                    if len(lobes)<8:lobes.append([pos,lobe_volume])
                    else:
                        item=min(lobes,key=lambda item:dot(sub(item[0],pos),sub(item[0],pos)))
                        total=item[1]+lobe_volume;item[0]=mul(add(mul(item[0],item[1]),mul(pos,lobe_volume)),1/total);item[1]=total
            d.lobes=tuple((pos,(3*volume/(4*pi))**(1/3)) for pos,volume in lobes)
            candidates=sorted({q.ref.instance_id for q in old if q.ref})
            best=[]
            for key in candidates:
                s=sources[key];theta=MATERIALS[s.material][0];shape=Shape(d.volume,theta,True)
                c=s.project(shape,p,t,max_distance=shape.radius)
                if c:best.append((hypot(*sub(c.center(shape),p)),key,c,shape))
            if best:
                _,key,c,shape=min(best,key=lambda v:(v[0],v[1]));d.ref=c.ref;d.theta=shape.theta;d.p=c.center(shape)
                ct=c.velocity(shape);d.v=add(ct,mul(c.tangent,dot(sub(v,ct),c.tangent)))
            for i in group:del drops[i]
            drops[d.id]=d
            merged.append((d.id,d.generation,tuple(group),d.volume))
        return merged

    def _integrate(self,dt):
        if type(self.drops) is dict and not self.drops:return
        destinations={};finals={};releases={};released_from={}
        for d in self.drops.values():
            flow=self._flow(d,dt,1.)
            if flow:
                if len(flow)==4:
                    dest,velocity,contact,at=flow
                    releases[d.id]=(at,contact,velocity)
                    destinations[d.id]=add(d.p,mul(sub(dest,d.p),1/at)) if at>1e-12 else d.p
                else:
                    dest,velocity,ref=flow;destinations[d.id]=dest;finals[d.id]=(velocity,ref)
            else:
                d.v=add(d.v,(0,900*dt));destinations[d.id]=add(d.p,mul(d.v,dt))
        remaining=dt;fraction=0.;iterations=0
        while remaining>1e-10:
            iterations+=1
            if iterations>64:raise WaterFatal('E01_FATAL: TOI limit')
            ids=sorted(self.drops);deltas={i:sub(destinations[i],self.drops[i].p) for i in ids}
            events=[]
            for i,(at,contact,velocity) in releases.items():
                if i in self.drops:
                    events.append((clamp((at-fraction)/(1-fraction),0.,1.),3,i,contact.ref.instance_id,(contact,velocity)))
            for i in ids:
                d=self.drops[i]
                if not d.ref:
                    for key,s in self.sources.items():
                        if s.physics_layer!=d.layer:continue
                        box=s.bounds(fraction,1.);r=d.shape.radius;end=add(d.p,deltas[i])
                        if (max(d.p[0],end[0])+r<box[0] or min(d.p[0],end[0])-r>box[2] or
                            max(d.p[1],end[1])+r<box[1] or min(d.p[1],end[1])-r>box[3]):continue
                        hits=s.sweep(d.shape,(d.p,add(d.p,deltas[i])),fraction,1.)
                        for hit in hits:events.append((hit.toi,0,i,key,hit))
                for water_id,left,right,y in self.waters if d.layer==0 else ():
                    bottom=d.p[1]+d.shape.radius;dy=deltas[i][1]
                    u=(y-bottom)/dy if dy>0 else -1
                    if bottom>=y and left<=d.p[0]<=right:u=0.
                    if 0<=u<=1 and left<=d.p[0]+u*deltas[i][0]<=right:events.append((u,2,i,water_id,None))
            # Swept AABB grid bounds fast crossings; pairs remain deterministic after deduplication.
            grid={};pairs=set()
            for i in ids:
                d=self.drops[i];r=d.shape.radius;end=add(d.p,deltas[i])
                from math import floor
                if (abs(deltas[i][0])/16+2)*(abs(deltas[i][1])/16+2)>4096:raise WaterFatal('E01 swept grid budget')
                for gx in range(floor((min(d.p[0],end[0])-r)/16),floor((max(d.p[0],end[0])+r)/16)+1):
                    for gy in range(floor((min(d.p[1],end[1])-r)/16),floor((max(d.p[1],end[1])+r)/16)+1):
                        for j in grid.get((gx,gy),()):pairs.add((j,i))
                        grid.setdefault((gx,gy),[]).append(i)
            polygons={}
            for a,b in sorted(pairs):
                if self.drops[a].layer!=self.drops[b].layer:continue
                for i in (a,b):
                    if i not in polygons:
                        d=self.drops[i];polygons[i]=silhouette(d,self.sources[d.ref.instance_id] if d.ref else None,fraction)
                u=pair_toi(self.drops[a],self.drops[b],polygons[a],polygons[b],deltas[a],deltas[b])
                if u is not None:
                    pa=add(self.drops[a].p,mul(deltas[a],u));pb=add(self.drops[b].p,mul(deltas[b],u))
                    if not any(s.occluded((pa,pb),fraction,filter=self.drops[a].layer) for s in self.sources.values()):events.append((u,1,a,b,None))
                    if events and events[-1][0]==0 and events[-1][1]==1:break
            u=min((e[0] for e in events),default=1.)
            for i in ids:self.drops[i].p=add(self.drops[i].p,mul(deltas[i],u))
            fraction+=remaining/dt*u;remaining*=1-u
            now=sorted((e for e in events if abs(e[0]-u)*dt<=1e-6),key=lambda e:(e[1],e[2],str(e[3])))
            if not now:break
            for _,kind,i,key,hit in now:
                if i not in self.drops:continue
                d=self.drops[i]
                if kind==0:
                    s=self.sources[key];theta=MATERIALS[s.material][0];shape=Shape(d.volume,theta,True)
                    c=s.project(shape,d.p,fraction,max_distance=shape.radius*2) if released_from.get(i)!=key else None
                    if c:
                        d.ref=c.ref;d.theta=theta;d.p=c.center(shape);ct=c.velocity(shape)
                        d.v=add(ct,mul(c.tangent,dot(sub(d.v,ct),c.tangent)))
                        destinations[i]=add(d.p,mul(d.v,remaining));finals.pop(i,None)
                    else:
                        d.p=add(hit.point,mul(hit.normal,d.shape.r))
                        d.v=sub(d.v,mul(hit.normal,min(0.,dot(sub(d.v,hit.q_t),hit.normal))))
                        destinations[i]=add(d.p,mul(d.v,remaining));finals.pop(i,None)
                elif kind==3:
                    contact,velocity=hit;shape=d.shape
                    d.p=add(contact.center(shape),mul(contact.normal,max(0.,shape.r-shape.cap[3])))
                    d.ref=None;d.v=add(velocity,(0.,900*remaining))
                    destinations[i]=add(d.p,mul(d.v,remaining));finals.pop(i,None)
                    released_from[i]=key;releases.pop(i,None)
            for event in self._merge_contacts(self.drops,self.sources,fraction):self._event('merge',event)
            releases={i:plan for i,plan in releases.items() if i in self.drops and self.drops[i].merge_tick!=self.tick}
            for d in list(self.drops.values()):
                for water_id,left,right,y in self.waters if d.layer==0 else ():
                    if left<=d.p[0]<=right and d.p[1]+d.shape.radius>=y-.001:
                        self.absorbed+=d.volume
                        if len(self.ripples)>=32:
                            same=[r for r in self.ripples if r.water_id==water_id]
                            if same:self.ripples.remove(max(same,key=lambda r:(r.age,r.impact_id)))
                        if len(self.ripples)<32:
                            self.ripples.append(Ripple((self.epoch,d.id,0),d.p[0],y,d.shape.r,max(0,d.v[1]),water_id))
                        else:self.fx.skip('physical_ripple_capacity')
                        self._event('impact',(self.epoch,d.id,0));del self.drops[d.id];break
            for d in self.drops.values():
                if d.id not in destinations or d.merge_tick==self.tick:
                    destinations[d.id]=add(d.p,mul(d.v,remaining));finals.pop(d.id,None)
            if u==0 and not any(e[1]==1 for e in now) and not any(e[1]==0 for e in now) and not self.drops:break
        for d in self.drops.values():
            flowed=d.id in finals and d.merge_tick!=self.tick
            if flowed:d.v,d.ref=finals[d.id]
            if d.ref and not flowed:
                s=self.sources[d.ref.instance_id];c=s.project(d.shape,d.p,max_distance=2.)
                if c:d.p=c.center(d.shape);d.ref=c.ref
                else:d.ref=None
            d.age+=dt

    def step(self,dt=STEP,*,support=None,foot=None,external=None,support_height=None,fx_contacts=None):
        if abs(dt-STEP)>1e-10:raise ValueError('E01 requires 120Hz fixed ticks')
        if support_height is not None and not isfinite(support_height):raise ValueError('Invalid E01 character support height')
        from vfx_memory import guard
        guard(self)
        candidate=_transaction_candidate(self)
        try:
            candidate.tick+=1;candidate.last_external=candidate.external;candidate.external=external
            for key in sorted(candidate.removals):
                for d in candidate.drops.values():
                    if d.ref and d.ref.instance_id==key:d.ref=None
                candidate.sources.pop(key);candidate.motion_sources.pop(key,None);candidate.pending.pop(key,None)
            candidate.removals.clear()
            for s in candidate.sources.values():candidate._validate_source(s)
            for key,s in candidate.motion_sources.items():
                landing=candidate.landings.get(key)
                s.step(dt,foot if support==key else None,landing[:2] if landing else None)
            if candidate.landings:candidate.consumed_landing_seq=max(candidate.consumed_landing_seq,*(v[2] for v in candidate.landings.values()))
            candidate.landings={};candidate._switch();candidate._integrate(dt)
            for ripple in candidate.ripples:ripple.age+=dt
            candidate.ripples=[r for r in candidate.ripples if r.age<.6]
            left,right,bottom=candidate.bounds
            for d in list(candidate.drops.values()):
                if d.p[0]<left or d.p[0]>right or d.p[1]>bottom:
                    candidate.removed+=d.volume;del candidate.drops[d.id]
            candidate.check_volume()
            if support in candidate.motion_sources:
                source=candidate.motion_sources[support]
                candidate.player_offset=source.height(foot)-(source.y if support_height is None else support_height)
                candidate.release_age=0.;candidate.release_offset=candidate.player_offset
            else:
                if candidate.last_support:
                    candidate.release_age=0.;candidate.release_offset=candidate.player_offset
                candidate.release_age=min(.1,candidate.release_age+dt);u=candidate.release_age/.1
                candidate.player_offset=candidate.release_offset*(1-u*u*(3-2*u))
                if external and candidate.last_external and external[3]>=candidate.last_external[3]:
                    approach=[s for s in candidate.motion_sources.values() if s.left<=foot<=s.right and 0<=s.y-external[3]<=32]
                    if approach:
                        s=min(approach,key=lambda s:s.y);u=1-(s.y-external[3])/32
                        target=s.height(foot)-s.y
                        candidate.player_offset+=(target-candidate.player_offset)*u*u*(3-2*u)
            candidate.last_support=support
            if fx_contacts is not None:
                previous,current,action,cycle=fx_contacts
                candidate.fx.fish_contacts('C261',candidate.epoch,previous,current,action=action,cycle=cycle,tick=candidate.tick)
            from fx_environment import bridge_reentries
            bridge_reentries(candidate)
            candidate.fx.step(candidate.tick,candidate.sources)
            guard(self,candidate)
        except Exception as error:
            raise WaterFatal('E01_FATAL: '+str(error)) from error
        self.__dict__=candidate.__dict__

    def close(self):
        self.fx.close()
        for name in ('sources','motion_sources','drops','ripples','events','event_counts','pending','retry','landings','removals'):
            getattr(self,name).clear()
        self.external=self.last_external=None

    def check_volume(self):
        if (len(self.drops)>128 or not all(isfinite(v) and v>=0 for v in (self.initial,self.created,self.absorbed,self.removed)) or
            any(d.volume<=0 for d in self.drops.values()) or sum(d.volume for d in self.drops.values())>MAX_VOLUME+1e-6):
            raise WaterFatal('E01 invalid volume/budget')
        expected=self.initial+self.created
        actual=sum(d.volume for d in self.drops.values())+self.absorbed+self.removed
        if abs(expected-actual)>1e-6*max(expected,1):raise WaterFatal('E01 volume ledger mismatch')
        if any(not all(map(isfinite,(*d.p,*d.v,d.volume))) for d in self.drops.values()):raise WaterFatal('Nonfinite E01 state')

_WATER_TRANSACTION_FIELDS=frozenset(('mode','sources','motion_sources','profile_id','waters','bounds','epoch',
    'drops','ripples','tick','next_id','initial','created','absorbed','removed','events','event_counts','pending','retry',
    'landings','external','last_external','player_offset','last_support','release_offset','release_age',
    'consumed_landing_seq','removals','fx','_render_reservation','_memory_measurement'))
_WATER_TRANSACTION_METHODS=tuple((name,getattr(WaterSystem,name)) for name in
    ('__deepcopy__','step','_integrate','_switch','check_volume','_validate_source'))

def _transaction_candidate(system):
    """Private physics fork only; public deepcopy/snapshot retain their original path."""
    if (type(system) is not WaterSystem or set(system.__dict__)-_WATER_TRANSACTION_FIELDS or
            any(getattr(getattr(system,name),'__func__',None) is not method for name,method in _WATER_TRANSACTION_METHODS)):
        return deepcopy(system)
    # Consume the marker before copying any provider, container, RNG or user value.
    return deepcopy(system,{_FX_TRANSACTION_COPY:True})
