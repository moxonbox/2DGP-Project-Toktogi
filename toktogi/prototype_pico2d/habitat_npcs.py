"""Reactive habitat actors. World coordinates, contacts and cooldowns use the game clock."""
from combat_shapes import NPC_HURT,NPC_REACH,ATTACK_RADIUS
from dataclasses import dataclass
from math import hypot
from motion_extras import HalfTurn
from pathlib import Path
from asset_behaviors import AssetBehavior
from physics import CAP_HEIGHT, CAP_RADIUS, segment_box
from stage_world import POND_SPAN, WATER_Y

# Spawn platforms follow each species' microhabitat in stage_world (shore, pond, lotus, reeds),
# keeping spawn, storyboard start, checkpoints, stage entries and shell hazards clear.
# The C261 fish owns its open water volume across POND_SPAN.
SPAWNS = {'C211':(2,.58), 'C213':(3,.62),
          'C221':(6,.65), 'C222':(7,.68), 'C231':(8,.65), 'C241':(11,.62),
          'C281':(12,.30), 'C251':(14,.84), 'C212':(15,.62), 'C271':(16,.68)}
WATER = {'C221','C222','C231','C241'}
STENUS_PROFILES = {'labium': ('사출형',), 'mandible': ('위턱형',), 'agile': ('위턱형', '민첩형')}
STRIKE = {'strike_grasp','bite','grasp','bite_hold','probe','rostrum_probe','pierce_probe',
          'labium_strike','mandible_strike','chelicera_bite','tongue_strike'}
ESCAPE = {'evade_hide','evade_drop','release_escape','withdraw','evade','evade_reset','evade_or_skimming','retreat'}
APPROACH = {'stalk','rush','web_rush','approach','long_jump','align_capture'}
WALK = {'patrol','roam','surface_walk','scurry','leaf_walk','ground_search','creep','ground_hop',
        'edge_transition','plant_cross','leaf_cross','surface_cross','fast_run_variant','relocate'}
CROSS = {'edge_transition', 'plant_cross', 'leaf_cross', 'surface_cross', 'edge_probe'}
FEED = {'feed', 'feed_or_scavenge', 'suck_feed', 'feed_scavenge', 'swallow'}
FALL = {'fall_or_invalid_surface', 'support_lost', 'lose_surface', 'fall_from_leaf',
        'fall_between_crumbs', 'fall_land'}
FROG_JUMPS = {'ground_hop': (-65, 34), 'long_jump': (-145, 86),
              'evade_hide': (-102, -48)}
NPC_GRAVITY = 350.


def action_speed(action):
    if action in ESCAPE or action == 'fast_run_variant':
        return 58
    if action in APPROACH:
        return 42
    return 17 if action in WALK | CROSS else 0


@dataclass
class Prey:
    x: float
    y: float
    kind: str
    ready_at: float
    caught: bool = False
    local_position: tuple = None
    platform: object = None



def body_distance(x,y,game):
    if hasattr(game,'physics') and game.physics.mode=='pymunk':
        return game.physics.point_distance('C011',(x,y),position=(game.x,game.y))
    axis_y=max(game.y-CAP_HEIGHT+CAP_RADIUS,min(game.y-CAP_RADIUS,y))
    return max(0.,hypot(x-game.x,y-axis_y)-CAP_RADIUS)


