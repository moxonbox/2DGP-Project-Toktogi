"""Fixed-step platformer rules. Animation reads simulation state and never moves the player."""
from collections import deque
from math import ceil, copysign, cos, floor, hypot, isfinite, radians
from course import COURSE, BEACON, BEACON_TOUCH, CHECKPOINT, COLLECT, COLLECT_TOUCH, FOOD, FOOD_TOUCH, LEVEL, SHELL, Platform
from physics import STEP, GRAVITY, CAP_RADIUS, CAP_HEIGHT, approach, capsule_overlaps, overhang, segment_box, sweep_x, sweep_y
from motion import MotionSet, Track, validate_playable
from world import World
from fungi import step_contacts
from leaf_variants import step_contacts as step_leaf_contacts
from physics_backend import PhysicsBackend
from input_forgiveness import InputForgiveness, corner_nudge, step_forgiveness

from growth import JUMP_SPEED, ELASTIC_SPEED, level_for, launch_velocity, flight_plan, gauge_power, NORMAL_JUMP_POWER, JUMP_HOLD_SECONDS, JUMP_GAUGE_MIN
WALK_SPEED = 24.
POST_WINDOW = .165
PRE_WINDOW = .10


ATTACK_ACTIVE = (.078,.162)
YAW_DETENT_SECONDS = .10
WALK_HALF_TURN_SECONDS = .55


