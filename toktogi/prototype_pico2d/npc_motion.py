"""Habitat NPC images and contact sockets in the same world coordinate system."""
from pathlib import Path
import json,hashlib
from PIL import Image
from habitat_npcs import STRIKE, ESCAPE, APPROACH, WALK, FROG_JUMPS, SPAWNS
from npc_procedural import paint_procedural, contact

SCALE={'C221':.34,'C281':.16,'C211':.17}
SPIDER_FILES=('manifest.json','rig.zip','base.png')
SPIDER_DIR='C/C211_spider_paradosa/2D/live-rig-r02'

# Semantic combat actions reuse authored poses; runtime owns their travel and hit windows.
COMBAT_CLIPS = {
 'C211': {'dragline_backstep':'evade_hide','sidestep_feint':'stalk','dragline_pounce':'rush'},
 'C212': {'web_zip_escape':'evade_drop','web_zip_strike':'web_rush','web_spit':'bite','web_grapple_move':'web_rush'},
 'C213': {'carapace_tuck':'recover','drag_to_shelter':'approach','silk_bola_tether':'grasp'},
 'C221': {'kite_back':'withdraw','rostrum_skewer':'probe','ripple_lock':'detect_vibration'},
 'C222': {'kite_back':'evade','rostrum_skewer':'rostrum_probe','ripple_lock':'detect','overhang_ambush':'rostrum_probe'},
 'C231': {'skim_evade':'evade','pincer_flank':'approach','skate_circle':'scurry'},
 'C241': {'intercept_landing':'approach'},
 'C251': {'surfactant_jet':'evade_or_skimming','labium_harpoon':'labium_strike','feint_sprint':'fast_run_variant'},
 'C271': {'burrow_retreat':'retreat','ambush_pop':'chelicera_bite','ankle_latch':'chelicera_bite','litter_creep':'creep'},
 'C281': {'dive_reposition':'evade_hide','tongue_reel':'swallow','shockwave_land':'fall_land'},
}


def combat_clip(code, action):
    return COMBAT_CLIPS.get(code, {}).get(action, action)