class Actor:
    def __init__(self, code, world, assets):
        self.code=code
        self.tree=AssetBehavior.load(code,assets)
        index,ratio=SPAWNS[code]
        self.world = world
        self.home_platform = world.course.platforms[index]
        self.home=self.home_platform.x0+(self.home_platform.x1-self.home_platform.x0)*ratio
        self.profile = ()
        self.reset()

    def reset(self):
        from health_ui import reset_hp
        reset_hp(self)
        self.pose_generation=getattr(self,'pose_generation',0)+1
        self.support_anchor=None;self.physics_profile=None
        self.platform = self.home_platform
        self.x,self.y=self.home,self.platform.y
        self.in_water = False
        self.water_target = None
        self.bank_entry = None
        self.hurt_until = 0.
        self.combat_until=0.
        self.threat_until = 0.
        self.web_x = self.home
        self.web_y=self.platform.y
        self.web_platform=self.platform
        self.web_local=(self.home-self.platform.x0,0.)
        self.web_expires = 0.
        self.prey = self.new_prey(4.0 + (int(self.code[1:]) % 5) * .5)
        self.direction=1
        self.turn=HalfTurn()
        self.edge_direction=None
        self.retraction=None
        self.action=self.intent=None
        self.behavior = None
        self.age=self.cooldown=self.captured=self.vy=self.air_speed=0.
        self.events=self.hits=0
        self.committed=False
        self.landing_clip = False
        self.web='site'
        self.facts=set()
        self.tree.tick(())
        from spider_combat import reset as reset_spider
        from species_combat import reset as reset_species
        reset_spider(self)
        reset_species(self)
        from death_runtime import reset as reset_death
        reset_death(self)

    def surface_y(self,p=None,x=None):
        p=p or self.platform;x=self.x if x is None else x
        cache=getattr(self,'_step_heights',None);key=(id(p),x)
        if cache is None:height=self.world.surface_height(p,x)
        else:
            if key not in cache:cache[key]=self.world.surface_height(p,x)
            height=cache[key]
        return p.y if height is None else height

    def new_prey(self, ready_at):
        p = self.home_platform
        x = max(p.x0 + 8, min(p.x1 - 8, self.home - 16))
        kind = 'carrion' if self.code in ('C221', 'C241') else 'insect'
        return Prey(x,p.y-4,kind,ready_at,local_position=(x-p.x0,-4.),platform=p)

    def update_anchors(self):
        if self.prey.platform is not None:
            self.prey.x,self.prey.y=self.world.surface_point(self.prey.platform,self.prey.local_position)
        if self.web_platform is not None:
            self.web_x,self.web_y=self.world.surface_point(self.web_platform,self.web_local)

    def foraging(self, game):
        return (not self.prey.caught and game.time >= self.prey.ready_at
                and self.platform is self.home_platform
                and abs(self.y - self.surface_y()) < .05
                and body_distance(self.x, self.y - 7, game) >= 165
                and not self.committed)

    def sense(self, game, motions=None, *, at_beacon=None):
        motions = motions or game.npcs.motion
        p=self.platform
        dist=body_distance(self.x,self.y-7,game)
        if at_beacon is None:
            at_beacon = any(abs(game.x - beacon.point[0]) <= 55 and abs(game.y - beacon.point[1]) <= 16
                            for beacon in self.world.targets('beacon'))
        near = dist < 165 and not at_beacon
        locomote=(game.time+int(self.code[1:])*.13)%4<2.1
        left,right=self.world.surface_bounds(p)
        edge = min(self.x-left,right-self.x)<20
        asset = self.world.surface_art[self.world.platform_ids[id(p)]]['asset']
        plant = asset in ('A01', 'A08', 'A13', 'A14', 'A15')
        pond_edge = POND_SPAN[0] <= self.x <= POND_SPAN[1]
        forage = self.foraging(game)
        supported=abs(self.y-self.surface_y(p))<.05 and left<=self.x<=right
        same=game.support is p
        facing_player = (self.x - game.x) * (1 if game.view == 'right' else -1) >= 0
        hit = game.time < self.hurt_until
        observed_threat = near and dist < 100 and game.action == 'Combat' and (facing_player or dist < 24)
        if observed_threat:self.threat_until=game.time+.9
        threat = hit or observed_threat or game.time<self.threat_until
        landing=game.landings.get(p)
        vibration=same and (abs(game.vx)>8 or (landing and game.time-landing[0]<.45))
        reach=76 if self.code=='C281' else 31
        f=set()
        def add(test,words):
            if test:f.update(words.split())
        floating = self.in_water and self.code in WATER
        add(supported, '지면지지 지상지지 지지회복')
        add(supported or floating, '유효지지 접촉')
        add(supported and plant, '식물접촉 물가지지')
        add(supported and not plant, '안전한틈 토양틈지지')
        add(not supported and not self.in_water and self.vy >= 0, '공중낙하 지지상실')
        add(floating or (supported and plant and pond_edge), '수면지지')
        add(self.in_water and self.code == 'C281', '수중 안전깊이')
        add((locomote or forage) and supported, '이동경로 지상이동경로 이동의도')
        add((locomote or forage) and supported and not plant, '토양경로')
        add((locomote or forage) and supported and plant, '식물지지연결')
        add((locomote or forage) and (floating or (supported and pond_edge)), '수면경로')
        add(edge and supported and pond_edge and plant, '수면식물경계 젖은기질경계 부유잎경계')
        add(edge and supported and pond_edge, '수면횡단허용')
        add(edge and supported and not plant and self.code == 'C271', '토양틈경계')
        add(self.prey.caught, '먹이확보 포획확인')
        add(self.prey.caught and self.prey.kind == 'insect', '유효먹이')
        add(self.prey.caught and self.prey.kind == 'carrion', '유효사체')
        add(not near,'표적없음')
        add(near,'유효표적 작은표적 시각단서 감지단서 근거리단서 먹이위치 유효먹이위치')
        add(same and near,'접근경로 지상경로 포획가능지면')
        add(near and dist<86 and same,'돌진기회')
        add(near and dist<65,'표적접촉후보 먹이접촉단서')
        add(vibration, '진동단서')
        add(vibration and pond_edge, '수면진동')
        add(threat,'위협 교란 탈출경로')
        add(hit, '피격')
        add(threat and (vibration or dist<35),'위협진동')
        in_range = near and dist <= reach
        if self.code == 'C221':
            from npc_motion import NpcMotion,_SNAPSHOT_METHODS
            default=next(method for name,method in _SNAPSHOT_METHODS if name=='contact')
            # Default contact is a pure authored lookup; custom observers still receive far queries.
            if (near or type(self) is not Actor or type(motions) is not NpcMotion
                    or getattr(motions.contact,'__func__',None) is not default):
                facing = 1 if game.x >= self.x else -1
                _, socket = motions.contact(self, 'probe', facing)
                in_range = near and body_distance(*socket, game) <= NPC_REACH
        if self.code == 'C212' and self.web == 'ready':
            in_range = in_range and (self.action == 'bite' or
                                     (self.action == 'web_rush' and self.age >= .12))
        add(self.cooldown > 0 and self.captured <= 0, '회복중')
        can_attack = self.cooldown <= 0 and in_range and supported
        add(can_attack, '사거리 주둥이사거리 협각사거리 혀사거리')
        if can_attack:
            actors_map = getattr(getattr(game, 'npcs', None), 'actors', None)
            if not actors_map or len(actors_map) <= 1 or self.committed or self.action in STRIKE:
                f.add('공격승인')
            else:
                live = sum(1 for a in actors_map.values()
                           if getattr(a, 'hp', 1) > 0 and not getattr(a, 'dying', False) and not getattr(a, 'dead', False))
                if live <= 1:
                    f.add('공격승인')
                else:
                    from combat_juice import attack_allowed
                    if attack_allowed(actors_map, self, game):
                        f.add('공격승인')
        add(self.code=='C281','성체')
        add(self.code=='C281' and ((same and 76<dist<145 and self.cooldown<=0)
                                   or self.vy<0 and self.action=='long_jump'),'허용발판 도약목표 도약승인')
        f.update(self.profile)
        if self.code=='C212':
            add(self.web=='site','새자리 그물없음')
            add(self.web=='anchored','그물형 유효앵커')
            add(self.web=='ready','그물배치 실지지')
            crossing_web = same and abs(game.x - self.web_x) <= 28
            near_landing = landing and abs(landing[1] - self.web_x) <= 28
            disturbed = crossing_web and (abs(game.vx) > 8 or (near_landing and vibration))
            add(self.web == 'ready' and disturbed, '그물진동')
            oriented = self.action == 'web_rush' or (self.action == 'detect_vibration' and self.age >= .12)
            add(self.web == 'ready' and disturbed and oriented, '실경로')
            add(self.web == 'relocating' or (self.web == 'ready' and game.time >= self.web_expires),
                '먹이부족')
            add(self.web=='damaged','그물파손 유효앵커')
        if self.code=='C213':
            add(threat,'포획거부')
            add(self.captured>0 and dist<reach,'동일공격포획')
            add(self.captured>0 and dist>=reach,'표적이탈')
        from spider_combat import sense as spider_sense
        from species_combat import sense as species_sense
        spider_sense(self, game, f)
        species_sense(self, game, f)
        return f & self.tree.inputs

    def step(self,game,dt,motions,*,at_beacon=None):
        # Surface dynamics advance after all actors, so reads within this tick are stable.
        previous=getattr(self,'_step_heights',None);self._step_heights={}
        try:return self._step(game,dt,motions,at_beacon=at_beacon)
        finally:self._step_heights=previous

    def _step(self,game,dt,motions,*,at_beacon=None):
        if dt<=0:return
        from death_runtime import step as step_death
        if step_death(self, game, dt):
            self.facts = {'HP0'}
            self.intent = self.tree.tick(self.facts)
            return
        self.update_anchors()
        anchor=getattr(self,'support_anchor',None)
        if anchor and anchor[0] is self.platform and not self.vy and not self.in_water:
            pose=self.world.physics._surface(self.platform)
            point=pose.to_world(anchor[1]);self.x,self.y=point
        if self.bank_entry is not None:
            bank,x,y,age=self.bank_entry
            age=min(.65,age+dt);u=age/.65;u=u*u*(3-2*u)
            self.y=y+(self.surface_y(bank,x)-y)*u
            self.age+=dt
            self.bank_entry=(bank,x,y,age)
            if age>=.65:
                self.platform=bank;self.x=x;self.y=self.surface_y(bank,x)
                self.in_water=False;self.bank_entry=None;self.action=None
            return
        if self.landing_clip and self.age >= motions.duration(self):
            self.action = None
            self.landing_clip = False
        self.cooldown=max(0.,self.cooldown-dt)
        self.captured=max(0.,self.captured-dt)
        self.facts=self.sense(game, motions,at_beacon=at_beacon)
        chosen=self.tree.combat_intent(self.facts,self.code,{
            'dx':game.x-self.x,'dy':game.y-self.y,'cooldown':self.cooldown,
            'grounded':not self.in_water and not self.vy,
            'latched':self.captured>0,'captured':self.captured>0,
            'player_charging_jump':'C011_도약충전중' in self.facts,
            'web_vibrating':'그물진동' in self.facts,
            'player_snared':'실포획' in self.facts,
        }) if not self.committed and not self.behavior else self.tree.tick(self.facts)
        self.intent = chosen
        from spider_combat import step as spider_step
        from species_combat import step as species_step
        if spider_step(self, game, dt, motions) or species_step(self, game, dt, motions):
            return
        self.behavior = None
        from npc_motion import combat_clip
        chosen=combat_clip(self.code,chosen)
        frog_jump = self.code == 'C281' and self.action in FROG_JUMPS
        airborne = not self.in_water and (bool(self.vy) or abs(self.y-self.surface_y())>=.05)
        if frog_jump and airborne:
            chosen = self.action
        if self.retraction:
            action,start,end,age=self.retraction
            if not (airborne or self.in_water or chosen in FALL) and age+dt < .125:
                self.retraction=action,start,end,age+dt
                return
            self.retraction=None
        if (self.landing_clip and self.age < motions.duration(self)
                and chosen not in ESCAPE and chosen not in STRIKE):
            chosen = self.action
        # Complete a committed strike's recovery unless danger or support loss interrupts.
        if (self.committed and self.action in STRIKE and self.age<motions.duration(self)
                and chosen not in ESCAPE and abs(self.y-self.surface_y())<.05
                and not (self.action == 'grasp' and self.captured > 0)):
            chosen=self.action
        if (self.code in motions.authored and self.action in STRIKE and chosen in ESCAPE
                and not (airborne or self.in_water)):
            index=motions.sample_index(self)
            end=motions.authored[self.code].clips[self.action]['frames']-1 if self.committed else 0
            if index!=end:
                self.retraction=self.action,index,end,0.
                self.action,self.age,self.committed=None,0.,False
                return
        target_side=1 if game.x>=self.x else -1
        wanted=self.edge_direction or self.direction
        p=self.platform
        foraging = self.foraging(game)
        if chosen == 'relocate' and chosen != self.action:
            wanted = -1 if self.web_x >= self.home else 1
        if ((chosen in STRIKE and not self.committed) or chosen in APPROACH
                or chosen in ('orient','orient_prey','inspect_target','vibration_orient',
                              'detect','detect_vibration','scan','detect_contact')):
            wanted=target_side
        if chosen in ESCAPE:
            wanted=target_side if self.code in motions.authored or self.code=='C211' else -target_side
        if foraging and chosen not in STRIKE | ESCAPE | FALL and self.code!='C212':
            wanted=1 if self.prey.x>=self.x else -1
        if chosen in CROSS:
            wanted=-1 if self.x < sum(self.world.surface_bounds(p))/2 else 1
        if self.in_water:
            wanted=1 if self.x<self.water_target[1] else -1
        if airborne or chosen in FALL:
            self.turn.origin=0
        else:
            self.direction, turning = self.turn.step(self.direction,wanted,dt)
            if turning:
                self.action,self.age,self.committed=None,0.,False
                self.landing_clip=False
                if not self.turn.origin:self.edge_direction=None
                return
        if chosen!=self.action:
            self.action,self.age,self.committed=chosen,0.,False
            self.landing_clip = False
        previous=self.age
        self.age+=dt
        if chosen in ESCAPE:
            self.captured = 0.
        if chosen == 'relocate' and previous == 0:
            self.web = 'relocating'
        speed = action_speed(chosen)
        authored_step = motions.walk_distance(self, previous, self.age)
        if authored_step is not None:
            speed = authored_step / dt
        if self.in_water:
            speed = 28
        frog_jump = self.code=='C281' and chosen in FROG_JUMPS
        if frog_jump and not airborne and not self.in_water and not self.landing_clip:
            launch = motions.event_time(self, chosen)
            if previous < launch <= self.age + 1e-9:
                self.vy, horizontal = FROG_JUMPS[chosen]
                self.air_speed = horizontal * self.direction
        direction = self.direction
        if self.code == 'C221' and chosen == 'approach':
            _, socket = motions.contact(self, 'probe', self.direction)
            if (socket[0] - game.x) * self.direction > 0:
                direction = -self.direction
        moving=self.air_speed if self.vy or self.y<self.surface_y(p)-.05 else speed*direction
        previous_root=(self.x,self.y)
        if self.in_water:self.x+=moving*dt
        else:
            grounded=p if not self.vy and abs(self.y-self.surface_y(p))<.05 else None
            result=game.physics._move_npc(self.code,position=previous_root,velocity=(moving,self.vy),grounded=grounded,dt=dt)
            self.x=result.x
            native_motion=result
        left,right=self.world.surface_bounds(p)
        on_platform = left <= self.x <= right
        can_leave = self.code in WATER | {'C271', 'C281'}
        if self.in_water:
            bank, water_x = self.water_target
            if abs(self.x - water_x) < 2:
                self.bank_entry=(bank,self.x,self.y,0.)
        elif not on_platform and not can_leave:
            self.edge_direction = 1 if self.x < left else -1
            self.x = max(left, min(self.x, right))
        elif self.vy or abs(self.y-self.surface_y(p))>=.05 or not on_platform:
            old_y = self.y
            self.y,self.vy=native_motion.y,native_motion.vy
            if native_motion.contact:self.platform=native_motion.contact
            landings=[bank for bank in self.world.course.platforms
                      if self.world.surface_height(bank,self.x) is not None
                      and old_y-1e-6<=self.world.surface_height(bank,self.x)<=self.y+1e-6] if self.vy>=0 else []
            if landings:
                p=min(landings,key=lambda bank:self.world.surface_height(bank,self.x))
                self.platform=p
                self.y, self.vy = self.surface_y(p), 0.
                if frog_jump or (self.code=='C281' and chosen=='fall_land'):
                    self.age = motions.landing_time(self)
                    self.landing_clip = True
            elif (self.code in WATER | {'C281'} and POND_SPAN[0] <= self.x <= POND_SPAN[1]
                  and self.y >= WATER_Y):
                self.in_water = True
                rightward = self.x > right
                banks = [bank for bank in self.world.course.platforms if bank is not p
                         and POND_SPAN[0] <= (self.world.surface_bounds(bank)[0] if rightward else self.world.surface_bounds(bank)[1]) <= POND_SPAN[1]
                         and (self.world.surface_bounds(bank)[0]>self.x if rightward else self.world.surface_bounds(bank)[1]<self.x)]
                if banks and self.code in WATER:
                    bank = min(banks, key=lambda bank: abs((self.world.surface_bounds(bank)[0] if rightward else self.world.surface_bounds(bank)[1])-self.x))
                    self.water_target = bank, self.world.surface_bounds(bank)[0]+28 if rightward else self.world.surface_bounds(bank)[1]-28
                else:
                    self.water_target = p, sum(self.world.surface_bounds(p))/2
                self.y = WATER_Y
                self.vy = 0.
            elif self.y > self.world.course.fail_bounds[2]:
                self.support_anchor=None
                self.platform = self.home_platform
                self.x,self.y=self.world.surface_point(self.home_platform,(self.home-self.home_platform.x0,0.));self.vy=0.
        if foraging and hypot(self.x - self.prey.x, self.y - self.prey.y) <= 9:
            self.prey.caught = True
        if chosen in FEED and self.age >= .5:
            self.prey = self.new_prey(game.time + 9.)
        if self.code=='C212':
            if chosen == 'relocate' and self.age >= .65:
                self.web = 'site'
            elif chosen == 'choose_site' and self.age >= .35:
                self.web,self.web_x='anchored',self.x
                self.web_platform=self.platform
                self.web_local=self.world.physics._surface(self.platform).from_world((self.x,self.y))
                self.prey.x = self.web_x
            elif chosen in ('build_sheet', 'repair_web') and self.age >= .75:
                self.web = 'ready'
                self.web_expires = game.time + 7.
            elif chosen == 'evade_drop' and self.age >= .1 and self.web in ('ready', 'relocating'):
                self.web = 'damaged'
        if chosen in STRIKE:
            when, socket=motions.contact(self)
            if not self.committed and previous<when<=self.age+1e-9:
                self.committed=True
                self.events+=1
                self.cooldown=.9
                valid='유효표적' in self.facts and game.time>=game.hit_until
                contact=body_distance(*socket,game)<=NPC_REACH if valid else False
                if valid:
                    from combat_shapes import record_probe
                    from physics import CAP_HEIGHT,CAP_RADIUS
                    player=[{'part_id':'Body','role':'Hurt','kind':'capsule','a':(game.x,game.y-CAP_HEIGHT+CAP_RADIUS),'b':(game.x,game.y-CAP_RADIUS),'radius':CAP_RADIUS}]
                    record_probe(game,socket,socket,NPC_REACH,target='C011',hit=contact,rows=player)
                if chosen == 'grasp':
                    if valid and contact:
                        self.captured = .6
                elif ((self.captured > 0 if chosen == 'bite_hold' else contact)
                      and '유효표적' in self.facts and game.time >= game.hit_until):
                    self.hits += 1
                    self.captured = 0.
                    if getattr(game,'presentation_fx',None) is not None:
                        game._fx_damage_cause=(self.code,self.pose_generation,tuple(socket))
                    game.hit(npc_x=self.x, source_code=self.code)
        if self.committed and chosen in STRIKE and self.age>.8:self.cooldown=max(.1,self.cooldown)


