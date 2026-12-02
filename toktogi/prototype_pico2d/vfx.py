"""EffectList v1.3: bounded deterministic environmental and external surface FX.
Owned by WaterSystem's candidate transaction; rendering never creates events.
"""
from dataclasses import dataclass, field
from copy import deepcopy
from math import floor, hypot, isfinite, pi
import hashlib, json, random
from vfx_random import RandomStream
from water_geometry import Shape

DT = 1/120
PRESETS = {
    'mist_v2': ((16,32),(6,10),(-3,3),-.5,4.,1,12,(157,190,198),.08),
    'turbidity_v2': ((6,12),(6,12),(-4,4),-2.,1.5,0,16,(111,121,101),.12),
    'organic_air_v2': ((1,2),(1,2),(-2,2),.4,3.,2,24,(117,133,110),.25),
    'organic_water_v2': ((1,2),(1,2),(-2,2),.6,3.,2,24,(117,133,110),.25),
    'pollen_v2': ((1,2),(1,2),(-2,2),3.,4.,1,16,(182,173,118),.35),
}
KINDS = {'exit','reentry','gape','contact','disturbance'}
WIND_PRESETS={'mist_wind_v3':'mist_v2','organic_air_wind_v3':'organic_air_v2','pollen_wind_v3':'pollen_v2'}
PRESETS.update({key:PRESETS[value] for key,value in WIND_PRESETS.items()})
def base_preset(key):return WIND_PRESETS.get(key,key)
LIMITS = {'environment':8,'fish':4,'contact':4}

def canonical(value):
    return json.dumps(value,ensure_ascii=True,separators=(',',':'),sort_keys=True,allow_nan=False)

def render_id(family, identifier): return family+canonical(identifier)
def finite(values): return all(type(x) in (int,float) and isfinite(x) for x in values)
def pool_kind(preset): return 'organic' if preset.startswith('organic_') else base_preset(preset)

def smooth(u):
    u=max(0.,min(1.,u));return u*u*(3-2*u)

def owned_bytes(*roots):
    """Account owned Python buffers once, including immutable shared masks and PRNG storage."""
    import sys
    seen=set()
    def visit(value):
        if id(value) in seen:return 0
        seen.add(id(value));size=sys.getsizeof(value)
        if isinstance(value,random.Random):return size+2500
        if isinstance(value,dict):return size+sum(visit(k)+visit(v) for k,v in value.items())
        if isinstance(value,(tuple,list,set,frozenset)):return size+sum(visit(v) for v in value)
        if hasattr(value,'getbands') and hasattr(value,'size'):return size+value.width*value.height*len(value.getbands())
        if hasattr(value,'__dict__') and not isinstance(value,type):return size+visit(value.__dict__)
        return size
    return sum(visit(v) for v in roots)

@dataclass(frozen=True)
class Medium:
    key: str
    origin: tuple
    size: tuple
    mask: bytes
    water: object = None
    full: bool = field(init=False,repr=False)
    def __post_init__(self):
        if (not self.key or len(self.origin)!=2 or not finite(self.origin) or
            len(self.size)!=2 or any(type(x) is not int or x<=0 for x in self.size) or
            self.size[0]*self.size[1]>2*1024*1024 or len(self.mask)!=self.size[0]*self.size[1] or
            (self.mask.count(0)+self.mask.count(1)!=len(self.mask) if type(self.mask) is bytes else any(v not in (0,1) for v in self.mask))): raise ValueError('Invalid FX medium')
        object.__setattr__(self,'origin',tuple(self.origin));object.__setattr__(self,'size',tuple(self.size))
        object.__setattr__(self,'mask',bytes(self.mask))
        object.__setattr__(self,'full',self.mask.count(1)==len(self.mask))
        if isinstance(self.water,list):object.__setattr__(self,'water',tuple(self.water))
    @property
    def revision(self):return hashlib.sha256(self.mask+canonical((self.origin,self.size,self.water)).encode()).hexdigest()
    def contains(self,p):
        x,y=(floor(p[i]-self.origin[i]) for i in range(2))
        return 0<=x<self.size[0] and 0<=y<self.size[1] and bool(self.mask[y*self.size[0]+x])
    def __deepcopy__(self,memo):return self