class NpcMotion:
    def __init__(self,root):
        self.root=Path(root)
        selection=json.loads(Path(__file__).with_name('enhance.source.json').read_bytes())
        self.primitive_metadata={}
        for code,row in selection.get('procedural_rigs',{}).items():
            folder=self.root/Path(*Path(row['path']).parts[3:])
            if not folder.resolve().is_relative_to(self.root.resolve()):raise ValueError('Primitive rig path escapes assets')
            blob=(folder/'manifest.json').read_bytes()
            if hashlib.sha256(blob).hexdigest()!=row['sha256']:raise ValueError('Primitive rig metadata mismatch: '+code)
            meta=json.loads(blob);source=Path(__file__).with_name('npc_procedural.py')
            if meta['source']!='../../../../../toktogi/prototype_pico2d/npc_procedural.py' or hashlib.sha256(source.read_bytes()).hexdigest()!=meta['source_sha256']:raise ValueError('Primitive artwork source mismatch: '+code)
            self.primitive_metadata[code]=meta
        self.weighted={}
        self.rig_player=None
        self.procedural={}
        self.authored={}
        self.spider={}
        self.frames={}
        self.extras={}
        try:
            from rig_assets import NpcRig
            from gpu_device import native_library
            dll=native_library()
            for code in selection['rigs']:
                if code=='C211' or code not in SPAWNS:continue
                rig=self.weighted[code]=NpcRig(root,code,dll)
                if rig.metadata is not None:
                    self.authored[code]=rig.metadata;self.extras[code]=rig.extras
            from rig_player import RigPlayer
            row=selection['rigs']['C211'];folder=(Path(root)/SPIDER_DIR).resolve()
            if not folder.is_relative_to(Path(root).resolve()):raise ValueError('C211 rig escapes asset root')
            if hashlib.sha256((folder/'manifest.json').read_bytes()).hexdigest()!=row['sha256']:raise ValueError('C211 rig selection hash mismatch')
            self.rig_player=RigPlayer(folder)
        except BaseException:
            self.close()
            raise

    @property
    def ready_codes(self):
        # Procedural placeholder drawings are for inspection, never world placement.
        return frozenset(self.weighted)|({'C211'} if self.rig_player is not None else set())

    def event_time(self, actor, action):
        asset = self.authored[actor.code]
        return asset.clips[action]['event']['sample'] / asset.fps

    def contact(self, actor, action=None, direction=None):
        action = action or actor.action
        direction = actor.direction if direction is None else direction
        side = 'right' if direction > 0 else 'left'
        code = actor.code
        if code in self.authored:
            asset=self.authored[code]
            clip=asset.clips[action]
            event=clip['event']
            track=clip['views'][side]
            sample=track['samples'][event['sample']]
            mx,my=sample['markers'][event['marker']]['xy']
            px,py=track['pivot']
            return event['sample']/asset.fps,(actor.x+(mx-px)*SCALE[code],actor.y+(my-py)*SCALE[code])
        if code == 'C211':
            when,(x,y)=self.rig_player.contact(action,side,'attack_socket')
            return when,(actor.x+x,actor.y+y)
        if code in self.weighted:
            when,(x,y)=self.weighted[code].contacts[action,side]
            return when,(actor.x+x,actor.y+y)
        reach,dy=contact(code,action)
        return .24, (actor.x + direction*reach, actor.y+dy)

    def duration(self,actor):
        if actor.code in self.authored:
            asset=self.authored[actor.code]
            return asset.clips[actor.action]['frames']/asset.fps
        if actor.code=='C211' and actor.action!='idle_scan':
            side='right' if actor.direction>0 else 'left'
            return self.rig_player.timing(actor.action)
        if actor.code in self.weighted:
            return self.weighted[actor.code].rig.clips[actor.action]['duration']
        return .56

    def landing_time(self, actor):
        return self.authored[actor.code].clips[actor.action]['boundaries'][1] / self.authored[actor.code].fps

    def walk_distance(self, actor, previous, current):
        if actor.code=='C211':
            extra=self.rig_player
            stride=extra.rig.manifest['stride_bu'].get(actor.action)
            if stride is not None:
                side='right' if actor.direction>0 else 'left'
                rate=stride*SCALE['C211']*abs(.841879)/(1.78/128)/extra.timing(actor.action)
                return rate*(current-previous)
        if actor.code not in self.authored or actor.action == 'swim':
            return None
        asset = self.authored[actor.code]
        clip = asset.clips[actor.action]
        track = clip['views']['right' if actor.direction>0 else 'left']
        if actor.code=='C221' and actor.action=='surface_walk':
            rate=.36*asset.body_px*SCALE[actor.code]*abs(track['axes'][0][0])*24/28
            return rate*(current-previous)
        def distance(age):
            frame = age * asset.fps
            repeat = not (actor.code=='C281' and actor.action in (*FROG_JUMPS,'fall_land'))
            cycles = int(frame // clip['frames']) if repeat else 0
            local = frame % clip['frames'] if repeat else min(frame,clip['frames'])
            i = int(local)
            x = clip['path'][i][0]
            if i<clip['frames']:x += (clip['path'][i+1][0]-x)*(local-i)
            return (cycles*clip['path'][-1][0]+x)*abs(track['axes'][0][0])*asset.body_px*SCALE[actor.code]
        return distance(current)-distance(previous)

    def sample_index(self,actor):
        clip=self.authored[actor.code].clips[actor.action]
        repeated=clip['loop'] or actor.action in WALK|APPROACH|ESCAPE or actor.action in ('swim','orient_prey','detect_vibration')
        tick=int(actor.age*self.authored[actor.code].fps)
        landing=getattr(actor,'landing_clip',False)
        if actor.code=='C281' and actor.action in (*FROG_JUMPS,'fall_land'):
            repeated=False
            if not landing and getattr(actor,'vy',0) and not getattr(actor,'in_water',False):
                end=clip['boundaries'][1]-1
                if actor.action in FROG_JUMPS:
                    start=clip['event']['sample']
                    launch_speed=FROG_JUMPS[actor.action][0]
                    progress=max(0.,min(1.,(actor.vy-launch_speed)/(-2*launch_speed)))
                    return round(start+(end-start)*progress)
                return min(tick,end)
        if landing:repeated=False
        return tick%clip['frames'] if repeated else min(tick,clip['frames']-1)

    def prime(self,actor):
        if actor.code not in self.weighted and actor.code!='C211' and actor.code not in self.procedural:
            from procedural_rig import ProceduralRig
            self.procedural[actor.code]=ProceduralRig(actor)

    def kinematics(self,actor):
        if actor.code=='C211':self.rig_player.update_pose(actor)
        elif actor.code in self.weighted:self.weighted[actor.code].kinematics(actor,self.sample_index)
        elif actor.code in self.procedural:self.procedural[actor.code].update_pose(actor)

    def prefetch(self,actor):
        # Keep camera-only redraws free of ZIP reads without repeating visual IK at 120Hz.
        if actor.code=='C211':self.rig_player.sample_actor(actor)
        elif actor.code in self.weighted:
            player=self.weighted[actor.code];clip,seconds,angle=player.coordinates(actor,self.sample_index)
            player.rig.prefetch(clip,seconds,heading=angle,previous_view=player.player.view)

    def enable_gpu(self,device):
        self.rig_player.enable_gpu(device)
        self.device=device
        for rig in self.weighted.values():rig.enable_gpu(device)
        for rig in self.procedural.values():
            if not rig.gpu:rig.enable_gpu(device)


    def prepare(self,actor,*,light=(-45.,87.),power=1.15,ambient=.25):
        if actor.code=='C211':self.rig_player.prepare(actor,light=light,power=power,ambient=ambient)
        elif actor.code in self.weighted:self.weighted[actor.code].prepare(actor,self.sample_index,light=light,power=power,ambient=ambient)
        elif actor.code not in self.authored:
            if actor.code not in self.procedural:
                from procedural_rig import ProceduralRig
                self.procedural[actor.code]=ProceduralRig(actor)
                if hasattr(self,'device'):self.procedural[actor.code].enable_gpu(self.device)
            self.procedural[actor.code].prepare(actor,light=light,power=power,ambient=ambient)

    def hurt_rows(self,actor):
        if getattr(actor, 'hp', 1) <= 0:
            return []
        from combat_shapes import NPC_HURT,hurt_row
        rows = list(self.weighted[actor.code].hurt_rows(actor,self.sample_index)) if actor.code in self.weighted else [hurt_row(NPC_HURT)]
        behavior = getattr(actor, 'behavior', None)
        extended = (behavior == 'labium_harpoon' and actor.age >= .22
                    or behavior == 'tongue_strike' and actor.age >= .12
                    or behavior == 'tongue_reel')
        if extended:
            from math import hypot
            origin = (0., -8.)
            aim = actor.combat_aim[0]-actor.x, actor.combat_aim[1]-actor.y
            length = 58. if behavior == 'labium_harpoon' else 76.
            scale = min(1., length/max(.001, hypot(aim[0], aim[1]+8)))
            tip = aim[0]*scale, -8.+(aim[1]+8.)*scale
            rows.append({'part_id':'CaptureExtension', 'role':'Hurt', 'kind':'capsule',
                         'a':origin, 'b':tip, 'radius':3.})
        return rows

    def collision_rows(self,actor,*,detailed=False):
        if getattr(actor, 'hp', 1) <= 0:
            return []
        from combat_shapes import NPC_REACH,attack_row
        rows=self.hurt_rows(actor)
        if detailed and actor.code=='C211':
            self.rig_player.update_pose(actor)
            player=self.rig_player
            for tag,source in player.contact_sample.metadata['legs'].items():
                leg=player.resolved.get(tag,source)
                for i,(a,b) in enumerate((('root','knee'),('knee','tip'))):
                    rows.append({'part_id':'Leg_'+tag+'_'+str(i),'role':'Sense','kind':'capsule','a':leg[a],'b':leg[b],'radius':1.})
        elif detailed and actor.code in self.weighted:rows.extend(self.weighted[actor.code].collision_rows())
        elif detailed and actor.code in self.procedural:rows.extend(self.procedural[actor.code].collision_rows(actor))
        if actor.action in STRIKE and not actor.committed:
            _,point=self.contact(actor)
            rows.append(attack_row((point[0]-actor.x,point[1]-actor.y),NPC_REACH))
        if len(rows)>48:raise ValueError('NPC collider budget exceeded')
        from collision_primitives import compact_rows
        return compact_rows(rows)

    def snapshot_collision_rows(self,actor):
        if getattr(actor, 'hp', 1) <= 0:
            return lambda: []
        rig=self.weighted[actor.code]
        clip,seconds,angle=rig.coordinates(actor,self.sample_index)
        sample=rig.rig.geometry_sample(clip,seconds,heading=angle-rig.camera_yaw)
        snapshot=rig.core_hurt.snapshot_rows(sample,rig.rig.pivot)
        work=None
        if actor.action in STRIKE and not actor.committed:
            from combat_shapes import attack_row,NPC_REACH
            _,point=self.contact(actor)
            work=attack_row((point[0]-actor.x,point[1]-actor.y),NPC_REACH)
        def rows():
            from collision_primitives import compact_rows
            result=snapshot()
            if work is not None:result.append(dict(work))
            return compact_rows(result)
        return rows

    def can_snapshot_rows(self,actor):
        from habitat_npcs import Actor
        from rig_assets import NpcRig,_SNAPSHOT_METHODS as rig_methods
        from core_hurt import CoreHurt,_SNAPSHOT_METHODS as core_methods
        rig=self.weighted.get(actor.code);core=getattr(rig,'core_hurt',None)
        return (type(self) is NpcMotion and type(actor) is Actor and type(rig) is NpcRig and type(core) is CoreHurt
                and all(getattr(getattr(owner,name),'__func__',None) is expected
                        for owner,methods in ((self,_SNAPSHOT_METHODS),(rig,rig_methods),(core,core_methods))
                        for name,expected in methods))

    def paint(self,frame,actor,camera):
        if getattr(actor, 'dead', False):
            return
        if getattr(actor, 'dying', False):
            from death_runtime import DeathCamera,DeathFrame,visual
            camera = DeathCamera(camera, actor)
            frame = DeathFrame(frame,visual(actor)[3])
        if actor.code in self.weighted:
            rig=self.weighted[actor.code]
            if actor.code=='C212':
                from gpu_frame import draw
                web,action=actor.web,actor.action
                if web in ('ready','damaged','anchored') or action in ('build_sheet','repair_web','evade_drop'):
                    brush=draw(frame)
                    x,y=camera.point(actor.web_x,getattr(actor,'web_y',actor.platform.y))
                    span=28*min(1.,actor.age/.75) if action=='build_sheet' else 28
                    for offset in (0,4,8):
                        if web!='damaged' or offset!=4 or action=='repair_web':
                            brush.line((x-span,y-16+offset,x,y-12+offset,x+span,y-16+offset),fill='#95aa9f')
                    if action=='evade_drop':
                        sx,sy=rig.player.sampled.metadata['markers']['Spinneret']
                        ax,ay=camera.point(actor.x+sx,actor.y+sy)
                        brush.line((x,y-17,ax,ay),fill='#a4afa7')
            rig.paint(frame,actor,camera);return
        if actor.code=='C211':
            self.rig_player.paint(frame,actor,camera)
            return
        if actor.code not in self.procedural:raise ValueError('NPC rig was not initialized: '+actor.code)
        self.procedural[actor.code].paint(frame,actor,camera)

    def close(self):
        for rig in self.weighted.values():rig.close()
        self.weighted.clear()
        for rig in self.procedural.values():rig.close()
        self.procedural.clear()
        if self.rig_player:self.rig_player.close();self.rig_player=None
        for extra in self.extras.values():extra.close()
        self.extras.clear()
        for frame in self.frames.values():
            frame.close()
        self.frames.clear()
        for asset in self.authored.values():asset.close()
        self.authored.clear()
        for img in self.spider.values():img.close()
        self.spider.clear()

_SNAPSHOT_METHODS=tuple((name,getattr(NpcMotion,name)) for name in ('collision_rows','hurt_rows','contact','sample_index'))
