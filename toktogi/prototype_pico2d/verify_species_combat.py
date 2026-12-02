"""Headless checks for committed species attack timing and release windows."""
from types import SimpleNamespace as NS
from unittest.mock import patch

import species_combat as combat
from asset_behaviors import AssetBehavior
from combat_runtime import release, constrain


def fixtures(code, intent, distance=38.):
    platform = NS(x0=-100., x1=200., y=100.)
    world = NS(course=NS(platforms=[platform], fail_bounds=(-1000, 1000, 1000)),
               surface_bounds=lambda p: (p.x0, p.x1))
    actor = NS(code=code, x=0., y=100., direction=1, action=None, intent=intent,
               behavior=None, age=0., captured=0., cooldown=0., vy=0., events=0,
               hits=0, pose_generation=1, committed=False, landing_clip=False,
               hurt_until=0., in_water=False, platform=platform, world=world,
               facts={'유효표적', '혀사거리'}, surface_y=lambda: 100.)
    combat.reset(actor)
    def movement(code, *, position, velocity, grounded, dt):
        return NS(x=position[0]+velocity[0]*dt, y=position[1], vy=0., contact=platform)
    game = NS(x=distance, y=100., vx=0., vy=0., time=0., hit_until=0., view='left',
              space_started=None, collision_probes=[], physics=NS(tick=0, _move_npc=movement),
              action='Idle', world=world, support=platform, landings={}, recovery=0.)
    game.hit = lambda **kwargs: setattr(game, 'hit_until', game.time + 1.)
    motion = NS(contact=lambda a: (.25, (a.x + a.direction*38., a.y - 8.)),
                duration=lambda a: .8)
    def tick(count=1):
        for _ in range(count):
            game.time += .01
            actor.cooldown = max(0., actor.cooldown - .01)
            actor.captured = max(0., actor.captured - .01)
            combat.step(actor, game, .01, motion)
    return actor, game, motion, tick


def verify():
    actor, game, _, tick = fixtures('C221', 'rostrum_skewer')
    tick(20)
    assert actor.hits == 0, 'No thrust damage before authored contact event'
    tick(25)
    assert actor.hits == 1 and actor.committed
    game.hit_until = 0.
    tick(30)
    assert actor.hits == 1, 'Thrust contact occurs once during recovery'

    actor, game, _, tick = fixtures('C281', 'orient_prey', 55.)
    tick(30)
    assert actor.behavior == 'orient_prey' and actor.captured == 0
    tick(18)
    assert actor.behavior == 'tongue_reel' and actor.captured > 0 and actor.hits == 0
    assert release(game, burst=True)
    tick(80)
    assert actor.hits == 0, 'Break-free cancels pending swallow'

    actor, game, _, tick = fixtures('C281', 'orient_prey', 55.)
    tick(48)
    assert actor.captured > 0
    for _ in range(95):
        constrain(game, .01)
        game.x += game.vx * .01
        tick()
    assert actor.hits == 1 and actor.captured == 0, 'Successful reel reaches mouth before swallow'

    actor, game, _, tick = fixtures('C281', 'orient_prey', 75.)
    tick(30)
    game.x = -65.
    tick(25)
    assert actor.captured == 0, 'Locked tongue aim permits evasion'

    actor, game, _, tick = fixtures('C271', 'ambush_pop', 12.)
    tick(20)
    assert actor.behavior == 'ankle_latch' and actor.captured > 0
    assert release(game)
    tick(50)
    assert actor.hits == 0, 'Furca/strike release cancels ankle damage'
    actor.burrow_until = actor.tongue_counter_until = 99.
    combat.reset(actor)
    assert actor.burrow_until == actor.tongue_counter_until == 0.

    actor, game, _, _ = fixtures('C241', 'intercept_landing')
    game.y, game.vx, game.vy, game.support = 20., 40., -50., None
    target = combat.landing_target(game)
    assert target and target[1] > game.x and target[0] > 0

    cases = {'C221': ({'주둥이사거리', '쿨다운0'}, 'rostrum_skewer'),
             'C222': ({'식물접촉', '근거리단서', '쿨다운0'}, 'overhang_ambush'),
             'C231': ({'아군교전신호', '수면경로'}, 'pincer_flank'),
             'C241': ({'C011_공중', '착지예측가능'}, 'intercept_landing'),
             'C251': ({'사출형', '중거리', '쿨다운0'}, 'labium_harpoon'),
             'C271': ({'매복중', 'C011_머리위통과', '쿨다운0'}, 'ambush_pop'),
             'C281': ({'혀반격피격'}, 'dive_reposition')}
    for code, (facts, expected) in cases.items():
        assert AssetBehavior.load(code).tick(facts) == expected, code
    print('Species combat: timing, locked aim, latch release, reel/swallow, reset, prediction and seven trees passed.')


if __name__ == '__main__':
    verify()