@dataclass
class Emitter:
    key: str
    generation: int
    preset: str
    medium: str
    rect: tuple
    seed: int = 101
    layer: int = 0
    depth: float = 16.
    enabled: bool = True
    deposits: tuple = ()
    anchor: object = None
    credit: int = 0
    sequence: int = 0
    draining: bool = False
    wind_snapshot: tuple = (0.,0.)
    rng: object = field(init=False,repr=False)
    def __setattr__(self,name,value):
        if name=='wind_snapshot':
            value=tuple(value)
            if name in self.__dict__ and self.__dict__[name]!=value:raise ValueError('Environmental wind changes require a new epoch')
        object.__setattr__(self,name,value)
    def __deepcopy__(self,memo):
        result=type(self).__new__(type(self));memo[id(self)]=result;result.__dict__=self.__dict__.copy()
        if isinstance(self.rng,RandomStream):result.rng=deepcopy(self.rng,memo)
        else:result.rng=random.Random(0);result.rng.setstate(self.rng.getstate())
        return result
    def __post_init__(self):
        if (not isinstance(self.key,str) or not self.key or type(self.generation) is not int or self.generation<0 or
            self.preset not in PRESETS or len(self.rect)!=4 or not finite(self.rect) or
            self.rect[0]>=self.rect[2] or self.rect[1]>=self.rect[3] or type(self.seed) is not int or
            not finite((self.depth,))):raise ValueError('Invalid FX emitter')
        self.rng=RandomStream(self.seed)
        if (len(self.wind_snapshot)!=2 or not finite(self.wind_snapshot) or hypot(*self.wind_snapshot)>200.+1e-10
                or self.preset not in WIND_PRESETS and self.wind_snapshot!=(0.,0.)):
            raise ValueError('Invalid immutable environmental wind')
        self.wind_snapshot=tuple(self.wind_snapshot)

@dataclass
class Particle:
    id: tuple
    owner: tuple
    preset: str
    medium: str
    p: tuple
    v: tuple
    size: tuple
    born: float
    life: float
    layer: int
    depth: float
    age: float = 0.
    ref: object = None
    deposited: object = None
    deposit_alpha: float = 0.
    vbase: tuple = None
    def __deepcopy__(self,memo):
        result=type(self).__new__(type(self));memo[id(self)]=result;result.__dict__=self.__dict__.copy();return result
    def alpha(self):
        if self.deposited is not None:return self.deposit_alpha*max(0.,1-(self.age-self.deposited)/.5)
        u=self.age/self.life;return PRESETS[self.preset][8]*smooth(u/.2)*smooth((1-u)/.2)

@dataclass
class Bundle:
    id: tuple
    owner: tuple
    kind: str
    water: object
    point: tuple
    born: float
    age: float = 0.
    def __deepcopy__(self,memo):
        result=type(self).__new__(type(self));memo[id(self)]=result;result.__dict__=self.__dict__.copy();return result
    @property
    def params(self):return {'exit':(4,60,.45,1),'reentry':(6,80,.6,2)}.get(self.kind,(2,40,.4,.5))

