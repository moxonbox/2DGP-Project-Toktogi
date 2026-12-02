"""C261 behavior inputs from its target, the waterline and authored sprite markers."""
from combat_shapes import FISH_REACH
from math import isfinite, pi, sin

from asset_behaviors import AssetBehavior
from habitat_npcs import body_distance
from motion_extras import HalfTurn
from pond import Pond


class HabitatFish(Pond):
    def __init__(self, world, asset_root, **settings):
        self.tree = AssetBehavior.load('C261', asset_root / 'C')
        super().__init__(world, **settings)

    def reset(self):
        super().reset()
        self.target_x = self.active_span[0] + 90
        self.mouth = self.target_x, self.water_y + 40
        self.body_y = self.mouth[1]
        self.facing = 1
        self.turn = HalfTurn()
        self.turn_center = None
        self.turn_start_x = None
        self.reentries = 0
        self.school_x = self.active_span[0] + 62
        self.school_ready = 8.
        self.events = []
        self.combat_mode = None
        self.bumped = False
        self.launch_x = self.target_x
        self.warning_duration = self.warning_seconds
        self.choose('유영공간')

    def drain_events(self):
        events, self.events = self.events, []
        return events

    def emit(self, kind, strength):
        self.events.append(dict(type=kind, x=self.target_x, y=self.water_y,
                                strength=strength, cycle=self.cycle))

    def intercept(self, game, delay=0.):
        """Find a reachable intersection with the player's ballistic body center."""
        from physics import CAP_HEIGHT, GRAVITY
        low, high = self.active_span
        vx, vy = getattr(game, 'vx', 0.), getattr(game, 'vy', 0.)
        for i in range(1, 65):
            t = self.attack_seconds * i / 64
            horizon = delay + t
            px = game.x + vx * horizon
            py = game.y - CAP_HEIGHT / 2 + vy * horizon + .5 * GRAVITY * horizon ** 2
            fish_y = self.water_y - 3 - 162 * sin(pi * t / self.attack_seconds) + 24 * t / self.attack_seconds
            if (low <= px <= high and abs(py - fish_y) < FISH_REACH
                    and abs(px - self.mouth[0]) <= 190 * delay + 300 * t):
                return px, t
        return None

    def choose(self, *facts):
        self.facts = set(facts)
        self.intent = self.tree.tick(self.facts)
        self.action = {'lead_breach': 'surface_snap', 'bump_leaf': 'surface_rise'}.get(self.intent, self.intent)
        return self.action

    def marker_depth(self, action, progress):
        if not hasattr(self,'art'):
            return 28.
        phase,u=self.display_phase(action,progress)
        return self.art.body_delta(action,u,self.facing,phase)[1]

    def display_phase(self,action,u):
        if self.phase=='warn' and action=='surface_rise':
            return ('pre',u/.18) if u<.18 else ('mid',(u-.18)/.82)
        if self.phase=='recover' and action in ('surface_submerge','evade_or_dive','swallow'):
            if u<.14:return 'pre',u/.14
            if u>=.85:return 'end',(u-.85)/.15
            return 'mid',(u-.14)/.71
        return 'mid',u

    def set_mouth(self, x, y):
        self.mouth = x, y
        self.body_y = y + self.marker_depth(self.action, self.clip_u)

    def recover(self, kind='submerge'):
        self.phase, self.kind, self.age = 'recover', kind, 0.
        self.target_x, self.return_y = self.mouth

    def steer(self, desired, dt, evade):
        if desired==self.facing and not self.turn.origin:
            return False
        if self.turn_center is None:
            dx,dy = self.art.body_delta(self.action,self.clip_u,self.facing)
            self.turn_center = self.mouth[0]+dx,self.mouth[1]+dy
            self.turn_start_x = self.mouth[0]
        self.facing,_ = self.turn.step(self.facing,desired,dt)
        cx,cy = self.turn_center
        if self.turn.origin:
            self.choose('방향전환')
            markers = self.art.turns.markers(self.turn)
            mouth = markers['mouth_tip']['xy']
            body = markers['body_ref']['xy']
            mouth_x = cx+mouth[0]-body[0]
            clamped_x = max(self.active_span[0],min(self.active_span[1],mouth_x))
            self.turn_center = cx + clamped_x - mouth_x,cy
            self.mouth = clamped_x,cy+mouth[1]-body[1]
            self.body_y = cy
        else:
            self.choose('유영공간')
            dx,dy = self.art.body_delta(self.action,0.,self.facing)
            self.u = 0.
            self.set_mouth(cx-dx,cy-dy)
            self.turn_center = None
            self.turn_start_x = None
            if evade:
                self.recover('evade')
        return True

    def step(self, game, dt, *, airborne=None, floating_leaf=None, surface_vibration=None):
        if not isfinite(dt) or dt < 0:
            raise ValueError('Pond dt must be finite and nonnegative.')
        if self.world.run_epoch != self.run_epoch:
            self.reset()
        if game.run != 'Playing' or dt <= 0:
            return
        if self.step_dying(game, dt):return
        self.time += dt
        self.age += dt
        x, y = self.mouth
        low, high = self.active_span
        distance = abs(game.x - (x if self.turn_start_x is None else self.turn_start_x))
        in_pond = low <= game.x <= high
        sees = in_pond and distance < 220 and abs(game.y - self.water_y) < 180
        threat = sees and game.action == 'Combat' and distance < 95
        support = getattr(game, 'support', None)
        if airborne is None:
            airborne = support is None
        if floating_leaf is None:
            key = getattr(self.world, 'platform_ids', {}).get(id(support))
            floating_leaf = support is not None and getattr(self.world, 'surface_art', {}).get(key, {}).get('asset') in ('A01', 'A13', 'A14')
        if surface_vibration is None:
            landing = getattr(game, 'landings', {}).get(support)
            surface_vibration = sees and abs(game.y - self.water_y) <= 90 and (
                abs(getattr(game, 'vx', 0.)) > 8 or abs(getattr(game, 'vy', 0.)) > 20
                or landing is not None and 0 <= game.time - landing[0] < .45)
        lead = self.intercept(game, .16) if airborne and in_pond and self.phase == 'idle' else None
        if self.phase == 'idle':
            food=not sees and self.time>=self.school_ready
            target=self.school_x + 9*sin(self.time) if food else game.x
            # The body reference stays fixed through the turn, so mouth motion
            # cannot change the requested heading halfway through the arc.
            if self.turn_center:
                pivot_x=self.turn_center[0]
            else:
                phase,u=self.display_phase(self.action,self.clip_u)
                pivot_x=x+self.art.body_delta(self.action,u,self.facing,phase)[0]
            delta=target-pivot_x
            desired=self.facing
            if threat:
                desired=1 if game.x<pivot_x else -1
            elif (food or sees) and (abs(delta)>12 or (sees and distance<=100 and self.time>=self.next_attack)):
                desired=1 if delta>=0 else -1
            if y>=self.water_y and low<=x<=high and self.steer(desired,dt,threat):
                return
            if y < self.water_y or not low <= x <= high:
                self.turn.origin=0
                self.turn_center=None
                self.turn_start_x=None
                self.recover('stranded')
            elif threat:
                self.recover('evade')
            elif sees and self.time >= self.next_attack and (lead or distance <= 100 and (floating_leaf or surface_vibration)):
                self.phase, self.age = 'warn', 0.
                self.combat_mode = 'lead_breach' if lead else 'bump_leaf' if floating_leaf else 'surface_peek'
                self.warning_duration = .16 if lead else self.warning_seconds
                self.target_x = lead[0] if lead else game.x
                self.bumped = False
                self.struck = self.repelled = False
                self.cycle += 1
                self.emit('surface_peek', .4)
            else:
                if food and abs(delta) <= 5:
                    self.school_ready = self.time + 12.
                    self.recover('swallow')
                else:
                    if food:
                        self.choose('먹이군')
                    elif sees and abs(delta) > 20:
                        self.choose('수중항로')
                    else:
                        self.choose('유영공간')
                    period=self.art.periods[self.action,'mid']
                    self.u=(self.time%period)/period
                    if self.action in ('forage_cruise', 'cruise'):
                        x += max(-38*dt,min(38*dt,delta))
                    self.set_mouth(x, self.water_y + 38 + 3 * sin(self.time * 2))
                    return
        if self.phase == 'warn':
            progress = min(1., self.age / self.warning_duration)
            if airborne and in_pond:
                lead = self.intercept(game, max(0., self.warning_duration - self.age))
                if lead:
                    self.combat_mode = 'lead_breach'
                    self.target_x = lead[0]
            x += max(-190 * dt, min(190 * dt, self.target_x - x))
            if progress < .32:
                self.u = progress / .32
                self.choose('표층탐색')
                self.set_mouth(x, self.water_y + 38 * (1 - self.u))
            elif progress < .76:
                self.u = (progress - .32) / .44
                self.choose('몸체잠김', '수면입소켓', '수면진동')
                self.set_mouth(x, self.water_y - 3)
            else:
                self.u = (progress - .76) / .24
                if self.mouth[1] < self.water_y <= self.body_y:
                    self.choose('입끝노출완료')
                self.set_mouth(x, self.water_y - 3)
            if threat:
                self.recover()
            elif progress < 1:
                return
            elif not in_pond or self.combat_mode != 'lead_breach' and abs(game.x - x) >= 75:
                self.recover()
            elif self.combat_mode == 'lead_breach':
                lead = self.intercept(game)
                if not airborne or lead is None:
                    self.recover()
                else:
                    self.target_x, self.intercept_time = lead
                    self.launch_x = x
                    self.choose('C011_공중(연못위)', '조준가능')
                    self.phase, self.kind, self.age = 'attack', 'jump', 0.
            elif self.combat_mode == 'bump_leaf' and floating_leaf:
                self.choose('C011_부유잎위', '쿨다운0')
                self.bumped = True
                self.emit('bump_leaf', 1.)
                self.launch_x = self.target_x = x
                self.phase, self.kind, self.age = 'attack', 'jump', 0.
            elif self.water_y - 90 <= game.y <= self.water_y + 36:
                self.choose('표층먹이', '사거리')
                self.phase, self.kind, self.age = 'attack', 'peek', 0.
            elif self.water_y - 170 <= game.y < self.water_y - 90:
                self.choose('돌파허용', '상부공간', '수면접근')
                self.phase, self.kind, self.age = 'attack', 'jump', 0.
            else:
                self.recover()
            if self.combat_mode != 'lead_breach':
                self.target_x = x
        if self.phase == 'attack':
            self.u = min(1., self.age / self.attack_seconds)
            amplitude = 50 if self.kind == 'peek' else 162
            depth = -3 - amplitude * sin(pi * self.u) + 24 * self.u
            if self.kind == 'jump':
                if self.u >= .5:
                    self.choose('돌파중', '정점통과')
                elif depth + self.marker_depth('breach_launch', min(1., self.u / .20)) < 0:
                    self.choose('돌파중', '공중이탈')
                else:
                    self.choose('돌파허용', '상부공간', '수면접근')
            attack_x = self.target_x
            if self.combat_mode == 'lead_breach':
                attack_x = self.launch_x + (self.target_x - self.launch_x) * min(1., self.age / self.intercept_time)
                if abs(self.age - self.intercept_time) <= .06:
                    self.choose('표층먹이', '사거리')
            self.set_mouth(attack_x, self.water_y + depth)
            if not self.struck and game.time >= game.hit_until:
                from combat_shapes import record_probe
                from physics import CAP_HEIGHT,CAP_RADIUS
                rows=[{'part_id':'Body','role':'Hurt','kind':'capsule','a':(game.x,game.y-CAP_HEIGHT+CAP_RADIUS),'b':(game.x,game.y-CAP_RADIUS),'radius':CAP_RADIUS}]
                record_probe(game,self.mouth,self.mouth,FISH_REACH,target='C011',hit=game.physics.point_distance('C011',self.mouth,position=(game.x,game.y))<FISH_REACH,rows=rows)
            if not self.struck and game.time >= game.hit_until and body_distance(*self.mouth, game) < FISH_REACH:
                self.struck = True
                self.hits += 1
                game.hit(fish_x=self.mouth[0])
            if self.kind == 'jump' and y < self.water_y <= self.mouth[1]:
                self.reentries += 1
                self.recover('reentry')
                self.choose('돌파중', '입수교차')
                self.u = 0.
            elif self.u >= 1:
                self.recover()
            return
        if self.phase == 'recover':
            duration = .45 if self.kind in ('evade', 'swallow') else self.recovery_seconds
            self.u = min(1., self.age / duration)
            if self.kind == 'stranded':
                self.choose('수역이탈', '돌파시퀀스밖')
                nx = max(low, min(high, self.target_x))
                x = self.target_x + (nx - self.target_x) * self.u
            elif self.kind == 'evade':
                self.choose('반격명중' if self.repelled else '위협')
                x = max(low, min(high, self.target_x + self.facing * 42 * self.u))
            elif self.kind == 'swallow':
                self.choose('먹이확보')
            elif self.kind == 'reentry':
                self.facts.clear()
                self.intent = self.tree.tick(())
            else:
                self.choose('노출종료')
            end_y = self.water_y + (65 if self.kind == 'evade' else 40)
            self.set_mouth(x, self.return_y + (end_y - self.return_y) * self.u)
            if self.u >= 1:
                self.phase, self.age = 'idle', 0.
                self.next_attack = max(self.next_attack, self.time + 3.5)

    def apply_counter(self, game):
        if not super().apply_counter(game):
            return False
        self.turn.origin = 0
        self.turn_center = self.turn_start_x = None
        self.facing = 1 if game.x < self.mouth[0] else -1
        self.recover('evade')
        self.u = 0.
        self.next_attack = max(self.next_attack, self.time + 3.5)
        self.choose('반격명중')
        return True

    @property
    def clip_u(self):
        if self.phase != 'attack' or self.kind == 'peek' or self.action == 'surface_snap':
            return self.u
        bounds = {'breach_launch': (0, .19), 'airborne_arc': (.20, .5), 'surface_fall': (.5, .97)}
        start, end = bounds[self.action]
        return min(1., max(0., (self.u - start) / (end - start)))
