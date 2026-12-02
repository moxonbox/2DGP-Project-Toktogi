"""Bounded EffectList v1.5 presentation state. No physics, draw calls, or global RNG."""
from collections import Counter, deque
from dataclasses import dataclass, asdict, replace
from math import cos, sin, pi, isfinite
from pathlib import Path
import hashlib
import json

DT = 1 / 120
EFFECTS = tuple(f'V{i:02d}' for i in range(1, 15))
KINDS = frozenset(('attack_begin','attack_end','attack_hit','hurt','break','collect','consume',
    'launch','landing','beacon','checkpoint','clear','level_up','npc_windup_begin','npc_windup_end',
    'spore_release','seed_release'))
CAPS = dict(zip(('V02','V05','V06','V07','V08','V09','V10','V11','V13','V14'),
                (8,4,4,4,4,4,4,4,8,8)))
CHILDREN = dict(zip(CAPS, (4,4,4,3,4,2,1,4,1,1)))
LIFE = dict(zip(CAPS, (.10,.25,.18,.12,.15,.12,.50,.25,3.,3.)))
PRIORITY = {key: 1 if int(key[1:]) <= 6 else 2 if int(key[1:]) <= 10 else 3 for key in EFFECTS}
NEUTRAL=(188,197,200)
COLOURS={'V01':(236,250,220),'V02':(255,226,148),'V04':(255,204,104),
         'V05':(196,126,94),'V06':(182,173,118),'V07':(180,231,169),
         'V08':(117,133,110),'V09':(118,141,83),'V14':(182,173,118)}
LOGICAL_PEAK = 512 * 1024
PRIVATE_LIMIT = 2 * 1024 * 1024


class FxContractError(RuntimeError):
    def __init__(self,message):
        super().__init__(message if message.startswith('FX_CONTRACT_ERROR:') else 'FX_CONTRACT_ERROR: '+message)


def canonical(value):
    try:
        return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',',':'), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise FxContractError('FX_CONTRACT_ERROR: noncanonical data') from error


def event_copy(value):
    """Bound before serialization/copying so a rejected payload cannot allocate an oversized candidate."""
    count=0
    def visit(item,depth=0):
        nonlocal count
        count+=1
        if count>256 or depth>8:raise FxContractError('event structure cap')
        if isinstance(item,str):
            if len(item)>1024:raise FxContractError('event string cap')
        elif item is None or type(item) is bool:pass
        elif type(item) in (int,float):
            if type(item) is int and item.bit_length()>128:raise FxContractError('event integer cap')
            if not isfinite(item):raise FxContractError('nonfinite event value')
        elif isinstance(item,(tuple,list)):
            if len(item)>64:raise FxContractError('event array cap')
            for child in item:visit(child,depth+1)
        elif isinstance(item,dict):
            if len(item)>64 or any(not isinstance(k,str) or len(k)>128 for k in item):raise FxContractError('event object cap')
            for child in item.values():visit(child,depth+1)
        else:raise FxContractError('event value type')
    visit(value);payload=canonical(value)
    if len(payload.encode())>1024:raise FxContractError('event payload exceeds 1KiB')
    return json.loads(payload)


def finite(values):
    return all(type(v) in (int,float) and isfinite(v) for v in values)


def pair(value, name='point'):
    if not isinstance(value,(tuple,list)) or len(value)!=2 or not finite(value):
        raise FxContractError('FX_CONTRACT_ERROR: invalid '+name)
    return tuple(float(v) for v in value)


def integer(value, name):
    if type(value) is not int or not 0 <= value < 2**64:
        raise FxContractError('FX_CONTRACT_ERROR: invalid '+name)
    return value


@dataclass(frozen=True, slots=True)
class VisualSource:
    key: str
    effect: str
    point: tuple
    asset: str
    revision: str
    approved: bool = False
    generation: int = 0
    period_ticks: int = 120
    bounds: tuple = (0.,-2048.,4096.,560.)
    depth: float = 17.9

    def __post_init__(self):
        if (not isinstance(self.key,str) or not self.key or self.effect not in ('V13','V14')
                or not isinstance(self.asset,str) or not isinstance(self.revision,str)
                or not self.asset or not self.revision or len(self.key)>128 or len(self.revision)>128 or type(self.approved) is not bool):
            raise ValueError('REJECTED_PROFILE: invalid visual source')
        if not self.approved:
            raise ValueError('REJECTED_PROFILE: visual source is not approved')
        if self.key=='World' or len(self.key)==4 and self.key[0]=='C' and self.key[1:].isdigit():
            raise ValueError('REJECTED_PROFILE: visual source uses an actor namespace')
        if self.effect=='V13' and self.asset not in ('A09','A10','A11','A12','B13'):
            raise ValueError('REJECTED_PROFILE: unsupported spore source')
        if self.effect=='V14' and self.asset!='B06':
            raise ValueError('REJECTED_PROFILE: unsupported seed source')
        integer(self.generation,'generation')
        if type(self.period_ticks) is not int or not 120<=self.period_ticks<2**63:
            raise ValueError('REJECTED_PROFILE: visual source period')
        point=pair(self.point)
        if not isinstance(self.bounds,(tuple,list)) or len(self.bounds)!=4:raise ValueError('REJECTED_PROFILE: source bounds')
        bounds=tuple(self.bounds)
        if (len(bounds)!=4 or not finite(bounds) or bounds[0]>=bounds[2] or bounds[1]>=bounds[3]
                or not bounds[0]<=point[0]<bounds[2] or not bounds[1]<=point[1]<bounds[3]
                or not finite((self.depth,))):
            raise ValueError('REJECTED_PROFILE: visual source bounds/depth')
        object.__setattr__(self,'point',point)
        object.__setattr__(self,'bounds',bounds)