class Effects:
    def __init__(self,epoch,world,waters):
        self.epoch=epoch;self.world=str(world);self.waters={canonical(w[0]):w for w in waters}
        self.water_revisions={key:hashlib.sha256(canonical(w).encode()).hexdigest() for key,w in self.waters.items()}
        self.media={};self.emitters={};self.wind_profile={};self.sources={};self.generations={};self.particles=[];self.bundles=[]
        self.queue=[];self.proofs={};self.tick=0;self.delivery_epoch=0;self.counts={};self.reasons={};self.flights={};self.closed=False
    def __deepcopy__(self,memo):
        result=type(self).__new__(type(self));memo[id(self)]=result
        result.__dict__={k:(v.copy() if k=='media' else deepcopy(v,memo)) for k,v in self.__dict__.items()}
        return result
    def __eq__(self,other):
        return isinstance(other,Effects) and self.state()==other.state()
    def state(self):
        def freeze(value):
            if isinstance(value,(random.Random,RandomStream)):return value.getstate()
            if isinstance(value,Medium):return (value.key,value.revision)
            if isinstance(value,dict):return tuple(sorted(((canonical(k),freeze(v)) for k,v in value.items())))
            if isinstance(value,(tuple,list)):return tuple(map(freeze,value))
            if hasattr(value,'__dict__'):return freeze(value.__dict__)
            return value
        return freeze(self.__dict__)
    def count(self,key):self.counts[key]=self.counts.get(key,0)+1
    def skip(self,key):self.reasons[key]=self.reasons.get(key,0)+1
    def add_medium(self,medium):
        if self.tick or medium.key in self.media:raise ValueError('FX medium is immutable')
        if medium.water is not None:
            water=self.waters.get(canonical(medium.water))
            if water is None:raise ValueError('Unknown FX water')
            if type(medium) is Medium and type(water) in (tuple,list) and len(water)>=4 and finite(water[1:4]):
                # A water is rectangular; each occupied row's endpoints prove every occupied cell.
                width,height=medium.size
                for row in range(height):
                    start,end=row*width,(row+1)*width
                    first=medium.mask.find(b'\x01',start,end)
                    if first<0:continue
                    last=medium.mask.rfind(b'\x01',start,end)
                    for i in (first,last):
                        x=medium.origin[0]+i%width;y=medium.origin[1]+i//width
                        if not water[1]<=x<=water[2] or y<water[3]:raise ValueError('FX medium outside water')
            else:
                for i,v in enumerate(medium.mask):
                    if v:
                        x=medium.origin[0]+i%medium.size[0];y=medium.origin[1]+i//medium.size[0]
                        if not water[1]<=x<=water[2] or y<water[3]:raise ValueError('FX medium outside water')
        if sum(len(m.mask) for m in self.media.values())+len(medium.mask)>4*1024*1024:raise ValueError('FX medium budget')
        self.media[medium.key]=medium
    def register_source(self,key,generation,kind,*,gape=False):
        if not isinstance(key,str) or not key or type(generation) is not int or generation<0 or kind not in ('fish','contact'):raise ValueError('Invalid FX source')
        identifier=key,generation
        if identifier in self.sources:return 'OK'
        if generation<=self.generations.get(('source',key),-1):raise ValueError('Retired FX source generation')
        if sum(s['kind']==kind for s in self.sources.values())>=LIMITS[kind]:return 'REJECTED_CAPACITY'
        self.sources[identifier]={'kind':kind,'last':0,'gape':gape,'gate':-1.,'draining':False}
        self.generations['source',key]=generation;return 'OK'
    def register_emitter(self,emitter,providers=()):
        identifier=emitter.key,emitter.generation
        if identifier in self.emitters:return 'OK'
        if emitter.generation<=self.generations.get(('emitter',emitter.key),-1):raise ValueError('Retired FX emitter generation')
        if emitter.medium not in self.media:raise ValueError('Unknown FX medium')
        medium=self.media[emitter.medium]
        wet='water' in emitter.preset or emitter.preset=='turbidity_v2'
        if wet!=(medium.water is not None):raise ValueError('FX preset/medium mismatch')
        if emitter.anchor is not None:
            source=next((s for s in providers if s.instance_id==emitter.anchor),None)
            if source is None or not hasattr(source,'left') or not hasattr(source,'height'):raise ValueError('Unsupported FX anchor transform')
        for key in emitter.deposits:
            if key in self.waters:continue
            source=next((s for s in providers if canonical(s.instance_id)==key),None)
            if source is None or source.physics_layer!=emitter.layer or not {'bounds','overlaps','sweep','sample'}<=source.capabilities:raise ValueError('Unsupported FX deposit')
        if emitter.preset in WIND_PRESETS and emitter.wind_snapshot!=(0.,0.):
            if 0 in medium.mask:raise ValueError('Unsupported continuous wind medium mask')
            if base_preset(emitter.preset)=='pollen_v2':raise ValueError('Unsupported continuous pollen deposit provider')
        if emitter.preset in WIND_PRESETS:
            if emitter.key in self.wind_profile and self.wind_profile[emitter.key]!=emitter.wind_snapshot:
                raise ValueError('Environmental wind profile changes require a new epoch')
            if emitter.key not in self.wind_profile and len(self.wind_profile)>=8:return 'REJECTED_CAPACITY'
        if len(self.emitters)>=8:return 'REJECTED_CAPACITY'
        if emitter.preset in WIND_PRESETS:self.wind_profile[emitter.key]=emitter.wind_snapshot
        self.emitters[identifier]=deepcopy(emitter);self.generations['emitter',emitter.key]=emitter.generation
        return 'OK'
    def set_enabled(self,key,generation,enabled):self.emitters[key,generation].enabled=bool(enabled)
    def delete(self,key,generation,*,emitter=False):
        table=self.emitters if emitter else self.sources;entry=table.get((key,generation))
        if entry is None:return
        if emitter:entry.enabled=False;entry.draining=True
        else:entry['draining']=True
        self.queue=[q for q in self.queue if (q['source_id'],q['source_generation'])!=(key,generation)] if not emitter else self.queue
    def request(self,request):
        if self.closed:raise ValueError('FX closed')
        q=deepcopy(request)
        if q.get('delivery_epoch')!=self.delivery_epoch or q.get('run_epoch')!=self.epoch or q.get('world_id')!=self.world:return False
        source=self.sources.get((q.get('source_id'),q.get('source_generation')))
        if source is None or source['draining']:return False
        if len(self.queue)>=64:raise ValueError('FX queue overflow')
        self.queue.append(q);return True
    emit_surface_fx = request

    def make_requests(self,key,generation,records,tick):
        """One source batch per fixed tick. Producers supply authoritative contact records."""
        source=self.sources[key,generation];records=deepcopy(records)
        def key_of(q):return (q['toi'],q['kind'],canonical(q['water_id']),q['cycle_id'],*q['point'],q.get('emitter_key',''),q.get('emitter_generation',0))
        unique={}
        for q in records:
            k=key_of(q)
            if k in unique and canonical(unique[k])!=canonical(q):raise ValueError('FX tied record conflict')
            unique[k]=q
        for sequence,q in enumerate(sorted(unique.values(),key=key_of),source['last']+1):
            q.update(schema=2,run_epoch=self.epoch,world_id=self.world,source_id=key,source_generation=generation,event_seq=sequence,tick=tick,delivery_epoch=self.delivery_epoch)
            self.proofs[key,generation,sequence]=canonical(q)
            self.request(q)
    def _validated(self,q,sources):
        needed=('schema','preset_revision','event_seq','cycle_id','kind','water_id','physics_layer','tick','toi','point','N','v_relative','pose_stamp','geometry_id','topology_id')
        if any(k not in q for k in needed) or q['schema']!=2 or q['kind'] not in KINDS:raise ValueError('FX schema')
        if type(q['event_seq']) is not int or q['event_seq']<1 or type(q['tick']) is not int:raise ValueError('FX sequence')
        if q['tick']!=self.tick or not finite((q['toi'],*q['point'],*q['N'],*q['v_relative'])) or not 0<=q['toi']<=DT:raise ValueError('FX tick/finite contact')
        if len(q['point'])!=2 or len(q['N'])!=2 or len(q['v_relative'])!=2 or abs(hypot(*q['N'])-1)>1e-6:raise ValueError('FX normal')
        if not all(isinstance(q[k],str) and q[k] for k in ('cycle_id','geometry_id','topology_id','pose_stamp','preset_revision')):raise ValueError('FX evidence')
        water=self.waters.get(canonical(q['water_id']))
        if water is None or q['physics_layer']!=0 or not water[1]<=q['point'][0]<=water[2]:raise ValueError('FX water/layer')
        if q['kind']!='disturbance' and (abs(q['point'][1]-water[3])>1e-6 or q['toi']==0):raise ValueError('FX actual crossing')
        speed=sum(a*b for a,b in zip(q['N'],q['v_relative']))
        if q['kind']=='exit' and speed<=0 or q['kind']=='reentry' and speed>=0:raise ValueError('FX direction')
        owner=q['source_id'],q['source_generation'];source=self.sources[owner]
        if self.proofs.get((*owner,q['event_seq']))!=canonical(q):raise ValueError('FX missing authoritative game_contact record')
        if (q['kind'] in ('exit','reentry','gape'))!=(source['kind']=='fish'):raise ValueError('FX source kind')
        return owner,source,water
    def _consume(self,q,providers):
        owner,source,water=self._validated(q,providers)
        identifier=(self.epoch,self.world,*owner,q['event_seq']);born=(self.tick-1)*DT+q['toi']
        if q['kind']=='disturbance':
            target=q.get('emitter_key'),q.get('emitter_generation');emitter=self.emitters.get(target)
            if emitter is None:
                if target[1] is not None and target[1]<=self.generations.get(('emitter',target[0]),-1):self.skip('closed_target');return
                raise ValueError('Unknown FX disturbance target')
            if emitter.preset!='turbidity_v2' or self.media[emitter.medium].water!=q['water_id'] or q['preset_revision']!=emitter.preset:raise ValueError('FX target settings')
            if not emitter.enabled or emitter.draining:self.skip('disabled_target');return
            if not self.media[emitter.medium].contains(q['point']):raise ValueError('Disturbance outside medium')
            for _ in range(4):self._spawn(emitter,born,providers,center=q['point'])
            return
        if q['preset_revision']!='surface_v2':raise ValueError('FX surface preset')
        if q['kind']=='gape':
            if not source['gape']:self.skip('gape_disabled');return
            if born-source['gate']<.4-1e-12:self.skip('gape_gate');return
            source['gate']=born
        owned=[b for b in self.bundles if b.owner==owner];cap=2 if source['kind']=='fish' else 1
        if len(owned)>=cap:
            if q['kind']=='gape':self.skip('gape_capacity');return
            self.bundles.remove(min(owned,key=lambda b:(b.born,b.id)));self.skip('bundle_replaced')
        self.bundles.append(Bundle(identifier,owner,q['kind'],q['water_id'],tuple(q['point']),born))
        self.count('ripple');self.count('splash') if q['kind'] in ('exit','reentry') else None
    def _spawn(self,e,born,providers,center=None):
        samples=e.rng.samples(5) if isinstance(e.rng,RandomStream) else [e.rng.random() for _ in range(5)]
        e.sequence+=1;preset=PRESETS[e.preset]
        lerp=lambda bounds,u:bounds[0]+(bounds[1]-bounds[0])*u
        width=lerp(preset[0],samples[0]);height=lerp(preset[1],samples[1]) if base_preset(e.preset)=='mist_v2' else width
        rect=e.rect if center is None else (center[0]-2,center[1]-2,center[0]+2,center[1]+2)
        p=(rect[0]+samples[3]*(rect[2]-rect[0]),rect[1]+samples[4]*(rect[3]-rect[1]))
        if center is None and e.anchor is not None:
            source=providers.get(e.anchor)
            if source is None:self.skip('anchor_deleted');return
            x=source.left+p[0];p=(x,p[1]+source.height(x))
        if not self.media[e.medium].contains(p):self.skip('outside_medium');return
        if sum(pool_kind(p.preset)==pool_kind(e.preset) for p in self.particles)>=preset[6]:self.skip('particle_capacity');return
        if base_preset(e.preset)=='pollen_v2':
            shape=Shape(4*pi*(width/2)**3/3,90,False)
            solid_overlap=any(s.overlaps(shape,p,filter=e.layer) for k,s in providers.items() if canonical(k) in e.deposits)
            water_overlap=e.layer==0 and any(key in e.deposits and w[1]<=p[0]<=w[2] and p[1]+width/2>=w[3] for key,w in self.waters.items())
            if solid_overlap or water_overlap:self.skip('initial_overlap');return
        identifier=(self.epoch,self.world,e.key,e.generation,e.sequence)
        self.particles.append(Particle(identifier,(e.key,e.generation),e.preset,e.medium,p,(lerp(preset[2],samples[2]),preset[3]),(width,height),born,preset[4],e.layer,e.depth))
        if e.preset in WIND_PRESETS:self.particles[-1].vbase=self.particles[-1].v
        self.count(e.preset)
    def _advance(self,delta,providers,t0=0.,t1=1.):
        if delta<=0:return
        live=[]
        for p in self.particles:
            p.age+=delta
            if p.age>=p.life or p.deposited is not None and p.age-p.deposited>=.5:continue
            if p.ref is not None:
                if isinstance(p.ref,tuple):p.p=self._deposit_position(p,providers,t1)
                else:
                    source=providers.get(p.ref.instance_id)
                    if source is None:self.skip('deposit_deleted');continue
                    if p.ref.geometry_id!=source.geometry_id or p.ref.topology_id!=source.topology_id:self.skip('deposit_mapping_missing');continue
                    c=source.sample(p.ref,t1);p.p=(c.point[0]+p.size[0]/2*c.normal[0],c.point[1]+p.size[0]/2*c.normal[1])
            else:
                end=tuple(p.p[i]+p.v[i]*delta for i in range(2));contacts=[]
                emitter=self.emitters[p.owner]
                if p.preset in WIND_PRESETS and emitter.wind_snapshot!=(0.,0.):
                    from fx_wind import trajectory,rectangle_exit
                    if rectangle_exit(p.p,p.v,p.vbase,emitter.wind_snapshot,delta,self.media[p.medium]) is not None:
                        self.skip('medium_exit');continue
                    end,p.v=trajectory(p.p,p.v,p.vbase,emitter.wind_snapshot,delta)
                if base_preset(p.preset)=='pollen_v2':
                    e=self.emitters[p.owner];r=p.size[0]/2;shape=Shape(4*pi*r**3/3,90,False)
                    for k,s in providers.items():
                        if canonical(k) in e.deposits:
                            for hit in s.sweep(shape,(p.p,end),t0=t0,t1=t1,filter=p.layer):
                                if hit.normal[1]<0:contacts.append((hit.toi,canonical(k),hit))
                    for key,w in self.waters.items():
                        if key in e.deposits and p.p[1]+r<w[3]<=end[1]+r:
                            u=(w[3]-r-p.p[1])/(end[1]-p.p[1]);x=p.p[0]+(end[0]-p.p[0])*u
                            if w[1]<=x<=w[2]:contacts.append((u,key,('water',key,self.water_revisions[key],x)))
                if contacts:
                    u,_,hit=min(contacts,key=lambda c:c[:2]);p.deposited=p.age-delta+delta*u;p.deposit_alpha=PRESETS[p.preset][8]*smooth(p.deposited/p.life/.2)*smooth((1-p.deposited/p.life)/.2)
                    p.ref=hit if isinstance(hit,tuple) else hit.ref
                    p.p=self._deposit_position(p,providers,t1)
                    p.v=(0.,0.)
                else:p.p=end
            if not self.media[p.medium].contains(p.p):self.skip('medium_exit');continue
            live.append(p)
        self.particles=live
        for b in self.bundles:b.age+=delta
        self.bundles=[b for b in self.bundles if b.age<b.params[2]]
    def step(self,tick,providers):
        self.tick=tick;timeline=[];seen={}
        for q in self.queue:
            owner=q['source_id'],q['source_generation'];source=self.sources.get(owner)
            if source is None or source['draining']:continue
            seq=q.get('event_seq');identifier=owner+(seq,);payload=canonical(q)
            if identifier in seen and seen[identifier]!=payload:raise ValueError('FX payload conflict')
            if identifier in seen:continue
            seen[identifier]=payload
            if type(seq) is not int:raise ValueError('FX sequence type')
            if seq<=source['last']:continue
            timeline.append((q['toi'],0,q['source_id'],q['source_generation'],seq,q))
        for e in self.emitters.values():
            if e.enabled and not e.draining:
                rate=PRESETS[e.preset][5];before=e.credit;n=(before+rate)//120;e.credit=(before+rate)%120
                for i in range(n):timeline.append(((120-before+120*i)/(120*rate),1,e.key,e.generation,e.sequence+i,e))
        cursor=0.
        for toi,kind,_,__,___,entry in sorted(timeline,key=lambda row:row[:5]):
            if not isfinite(toi) or not 0<=toi<=DT:raise ValueError('FX timeline')
            self._advance(toi-cursor,providers,cursor/DT,toi/DT);cursor=toi
            if kind:self._spawn(entry,(tick-1)*DT+toi,providers)
            else:
                source=self.sources[entry['source_id'],entry['source_generation']]
                if entry['event_seq']!=source['last']+1:raise ValueError('FX sequence gap')
                self._consume(entry,providers);source['last']=entry['event_seq']
        self._advance(DT-cursor,providers,cursor/DT,1.);self.queue=[];self.proofs={}
        for key,e in list(self.emitters.items()):
            if e.draining and not any(p.owner==key for p in self.particles):del self.emitters[key]
        for key,s in list(self.sources.items()):
            if s['draining'] and not any(b.owner==key for b in self.bundles):del self.sources[key];self.flights.pop(key,None)
    def _deposit_position(self,p,providers,t=1.):
        ref=p.ref;r=p.size[0]/2
        if isinstance(ref,tuple):
            if len(ref)!=4 or ref[0]!='water' or ref[1] not in self.waters or ref[2]!=self.water_revisions[ref[1]] or not finite((ref[3],)):
                raise ValueError('FX stale water deposit')
            water=self.waters[ref[1]]
            if p.layer!=0 or not water[1]<=ref[3]<=water[2]:raise ValueError('FX water deposit range/layer')
            return ref[3],water[3]-r
        source=providers[ref.instance_id]
        if source.physics_layer!=p.layer:raise ValueError('FX deposit layer')
        c=source.sample(ref,t)
        return c.point[0]+r*c.normal[0],c.point[1]+r*c.normal[1]

    def validate(self,providers,tick):
        if self.tick!=tick or self.queue or self.proofs or self.closed:raise ValueError('FX snapshot commit boundary')
        if len(self.emitters)>8 or any(sum(s['kind']==kind for s in self.sources.values())>cap for kind,cap in (('fish',4),('contact',4))):raise ValueError('FX snapshot reservations')
        for key,e in self.emitters.items():
            if key!=(e.key,e.generation) or e.preset not in PRESETS or e.medium not in self.media or type(e.credit) is not int or not 0<=e.credit<120 or type(e.sequence) is not int or e.sequence<0:raise ValueError('FX snapshot emitter')
            if len(e.wind_snapshot)!=2 or not finite(e.wind_snapshot) or hypot(*e.wind_snapshot)>200.+1e-10:raise ValueError('FX snapshot environmental wind')
            if e.preset in WIND_PRESETS and e.wind_snapshot!=self.wind_profile.get(e.key):raise ValueError('FX snapshot wind profile mismatch')
        ids=set()
        for p in self.particles:
            if p.preset in WIND_PRESETS and (p.vbase is None or len(p.vbase)!=2 or not finite(p.vbase) or hypot(*p.vbase)>8):raise ValueError('FX snapshot base velocity')
            if p.id in ids or p.owner not in self.emitters or p.preset not in PRESETS or p.medium not in self.media or not finite((*p.p,*p.v,*p.size,p.age,p.life,p.born)) or min(p.size)<=0 or not 0<=p.age<p.life:raise ValueError('FX snapshot particle')
            ids.add(p.id)
            emitter=self.emitters[p.owner]
            if p.preset!=emitter.preset or p.medium!=emitter.medium or p.layer!=emitter.layer or not finite((p.deposit_alpha,)) or not 0<=p.deposit_alpha<=PRESETS[p.preset][8]:raise ValueError('FX snapshot particle owner/alpha')
            if p.deposited is None:
                if p.ref is not None or p.deposit_alpha!=0.:raise ValueError('FX snapshot airborne deposit')
            else:
                if base_preset(p.preset)!='pollen_v2' or not finite((p.deposited,)) or not 0<=p.deposited<=p.age or p.age-p.deposited>=.5 or p.ref is None or p.v!=(0.,0.):raise ValueError('FX snapshot deposit state')
                key=p.ref[1] if isinstance(p.ref,tuple) and len(p.ref)>1 else canonical(p.ref.instance_id)
                if key not in emitter.deposits:raise ValueError('FX snapshot deposit parent')
                if hypot(*(a-b for a,b in zip(p.p,self._deposit_position(p,providers))))>1e-6:raise ValueError('FX snapshot deposit position')
        for preset in PRESETS:
            if sum(pool_kind(p.preset)==pool_kind(preset) for p in self.particles)>PRESETS[preset][6]:raise ValueError('FX snapshot pool')
        for owner,s in self.sources.items():
            if s['kind'] not in ('fish','contact') or type(s['last']) is not int or s['last']<0 or not finite((s['gate'],)):raise ValueError('FX snapshot consumer')
            if sum(b.owner==owner for b in self.bundles)>(2 if s['kind']=='fish' else 1):raise ValueError('FX snapshot bundle capacity')
        for b in self.bundles:
            if b.owner not in self.sources or canonical(b.water) not in self.waters or b.kind not in KINDS or not finite((*b.point,b.age,b.born)) or not 0<=b.age<b.params[2]:raise ValueError('FX snapshot bundle')

    def migrate(self,old_sources,new_sources):
        """Pollen queries participate in the optional provider transaction."""
        from math import pi
        live=[]
        for e in self.emitters.values():
            for key in e.deposits:
                for source in new_sources.values():
                    if canonical(source.instance_id)==key and (source.physics_layer!=e.layer or not {'bounds','overlaps','sweep','sample'}<=source.capabilities):raise ValueError('Unsupported candidate deposit')
        for p in self.particles:
            ref=p.ref
            if ref is not None and not isinstance(ref,tuple):
                old=old_sources.get(ref.instance_id);new=new_sources.get(ref.instance_id)
                if new is None:self.skip('deposit_deleted');continue
                if (old.provider_kind,old.geometry_id,old.topology_id)!=(new.provider_kind,new.geometry_id,new.topology_id):
                    normal=old.sample(ref).normal;r=p.size[0]/2
                    contact=new.project(Shape(4*pi*r**3/3),p.p,max_distance=1.,filter=p.layer)
                    if contact is None or contact.ref.part_id!=ref.part_id or sum(a*b for a,b in zip(normal,contact.normal))<.8660254:self.skip('deposit_mapping_missing');continue
                    center=tuple(contact.point[i]+r*contact.normal[i] for i in range(2))
                    if hypot(*(center[i]-p.p[i] for i in range(2)))>1:self.skip('deposit_mapping_missing');continue
                    p.ref=contact.ref;p.p=center
            live.append(p)
        self.particles=live
    def close(self):
        self.particles.clear();self.bundles.clear();self.media.clear();self.queue.clear();self.proofs.clear();self.sources.clear();self.emitters.clear();self.flights.clear();self.generations.clear();self.closed=True

    def fish_contacts(self,key,generation,previous,current,*,action,cycle,tick,teleport=False):
        """Swept projected skin vertices, never gameplay hurt capsules or clip markers."""
        owner=key,generation
        if owner not in self.sources:
            if self.register_source(key,generation,'fish')!='OK':raise ValueError('Required fish FX capacity')
        state=self.flights.setdefault(owner,{'armed':{},'flight':False,'above':False,'sequence':0})
        if teleport or previous is None or previous['geometry']!=current['geometry'] or previous.get('continuity')!=current.get('continuity') or len(previous['vertices'])!=len(current['vertices']):
            state['flight']=state['above']=False;state['armed']={};state['cleared']={};return
        vertices0,vertices1=previous['vertices'],current['vertices'];records=[];candidates=[];bounds={};air_windows={}
        # Idle/peek cannot start a flight episode; exact vertex bounds still maintain arming.
        narrow=state['flight'] or action in ('breach_launch','airborne_arc','surface_fall')
        from vfx_native import VertexRows
        for wk,w in sorted(self.waters.items()):
            y=w[3]
            if isinstance(vertices0,VertexRows) and isinstance(vertices1,VertexRows):
                from vfx_native import crossings
                values=crossings(vertices0,vertices1,w,current.get('indices',b'') if narrow else b'')
            else:
                from vfx_contact import crossings
                values=crossings(vertices0,vertices1,w,current.get('indices',()) if narrow else ())
            low0,high0,low1,high1=values[:4];bounds[wk]=(high0,high1)
            air_windows[wk]=values[12:14]
            if low0>=y+.25:state['armed'][wk]=True
            down_offset=8 if state['flight'] and state.get('cleared',{}).get(wk) or high0<y else 14
            for offset,kind in ((4,'exit'),(down_offset,'reentry')):
                if isfinite(values[offset]):candidates.append((values[offset],wk,values[offset+1],values[offset+2],values[offset+3],kind))
        flight_water=state.get('flight_water')
        if state['flight']:
            cleared=state.setdefault('cleared',{})
            cleared.update((wk,True) for wk,heights in bounds.items() if heights[0]<self.waters[wk][3])
            state['above']=bool(cleared)
        for u,wk,x,vx,vy,kind in sorted(candidates):
            if kind=='exit':
                if state['flight'] or not state['armed'].get(wk) or action not in ('breach_launch','airborne_arc','surface_fall'):continue
                state['armed']={};state['flight']=True;state['above']=False;state['flight_water']=wk;state['sequence']+=1
                state['cleared']={water:True for water,heights in bounds.items() if heights[0]<self.waters[water][3]}
            else:
                air_lo,air_hi=air_windows[wk]
                became_airborne=air_lo<air_hi and air_lo<u
                if not state['flight'] or not (state.get('cleared',{}).get(wk) or became_airborne):continue
                state['flight']=state['above']=False;state['cleared']={}
            records.append((u,wk,x,vx,vy,kind))
        flight_water=state.get('flight_water')
        if state['flight']:
            state['cleared'].update((wk,True) for wk,heights in bounds.items() if heights[1]<self.waters[wk][3] or air_windows[wk][0]<air_windows[wk][1])
            state['above']=bool(state['cleared'])
        if action=='surface_gape' and self.sources[owner]['gape']:
            a=previous.get('mouth');b=current.get('mouth')
            if a and b and a[1]!=b[1]:
                for wk,w in sorted(self.waters.items()):
                    u=(w[3]-a[1])/(b[1]-a[1]);x=a[0]+(b[0]-a[0])*u
                    if 0<u<=1 and w[1]<=x<=w[2]:records.append((u,wk,x,(b[0]-a[0])/DT,(b[1]-a[1])/DT,'gape'))
        output=[]
        for u,wk,x,vx,vy,kind in sorted(records):
            output.append(dict(preset_revision='surface_v2',cycle_id=str(cycle),kind=kind,water_id=self.waters[wk][0],physics_layer=0,toi=u*DT,point=(x,self.waters[wk][3]),N=(0.,-1.),v_relative=(vx,vy),pose_stamp=canonical((tick,current['pose'])),geometry_id=current['geometry'],topology_id=current['geometry']))
        self.make_requests(key,generation,output,tick)