class HabitatNpcs:
    def __init__(self, world, asset_root, stenus_profile='labium'):
        from npc_motion import NpcMotion
        root=Path(asset_root)
        self.motion=NpcMotion(root)
        self.combat_input_revision=-1
        self.excluded_codes=tuple(code for code in SPAWNS if code not in self.motion.ready_codes)
        self.actors={code:Actor(code,world,root/'C') for code in SPAWNS if code in self.motion.ready_codes}
        if 'C251' in self.actors:self.actors['C251'].profile=STENUS_PROFILES[stenus_profile]
        for actor in self.actors.values():self.motion.prime(actor)
        for actor in self.actors.values():self.motion.kinematics(actor)

    def reset(self):
        self.combat_input_revision=-1
        for actor in self.actors.values():actor.reset()
        if self.motion.rig_player:self.motion.rig_player.reset()
        for rig in self.motion.weighted.values():rig.reset()
        for rig in self.motion.procedural.values():rig.prepared=None;rig.pose_key=None;rig.targets.clear();rig.knees.clear()
        for actor in self.actors.values():self.motion.kinematics(actor)

    def step(self,game,dt):
        input_refresh=self.combat_input_revision!=game.physics.combat_input_revision
        at_beacon=any(abs(game.x-beacon.point[0])<=55 and abs(game.y-beacon.point[1])<=16
                      for beacon in game.world.targets('beacon'))
        for actor in self.actors.values():
            actor.step(game,dt,self.motion,at_beacon=at_beacon)
        if len(self.actors) > 1:
            from combat_juice import separate_neighbors
            separate_neighbors(self.actors, game.world, dt)
        for actor in self.actors.values():
            if getattr(actor, 'dying', False):
                actor.support_anchor = None
                from dataclasses import replace
                state = game.physics._snapshots.get(actor.code)
                if state:
                    game.physics._snapshots[actor.code] = replace(state, support_ref=None)
                game.physics.submit_commands(actor.code, position=(actor.x,actor.y), velocity=(0.,0.), shapes=[])
                actor.physics_profile = ('dying',)
                continue
            if not actor.in_water and not actor.vy and self.world_supported(actor):
                actor.y=actor.surface_y()
                actor.support_anchor=(actor.platform,game.physics._surface(actor.platform).from_world((actor.x,actor.y)))
            else:actor.support_anchor=None
            detailed=game.contact_diagnostics
            if detailed:self.motion.kinematics(actor)
            if actor.support_anchor is None:
                from dataclasses import replace
                state=game.physics._snapshots.get(actor.code)
                if state:game.physics._snapshots[actor.code]=replace(state,support_ref=None)
            fitted=hasattr(self.motion.weighted.get(actor.code),'core_hurt')
            detected=bool(actor.facts&{'유효표적','위협','피격'}) or game.time<actor.hurt_until or actor.action in STRIKE
            if detected:actor.combat_until=game.time+.9
            if fitted and not detailed and not input_refresh and game.time>=actor.combat_until and game.physics.can_defer_shapes and self.motion.can_snapshot_rows(actor):
                provider=self.motion.snapshot_collision_rows(actor)
                game.physics.submit_deferred_shapes(actor.code,provider,position=(actor.x,actor.y))
                actor.physics_profile=(True,game.time)
                continue
            profile=(True,game.time) if detailed or fitted else (False,actor.action,actor.direction,actor.committed)
            rows=self.motion.collision_rows(actor,detailed=detailed) if profile!=actor.physics_profile else None
            game.physics.submit_commands(actor.code,position=(actor.x,actor.y),velocity=(0.,0.),shapes=rows)
            actor.physics_profile=profile
        self.combat_input_revision=game.physics.combat_input_revision

    def carry_supports(self,physics):
        for actor in self.actors.values():
            actor.update_anchors()
            anchor=getattr(actor,'support_anchor',None)
            if anchor and anchor[0] is actor.platform:
                state=physics._snapshots.get(actor.code)
                point=state.position if state else physics._surface(actor.platform).to_world(anchor[1])
                if state and state.support_ref is None:actor.support_anchor=None
                actor.x,actor.y=point
                physics.reindex_actor(actor.code,point)

    @staticmethod
    def world_supported(actor):
        h=actor.world.surface_height(actor.platform,actor.x)
        return h is not None and abs(actor.y-h)<.5

    def counter(self, game, start, end, *, include_end=True):
        from spider_combat import cut_web
        if cut_web(game, start, end, ATTACK_RADIUS, include_end=include_end):return True
        for actor in self.actors.values():
            if (game.time >= actor.hurt_until and
                    game.physics.actor_rows_hit(actor.code,(actor.x,actor.y),start,end,self.motion.hurt_rows(actor),include_end=include_end,radius=ATTACK_RADIUS)):
                from combat_runtime import apply_counter
                return apply_counter(actor, game)
        return False

    def enemy_near(self, game):
        return self.counter_target(game) is not None

    def counter_target(self, game, path=None):
        if game.support is None or game.run != 'Playing':
            return None
        from combat_shapes import attack_path, ATTACK_RADIUS
        if path is None:
            path = attack_path(game)
        from spider_combat import web_target
        for a, b in zip(path, path[1:]):
            actor = web_target(game, a, b, ATTACK_RADIUS)
            if actor is not None:
                return actor.web_x, actor.web_y-12
        for actor in self.actors.values():
            if game.time < actor.hurt_until:
                continue
            point = (actor.x, actor.y)
            rows = self.motion.hurt_rows(actor)
            if any(game.physics.actor_rows_hit(actor.code, point, a, b, rows, radius=ATTACK_RADIUS)
                   for a, b in zip(path, path[1:])):
                return point
        return None

    def close(self):
        self.motion.close()
