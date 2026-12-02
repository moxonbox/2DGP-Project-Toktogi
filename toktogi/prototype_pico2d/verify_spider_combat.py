"""Headless checks for spider movement, capture windows and counterplay."""
from types import SimpleNamespace as NS

from asset_behaviors import AssetBehavior
from combat_runtime import apply_counter, effects, release
from spider_combat import counter, cut_web, reset, sense, step, web_target


def fixture(code):
    platform = NS(x0=-300., x1=300., y=100.)
    upper = NS(x0=-100., x1=200., y=65.)
    surface = NS(from_world=lambda point: point)
    world = NS(course=NS(platforms=[platform, upper], fail_bounds=(-1000, 1000, 1000)),
               surface_bounds=lambda p: (p.x0, p.x1),
               surface_height=lambda p, x: p.y,
               physics=NS(_surface=lambda p: surface))
    actor = NS(code=code, x=0., y=100., vy=0., platform=platform,
        home_platform=platform, home=0., world=world, in_water=False,
        direction=1, action=None, behavior=None, age=0., events=0, hits=0,
        captured=0., cooldown=0., hurt_until=0., air_speed=0., committed=False,
        web='ready', web_x=0., web_y=100., pose_generation=0,
        intent=None, facts={'유효표적', '지면지지'}, surface_y=lambda: platform.y)
    reset(actor)
    def move_npc(code, *, position, velocity, grounded, dt):
        x, y = position
        vx, vy = velocity
        if grounded is not None and vy == 0:
            return NS(x=x + vx * dt, y=y, vy=0., contact=grounded)
        return NS(x=x + vx * dt, y=y + vy * dt + 175 * dt * dt,
                  vy=vy + 350 * dt, contact=None)
    game = NS(time=1., x=45., y=100., vx=0., vy=0., view='left',
        support=platform, action='Idle', space_started=None, hit_until=0., collision_probes=[],
        physics=NS(_move_npc=move_npc, tick=0), npcs=NS(actors={code: actor}),
        hit=lambda **kwargs: None)
    motions = NS(contact=lambda a: (.24, (a.x + a.direction * 18, a.y - 7)))
    return actor, game, motions


def advance(actor, game, motions, intent, duration, dt=.01):
    actor.intent = intent
    for _ in range(round(duration / dt)):
        game.time += dt
        actor.cooldown = max(0., actor.cooldown - dt)
        actor.captured = max(0., actor.captured - dt)
        step(actor, game, dt, motions)


def verify():
    for code in ('C211', 'C212', 'C213'):
        actor, game, motions = fixture(code)
        facts = set(actor.facts)
        sense(actor, game, facts)
        tree = AssetBehavior.load(code)
        assert tree.tick(facts & tree.inputs) is not None
    actor, game, motions = fixture('C211')
    advance(actor, game, motions, 'dragline_pounce', .3)
    assert actor.x > 10 and actor.y < 100, 'Pounce must leave ground'
    apply_counter(actor, game)
    assert abs(actor.hurt_until - game.time - .9) < 1e-8
    assert actor.dragline_broken_until > game.time
    origin = actor.x
    advance(actor, game, motions, 'stalk', .1)
    assert actor.x < origin, 'Hurt wolf spider must retreat'

    actor, game, motions = fixture('C212')
    advance(actor, game, motions, 'web_spit', .3)
    assert len(effects(game)['projectiles']) == 1
    shot = effects(game)['projectiles'][0]
    assert shot['vx'] > 0 and shot['until'] > game.time
    assert cut_web(game, (-10., 88.), (10., 88.))
    assert actor.web == 'damaged' and not effects(game)['projectiles']
    advance(actor, game, motions, 'repair_web', .9)
    assert actor.web == 'ready'
    # Context candidates and committed strikes must share the same circle geometry.
    assert web_target(game, (-20., 88.), (-11., 88.)) is actor
    assert not cut_web(game, (-20., 88.), (-11., 88.), include_end=False)
    assert actor.web == 'ready'
    assert web_target(game, (-20., 88.), (-10., 88.), include_end=False) is actor
    assert web_target(game, (10., 98.), (10., 98.)) is None
    assert not cut_web(game, (10., 98.), (10., 98.))
    assert cut_web(game, (-20., 88.), (-10., 88.), include_end=False)
    actor.web = 'ready'
    actor.behavior = None
    actor.silk_anchor = (actor.world.course.platforms[1], 30., 65.)
    advance(actor, game, motions, 'web_zip_escape', .3)
    assert actor.y < 100 and actor.x > 0, 'Silk escape must move toward anchor'

    actor, game, motions = fixture('C213')
    game.x = 18.
    assert counter(actor, game)
    assert actor.hurt_until == 0. and actor.action == 'recover'
    game.x = -18.
    assert not counter(actor, game), 'Rear strike bypasses armor'
    actor, game, motions = fixture('C213')
    game.x = 18.
    advance(actor, game, motions, 'grasp', .3)
    assert actor.captured > 0 and effects(game)['latches']
    assert not counter(actor, game), 'Post-grasp window must allow counter'
    assert release(game, burst=True)
    before = actor.hits
    advance(actor, game, motions, 'bite_hold', .4)
    assert actor.hits == before and not effects(game)['latches']
    actor, game, motions = fixture('C213')
    game.x = 18.
    advance(actor, game, motions, 'grasp', 1.2)
    assert actor.hits == 1, 'Unbroken capture must lead to bite'
    print('Spider combat: movement, projectiles, armor, capture and counters passed')


if __name__ == '__main__':
    verify()