_FX_DEEPCOPY_DEFAULT=Effects.__deepcopy__
_FX_TRANSACTION_FIELDS=frozenset(('epoch','world','waters','water_revisions','media','emitters','wind_profile','sources',
    'generations','particles','bundles','queue','proofs','tick','delivery_epoch','counts','reasons','flights','closed'))
_FX_FLAT_FIELDS=frozenset(('waters','water_revisions','wind_profile','generations','proofs','counts','reasons'))

def _transaction_atomic(value,depth=0):
    kind=type(value)
    if kind in (type(None),bool,int,float,str,bytes):return True
    return kind is tuple and depth<8 and all(_transaction_atomic(item,depth+1) for item in value)

def _transaction_remember(value,result,memo):
    memo[id(value)]=result
    memo.setdefault(id(memo),[]).append(value)  # Match deepcopy's lifetime guarantee for memo keys.
    return result

def _transaction_dict(value,memo):
    if id(value) in memo:return memo[id(value)]
    if type(value) is dict and all(_transaction_atomic(k) and _transaction_atomic(v) for k,v in value.items()):
        # Insert into a fresh dict like deepcopy, retaining its memory-ledger growth pattern.
        return _transaction_remember(value,{k:v for k,v in value.items()},memo)
    return deepcopy(value,memo)

def _transaction_queue(value,memo):
    if id(value) in memo:return memo[id(value)]
    if type(value) is not list:return deepcopy(value,memo)
    result=_transaction_remember(value,[],memo)
    for item in value:result.append(_transaction_dict(item,memo) if type(item) is dict else deepcopy(item,memo))
    return result

def _transaction_copy(effects,memo):
    """Reuse only verified builtin immutable leaves inside the physics-owned fork."""
    if id(effects) in memo:return memo[id(effects)]
    if (type(effects) is not Effects or set(effects.__dict__)!=_FX_TRANSACTION_FIELDS or
            getattr(effects.__deepcopy__,'__func__',None) is not _FX_DEEPCOPY_DEFAULT):
        return deepcopy(effects,memo)
    result=_transaction_remember(effects,Effects.__new__(Effects),memo)
    fields={}
    for name,value in effects.__dict__.items():
        if name=='media':fields[name]=value.copy()  # Preserve the public copier's existing Medium ownership.
        elif name in _FX_FLAT_FIELDS:fields[name]=_transaction_dict(value,memo)
        elif name=='queue':fields[name]=_transaction_queue(value,memo)
        else:fields[name]=deepcopy(value,memo)
    result.__dict__=fields
    return result