class Game:
    def __init__(self,assets,course=COURSE,*,world=None,walk_speed=WALK_SPEED,directional_yaw=False,physics_backend="pymunk",vfx_profile=None,input_forgiveness=False):
        if not isfinite(walk_speed) or walk_speed<=0:raise ValueError('Walk speed must be positive and finite.')
        self.walk_speed=float(walk_speed)
        self.directional_yaw=directional_yaw
        self.input_forgiveness=bool(input_forgiveness)
        self.forgiveness=InputForgiveness()
        self.assets = assets
        validate_playable(assets)
        self.motion = MotionSet(assets)
        self.world = world if world is not None else World(course)
        self.presentation_fx=None;self._presentation_profile=None;self._fx_damage_cause=None
        if vfx_profile is not None:
            from presentation_fx import Profile
            from fx_environment import configure_world
            self._presentation_profile=Profile.load(vfx_profile)
            configure_world(self.world,self._presentation_profile)
        from wind import Wind
        self.wind=getattr(self.world,'wind',Wind())
        if not isinstance(self.wind,Wind):raise ValueError('World wind must be a validated Wind')
        self.contact_diagnostics=False
        self.defer_combat_shapes=False
        self.physics=PhysicsBackend(self.course.platforms,self.world.platform_ids,mode=physics_backend)
        self.world.physics=self.physics
        self.pond=None
        self.npcs=None
        self.water=None
        course = self.course
        starts = [self.world.stage_entry(level.level_id) for level in self.world.levels]
        starts.extend((c.platform,c.point) for c in self.world.checkpoints)
        for platform,(x,_) in starts:
            self.x,self.view,self.support=x,'right',platform
            if not self.stable_feet(assets.tracks['idle','right']):
                raise ValueError('Stage entry and checkpoint need room for a supported idle pose.')
            if any(capsule_overlaps(p,x,platform.y) for p in course.platforms if p is not platform):
                raise ValueError('Stage entry and checkpoint must clear other solid platforms.')
        self.reset()
        from water_physics import WaterSystem
        self.water=WaterSystem.for_world(self.world)
        if self._presentation_profile is not None:
            from presentation_hooks import configure
            configure(self,self._presentation_profile)

    @property
    def course(self):
        return self.world.course

    @course.setter
    def course(self,value):
        self.world.rebind_legacy(value)
        if hasattr(self,"physics"):
            self.physics.reset(value.platforms,self.world.platform_ids)
            self.physics_profile=None

    @property
    def food(self):
        return self.world.value('food')

    @food.setter
    def food(self,value):
        self.world.set_value('food',value)

    @property
    def beacon(self):
        return self.world.value('beacon')

    @beacon.setter
    def beacon(self,value):
        self.world.set_value('beacon',value)

    @property
    def shell(self):
        return self.world.value('shell')

    @shell.setter
    def shell(self,value):
        self.world.set_value('shell',value)

    @property
    def collected(self):
        return self.world.value('collect')

    @collected.setter
    def collected(self,value):
        self.world.set_value('collect',value)

    @property
    def growth_level(self):
        return level_for(self.growth_jumps)

    def reset(self, checkpoint=False, *, level_id=None):
        self.forgiveness.reset()
        from health_ui import reset_hp
        reset_hp(self)
        from death_runtime import reset as reset_death
        from asset_behaviors import AssetBehavior
        reset_death(self)
        if not hasattr(self, 'life_tree'):
            self.life_tree = AssetBehavior.load('C011')
        self.life_tree.tick(())
        self.combat_effects = {'latches': [], 'wakes': [], 'projectiles': []}
        previous_fx=getattr(self,'presentation_fx',None)
        if previous_fx:previous_fx.close();self.presentation_fx=None
        from random import Random
        self.wind_rng=Random(getattr(self.world,'wind_seed',0))
        from wind import Wind
        self.wind=getattr(self.world,'wind',Wind());self.wind_inputs=0;self.wind_changed=False
        self.growth_jumps = getattr(self, "growth_jumps", 0) if checkpoint else 0
        self.physics.reset(self.course.platforms,self.world.platform_ids)
        self.physics.deferred_combat=self.defer_combat_shapes
        self.configure_surfaces()
        self.support,(self.x,self.y) = self.world.reset(checkpoint,level_id=level_id)
        self.physics_profile=None
        self.physics_self_contacts=();self.physics_foot_contacts=();self.attack_probe=None;self.collision_probes=deque(maxlen=256);self.pending_strike=None
        self.physics_coverage={"part_query_ticks":0,"root_query_ticks":0}
        self.vx=self.vy=0.
        self.time=self.recovery=self.goal_hold=0.
        self.held=set()
        self.input_presses=set()
        self.view='right'
        self.yaw_angle=0.
        self.yaw_pose=None
        self.heading_entry=None
        self.yaw_turning=False
        self.yaw_detent_until=0.
        self.yaw_detent_direction=0
        self.yaw_w_arc=False
        self.aim=0
        self.aim_display=0.
        self.run='Playing'
        self.action='Idle'
        self.clip='idle'
        self.visual_time=0.
        self.gait=0.
        self.stride=self.assets.clips['walk']['gait_reference']['visual_speed_model_units_s']*.48/self.assets.manifest['coordinate_contract']['world_units_per_pixel']
        # Current controls play one authored cycle per ordinary walking period in either world scale.
        if self.directional_yaw:
            self.stride=max(self.stride,self.walk_speed*self.assets.tracks['walk',self.view].duration)
        self.transition=None
        self.transition_kind=None
        self.turn_origin=None
        self.turn_start_angle=None
        self.turn_path=None
        self.turn_foot_offsets=None
        self.full_turn=False
        self.pending_work=None
        self.transition_time=0.
        self.edge_pose=None
        self.edge_time=0.
        self.jump_source=None
        self.pending_jump=False
        self.flight_started=None
        self.flight_delay=0.
        self.flight_rotation=False
        self.flight_turns=0
        self.flight_period=.33
        self.flight_height=self.flight_range=0.
        self.launch_level=self.growth_level
        self.paused_cell=None
        self.balancing=False
        self.prep=None
        self.work=None
        self.elastic_at=None
        self.offer=None
        self.landings={}
        self.fungi_contacts={}
        self.leaf_contacts={}
        self.space_pressed=False
        self.space_started=None
        self.jump_gauge_at=None
        self.jump_power=self.launch_power=1.
        self.was_walking=False
        self.launched=False
        self.launch_count=self.elastic_count=self.bites=self.attack_hits=0
        self.checkpoint=checkpoint
        self.hurt_until=0.
        self.hit_until=0.
        self.reject_until=0.
        self.notice='발판을 올라 꼭대기 등불까지 도달하세요.'
        self.notice_until=4.
        self.notice_priority=False
        if checkpoint:
            self.set_clip('respawn')
        if self.pond:self.pond.reset()
        if self.npcs:self.npcs.reset()
        if getattr(self,'water',None):
            self.water.close()
            from water_physics import WaterSystem
            if getattr(self,'_presentation_profile',None) is not None:
                from fx_environment import configure_world
                configure_world(self.world,self._presentation_profile)
            self.water=WaterSystem.for_world(self.world)
        self.water_landing_seq=0
        self.audio_commits=[]
        self._audio_seq=0
        if previous_fx:
            from presentation_hooks import configure
            configure(self,self._presentation_profile)
        from fungal_launch import FungalLaunch
        self.fungal_launch=FungalLaunch(self.world)

    def configure_surfaces(self):
        for p in self.course.platforms:
            art=getattr(self.world,'surface_art',{}).get(self.world.platform_ids[id(p)],{})
            if art.get('asset') in ('A01','A04','A08','A13','A14','A15'):
                width,height=p.x1-p.x0,p.bottom-p.y
                self.physics.set_surface_geometry(p,[[(0,0),(width,0),(width,height),(0,height)]],walkable_edges=[((0,0),(width,0))])
            if art.get('asset')=='A01':self.physics._enable_leaf_dynamics(p,max_angle=min(.01745329252,1./(p.x1-p.x0)))

    def support_bounds(self):return self.world.surface_bounds(self.support)

    def duration(self,clip,to=None):
        return self.motion.duration(clip,self.view,to)

    def tell(self,text):
        self.notice=text
        self.notice_priority=True
        self.notice_until=self.time+2.7

    def set_clip(self,name,time=0.):
        self.clip=name
        self.visual_time=time

    def visual(self):
        return self.motion.cell(self)

    def cancel_work(self,reason='game_cancelled'):
        fx=getattr(self,'presentation_fx',None)
        if fx is not None:
            fx.cancel_attack(reason,self.time,(self.x,self.y),self.visual())
        if self.work and self.work.get('entry') and self.support:
            track=self.motion.feed_return(self.visual())
            if track:
                self.transition=(track,self.view)
                self.transition_kind='feed_return'
                self.transition_time=0.
        elif self.work and self.work['stage']=='groom' and self.work['age']<self.assets.groom.duration and self.support:
            direction=int('right' in self.held)-int('left' in self.held)
            target=('right' if direction>0 else 'left') if direction else self.view
            self.transition=(self.motion.groom_return(self.visual_time,target),target)
            self.transition_kind='groom_return'
            self.transition_time=0.
            self.turn_origin=None
        if self.work:self.was_walking=False
        self.work=None
        if self.action in ('Interact','Combat'):
            self.action='Idle'
            self.set_clip('idle')

    def close_input(self,preserve_pose=False):
        self.forgiveness.invalidate('input_closed')
        self.heading_entry=None
        self.held.clear()
        self.input_presses.clear()
        self.yaw_w_arc=False
        self.space_pressed=False
        self.space_started=None
        self.cancel_jump_gauge()
        self.elastic_at=None
        self.prep=None
        if preserve_pose and self.work and self.work['key']=='f' and self.support:
            self.end_work()
        else:
            self.cancel_work('input_closed')
        if not preserve_pose:
            self.fungal_launch.cancel()
            self.transition=None
            self.turn_origin=None
        self.pending_work=None
        self.pending_jump=False
        self.edge_pose=None
        self.was_walking=False
        if self.run in ('Playing','Paused'):
            self.action='Idle'
            if self.support:self.set_clip('idle')

    def pause(self):
        if self.run=='Playing':
            self.paused_cell=self.visual()
            self.close_input(preserve_pose=True)
            self.run='Paused'
        elif self.run=='Paused':
            self.run='Playing'
            self.paused_cell=None

    def edge(self,key,down,*,at=None,tick_at=None):
        if key=='space' and any(t is not None and not isfinite(t) for t in (at,tick_at)):
            raise ValueError('Invalid Space input time')
        if self.run!='Playing':
            return
        if getattr(self, 'hp', 100) <= 0:
            return
        if down:
            if key in self.held:
                return
            self.held.add(key)
            if self.directional_yaw and key in ('left','right','up','down','shift','run'):
                self.input_presses.add(key)
                if key in ('left','right','up','down'):self.input_presses.update(self.held & {'shift','run'})
        else:
            if key not in self.held:
                return
            self.held.remove(key)
        if down and self.directional_yaw and key in ('up','down'):
            self.yaw_w_arc=key=='down' and 'up' not in self.held
        if down and key in ('left', 'right'):
            self.fungal_launch.directional_jump(self, -1 if key == 'left' else 1)
        if down and key in ('space', 'x', 'e', 'f'):
            from combat_runtime import release
            release(self, burst=key == 'space')
        if key=='space':
            if down:
                if self.input_forgiveness:
                    if self.prep is not None or self.pending_jump or self.jump_gauge_at is not None:
                        self.forgiveness.invalidate('space_cancel')
                    else:
                        self.forgiveness.clear_buffer('space_cancel')
                self.fungal_launch.cancel()
                from wind import space_wind
                self.wind,self.wind_changed=space_wind(self.wind,self.wind_rng);self.wind_inputs+=1
                self.cancel_jump_gauge()
                # Map the event into game time without rounding its DOWN to a physics tick.
                self.space_started=(self.time+(at-tick_at if at is not None and tick_at is not None else 0.),at)
                self.jump_source=(self.visual(),self.time)
                self.pending_jump=False
                self.pending_work=None
                self.space_pressed=True
                self.elastic_at=None
                self.prep=None
                self.cancel_work()
                if not self.turn_origin:
                    self.transition=None
                self.edge_pose=None
                if self.time>=self.hurt_until:
                    self.action='Idle'
                    if self.support:self.set_clip('idle')
            elif self.space_pressed:
                self.space_pressed=False
                started=self.space_started;self.space_started=None
                held=(at-started[1] if started and at is not None and started[1] is not None
                      else self.time-started[0] if started else 0.)
                power=(gauge_power(max(0.,held-JUMP_HOLD_SECONDS))
                       if held+1e-9>=JUMP_HOLD_SECONDS and self.support is not None else NORMAL_JUMP_POWER)
                self.cancel_jump_gauge()
                if self.transition and self.turn_origin:
                    self.pending_work=None;self.pending_jump=True;self.jump_power=power
                    return
                self.jump_request(power)
        elif down and key=='fungal_launch':
            self.fungal_launch.request(self)
        elif down and key in ('e','f','g','x','q','z'):
            self.fungal_launch.cancel()
            self.start_work(key)
        elif not down and self.work and self.work['key']==key and key in ('f','g'):
            self.end_work()

    @property
    def jump_gauge_power(self):
        return None if self.jump_gauge_at is None else gauge_power(max(0.,self.time-self.jump_gauge_at))

    def cancel_jump_gauge(self):
        self.space_pressed=False;self.space_started=None;self.pending_jump=False
        self.jump_gauge_at=None;self.jump_power=1.
        if self.action=='JumpGauge':self.action='Idle' if self.support else 'Jump'

    def advance_jump_gauge(self):
        if (self.space_pressed and self.space_started and self.support is not None
                and self.jump_gauge_at is None and self.time>=self.hurt_until
                and self.time-self.space_started[0]+1e-9>=JUMP_HOLD_SECONDS):
            self.jump_gauge_at=self.space_started[0]+JUMP_HOLD_SECONDS
            self.action='JumpGauge'

    def jump_request(self,strength=1.):
        if type(strength) not in (int,float) or not isfinite(strength) or not JUMP_GAUGE_MIN<=strength<=1:
            raise ValueError('Invalid jump strength.')
        self.jump_power=strength
        if self.time<self.hurt_until:
            if self.input_forgiveness:
                self.forgiveness.queue('space',self.time,power=strength)
            return
        self.notice_priority=False
        self.cancel_work()
        self.transition=None
        self.turn_origin=None
        self.edge_pose=None
        self.action='Jump'
        support=self.support
        coyote=None
        if support is None:
            if self.input_forgiveness:
                coyote=self.forgiveness.coyote_support(self)
                support=coyote
            if support is None:
                self.elastic_at=self.time
                if self.input_forgiveness:
                    self.forgiveness.queue('space',self.time,power=strength)
                return
        direction=int('right' in self.held)-int('left' in self.held)
        if direction:self.view='right' if direction>0 else 'left'
        self.aim=int('up' in self.held)-int('down' in self.held)
        bonus = self.offer is not None and self.offer[0] is support and self.time-self.offer[1]<=POST_WINDOW
        self.request_prep(bonus,surface=support)
        if coyote is not None:
            self.forgiveness.arm_coyote_prep(coyote)

    def request_prep(self,bonus,*,surface=None):
        support=self.support if surface is None else surface
        if self.input_forgiveness and self.forgiveness.pending_action=='space':
            self.forgiveness.clear_buffer('jump_prep')
        entry_source=self.jump_source[0] if self.jump_source and self.time-self.jump_source[1]<=STEP+1e-9 else self.visual()
        recovery=self.recovery>0 and not bonus
        self.prep=(self.time+(.045 if bonus else .08),support,self.vx,bonus,recovery,self.aim,self.view)
        self.action='Jump'
        self.set_clip(self.motion.recovery_prep(self.view,self.gait) if recovery else 'jump_pre')
        self.begin_heading_entry(min(.075,self.prep[0]-self.time),entry_source)
        source,when=self.jump_source or (('idle',self.view,0),-1.)
        immediate=self.time-when<=STEP+1e-9
        if immediate and source[0] in ('land_soft','land_hard'):
            track=self.motion.landing_prep(source,self.view)
            self.transition=(track,self.view)
            self.transition_kind='landing_prep'
            self.transition_time=0.
            self.prep=(self.time+track.duration,*self.prep[1:])
        elif recovery and not (immediate and source[0] in ('walk','recovery_walk','control_recovery_walk')):
            self.set_clip('jump_pre')
        self.jump_source=None
        self.was_walking=False

    def _next_audio_seq(self):
        self._audio_seq+=1
        return self._audio_seq

    def _audio_commit(self,cue,actor,action,**data):
        self.audio_commits.append((cue,actor,action,data))

    def launch(self):
        _,surface,speed,bonus,recovery,aim,view=self.prep
        power=self.jump_power;self.jump_power=1.
        self.prep=None
        self.transition=None
        self.turn_origin=None
        coyote=self.input_forgiveness and self.forgiveness.can_launch_coyote(self,surface)
        if self.support is not surface and not coyote:
            return
        self.forgiveness.invalidate('launch')
        self.offer=None
        self.elastic_at=None
        self.support=None
        self.launched=True
        self.recovery=0.
        self.launch_level=self.growth_level
        self.launch_power=power
        self.launch_count+=1
        self.growth_jumps+=1
        self.flight_started=self.time
        if bonus:
            self.elastic_count+=1
            self.tell('탄성 도약 성공')
        direction = -1 if view=='left' else 1
        self.vx,self.vy=launch_velocity(self.launch_level,speed,bonus,recovery,aim,direction,strength=self.launch_power)
        self.action='Jump'
        self.set_clip('elastic_release' if bonus else 'jump_release')
        self.flight_delay=self.duration(self.clip,'air_rise')
        self.flight_height,self.flight_range,self.flight_turns,self.flight_period=flight_plan(
            self.vx,self.vy,self.flight_delay,self.motion.track('flight_roll',view).duration,recovery and not bonus,wind=self.wind.acceleration)
        self.flight_rotation=self.flight_turns>0
        if self.growth_level!=self.launch_level:
            self.tell(f'성장 Lv{self.growth_level} · 다음 점프부터 추진력 증가')
        self._audio_commit('player.jump','C011',self.launch_count,bonus=bool(bonus),power=float(self.launch_power))
        if getattr(self,'presentation_fx',None) is not None:
            from presentation_hooks import launch
            launch(self,surface,bonus)

    def nearby(self,point,reach):
        return abs(self.y-point[1])<3 and abs(self.x-point[0])<=reach

    def in_reach(self,point,guide,reach):
        delta = point[0]-self.x
        return self.nearby(point,reach) and (abs(delta)<10 or (delta>0)==(guide=='right'))

    def socket(self,clip,seconds,marker):
        key=(clip,self.view,self.assets.tracks[clip,self.view].index(seconds))
        xy=self.assets.sample(key)[0][marker]['xy']
        px,py=self.assets.pivot
        return self.x+xy[0]-px,self.y+xy[1]-py

    def work_contact(self,clip,target,seconds,*,drift=0.):
        marker='mouth_marker' if clip=='feed_cycle' else 'interaction_work_socket_RF' if self.view=='right' else 'interaction_work_socket'
        x,y=self.socket(clip,seconds,marker)
        return hypot(x+drift-target[0],y-target[1])<=3.5

    def stance_range(self):
        markers,legs=self.assets.sample(('idle',self.view,0))
        offsets=[markers['foot_contact_'+leg]['xy'][0]-self.assets.pivot[0] for leg in legs]
        return self.support_bounds()[0]-min(offsets)+1,self.support_bounds()[1]-max(offsets)-1

    def work_candidate(self,key):
        """Use the same admission check for input and the ready color."""
        if self.support is None:
            return None,None,'지지한 상태에서 작업할 수 있습니다.'
        suffix='_right' if self.view=='right' else ''
        activate,collect='interact_activate'+suffix,'interact_collect'+suffix
        target=None
        if key in ('f','e'):
            choices=(('food','feed_cycle','feed_pre',.22),) if key=='f' else (
                ('beacon',activate,activate,.20),('collect',collect,collect,.20))
            for kind,contact,clip,seconds in choices:
                target=next((e for e in self.world.targets(kind)
                             if (self.world.food.eligible(e.key) if kind=='food' else not self.world.states[e.key])
                             and self.work_contact(contact,e.touch,seconds)
                             and (kind!='food' or self.world.food.reachable(e.key,self.support,True))),None)
                if target is not None:
                    break
            if target is None:
                return None,None,'대상 가까이에서 방향과 지지를 확인하세요.'
            target=target.kind if self.world.legacy else target.key
            tracks=(self.assets.tracks[name,self.view] for name in ('feed_pre','feed_cycle')) if key=='f' else (self.assets.tracks[clip,self.view],)
        elif key=='g':
            if self.view!='left' or not self.stable_feet(self.assets.groom):
                return None,None,'넓은 발판에서 왼쪽을 향하면 손질할 수 있습니다.'
            return 'groom',None,None
        elif key=='x':
            clip='attack_demo'
            tracks=(self.assets.tracks[clip,self.view],)
        else:
            return None,None,'대상 가까이에서 방향과 지지를 확인하세요.'
        if not all(self.stable_feet(track) for track in tracks):
            return None,None,'작업 자세를 지지할 넓은 발판이 필요합니다.'
        return clip,target,None

    def interaction_command(self):
        return self.interaction_selection()[0]

    def interaction_selection(self):
        """Resolve the contextual E binding and the object it refers to."""
        attack_ready = (self.run == 'Playing' and self.support is not None
                        and not self.prep and self.time >= self.hurt_until
                        and not (self.work and self.work['key'] == 'x')
                        and self.work_candidate('x')[2] is None)
        if attack_ready:
            from combat_shapes import attack_path
            from physics import segment_box
            path = attack_path(self)
            if self.pond:
                point = self.pond.counter_target(self, path)
                if point is not None:
                    return 'x', point
            if self.npcs:
                point = self.npcs.counter_target(self, path)
                if point is not None:
                    return 'x', point
            for entity in self.world.targets('shell'):
                x, y = entity.point
                if self.world.states[entity.key] and any(
                    segment_box(a, b, (x-19, y-18, x+19, y+3)) for a, b in zip(path, path[1:])
                ):
                    return 'x', entity.point
        for command in ('e', 'f'):
            clip, key, _ = self.work_candidate(command)
            if clip:
                return command, self.world.entity(key)
        mushroom = self.fungal_launch.candidate(self)
        if mushroom is not None:
            return 'fungal_launch', mushroom
        return 'g', None

    def ready_work(self):
        if (self.run!='Playing' or not self.support or self.prep or
                self.transition and self.transition_kind!='feed_return' or
                self.time<self.hurt_until or self.work and self.work['key']=='x'):
            return set()
        return {target for key in ('f','e') if (target:=self.work_candidate(key)[1])}

    def reject(self,text):
        self.tell(text)
        self.reject_until=self.time+.18

    def start_work(self,key):
        if not self.support or self.prep or self.time<self.hurt_until:
            if self.input_forgiveness and key in ('x','f') and not self.prep:
                self.forgiveness.queue(key,self.time)
                self.elastic_at=None
                return
            self.reject('지지한 상태에서 작업할 수 있습니다.')
            return
        if self.work and self.work['key']=='x':
            if self.input_forgiveness and key in ('x','f'):
                self.forgiveness.queue(key,self.time)
                self.elastic_at=None
                return
            self.reject('공격이 끝난 뒤 작업할 수 있습니다.')
            return
        self.cancel_jump_gauge()
        if self.transition and (self.transition_kind!='feed_return' or key in ('q','z')):
            self.pending_jump=False
            self.pending_work=key
            return
        if key in ('q','z'):
            full=key=='z'
            if full and (self.work or self.clip not in ('idle','walk','recovery_walk') or self.edge_pose):
                self.reject('안정된 대기 또는 보행 자세에서 회전할 수 있습니다.')
                return
            if not self.try_turn(full=full):
                self.reject('회전 자세를 지지할 넓은 발판이 필요합니다.')
                return
            self.notice_priority=False
            if full:
                self.vx=0.
                self.action='Idle'
            return
        clip,target,reason=self.work_candidate(key)
        if reason:
            self.reject(reason)
            return
        self.notice_priority=False
        from_feed=(self.work and self.work['key']=='f' or
                   self.transition and self.transition_kind=='feed_return')
        attack_entry=self.motion.feed_to_attack(self.visual(),self.view) if key=='x' and from_feed else None
        source=self.visual()
        entry=self.motion.feed_to_work(source,self.view,clip) if key in ('f','g') and from_feed else None
        if entry and key=='f' and source[0] in ('feed_pre','feed_cycle'):
            clip='feed_cycle'
        self.transition=None
        self.turn_origin=None
        self.pending_work=None
        self.edge_pose=None
        self.work={'key':key,'stage':clip,'age':0.,'started_at':self.time,'position':(self.x,self.y),'committed':False,
                   'target':self.world.entity(target).key if target is not None else None}
        if key=='x':self.physics.combat_input_revision+=1
        if target is not None and self.vx:
            # Keep normal coasting across portals when the socket stays in reach.
            drift=self.vx*abs(self.vx)/(2*1200)
            contact,when=('feed_cycle',.22) if key=='f' else (clip,.20)
            if not self.work_contact(contact,self.world.entity(target).touch,when,drift=drift):
                self.vx=0.
        if attack_entry:
            self.work['attack_entry']=attack_entry
        if entry:
            self.work['entry']=entry
        if self.clip in ('walk','recovery_walk') and self.was_walking:
            self.work.update(stage=self.motion.walk_stop(self.view,self.gait),next=clip)
        self.was_walking=False
        self.action='Combat' if key=='x' else 'Interact'
        self.set_clip(self.work['stage'])
        self.begin_heading_entry(.075,source)

    def begin_heading_entry(self,seconds,source):
        self.heading_entry=None
        if not self.directional_yaw or self.yaw_pose is None or not self.support:
            return
        track=self.motion.heading_entry(self.yaw_angle,self.view,seconds,source=source)
        if track and self.stable_feet(track):
            self.heading_entry=(track,self.time)

    def foot_offsets(self,track):
        return [markers['foot_contact_'+leg]['xy'][0]-self.assets.pivot[0]
                for cell in track.cells for markers,legs in (self.assets.sample(cell),) for leg in legs]

    def stable_feet(self,track):
        return self.support is not None and all(self.support_bounds()[0]<=self.x+offset<=self.support_bounds()[1] for offset in self.foot_offsets(track))

    def try_turn(self,*,full=False,entry=None):
        angle=None
        if self.directional_yaw and self.yaw_pose is not None and abs((self.yaw_angle+90)%180-90)>1e-6:
            angle=self.yaw_angle
            turn=self.motion.oblique_turn(self.visual(),angle,self.view,full)
        else:
            turn=self.motion.ground_turn(self.view,self.gait,self.was_walking,full=full,entry=entry,
                                         idle_time=self.visual_time if self.clip=='idle' else 0.)
        offsets=self.foot_offsets(turn[0])
        if not all(self.support_bounds()[0]<=self.x+offset<=self.support_bounds()[1] for offset in offsets):
            return False
        self.cancel_work()
        self.transition=turn
        self.transition_kind='turn'
        self.turn_origin=self.view
        self.turn_start_angle=angle
        self.turn_path=turn[0]
        self.turn_foot_offsets=(min(offsets,default=0.),max(offsets,default=0.))
        self.transition_time=0.
        self.full_turn=full
        self.edge_pose=None
        return True

    def steer_yaw(self,dt,inputs):
        if not self.directional_yaw:return
        if (not self.support or self.prep or self.work or self.transition or self.time<self.hurt_until
                or self.clip not in ('idle','walk','walk_start','recovery_walk','aim_up','aim_down',
                                     'aim_return_up','aim_return_down') and not self.clip.startswith('brake')):
            self.yaw_angle=0. if self.view=='right' else 180.
            self.yaw_pose=None
            self.yaw_turning=False
            self.yaw_detent_until=0.
            self.yaw_detent_direction=0
            return
        self.yaw_turning=False
        if self.yaw_pose is None:
            self.yaw_angle=360*(self.yaw_angle//360)+(0. if self.view=='right' else 180.)
        x=int('right' in inputs)-int('left' in inputs)
        y=int('up' in inputs)-int('down' in inputs)
        step=dt*360/self.motion.track('ground_spin','left').duration
        horizontal='left' in inputs or 'right' in inputs
        continuous='shift' in inputs and horizontal
        if 'shift' in inputs and not x:return
        if not continuous or x!=self.yaw_detent_direction:self.yaw_detent_until=0.
        detent=False
        if horizontal:
            if not x:return
            if not continuous:
                step=dt*180/WALK_HALF_TURN_SECONDS
                target=0. if x>0 else 180.
                delta=(target-self.yaw_angle+180)%360-180
                if abs(abs(delta)-180)<1e-7:delta=(x if self.yaw_w_arc else -x)*180.
                if abs(delta)<=step+1e-9:
                    angle=target+360*round((self.yaw_angle+delta-target)/360)
                else:
                    angle=self.yaw_angle+copysign(step,delta)
            elif self.time+1e-9<self.yaw_detent_until:
                angle=self.yaw_angle
            else:
                angle=self.yaw_angle+x*step
                boundary=180*(floor((self.yaw_angle+1e-7)/180)+1 if x>0 else ceil((self.yaw_angle-1e-7)/180)-1)
                if x*(angle-boundary)>=-1e-7:
                    angle=boundary
                    detent=True
        else:
            if not y:return
            target=90. if y>0 else 270.
            delta=(target-self.yaw_angle+180)%360-180
            if delta==-180:delta=180
            angle=self.yaw_angle+copysign(min(abs(delta),step),delta)
        if abs(angle-self.yaw_angle)>1e-7 and abs(self.aim_display)>1e-7:
            angle=self.yaw_angle
            detent=False
        pose=self.motion.yaw_cell(angle)
        markers,legs=self.assets.sample(pose)
        if not all(self.support_bounds()[0]<=self.x+markers['foot_contact_'+leg]['xy'][0]-self.assets.pivot[0]<=self.support_bounds()[1] for leg in legs):return
        if detent:
            self.yaw_detent_until=self.time+YAW_DETENT_SECONDS
            self.yaw_detent_direction=x
        self.yaw_turning=continuous or abs((target-angle+180)%360-180)>1e-7
        if horizontal and not continuous and not self.yaw_turning and abs(angle-self.yaw_angle)>1e-7:
            self.yaw_w_arc=False
        self.yaw_angle=angle
        facing=cos(radians(angle))
        if abs(facing)>1e-7:self.view='right' if facing>0 else 'left'
        # Ctrl permits continued rotation; ordinary A/D settles on its left/right heading.
        self.yaw_pose=pose

    def end_work(self):
        if self.work and self.work['key']=='f' and self.support:
            track=self.motion.feed_return(self.visual())
            self.cancel_work('completed')
            self.transition=(track,self.view) if track else None
            self.transition_kind='feed_return'
            self.transition_time=0.
            self.turn_origin=None
        else:
            self.cancel_work('completed')

    def work_tick(self,dt):
        task=self.work
        target=self.world.entity(task['target']) if task['target'] is not None else None
        key,stage=task['key'],task['stage']
        previous=task['age']
        old_position=task['position']
        task['position']=(self.x,self.y)
        task['age']=max(0.,self.time-task['started_at'])
        age=task['age']
        self.visual_time=age
        if entry:=task.get('entry'):
            if age+1e-9>=entry.duration:
                task.pop('entry')
                task.update(age=0.,started_at=self.time)
                self.set_clip(stage)
            return
        if task.get('next'):
            if age+1e-9>=self.duration(stage):
                task.update(stage=task.pop('next'),age=0.,started_at=self.time)
                self.set_clip(task['stage'])
            return
        if key=='f' and not self.world.food.reachable(target.key,self.support,self.work_contact('feed_cycle',target.touch,.22)):
            if self.world.states[target.key]:
                self.tell('먹이와 거리가 벌어졌습니다. 가까이에서 E를 다시 누르세요.')
            self.end_work()
            return
        if stage=='feed_cycle':
            if age+1e-9>=.22 and not task['committed']:
                task['committed']=True
                token=self.world.food.reserve(target.key,reachable=True)
                if not self.world.food.commit(token,reachable=self.world.food.reachable(
                        target.key,self.support,self.work_contact('feed_cycle',target.touch,.22))):
                    self.end_work()
                    return
                self.bites+=1
                self.tell(f'섭식 · 먹이 {self.world.states[target.key]}회분 남음')
                self._audio_commit('resource.consume',str(target.key),self.bites,seq=self.bites)
                if getattr(self,'presentation_fx',None) is not None:
                    from presentation_hooks import work_commit
                    work_commit(self,'consume',target,loop=self.bites)
            if age+1e-9>=self.duration(stage):
                task.update(age=max(0.,age-self.duration(stage)),started_at=task['started_at']+self.duration(stage),committed=False)
                self.visual_time=task['age']
        elif key=='e' and not task['committed'] and age+1e-9>=.20:
            task['committed']=True
            if stage.startswith('interact_activate') and self.work_contact(stage,target.touch,age):
                previous=self.world.states[target.key]
                self.world.states[target.key]=True
                self.tell('중간 등불을 켰습니다.')
                if self.world.landed(self.support):self.checkpoint=True
                if not previous:
                    self._audio_commit('progress.confirm',str(target.key),0,variant='beacon',anchor=target.key)
                    if getattr(self,'presentation_fx',None) is not None:
                        from presentation_hooks import work_commit
                        work_commit(self,'beacon',target)
            if stage.startswith('interact_collect') and self.work_contact(stage,target.touch,age):
                previous=self.world.states[target.key]
                self.world.states[target.key]=True
                self.tell('잎 위의 씨앗을 수집했습니다.')
                if not previous:
                    self._audio_commit('resource.collect',str(target.key),0,seq=1)
                    if getattr(self,'presentation_fx',None) is not None:
                        from presentation_hooks import work_commit
                        work_commit(self,'collect',target)
            if not self.world.states[target.key]:
                self.tell('접점에서 벗어났습니다. 가까이에서 E를 다시 누르세요.')
        elif key=='x' and not task['committed']:
            start,end=max(previous,ATTACK_ACTIVE[0]),min(age,ATTACK_ACTIVE[1])
            if start<end:
                self._audio_commit('combat.swing','C011',self.physics.combat_input_revision)
                # Fixed two-direction game trajectory; display view/scale does not set hits.
                direction=-1 if self.view=='left' else 1
                def point(t):
                    u=(t-ATTACK_ACTIVE[0])/(ATTACK_ACTIVE[1]-ATTACK_ACTIVE[0])
                    fraction=(t-previous)/(age-previous)
                    x=old_position[0]+(self.x-old_position[0])*fraction
                    y=old_position[1]+(self.y-old_position[1])*fraction
                    return x+direction*(29.55-.55*u),y-11.66-7.92*min(1,u*2)
                self.attack_probe=(point(start),point(end))
                for target in self.world.targets('shell'):
                    x,y=target.point
                    box=(x-19,y-18,x+19,y+3)
                    intersects=self.world.states[target.key] and segment_box(point(start),point(end),box,include_end=end<ATTACK_ACTIVE[1])
                    if self.world.states[target.key]:
                        from combat_shapes import record_probe
                        shell_rows=[{'part_id':'shell','role':'Hurt','kind':'poly','vertices':[(box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])]}]
                        record_probe(self,point(start),point(end),.5,target=target.key,hit=bool(intersects),rows=shell_rows)
                    if intersects:
                        task['committed']=True
                        task['target']=target.key
                        self.attack_hits+=1
                        self.world.states[target.key]=False
                        self.tell('가시 껍질을 부쉈습니다.')
                        self._audio_commit('object.shell_break',str(target.key),self.physics.combat_input_revision,seq=self.attack_hits)
                        if getattr(self,'presentation_fx',None) is not None:
                            from presentation_hooks import attack_hit
                            attack_hit(self,target.key,point(end),broken=True)
                        break
                if not task['committed']:
                    from combat_shapes import world_rows
                    targets={}
                    if self.pond:targets['C261']=world_rows(self.pond.hurt_rows(),self.pond.mouth)
                    if self.npcs:
                        targets.update((actor.code,world_rows(self.npcs.motion.hurt_rows(actor),(actor.x,actor.y))) for actor in self.npcs.actors.values())
                    fractions=((start-previous)/(age-previous),(end-previous)/(age-previous))
                    self.pending_strike=(task,point(start),point(end),targets,fractions,end<ATTACK_ACTIVE[1])
        duration=self.assets.groom.duration if stage=='groom' else self.duration(stage,'feed_cycle' if stage=='feed_pre' else None)
        if age+1e-9>=duration and stage!='feed_cycle':
            if stage=='feed_pre':
                task.update(stage='feed_cycle',age=0.,started_at=self.time,committed=False)
                self.set_clip('feed_cycle')
            else:
                self.cancel_work()
                self.set_clip('idle')

    def resolve_strike(self):
        pending=self.pending_strike;self.pending_strike=None
        if pending is None:return
        task,a,b,previous,fractions,include_end=pending
        if self.work is not task or task['committed'] or self.run!='Playing' or getattr(self,'hp',100)<=0:return
        from combat_shapes import moving_hit,world_rows,record_probe,ATTACK_RADIUS
        from spider_combat import cut_web
        if cut_web(self, a, b, ATTACK_RADIUS, include_end=include_end):
            task['committed'] = True
            self.attack_hits += 1
            return
        hits=[]
        for code,old in previous.items():
            if code=='C261':
                actor=self.pond;eligible=actor.phase=='attack' and not actor.repelled
                current=world_rows(actor.hurt_rows(),actor.mouth)
            else:
                actor=self.npcs.actors[code];eligible=self.time>=actor.hurt_until
                current=world_rows(self.npcs.motion.hurt_rows(actor),(actor.x,actor.y))
            result=moving_hit(a,b,old,current,fractions) if eligible else None
            if result and (include_end or result[0]<1.-1e-12):hits.append((result[0],code,actor,result[1]))
            else:record_probe(self,a,b,ATTACK_RADIUS,target=code,rows=current)
        if not hits:return
        toi,code,actor,rows=min(hits,key=lambda x:(x[0],x[1]))
        if code=='C261':
            if not actor.apply_counter(self):return
        else:
            from combat_runtime import apply_counter
            if not apply_counter(actor, self):return
        task['committed']=True;self.attack_hits+=1
        self._audio_commit('combat.impact',code,self.physics.combat_input_revision,seq=self.attack_hits,
                           material='hard' if code in ('C231','C241','C251','C271') else 'body',toi=float(toi))
        record_probe(self,a,b,ATTACK_RADIUS,target=code,hit=True,rows=rows,fraction=fractions[0]+(fractions[1]-fractions[0])*toi)
        if getattr(self,'presentation_fx',None) is not None:
            from presentation_hooks import attack_hit
            attack_hit(self,code,(a[0]+(b[0]-a[0])*toi,a[1]+(b[1]-a[1])*toi),
                       toi=STEP*(fractions[0]+(fractions[1]-fractions[0])*toi))
        self.tell('물고기를 물러나게 했습니다.' if code=='C261' else '천적을 물러나게 했습니다.')

    def hit(self,target=None,*,fish_x=None,npc_x=None,source_code=None):
        if getattr(self, 'hp', 100) <= 0:return
        self.forgiveness.invalidate('hurt')
        if self.time >= self.hit_until:
            from health_ui import damage_hp
            damage_hp(self, self.time, source_code or ('C261' if fish_x is not None else 'hazard'))
        self._audio_commit('player.hurt','C011',self._next_audio_seq(),
                           cause='fish' if fish_x is not None else 'npc' if npc_x is not None else 'shell')
        if getattr(self,'presentation_fx',None) is not None:
            from presentation_hooks import hit
            hit(self,target,fish_x,npc_x)
        self.cancel_jump_gauge();self.space_pressed=False;self.space_started=None
        self.heading_entry=None
        name='hit_ground' if self.support else 'hit_air'
        self.cancel_work('hurt')
        self.transition=None
        self.turn_origin=None
        self.pending_work=None
        self.pending_jump=False
        self.flight_rotation=False
        self.edge_pose=None
        self.prep=None
        self.offer=None
        self.hurt_until=self.time+.36
        self.hit_until=self.time+.85
        if npc_x is not None:
            self.vx=-160 if self.x<=npc_x else 160
        elif fish_x is not None:
            self.vx=-160 if self.x<=fish_x else 160
        else:
            self.vx=-160 if self.x<(target.point[0] if target is not None else self.course.shell[0]) else 160
        self.vy=-165
        self.support=None
        self.set_clip(name)
        self.tell('천적의 공격을 받았습니다. 도약해 거리를 벌리세요.' if npc_x is not None else
                  '물고기에게 습격당했습니다. 물결 경고가 보이면 Space로 피하세요.' if fish_x is not None else
                  '가시에 부딪혔습니다. F로 껍질을 부술 수 있습니다.' if self.directional_yaw else
                  '가시에 부딪혔습니다. X로 껍질을 부술 수 있습니다.')

    def lose_support(self):
        previous=self.support
        self.cancel_jump_gauge()
        self.support=None
        earlier=self.prep is not None
        self.prep=None
        self.offer=None
        self.cancel_work('support_lost')
        self.transition=None
        self.turn_origin=None
        self.pending_work=None
        self.pending_jump=False
        self.edge_pose=None
        self.launched=False
        self.action='Jump'
        self.set_clip('fall_unlaunched_charged' if earlier else 'fall_unlaunched')
        if self.input_forgiveness:
            self.forgiveness.record_walk_off(self,previous)

    def collide(self,dt):
        previous_x=self.x
        previous_y=self.y
        had_support=self.support is not None
        if self.support is None:
            ax,ay=self.wind.acceleration
            self.vx+=ax*dt;self.vy+=ay*dt
        pre_vx=self.vx
        result=self.physics._move_character('C011',position=(self.x,self.y),velocity=(self.vx,self.vy),grounded=self.support,dt=dt)
        self.x,self.y,self.vx,self.vy=result.x,result.y,result.vx,result.vy
        if result.support_lost:self.lose_support()
        if result.contact:
            if result.impact<0:self.flight_rotation=False
            elif result.support_ref:self.landing(result.contact,result.impact)
        if self.input_forgiveness and not had_support and self.support is None:
            nudged=corner_nudge(self,previous_x,previous_y,self.course.platforms,max_nudge=self.forgiveness.corner_nudge_px)
            if nudged is not None:
                nx,platform=nudged
                impact=max(result.impact,self.vy)
                centre=.5*(platform.x0+platform.x1)
                self.x=nx
                self.vx=pre_vx if (nx<centre and pre_vx>=0) or (nx>centre and pre_vx<=0) else 0.
                self.landing(platform,impact)
                old=self.physics._snapshots.get('C011')
                if old is not None:
                    from dataclasses import replace
                    ref=self.physics._support_ref(platform,self.x,self.y)
                    self.physics._snapshots['C011']=replace(
                        old,x=self.x,y=self.y,vx=self.vx,vy=self.vy,
                        contact=platform,impact=impact,support_lost=False,
                        support_ref=ref,normal=ref.normal)
                    self.physics.reindex_actor('C011',(self.x,self.y))
        return abs(self.x-previous_x)

    def landing(self,platform,impact):
        self.forgiveness.clear_coyote('landed')
        self.landings[platform]=(self.time,self.x,impact)
        if self.water:
            self.water_landing_seq+=1
            self.water.landing(self.world.platform_ids[id(platform)],self.x,impact,self.water_landing_seq)
        self.support=platform
        self.y=float(self.physics._surface(platform).support_height(self.x))
        self.physics.landing_impulse(platform,(self.x,self.y),impact)
        self._audio_commit('player.land','C011',self._next_audio_seq(),
                           platform_id=self.world.platform_ids[id(platform)],impact=float(impact))
        if getattr(self,'presentation_fx',None) is not None:
            from presentation_hooks import landing
            landing(self,platform,impact)
        self.vy=0.
        if self.action!='Idle':self.action='Jump'
        self.launched=False
        self.flight_rotation=False
        self.transition=None
        self.turn_origin=None
        self.pending_work=None
        self.edge_pose=None
        self.recovery=.27 if impact>370 else .19
        self.set_clip('land_hard' if impact>370 else 'land_soft')
        self.offer=(platform,self.time) if platform.kind=='elastic' else None
        if self.world.landed(platform):
            self.checkpoint=True
        if self.offer and self.elastic_at is not None and self.time-self.elastic_at<=PRE_WINDOW and self.time>=self.hurt_until:
            direction=int('right' in self.held)-int('left' in self.held)
            if direction:self.view='right' if direction>0 else 'left'
            self.aim=int('up' in self.held)-int('down' in self.held)
            self.request_prep(True)
        self.elastic_at=None

    def step(self,dt=STEP,on_input=None):
        if getattr(self,'presentation_fx',None) is not None:
            from presentation_hooks import step
            return step(self,dt,on_input,self._step_with_contacts)
        return self._step_with_contacts(dt,on_input)

    def _step_with_contacts(self,dt=STEP,on_input=None):
        self.audio_commits.clear()
        if self.run == 'Playing' and getattr(self, 'hp', 100) <= 0:
            self._step_dying(dt)
            return
        if self.heading_entry and (self.time-self.heading_entry[1]>=self.heading_entry[0].duration or not self.support):
            self.heading_entry=None
        if self.run=='Playing':self.attack_probe=None;self.pending_strike=None
        self.combat_dt=dt
        previous=(self.x,self.y)
        epoch=self.world.run_epoch
        playing=self.run=='Playing'
        self._step(dt,on_input)
        if self.run == 'Playing' and getattr(self, 'hp', 100) <= 0:
            self._step_dying(0.)
            return
        if playing and self.run=='Playing' and self.world.run_epoch==epoch:
            self.world.advance(previous,(self.x,self.y))
            step_contacts(self,previous)
            step_leaf_contacts(self)
            fx_contacts=None
            if self.pond:
                art=getattr(self.pond,'fx_art',getattr(self.pond,'art',None))
                previous_fx=getattr(self.pond,'fx_previous_pose',None) if self.water and art else None
                if previous_fx is None and self.water and art:previous_fx=art.surface_contact_pose(self.pond)
                self.pond.step(self,dt)
                if hasattr(self.pond, 'drain_events'):
                    from combat_runtime import fish_events
                    fish_events(self, self.pond.drain_events())
            if self.npcs:self.npcs.step(self,dt)
            self.resolve_strike()
            if self.pond:
                if self.water and art:
                    current_fx=art.surface_contact_pose(self.pond)
                    self.pond.fx_previous_pose=current_fx
                    fx_contacts=(previous_fx,current_fx,self.pond.action,self.pond.cycle)
                if hasattr(self.pond,'art'):
                    if self.contact_diagnostics:self.pond.art.sample_actor(self.pond)
                    rows = self.pond.art.collision_rows(self.pond,detailed=self.contact_diagnostics) if self.pond.hp > 0 else []
                    self.physics.submit_commands('C261',position=self.pond.mouth,velocity=(0.,0.),shapes=rows)
            cell=self.visual()
            profile=":".join(map(str,cell))
            rows=getattr(self.assets,"collision_profiles",{}).get(profile)
            self.physics_coverage["part_query_ticks" if rows else "root_query_ticks"]+=1
            if rows is None:
                profile="root"
                rows=[{"part_id":"root","role":"Hurt","kind":"capsule",
                       "a":(0,-CAP_HEIGHT+CAP_RADIUS),"b":(0,-CAP_RADIUS),"radius":CAP_RADIUS}]
            if not self.contact_diagnostics:
                # The two stable Hurt capsules have this exact union. Other parts are QA queries.
                profile='gameplay_hurt'
                rows=[{"part_id":"Body","role":"Hurt","kind":"capsule",
                       "a":(0,-CAP_HEIGHT+CAP_RADIUS),"b":(0,-CAP_RADIUS),"radius":CAP_RADIUS}]
            self.physics.submit_commands("C011",position=(self.x,self.y),velocity=(self.vx,self.vy),
                                         shapes=rows if profile!=self.physics_profile else None)
            self.physics_profile=profile
            if self.support is None:
                from dataclasses import replace
                old=self.physics._snapshots.get('C011')
                if old:self.physics._snapshots['C011']=replace(old,support_ref=None)
            self.physics.step_world(dt,collect_events=False,contact_actors=None if self.contact_diagnostics else ())
            state=self.physics._snapshot('C011')
            before_carry=(self.x,self.y)
            self.x,self.y=state.position
            if self.support is not None and state.support_ref is None:self.lose_support()
            self.world.advance(before_carry,state.position)
            if self.npcs:self.npcs.carry_supports(self.physics)
            if self.contact_diagnostics:
                claws=[a['part_id'] for a in rows if a['part_id'].startswith('Leg_') and a['part_id'].endswith('_Claw')]
                targets=[b['part_id'] for b in rows if b['part_id'].startswith('Antenna_') or b['part_id']=='Furca']
                allowed=[(a,b) for a in claws for b in targets]
                candidates=self.physics.query_self('C011',allowed)
                profiles=self.assets.collision_profiles
                self.physics_self_contacts=tuple(q for q in candidates if not hasattr(profiles,'overlap') or profiles.overlap(cell,q[0],q[1]))
                self.physics_foot_contacts=tuple((tag,self.physics.query_segment((point[0],point[1]-1.),(point[0],point[1]+1.)))
                    for tag,point in profiles.foot_probes(cell,(self.x,self.y))) if hasattr(profiles,'foot_probes') and self.support else ()
            else:
                self.physics_self_contacts=();self.physics_foot_contacts=()
            if self.water:
                support=self.world.platform_ids.get(id(self.support)) if self.support else None
                if getattr(self,'presentation_fx',None) is not None:
                    from presentation_hooks import before_water
                    before_water(self)
                self.water.step(dt,support=support,foot=self.x,support_height=self.y if support else None,
                    external=(self.world.run_epoch,self.time,self.x,self.y,cell),fx_contacts=fx_contacts)
            if self.jump_gauge_at is not None:
                if self.support is None:self.cancel_jump_gauge()
                else:self.action='JumpGauge'
            self.fungal_launch.step(self,dt)

    def _step_dying(self, dt):
        from death_runtime import step as step_death
        if not self.dying:
            self.close_input()
            self.fungal_launch.cancel()
            self.pending_strike = None
            self.vx = self.vy = 0.
            self.set_clip('hit_ground' if self.support else 'hit_air')
            self._audio_commit('player.dying', 'C011', self._next_audio_seq(), variant='collapse')
        self.time += dt
        self.visual_time += dt
        self.life_tree.tick(('HP0',))
        step_death(self, self, dt)
        self.action = 'Dying'
        if self.dead:
            self.run = 'Failed'
            self.notice = 'HP 0 · R to retry'
            self.notice_until = self.time+10.

    def _step(self,dt=STEP,on_input=None):
        if self.run=='Paused':
            return
        inputs=self.held
        if self.directional_yaw:
            inputs=set(self.held)
            for axis in ({'left','right'},{'up','down'}):
                if not inputs & axis:inputs.update(self.input_presses & axis)
            inputs.update(self.input_presses & {'shift','run'})
        self.input_presses.clear()
        self.visual_time+=dt
        if self.run=='Playing':self.time+=dt
        if self.transition:
            self.transition_time+=dt
            if self.transition_time+1e-9>=self.transition[0].duration and not self.prep:
                self.view=self.transition[1]
                if self.turn_origin and self.turn_start_angle is not None:
                    self.yaw_angle=self.turn_start_angle if self.view==self.turn_origin else (0. if self.view=='right' else 180.)
                    self.yaw_pose=self.motion.yaw_cell(self.yaw_angle)
                self.transition=None
                self.turn_origin=None
                self.was_walking=False
                self.set_clip('idle')
                if self.pending_jump:
                    power=self.jump_power
                    self.pending_jump=False
                    self.jump_source=None
                    self.jump_request(power)
                key=self.pending_work
                self.pending_work=None
                if key and (key not in ('f','g') or key in self.held):
                    self.start_work(key)
        if self.edge_pose:self.edge_time+=dt
        if self.run!='Playing':
            return
        self.recovery=max(0.,self.recovery-dt)
        if self.offer and self.time-self.offer[1]>POST_WINDOW:
            self.offer=None
        direction=int('right' in inputs)-int('left' in inputs)
        if self.transition and self.turn_origin and direction and not self.full_turn:
            target='right' if direction>0 else 'left'
            if target!=self.transition[1]:
                track=self.transition[0]
                index=track.index(self.transition_time)
                current=track.cells[index]
                original=self.turn_path
                index=original.cells.index(current) if current in original.cells else 0
                if target==self.turn_origin:
                    cells=tuple(reversed(original.cells[:index+1]))
                    if self.turn_start_angle is None:cells+=(('idle',target,0),)
                else:
                    cells=original.cells[index:]
                self.transition=(Track(cells,[.024]*len(cells),False),target)
                self.transition_time=0.
        aim=int('up' in inputs)-int('down' in inputs)
        old_aim=self.aim
        if self.support and not self.prep:
            self.aim=aim
        braking='shift' in inputs
        self.balancing=False
        if (self.support and not direction and not self.work and not self.prep and not inputs
                and not self.transition and self.time>=self.hurt_until):
            lo,hi=self.stance_range()
            if lo<=hi and (self.x<lo-.2 or self.x>hi+.2):
                direction=1 if self.x<lo else -1
                self.balancing=True
        self.steer_yaw(dt,inputs)
        if self.directional_yaw:
            if self.yaw_pose is None or not self.support or self.prep or self.work or self.transition:
                self.aim_display=0.
            else:
                aligned=abs((self.yaw_angle+90)%180-90)<1e-7
                target=self.aim if aligned and not self.yaw_turning and ('left' in inputs or 'right' in inputs) else 0.
                side=self.aim_display if self.aim_display else target
                duration=self.motion.track('aim_up' if side>0 else 'aim_down',self.view).duration
                if self.yaw_turning:duration*=.5
                self.aim_display=approach(self.aim_display,target,dt/duration)
        if self.support and self.time>=self.hurt_until and not self.prep:
            landing_pose=self.clip in ('land_soft','land_hard','recovery_start','respawn') and self.visual_time<self.duration(self.clip)
            move_entry=None
            if direction and not braking and self.transition and self.transition_kind=='feed_return':
                move_entry=self.motion.feed_to_move(self.visual())
                self.transition=None
                self.set_clip('idle')
            if direction and not self.work and not self.transition and not landing_pose:
                target='right' if direction>0 else 'left'
                turned=not self.directional_yaw and target!=self.view and self.try_turn(entry=move_entry)
                if move_entry and not turned:
                    self.transition=(move_entry,self.view)
                    self.transition_kind='feed_move'
                    self.transition_time=0.
            spinning=self.transition and self.turn_origin and self.full_turn
            speed=direction*self.walk_speed*(2. if 'run' in inputs else 1.)*(.55 if self.recovery else 1.) if not self.work and not braking and not spinning else 0.
            if self.balancing:
                speed=direction*min(abs(speed),abs((lo if direction>0 else hi)-self.x)/dt)
            reversing=self.walk_speed!=WALK_SPEED and self.vx*speed<0
            self.vx=approach(self.vx,speed,dt*(1700 if braking or reversing else 760 if speed else 1200))
            if self.transition and self.turn_origin:
                lo,hi=self.turn_foot_offsets
                end=self.x+self.vx*dt
                if not (self.support_bounds()[0]<=end+lo and end+hi<=self.support_bounds()[1]):
                    self.vx=0.
        from combat_runtime import update_effects, constrain
        update_effects(self, dt)
        constrain(self, dt)
        moved=self.collide(dt)
        left,right,bottom=self.course.fail_bounds
        if self.y>bottom or self.x<left or self.x>right:
            from stage_world import POND_SPAN
            if self.y>bottom and POND_SPAN[0]<=self.x<=POND_SPAN[1]:
                self._audio_commit('player.dying', 'C011', 0, variant='drown')
            self.run='Failed'
            self.close_input()
            self.set_clip('failed')
            return
        if self.time>=self.hit_until:
            for target in self.world.targets('shell'):
                if self.world.states[target.key] and abs(self.x-target.point[0])<19 and abs(self.y-target.point[1])<10:
                    self.hit(target)
                    break
        if on_input is not None:
            on_input()
            requested=int('right' in self.held)-int('left' in self.held)
            if requested or not self.balancing or self.held:direction=requested
            braking='shift' in self.held
        self.advance_jump_gauge()
        if self.prep and self.time+1e-9>=self.prep[0]:
            self.launch()
        if self.support and self.work:
            if self.work['key']=='g' and not self.stable_feet(self.assets.groom):
                self.cancel_work()
            else:
                self.work_tick(dt)
        if self.input_forgiveness:
            step_forgiveness(self)
        if (self.support and self.support.kind=='goal' and self.world.level_id==self.world.final_level_id
                and self.world.goal_ready() and abs(self.vx)<1 and self.course.goal_span[0]<self.x<self.course.goal_span[1]):
            self.goal_hold+=dt
            if self.goal_hold>=.20:
                self.run='Cleared'
                self.world.completed_stages.add(self.world.stage_id)
                self.close_input()
                self.set_clip('goal')
                return
        else:
            self.goal_hold=0.
        if self.prep or self.work:
            return
        if self.transition:
            self.was_walking=False
            spinning=self.turn_origin and self.full_turn
            self.action='Walk' if not spinning and (direction or 'left' in self.held and 'right' in self.held) else 'Idle'
            return
        if not self.support:
            if self.action!='Idle':self.action='Jump'
            if self.time<self.hurt_until:
                return
            if self.clip in ('jump_release','elastic_release') and self.visual_time<self.duration(self.clip,'air_rise'):
                return
            if self.clip in ('fall_unlaunched','fall_unlaunched_charged') and self.visual_time<self.duration(self.clip):
                return
            name='air_rise' if self.vy<-38 else 'air_apex' if self.vy<42 else 'air_fall'
            if self.clip!=name:
                self.set_clip(name)
            return
        if self.clip in ('land_soft','land_hard'):
            if self.visual_time<self.duration(self.clip,'recovery_start'):
                return
            self.set_clip('recovery_start')
        if self.clip in ('recovery_start','respawn') and self.visual_time<self.duration(self.clip):
            return
        if self.action=='Jump' and not direction:
            self.set_clip('recovery_start',self.duration('recovery_start'))
            return
        walking = moved>.015 and bool(direction) and not braking
        if walking and self.edge_pose and direction!=(-1 if self.view=='left' else 1):
            # Walk inward on the remaining stance until the turn is supported.
            self.action='Walk'
            return
        if not walking and not self.was_walking and self.clip in ('idle','aim_up','aim_down'):
            lo,hi=self.stance_range()
            name='edge_'+('left' if self.x<lo else 'right')+'_'+self.view if self.x<lo or self.x>hi else None
            if name and self.aim:name+='_aim_'+('up' if self.aim>0 else 'down')
            if name!=self.edge_pose:self.edge_pose=name;self.edge_time=0.
        else:self.edge_pose=None
        if walking:
            self.action='Walk'
            cycle=self.assets.tracks['walk',self.view].duration
            advance=moved*cycle/self.stride
            if self.directional_yaw:
                advance=min(advance,1.5*dt)
            self.gait=(self.gait+advance)%cycle
            if not self.was_walking and not self.recovery:
                self.set_clip('walk_start')
            elif self.clip!='walk_start' or self.visual_time>=self.duration('walk_start'):
                self.set_clip('recovery_walk' if self.recovery else 'walk',self.gait)
        elif self.was_walking:
            self.set_clip(self.motion.walk_stop(self.view,self.gait))
        elif self.clip.startswith('brake') and self.visual_time<self.duration(self.clip):
            pass
        else:
            self.action='Walk' if 'left' in self.held and 'right' in self.held else 'Idle'
            if self.recovery and self.clip in ('land_soft','land_hard','recovery_start'):
                name='recovery_start'
            elif self.aim:
                name='aim_up' if self.aim>0 else 'aim_down'
            elif old_aim:
                name='aim_return_up' if old_aim>0 else 'aim_return_down'
            elif self.clip.startswith('aim_return') and self.visual_time<self.duration(self.clip):
                name=self.clip
            else:
                name='idle'
            if self.clip!=name:
                self.set_clip(name)
        self.was_walking=walking