@dataclass(frozen=True, slots=True)
class Profile:
    effects: tuple = ()
    environment: bool = False
    feet: tuple = ()
    wind: bool = False
    external_pollen: bool = False
    sources: tuple = ()
    revision: str = 'presentation_v1'

    def __post_init__(self):
        if (not isinstance(self.effects,(tuple,list)) or len(self.effects)>14
                or not isinstance(self.feet,(tuple,list)) or len(self.feet)>1
                or not isinstance(self.sources,(tuple,list)) or len(self.sources)>16):raise ValueError('REJECTED_PROFILE: field capacity')
        effects=tuple(self.effects)
        if (len(effects)!=len(set(effects)) or any(v not in EFFECTS for v in effects)
                or type(self.environment) is not bool or type(self.wind) is not bool or type(self.external_pollen) is not bool
                or not isinstance(self.revision,str) or not self.revision or len(self.revision)>128):
            raise ValueError('REJECTED_PROFILE: invalid presentation profile')
        feet=tuple(self.feet)
        if len(feet)!=len(set(feet)) or any(v not in ('C221',) for v in feet):
            raise ValueError('REJECTED_PROFILE: unsupported foot source')
        sources=tuple(s if isinstance(s,VisualSource) else VisualSource(**s) for s in self.sources)
        if len(sources)>16 or len({s.key for s in sources})!=len(sources):
            raise ValueError('REJECTED_CAPACITY: visual sources')
        for key in ('V13','V14'):
            if key in effects and not any(s.effect==key for s in sources):
                raise ValueError('REJECTED_PROFILE: missing approved source for '+key)
        if self.wind and not self.environment:
            raise ValueError('REJECTED_PROFILE: wind requires explicit environment')
        if self.external_pollen and not self.environment:
            raise ValueError('REJECTED_PROFILE: external pollen requires placement')
        object.__setattr__(self,'effects',tuple(sorted(effects)))
        object.__setattr__(self,'feet',feet)
        object.__setattr__(self,'sources',sources)

    @classmethod
    def load(cls,value):
        if value is None:return cls()
        if isinstance(value,cls):return value
        if isinstance(value,(str,Path)):
            path=Path(value)
            if path.stat().st_size>32768:raise ValueError('REJECTED_PROFILE: profile byte cap')
            value=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value,dict) or value.get('schema')!=1:
            raise ValueError('REJECTED_PROFILE: profile schema')
        allowed={'schema','effects','environment','feet','wind','external_pollen','sources','revision'}
        if set(value)-allowed:raise ValueError('REJECTED_PROFILE: unknown profile fields')
        return cls(**{k:v for k,v in value.items() if k!='schema'})

    @property
    def revision_hash(self):
        return hashlib.sha256(canonical(asdict(self)).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Effect:
    key: tuple
    effect: str
    source: str
    target: str
    point: tuple
    born: float
    life: float
    count: int
    depth: float
    colour: tuple = NEUTRAL
    normal: tuple = (0.,-1.)
    tangent: tuple = (1.,0.)
    data: str = '{}'

    @property
    def render_id(self):return 'presentation'+canonical((self.key,self.effect))

    def age(self,time):return max(0.,time-self.born)


class PresentationFX:
    """One manager per Game epoch. Display caches are external to logical state."""
    def __init__(self,profile,epoch,world):
        self.profile=Profile.load(profile)
        self.epoch=integer(epoch,'epoch')
        if not isinstance(world,str) or not world:raise ValueError('FX world requires a stable ID')
        self.world=world;self.enabled=set(self.profile.effects)
        self.scene_tick=0;self.game_tick=0;self.sources={};self.generations={};self.queue=[];self._local_queue=[];self.proofs={}
        self.states={};self.bursts=[];self.histories=[];self.counts=Counter();self.reasons=Counter()
        self.log=deque(maxlen=256);self._in_step=False;self._playing=False;self._frozen=False
        self._action_serial=0;self._landing_seq=0;self._attack=None;self._windups={};self._last_progress=None
        self._external=None;self.render_cache=None;self.closed=False;self._pending_attack_end=None
        self.register('C011',self.epoch)
        self.register('World',self.epoch)
        for source in self.profile.sources:self.register(source.key,source.generation)
        self._credits={source.key:0 for source in self.profile.sources}

    @property
    def time(self):return self.scene_tick*DT

    @property
    def reserved_bytes(self):return LOGICAL_PEAK

    def _alive(self):
        if self.closed:raise FxContractError('FX_CONTRACT_ERROR: closed presentation manager')

    def register(self,key,generation):
        self._alive();integer(generation,'source generation')
        if not isinstance(key,str) or not key or len(key)>128:raise FxContractError('FX source ID')
        if (key,generation) in self.sources:return 'REJECTED_CLOSED' if self.sources[key,generation]['closed'] else 'OK'
        if generation<=self.generations.get(key,-1):return 'REJECTED_CLOSED'
        if key not in self.generations and len(self.generations)>=32:return 'REJECTED_CAPACITY'
        if len(self.sources)>=32:return 'REJECTED_CAPACITY'
        self.generations[key]=generation
        self.sources[key,generation]={'issued':0,'consumed':0,'closed':False}
        return 'OK'

    def delete(self,key,generation):
        self._alive();source=self.sources[key,generation];source['closed']=True
        self.queue[:]=[q for q in self.queue if (q['source_id'],q['source_generation'])!=(key,generation)]
        self._local_queue[:]=[q for q in self._local_queue if (q['source_id'],q['source_generation'])!=(key,generation)]
        self.states={k:v for k,v in self.states.items() if v.source!=key and v.target!=key}

    def set_enabled(self,key,enabled):
        if key not in self.profile.effects or type(enabled) is not bool:raise ValueError('FX toggle is outside profile')
        if enabled:self.enabled.add(key)
        else:
            self.enabled.discard(key)
            if key in ('V01','V04'):self.states={k:v for k,v in self.states.items() if v.effect!=key}

    def begin(self,*,playing=True,frozen=False):
        self._alive()
        if self._in_step:raise FxContractError('FX nested tick')
        self._in_step=True;self._playing=bool(playing);self._frozen=bool(frozen)
        if playing and not frozen:self.game_tick+=1
        proofs={}
        for q in self.queue:
            if q['tick']!=self.game_tick:raise FxContractError('queued event tick mismatch')
            key=self.identifier(q);payload=canonical(q)
            if key in proofs and proofs[key]!=payload:raise FxContractError('queued payload conflict')
            proofs[key]=payload
        self.proofs=proofs
        if not frozen and self._pending_attack_end is not None:
            record=self._pending_attack_end;self._pending_attack_end=None
            self.post('attack_end',point=record['point'],action=record['action'],toi=0.,data=record['data'])

    def cancel_attack(self,reason,at,point,pose):
        if self._attack is None:return
        state=self.states.pop(('V01','C011'),None)
        record=event_copy(dict(action=self._action_serial,point=state.point if state else point,
            data={'cause':reason,'ended_at':at,'active_interval':(.078,.162),'pose_stamp':pose}))
        self._attack=None
        if self._in_step and not self._frozen:
            self.post('attack_end',point=record['point'],action=record['action'],data=record['data'])
        else:self._pending_attack_end=record

    def post(self,kind,*,source='C011',generation=None,point=(0.,0.),target='',action=0,
             toi=DT,normal=(0.,-1.),depth=0.,point_kind='visual_anchor',data=None,parent=None):
        if not self._in_step or self._frozen:raise FxContractError('FX post outside active tick')
        generation=self.epoch if generation is None else generation
        integer(generation,'source generation')
        if not isinstance(source,str) or not source or len(source)>128:raise FxContractError('source ID')
        if (source,generation) not in self.sources:
            if self.register(source,generation)!='OK':raise FxContractError('FX source capacity')
        if self.sources[source,generation]['closed']:return None
        if len(self.queue)+len(self._local_queue)>=64:raise FxContractError('FX queue exceeds 64 events')
        record=dict(schema=1,run_epoch=self.epoch,world_id=self.world,source_id=source,
            source_generation=generation,action_instance=action,event_kind=kind,event_seq=1,
            tick=self.game_tick,toi=toi,point=point,point_kind=point_kind,normal=normal,depth=depth,
            target_id=target,target_generation=self.epoch,preset_revision=self.profile.revision,
            parent_id=parent,data=event_copy(data or {}))
        record['source_pose_stamp']=record['data'].pop('pose_stamp',(self.epoch,self.game_tick,source,action))
        record['target_pose_stamp']=record['data'].pop('target_pose_stamp',
            (self.epoch,self.game_tick,target) if target else None)
        record['target_generation']=record['data'].pop('target_generation',self.epoch)
        record['material']=record['data'].get('material','visual')
        record['direction']=record['data'].get('direction',(1.,0.))
        # Local producers finish the Game tick before assigning time-ordered source sequences.
        # This keeps a later-resolved CCD witness ahead of a tick-end visual event.
        self._local_queue.append(event_copy(record))
        return None

    @staticmethod
    def identifier(q):
        return q['run_epoch'],q['world_id'],q['source_id'],q['source_generation'],q['event_seq']

    def receive(self,record):
        self._alive()
        if not isinstance(record,dict):raise FxContractError('FX event requires object')
        # Closed envelopes are discarded before interpreting obsolete/malformed payload fields.
        if (type(record.get('run_epoch')) is int and record['run_epoch']>=0 and isinstance(record.get('world_id'),str)
                and (record['run_epoch']!=self.epoch or record['world_id']!=self.world)):
            self.reasons['closed_generation']+=1;return False
        sid,gen=record.get('source_id'),record.get('source_generation')
        if isinstance(sid,str) and type(gen) is int and gen>=0:
            old=self.sources.get((sid,gen))
            if old is not None and old['closed'] or old is None and gen<=self.generations.get(sid,-1):
                self.reasons['closed_generation']+=1;return False
        q=event_copy(record)
        required={'schema','run_epoch','world_id','source_id','source_generation','action_instance',
                  'event_kind','event_seq','tick','toi','point','point_kind','normal','depth',
                  'target_id','target_generation','preset_revision','parent_id','data',
                  'source_pose_stamp','target_pose_stamp','material','direction'}
        if set(q)!=required or q['schema']!=1:raise FxContractError('FX event schema')
        for field in ('run_epoch','source_generation','action_instance','event_seq','tick','target_generation'):
            integer(q[field],field)
        if q['event_seq']==0:raise FxContractError('FX event sequence starts at one')
        if q['run_epoch']!=self.epoch or q['world_id']!=self.world:
            self.reasons['closed_generation']+=1;return False
        if not isinstance(q['source_id'],str) or not q['source_id']:raise FxContractError('source ID')
        source=self.sources.get((q['source_id'],q['source_generation']))
        if source is None:
            if q['source_generation']<=self.generations.get(q['source_id'],-1):
                self.reasons['closed_generation']+=1;return False
            raise FxContractError('FX unregistered source')
        if source['closed']:
            self.reasons['closed_source']+=1;return False
        if (not isinstance(q['event_kind'],str) or q['event_kind'] not in KINDS or q['point_kind'] not in ('visual_anchor','witness')
                or q['preset_revision']!=self.profile.revision or not isinstance(q['data'],dict)
                or not isinstance(q['material'],str) or not q['source_pose_stamp']
                or not isinstance(q['target_id'],str) or not finite((q['toi'],q['depth']))
                or not 0<=q['toi']<=DT):
            raise FxContractError('FX malformed current event')
        q['point']=pair(q['point']);q['normal']=pair(q['normal'],'normal')
        q['direction']=pair(q['direction'],'direction')
        if abs(sum(v*v for v in q['normal'])-1)>1e-6:raise FxContractError('FX normal must be unit length')
        kind=q['event_kind'];data=q['data']
        if kind in ('attack_hit','hurt','break','collect','consume','beacon','checkpoint','clear','level_up'):
            if not q['target_id'] or not q['target_pose_stamp']:raise FxContractError('FX required target/pose')
        if kind in ('attack_begin','attack_end','npc_windup_begin','npc_windup_end'):
            interval=data.get('active_interval')
            if (not q['action_instance'] or not isinstance(interval,(list,tuple)) or len(interval)!=2
                    or not finite(interval) or not 0<=interval[0]<=interval[1]
                    or not isinstance(data.get('cause'),str) or not data['cause']):
                raise FxContractError('FX required action interval/cause')
            at=data.get('started_at' if kind.endswith('begin') else 'ended_at')
            if not finite((at,)) or at<0:raise FxContractError('FX required action time')
            if kind.startswith('attack') and tuple(interval)!=(.078,.162):raise FxContractError('FX attack interval')
        if kind in ('launch','landing'):
            if not data.get('support'):raise FxContractError('FX required support')
            pair(data.get('simulation_point'),'simulation point')
        if kind=='consume':
            integer(data.get('loop'),'consumption sequence')
            if not data['loop']:raise FxContractError('FX consumption sequence starts at one')
        if kind=='level_up':
            for field in ('launch_seq','old','new'):integer(data.get(field),field)
            if not data['launch_seq'] or not 1<=data['old']<data['new']<=5:raise FxContractError('FX growth transition')
        payload=canonical(q)
        if len(payload.encode())>1024:raise FxContractError('FX payload exceeds 1KiB')
        identifier=self.identifier(q)
        if identifier in self.proofs and self.proofs[identifier]!=payload:
            raise FxContractError('FX duplicate ID with conflicting payload')
        if q['event_seq']<=source['consumed']:
            self.reasons['duplicate']+=1;return False
        expected_tick=self.game_tick if self._in_step else self.game_tick+1
        if q['tick']!=expected_tick:raise FxContractError('FX stale/future current event')
        if len(self.queue)+len(self._local_queue)>=64:raise FxContractError('FX queue exceeds 64 events')
        self.proofs[identifier]=payload
        self.queue.append(q)
        return True

    def _expire(self,time):
        self.bursts[:]=[v for v in self.bursts if time-v.born<v.life-1e-12]
        self.histories[:]=[v for v in self.histories if time-v.born<v.life-1e-12]
        self.states={k:v for k,v in self.states.items() if time-v.born<v.life-1e-12}

    def _make(self,effect,q,born,*,life=None,count=None,point=None,depth=None,data=None):
        if effect not in self.enabled:return None
        if effect in CAPS and sum(v.effect==effect for v in self.bursts)>=CAPS[effect]:
            self.reasons['capacity/'+effect]+=1;return None
        normal=pair(q['normal']);meta=dict(q['data']);meta.update(data or {})
        meta.setdefault('material',q['material']);meta.setdefault('direction',q['direction'])
        meta.setdefault('component_key',{'V02':'impact_spark','V03':'hurt_tint','V05':'shell_debris'}.get(effect,effect))
        meta.setdefault('source_pose_stamp',q['source_pose_stamp']);meta.setdefault('target_pose_stamp',q['target_pose_stamp'])
        meta.setdefault('target_generation',q['target_generation']);meta.setdefault('action_instance',q['action_instance'])
        tangent=pair(meta.get('tangent',(-normal[1],normal[0])),'tangent')
        colour=tuple(meta.get('colour',COLOURS.get(effect,NEUTRAL)))
        if effect in ('V07','V08') and meta['material']!='leaf' and 'colour' not in meta:colour=NEUTRAL
        if len(colour)!=3 or any(type(v) is not int or not 0<=v<=255 for v in colour):
            raise FxContractError('FX colour requires bytes')
        obj=Effect(self.identifier(q),effect,q['source_id'],q['target_id'],
                   pair(point or q['point']),born,LIFE.get(effect,.10) if life is None else life,
                   CHILDREN.get(effect,1) if count is None else count,
                   q['depth'] if depth is None else depth,colour,normal,tangent,canonical(meta))
        self.counts[effect]+=1
        self.log.append((effect,obj.key,'generated',obj.count))
        return obj

    def _burst(self,effect,q,born,**kwargs):
        obj=self._make(effect,q,born,**kwargs)
        if obj:self.bursts.append(obj)
        return obj

    def _state(self,effect,q,born,*,life,actor=None):
        actor=actor or q['target_id'] or q['source_id']
        key=(effect,actor)
        if key not in self.states and len(self.states)>=16:
            self.reasons['state_capacity']+=1;return
        if actor not in {a for _,a in self.states} and len({a for _,a in self.states})>=8:
            self.reasons['actor_capacity']+=1;return
        obj=self._make(effect,q,born,life=life)
        if obj:self.states[key]=obj

    def _consume(self,q,born):
        kind=q['event_kind'];data=q['data']
        for field in ('age','remaining','impact'):
            if field in data and (not finite((data[field],)) or data[field]<0):raise FxContractError('invalid '+field)
        if kind=='npc_windup_begin' and 'remaining' not in data:raise FxContractError('missing windup duration')
        if 'broken' in data and type(data['broken']) is not bool:raise FxContractError('invalid break flag')
        if kind in ('spore_release','seed_release'):
            effect='V13' if kind=='spore_release' else 'V14'
            source=next((s for s in self.profile.sources if (s.key,s.generation,s.effect)==
                         (q['source_id'],q['source_generation'],effect)),None)
            if (source is None or tuple(q['point'])!=source.point
                    or canonical(data.get('bounds'))!=canonical(source.bounds)
                    or data.get('asset')!=source.asset or data.get('revision')!=source.revision):
                raise FxContractError('unapproved visual release source/configuration')
        if kind=='attack_begin':
            age=float(data.get('age',0.))
            if not finite((age,)) or age<0:raise FxContractError('FX action age')
            self._state('V01',q,born-age,life=.162,actor=q['source_id'])
        elif kind=='attack_end':
            state=self.states.get(('V01',q['source_id']))
            if state and json.loads(state.data)['action_instance']==q['action_instance']:
                self.states.pop(('V01',q['source_id']))
        elif kind=='npc_windup_begin':
            remaining=float(data['remaining'])
            if not finite((remaining,)) or remaining<0:raise FxContractError('FX windup duration')
            self._state('V04',q,born,life=remaining,actor=q['source_id'])
        elif kind=='npc_windup_end':
            state=self.states.get(('V04',q['source_id']))
            if state and json.loads(state.data)['action_instance']==q['action_instance']:
                self.states.pop(('V04',q['source_id']))
        elif kind=='attack_hit':
            self._burst('V02',q,born)
            if q['target_id'].startswith('C'):
                self._state('V03',q,born,life=.10,actor=q['target_id'])
            if data.get('broken'):self._burst('V05',q,born)
        elif kind=='hurt':self._state('V03',q,born,life=.10,actor=q['target_id'] or 'C011')
        elif kind=='break':self._burst('V05',q,born)
        elif kind=='collect':self._burst('V06',q,born)
        elif kind=='consume':self._burst('V09',q,born)
        elif kind=='launch':self._burst('V07',q,born)
        elif kind=='landing':
            if data.get('impact',0)>370:self._burst('V08',q,born)
        elif kind in ('beacon','checkpoint','clear'):
            self._burst('V10',q,born)
        elif kind=='level_up':self._burst('V11',q,born)
        elif kind in ('spore_release','seed_release'):
            effect='V13' if kind=='spore_release' else 'V14'
            self._burst(effect,q,born)

    def candidate(self):
        """Copy bounded logical containers, sharing only immutable values and the render owner."""
        self._alive()
        candidate=object.__new__(PresentationFX)
        candidate.__dict__=self.__dict__.copy()
        candidate.sources={k:v.copy() for k,v in self.sources.items()}
        candidate.generations=self.generations.copy()
        candidate.queue=list(self.queue);candidate.proofs=dict(self.proofs)
        candidate._local_queue=list(self._local_queue)
        candidate.states=dict(self.states);candidate.bursts=list(self.bursts)
        candidate.histories=list(self.histories);candidate.counts=self.counts.copy()
        candidate.reasons=self.reasons.copy();candidate.log=deque(self.log,maxlen=256)
        candidate._credits=dict(self._credits)
        candidate._windups=dict(self._windups)
        if getattr(self,'contact_bridge',None) is not None:
            candidate.contact_bridge=self.contact_bridge.candidate()
        return candidate

    def finish(self,*,advance=True,external=None,playing=None):
        """Commit the bounded candidate only after the entire event batch succeeds."""
        candidate=self.candidate()
        if playing is not None:candidate._playing=bool(playing)
        candidate._finish(advance=advance,external=external)
        self.__dict__.update(candidate.__dict__)

    def _finish(self,*,advance=True,external=None):
        self._alive()
        if not self._in_step:raise FxContractError('FX finish outside tick')
        if self._frozen:
            if self.queue or self._local_queue:raise FxContractError('FX event while frozen')
            self._in_step=False;return
        if len(self.queue)+len(self._local_queue)>64:raise FxContractError('FX queue exceeds 64 events')
        external_sources={(q['source_id'],q['source_generation']) for q in self.queue}
        local=sorted(self._local_queue,key=lambda q:(q['toi'],q['source_id'],q['source_generation']))
        self._local_queue.clear()
        for q in local:
            source_key=(q['source_id'],q['source_generation'])
            if source_key in external_sources:raise FxContractError('FX source has two producers')
            source=self.sources[source_key]
            q['event_seq']=max(source['issued'],source['consumed'])+1
            self.receive(q)
            source['issued']=q['event_seq']
        ordered=sorted(self.queue,key=lambda q:(q['tick'],q['toi'],q['source_id'],q['source_generation'],q['event_seq']))
        # Same-anchor progression pulses choose the enabled component once.
        pulses={}
        for q in ordered:
            if q['event_kind'] in ('beacon','checkpoint','clear'):
                key=canonical(q['data'].get('pulse_anchor',q['target_id']))
                rank={'beacon':0,'checkpoint':1,'clear':2}[q['event_kind']]
                if key not in pulses or rank>pulses[key][0]:pulses[key]=(rank,self.identifier(q))
        for q in ordered:
            state=self.sources[q['source_id'],q['source_generation']]
            if q['event_seq']<=state['consumed']:
                self.reasons['duplicate']+=1;continue
            if q['event_seq']!=state['consumed']+1:raise FxContractError('FX missing event sequence')
            born=self.time+q['toi']
            self._expire(born)
            state['consumed']=q['event_seq'];self.counts['consumed']+=1
            state['issued']=max(state['issued'],state['consumed'])
            if q['event_kind'] in ('beacon','checkpoint','clear'):
                key=canonical(q['data'].get('pulse_anchor',q['target_id']))
                if pulses[key][1]!=self.identifier(q):
                    self.reasons['coalesced_pulse']+=1;continue
            self._consume(q,born)
        self.queue.clear();self._in_step=False
        if advance:self.scene_tick+=1
        self._expire(self.time)
        for source in self.profile.sources:
            registered=self.sources.get((source.key,source.generation))
            if source.effect in self.enabled and self._playing and registered and not registered['closed']:
                self._credits[source.key]+=1
        self._external=canonical(external) if external is not None else self._external
        live={(v.key[2],v.key[3]) for v in (*self.bursts,*self.histories,*self.states.values())}
        for key,state in tuple(self.sources.items()):
            if state['closed'] and key not in live:self.sources.pop(key)

    def periodic(self):
        """Called from Game before finish; never from a renderer."""
        for source in self.profile.sources:
            registered=self.sources.get((source.key,source.generation))
            if source.effect not in self.enabled or not self._playing or not registered or registered['closed']:continue
            if self._credits[source.key]+1<source.period_ticks:continue
            self._credits[source.key]=-1
            self.post('spore_release' if source.effect=='V13' else 'seed_release',
                source=source.key,generation=source.generation,point=source.point,depth=source.depth,
                data={'bounds':source.bounds,'asset':source.asset,'revision':source.revision})

    def move_state(self,effect,actor,point,*,depth=None,data=None):
        key=(effect,actor);old=self.states.get(key)
        if old:
            meta=json.loads(old.data);meta.update(data or {})
            self.states[key]=replace(old,point=pair(point),depth=old.depth if depth is None else depth,
                                     data=canonical(meta))

    def capture(self,pose,point,*,depth=.1,context=None):
        if 'V12' not in self.enabled or self.scene_tick%4:return
        if len(self.histories)>=3:
            self.reasons['history_capacity']+=1;return
        if (not isinstance(pose,(list,tuple)) or len(pose)!=3 or not isinstance(pose[0],str)
                or not isinstance(pose[1],str) or type(pose[2]) is not int):
            raise FxContractError('FX history requires an immutable authored cell')
        key=(self.epoch,self.world,'C011',self.epoch,'history',self.scene_tick)
        obj=Effect(key,'V12','C011','C011',pair(point),self.time,.15,1,depth,
                   data=canonical({'pose':tuple(pose),'context':context}))
        self.histories.append(obj);self.counts['V12']+=1

    def bind_history_context(self,context,*,origin_for=None):
        frozen=json.loads(canonical(context))
        for index,value in enumerate(self.histories):
            data=json.loads(value.data)
            if data['context'] is None:
                data['context']=dict(frozen)
                if origin_for is not None:data['context']['origin']=pair(origin_for(value))
                self.histories[index]=replace(value,data=canonical(data))

    def tint(self,actor):
        value=self.states.get(('V03',actor))
        if value is None:return None
        k=.20*max(0.,1-value.age(self.time)/.10)
        return (214,179,154),k

    def pieces(self,effect):
        age=effect.age(self.time);kind=effect.effect
        if age>=effect.life:return ()
        alpha=.65*max(0.,1-age/effect.life)
        if kind=='V02':
            fade=max(0.,1-age/effect.life)
            return tuple(((effect.point[0]+70*cos(j*pi/2)*age,
                           effect.point[1]+70*sin(j*pi/2)*age),
                          (5,5),.95*fade,'spark') for j in range(effect.count))
        if kind=='V06':
            return tuple(((effect.point[0]+6*(1-age/.18)*cos(j*pi/2),
                           effect.point[1]+6*(1-age/.18)*sin(j*pi/2)),(1,1),alpha,'dot') for j in range(4))
        if kind=='V10':return ((effect.point,(16,16),.65*sin(pi*age/.50),'ring'),)
        if kind in ('V13','V14'):
            vx,vy=(0.,.5) if kind=='V13' else (1.,2.)
            point=(effect.point[0]+vx*age,effect.point[1]+vy*age)
            bounds=json.loads(effect.data)['bounds']
            if not bounds[0]<=point[0]<bounds[2] or not bounds[1]<=point[1]<bounds[3]:return ()
            return ((point,(1,1) if kind=='V13' else (2,3),alpha,'dot'),)
        if kind=='V07' and json.loads(effect.data).get('material')=='leaf':
            return tuple(((effect.point[0]+d*effect.tangent[0],effect.point[1]+d*effect.tangent[1]-36*age),
                          (4,3),.9*max(0.,1-age/effect.life),'dot') for d in (-3,0,3))
        pieces=[]
        for j in range(effect.count):
            angle=(-135+90*j/max(effect.count-1,1))*pi/180
            point=(effect.point[0]+20*cos(angle)*age,
                   effect.point[1]+20*sin(angle)*age+60*age*age)
            side=(1+j%3) if kind=='V05' else (3+j%2) if kind=='V07' else 1
            pieces.append((point,(side,side),alpha,'chip' if kind=='V05' else 'dot'))
        return tuple(pieces)

    def snapshot(self,*,render_state=None):
        self._alive()
        if self._in_step or self.queue or self._local_queue:raise FxContractError('FX snapshot requires a committed tick')
        def encoded(v):return asdict(v)
        if render_state is None and self.render_cache is not None:render_state=self.render_cache.snapshot(self.histories)
        bridge=getattr(self,'contact_bridge',None)
        state=dict(schema=1,profile_hash=self.profile.revision_hash,epoch=self.epoch,world=self.world,
            scene_tick=self.scene_tick,game_tick=self.game_tick,enabled=sorted(self.enabled),
            sources=[(k,v.copy()) for k,v in self.sources.items()],
            generations=self.generations,
            states=[(k,encoded(v)) for k,v in self.states.items()],
            bursts=[encoded(v) for v in self.bursts],histories=[encoded(v) for v in self.histories],
            credits=self._credits.copy(),counts=dict(self.counts),reasons=dict(self.reasons),
            external=self._external,action_serial=self._action_serial,landing_seq=self._landing_seq,attack=self._attack,
            pending_attack_end=self._pending_attack_end,
            windups=self._windups,progress=self._last_progress,render_state=render_state,
            contact_bridge=bridge.snapshot() if bridge is not None else None)
        return json.loads(canonical(state))

    def restore(self,state,*,external=None):
        self._alive()
        value=json.loads(canonical(state))
        if (value['schema']!=1 or value['profile_hash']!=self.profile.revision_hash
                or value['epoch']!=self.epoch or value['world']!=self.world
                or value['external']!=(canonical(external) if external is not None else self._external)):
            raise ValueError('FX snapshot context mismatch')
        candidate=PresentationFX(self.profile,self.epoch,self.world)
        candidate.scene_tick=integer(value['scene_tick'],'scene tick')
        candidate.game_tick=integer(value['game_tick'],'game tick')
        candidate.enabled=set(value['enabled'])
        if not candidate.enabled<=set(self.profile.effects):raise ValueError('FX snapshot enabled set')
        candidate.sources={tuple(k):v for k,v in value['sources']}
        candidate.generations=value['generations']
        if not isinstance(candidate.generations,dict) or len(candidate.generations)>32:raise ValueError('FX retired source bound')
        for key,generation in candidate.generations.items():
            if not isinstance(key,str) or not key or len(key)>128:raise ValueError('FX source ID')
            integer(generation,'source generation')
        if len(candidate.sources)>32:raise ValueError('FX source snapshot capacity')
        if len(candidate.sources)!=len(value['sources']):raise ValueError('FX source snapshot duplicate')
        for (key,generation),row in candidate.sources.items():
            if not isinstance(key,str) or not key or len(key)>128 or set(row)!={'issued','consumed','closed'} or type(row['closed']) is not bool:
                raise ValueError('FX snapshot source')
            integer(generation,'source generation');integer(row['issued'],'issued');integer(row['consumed'],'consumed')
            if generation>candidate.generations.get(key,-1):raise ValueError('FX source generation context')
            if row['issued']!=row['consumed']:raise ValueError('FX uncommitted source snapshot')
        def decoded(v):
            v=dict(v);v['key']=tuple(v['key']);v['point']=pair(v['point'])
            v['normal']=pair(v['normal']);v['tangent']=pair(v['tangent']);v['colour']=tuple(v['colour'])
            if v['effect'] not in EFFECTS or not finite((v['born'],v['life'],v['depth'])) or v['life']<=0:
                raise ValueError('FX invalid snapshot effect')
            if (not isinstance(v['source'],str) or not isinstance(v['target'],str) or len(v['key'])<5
                    or v['key'][:2]!=(self.epoch,self.world) or type(v['count']) is not int or not 1<=v['count']<=4
                    or len(v['colour'])!=3 or any(type(c) is not int or not 0<=c<=255 for c in v['colour'])
                    or abs(sum(c*c for c in v['normal'])-1)>1e-6 or abs(sum(c*c for c in v['tangent'])-1)>1e-6
                    or not isinstance(v['data'],str) or len(v['data'].encode())>1024):raise ValueError('FX corrupt snapshot fields')
            canonical(json.loads(v['data']))
            return Effect(**v)
        candidate.states={tuple(k):decoded(v) for k,v in value['states']}
        candidate.bursts=[decoded(v) for v in value['bursts']]
        candidate.histories=[decoded(v) for v in value['histories']]
        if len(candidate.states)>16 or len(candidate.histories)>3:raise ValueError('FX snapshot capacity')
        if len({actor for _,actor in candidate.states})>8:raise ValueError('FX actor snapshot capacity')
        if any(k[0]!=v.effect or v.effect not in ('V01','V03','V04') for k,v in candidate.states.items()):raise ValueError('FX state snapshot kind')
        if any(v.effect!='V12' for v in candidate.histories):raise ValueError('FX history snapshot kind')
        if any(v.effect not in CAPS or v.count!=CHILDREN[v.effect] for v in candidate.bursts):raise ValueError('FX burst snapshot kind')
        for key,cap in CAPS.items():
            if sum(v.effect==key for v in candidate.bursts)>cap:raise ValueError('FX burst snapshot capacity')
        candidate._credits=value['credits'];candidate.counts=Counter(value['counts'])
        if (set(candidate._credits)!=set(self._credits) or any(type(v) is not int or not 0<=v<next(s.period_ticks for s in self.profile.sources if s.key==k)
                for k,v in candidate._credits.items())):raise ValueError('FX source credit snapshot')
        candidate.reasons=Counter(value['reasons']);candidate._external=value['external']
        candidate._action_serial=value['action_serial'];candidate._landing_seq=value['landing_seq'];candidate._attack=value['attack']
        pending=value.get('pending_attack_end')
        if pending is not None:
            pending=event_copy(pending)
            if not isinstance(pending,dict) or set(pending)!= {'action','point','data'}:
                raise FxContractError('FX pending cancellation schema')
            integer(pending['action'],'cancelled action');pending['point']=pair(pending['point'])
            data=pending['data']
            if (not isinstance(data,dict) or not isinstance(data.get('cause'),str)
                    or not finite((data.get('ended_at'),))
                    or tuple(data.get('active_interval',()))!=(.078,.162)):
                raise FxContractError('FX pending cancellation metadata')
        candidate._pending_attack_end=pending
        integer(candidate._action_serial,'action serial');integer(candidate._landing_seq,'landing sequence')
        candidate._windups=value['windups'];candidate._last_progress=value['progress']
        bridge=getattr(self,'contact_bridge',None)
        if (bridge is None)!=(value.get('contact_bridge') is None):raise ValueError('FX foot snapshot context')
        if bridge is not None:
            candidate.contact_bridge=bridge.candidate();candidate.contact_bridge.restore(value['contact_bridge'])
        cache=self.render_cache
        if candidate.histories and cache is not None:
            cache.validate_restore(value['render_state'],candidate.histories)
        if cache is not None:cache.restore(value['render_state'],candidate.histories)
        self.__dict__.update(candidate.__dict__)
        self.render_cache=cache

    def abort(self):
        self.queue.clear();self._local_queue.clear();self.proofs.clear();self._in_step=False

    def close(self):
        if self.closed:return
        if self.render_cache:self.render_cache.close()
        self.queue.clear();self._local_queue.clear();self.states.clear();self.bursts.clear();self.histories.clear()
        self.sources.clear();self.generations.clear();self.proofs.clear();self.log.clear();self.closed=True
        self._pending_attack_end=None
