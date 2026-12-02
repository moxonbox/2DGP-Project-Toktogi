"""One horizontal pond test course and a deterministic, telegraphed fish hazard."""
from combat_shapes import FISH_HURT,FISH_REACH,ATTACK_RADIUS
from math import hypot, isfinite, pi, sin

from course import Course, Platform
from world import Level, World


def test_world():
    platforms=tuple(Platform(35+210*i,205+210*i,360,378,
                             'elastic' if i==2 else 'goal' if i==5 else 'normal') for i in range(6))
    course=Course(platforms=platforms,spawn_x=120,checkpoint_platform=2,checkpoint=(540,360),
                  food=(130,360),beacon=(339,360),collect=(545,360),shell=(900,360),
                  goal_span=(1100,1240),fail_bounds=(-68,1328,460))
    return World(course,revision='pond-test-r1',levels=(Level('pond_test','pond_stage',(-68,0,1328,460)),),
                 spawn_platform=platforms[0],spawn_level='pond_test')


class Pond:
    water_y=380.
    warning_seconds=.65
    attack_seconds=.64
    recovery_seconds=.60

    def __init__(self,world,active_span=None,water_y=380.):
        self.world=world
        if not isfinite(water_y):raise ValueError('Pond waterline must be finite.')
        self.water_y=float(water_y)
        self.active_span=active_span
        self.reset()

    def reset(self):
        from health_ui import reset_hp
        reset_hp(self)
        from death_runtime import reset as reset_death
        from asset_behaviors import AssetBehavior
        reset_death(self)
        if not hasattr(self, 'tree'):
            self.tree = AssetBehavior.load('C261')
        self.fx_previous_pose=None
        self.run_epoch=self.world.run_epoch
        self.time=self.age=0.
        self.phase,self.kind='idle','peek'
        self.cycle=0
        self.next_attack=3.5
        self.target_x=self.world.course.spawn_x
        self.mouth=(self.target_x,self.water_y+40)
        self.action,self.u='water_reentry',1.
        self.hits=self.repels=0
        self.struck=self.repelled=False
        self.return_y=self.mouth[1]

    @property
    def clip_u(self):
        if self.phase!='attack' or self.kind=='peek':return self.u
        start,end=(0.,.2) if self.action=='breach_launch' else (.2,.72) if self.action=='airborne_arc' else (.72,1.)
        return max(0.,min(1.,(self.u-start)/(end-start)))

    def enemy_near(self,game):
        return self.counter_target(game) is not None

    def counter_target(self, game, path=None):
        if getattr(self, 'hp', 100) <= 0:return None
        if self.phase != 'attack' or self.repelled:
            return None
        from combat_shapes import attack_path, ATTACK_RADIUS
        if path is None:
            path = attack_path(game)
        rows = self.hurt_rows()
        if any(game.physics.actor_rows_hit('C261', self.mouth, a, b, rows, radius=ATTACK_RADIUS)
               for a, b in zip(path, path[1:])):
            return self.mouth
        return None

    def hurt_rows(self):
        if getattr(self, 'hp', 100) <= 0:return []
        from combat_shapes import hurt_row
        return self.art.hurt_rows(self) if hasattr(self,'art') else [hurt_row(FISH_HURT)]

    def counter(self,game,start,end,*,include_end=True):
        if game.run!='Playing' or self.phase!='attack' or self.repelled or getattr(self,'hp',100)<=0:
            return False
        x,y=self.mouth
        if not game.physics.actor_rows_hit('C261',(x,y),start,end,self.hurt_rows(),include_end=include_end,radius=ATTACK_RADIUS):
            return False
        return self.apply_counter(game)

    def apply_counter(self,game):
        """Commit one geometrically confirmed counter from either query path."""
        if getattr(self, 'hp', 100) <= 0:return False
        if game.run!='Playing' or self.phase!='attack' or self.repelled:
            return False
        self.repelled=True
        from health_ui import damage_hp
        damage_hp(self, getattr(game, 'time', 0.), source_level=getattr(game, 'growth_level', 1))
        self.repels+=1
        self.phase,self.age='recover',0.
        self.return_y=self.mouth[1]
        self.action,self.u='water_reentry',0.
        return True

    def step_dying(self, game, dt):
        if self.hp > 0:return False
        from death_runtime import step as step_death, DURATION
        self.time += dt
        self.tree.tick(('HP0',))
        step_death(self, game, dt)
        self.phase = 'dying'
        self.action = 'surface_submerge' if hasattr(self, 'art') else 'water_reentry'
        self.u = min(1., self.death_age/DURATION)
        return True

    def step(self,game,dt):
        if game.run!='Playing':
            return
        if self.world.run_epoch!=self.run_epoch:
            self.reset()
        if not isfinite(dt) or dt<0:
            raise ValueError('Pond dt must be finite and nonnegative.')
        if self.step_dying(game, dt):return
        self.time+=dt
        if self.active_span and not self.active_span[0]<=game.x<=self.active_span[1]:
            self.phase,self.age='idle',0.
            self.next_attack=self.time+3.5
            return
        self.age+=dt
        if self.phase=='idle':
            if self.time+1e-9<self.next_attack:
                return
            self.phase,self.age='warn',0.
            self.kind='peek' if self.cycle%2==0 else 'jump'
            self.cycle+=1
            self.target_x=game.x
            self.struck=self.repelled=False
        if self.phase=='warn':
            self.u=min(1.,self.age/self.warning_seconds)
            self.action='surface_peek'
            self.mouth=(self.target_x,self.water_y+40-26*self.u)
            if self.age+1e-9<self.warning_seconds:
                return
            self.phase,self.age='attack',0.
        if self.phase=='attack':
            self.u=min(1.,self.age/self.attack_seconds)
            amplitude=50 if self.kind=='peek' else 118
            self.mouth=(self.target_x,self.water_y+18-amplitude*sin(pi*self.u))
            self.action='surface_snap' if self.kind=='peek' else (
                'breach_launch' if self.u<.2 else 'airborne_arc' if self.u<.72 else 'surface_fall')
            mx,my=self.mouth
            if not self.struck and game.time>=game.hit_until:
                from combat_shapes import record_probe
                from physics import CAP_HEIGHT,CAP_RADIUS
                rows=[{'part_id':'Body','role':'Hurt','kind':'capsule','a':(game.x,game.y-CAP_HEIGHT+CAP_RADIUS),'b':(game.x,game.y-CAP_RADIUS),'radius':CAP_RADIUS}]
                record_probe(game,self.mouth,self.mouth,FISH_REACH,target='C011',hit=game.physics.point_distance('C011',self.mouth,position=(game.x,game.y))<FISH_REACH,rows=rows)
            if not self.struck and game.time>=game.hit_until and game.physics.point_distance('C011',(mx,my),position=(game.x,game.y))<FISH_REACH:
                self.struck=True
                self.hits+=1
                if getattr(game,'presentation_fx',None) is not None:
                    game._fx_damage_cause=('C261',getattr(self,'pose_generation',game.world.run_epoch),tuple(self.mouth))
                game.hit(fish_x=mx)
            if self.age+1e-9<self.attack_seconds:
                return
            self.phase,self.age='recover',0.
            self.return_y=self.mouth[1]
        if self.phase=='recover':
            self.u=min(1.,self.age/self.recovery_seconds)
            self.action='water_reentry'
            self.mouth=(self.target_x,self.return_y+(self.water_y+40-self.return_y)*self.u)
            if self.age+1e-9>=self.recovery_seconds:
                self.phase,self.age='idle',0.
                self.next_attack=self.time+3.5+1.25*(self.cycle%3)
