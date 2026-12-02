"""Six authored soles -> schema2 external requests. Never uses combat Hurt geometry."""
from copy import deepcopy
from hashlib import sha256
from math import hypot
from vfx import canonical,DT


class FootBridge:
    def __init__(self,game,codes):
        self.codes=tuple(codes);self.rows={};self.old={};self.latches={};self.entries={}
        self.labels={}
        for code in codes:
            actor=game.npcs.actors.get(code)
            rig=game.npcs.motion.weighted.get(code)
            if actor is None or rig is None:raise ValueError('REJECTED_PROFILE: authored foot rig missing')
            game.npcs.motion.kinematics(actor)
            labels=tuple(sorted(rig.player.sampled.metadata['legs']))
            if len(labels)!=6:raise ValueError('REJECTED_PROFILE: exactly six fixed soles required')
            self.labels[code]=labels
            if game.water.fx.register_source('feet/'+code,actor.pose_generation,'contact')!='OK':
                raise ValueError('REJECTED_CAPACITY: foot source')

    def candidate(self):return deepcopy(self)

    def snapshot(self):
        return dict(codes=self.codes,labels=self.labels,rows=list(self.rows.items()),old=list(self.old.items()),
                    latches=list(self.latches.items()),entries=list(self.entries.items()))

    def restore(self,value):
        value=deepcopy(value)
        if tuple(value['codes'])!=self.codes or {k:tuple(v) for k,v in value['labels'].items()}!=self.labels:
            raise ValueError('FX foot snapshot topology')
        from math import isfinite
        latches={tuple(k):v for k,v in value['latches']};entries={tuple(k):v for k,v in value['entries']}
        if (len(latches)>96 or len(entries)>96 or any(type(v) is not bool for v in latches.values())
                or any(type(v) is not int or v<0 for v in entries.values())):raise ValueError('FX foot snapshot capacity')
        def rows(raw):
            result={}
            for code,row in raw:
                if code not in self.codes or len(row)!=7 or len(row[6])!=6:raise ValueError('FX foot snapshot pose')
                row=list(row);row[6]=tuple(tuple(p) for p in row[6])
                if isinstance(row[2],list):row[2]=tuple(row[2])
                if any(len(p)!=2 or not all(type(v) in (int,float) and isfinite(v) for v in p) for p in row[6]):raise ValueError('FX foot snapshot finite')
                result[code]=tuple(row)
            return result
        current,old=rows(value['rows']),rows(value['old'])
        self.rows,self.old,self.latches,self.entries=current,old,latches,entries

    def sample(self,game,code):
        actor=game.npcs.actors[code];motion=game.npcs.motion
        motion.kinematics(actor);rig=motion.weighted[code]
        authored=rig.player.sampled.metadata['legs'];resolved=rig.player.resolved
        if tuple(sorted(authored))!=self.labels[code]:raise ValueError('Foot topology changed')
        feet=tuple((actor.x+resolved.get(k,authored[k])['tip'][0],actor.y+resolved.get(k,authored[k])['tip'][1]) for k in self.labels[code])
        return (actor.pose_generation,actor.action,(actor.direction,rig.player.sampled.view),actor.age,actor.x,actor.y,feet)

    def previous(self,game):
        self.old={code:self.sample(game,code) for code in self.codes}

    def current(self,game):
        for code in self.codes:
            a=self.old.get(code);b=self.sample(game,code);records=[]
            fx=game.water.fx;source='feet/'+code
            for key in tuple(fx.sources):
                if key[0]==source and key[1]!=b[0]:fx.delete(*key)
            if (source,b[0]) not in fx.sources and fx.register_source(source,b[0],'contact')!='OK':
                raise ValueError('REJECTED_CAPACITY: foot source generation')
            continuous=(a is not None and a[:3]==b[:3] and 0<=b[3]-a[3]<=2*DT+1e-10
                        and hypot(b[4]-a[4],b[5]-a[5])<=8.
                        and all(hypot(p1[0]-p0[0],p1[1]-p0[1])<=8. for p0,p1 in zip(a[6],b[6])))
            for water in game.water.waters:
                wid,left,right,y=water
                for i,(foot,p1) in enumerate(zip(self.labels[code],b[6])):
                    key=code,canonical(wid),foot
                    p0=a[6][i] if a else p1;s0=y-p0[1];s1=y-p1[1]
                    latched=self.latches.get(key,s0<=0)
                    if not continuous:
                        self.latches[key]=s1<=0;continue
                    if s0>=.25:latched=False
                    if not latched and s0>0 and s1<=0:
                        u=s0/(s0-s1);x=p0[0]+(p1[0]-p0[0])*u
                        if left<=x<=right:
                            self.entries[key]=self.entries.get(key,0)+1
                            episode=canonical((b[0],wid,foot,self.entries[key]))
                            stamp=canonical((game.world.run_epoch,code,b[:4],p0,p1))
                            records.append(dict(preset_revision='surface_v2',cycle_id=episode,kind='contact',
                                water_id=wid,physics_layer=0,toi=DT*u,point=(x,y),N=(0.,-1.),
                                v_relative=((p1[0]-p0[0])/DT,(p1[1]-p0[1])/DT),pose_stamp=stamp,
                                geometry_id=sha256(canonical((self.labels[code],b[:3])).encode()).hexdigest(),
                                topology_id='six_authored_soles_v1'))
                            latched=True
                    if s1>=.25:latched=False
                    self.latches[key]=latched
            if records:game.water.fx.make_requests('feet/'+code,b[0],records,game.water.tick+1)
            self.rows[code]=b
