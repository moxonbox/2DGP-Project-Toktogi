"""Headless C261 interception, leaf sequence, telegraph and repel regressions."""
from math import hypot
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from habitat_fish import HabitatFish
from physics import CAP_HEIGHT, CAP_RADIUS, GRAVITY, STEP


class Art:
    periods = {(action, 'mid'): 1. for action in ('cruise', 'hover_or_school', 'forage_cruise')}

    def body_delta(self, action, u, direction, phase='mid'):
        return 0., 28.


def verify():
    root = Path(__file__).resolve().parents[2] / 'asset'
    leaf = object()
    world = SimpleNamespace(run_epoch=0, course=SimpleNamespace(spawn_x=100),
                            platform_ids={id(leaf): 'leaf'}, surface_art={'leaf': {'asset': 'A13'}})

    def setup():
        fish = HabitatFish(world, root, active_span=(0., 600.))
        fish.art = Art()
        fish.next_attack = 0.
        game = SimpleNamespace(run='Playing', x=100., y=360., vx=0., vy=0.,
                               action='Idle', support=leaf, time=0., hit_until=0., hits=0)

        def distance(code, point, position):
            x, y = position
            return max(0., hypot(point[0] - x, point[1] - max(y - CAP_HEIGHT + CAP_RADIUS,
                         min(y - CAP_RADIUS, point[1]))) - CAP_RADIUS)

        game.physics = SimpleNamespace(mode='pymunk', point_distance=distance)

        def hit(**kwargs):
            game.hits += 1
            game.hit_until = game.time + 1.

        game.hit = hit
        return fish, game

    def step(fish, game, ballistic=False):
        if ballistic:
            game.x += game.vx * STEP
            game.y += game.vy * STEP + .5 * GRAVITY * STEP ** 2
            game.vy += GRAVITY * STEP
        game.time += STEP
        fish.step(game, STEP)

    with patch('combat_shapes.record_probe'):
        fish, game = setup()
        fish.step(game, STEP)
        assert fish.phase == 'warn' and fish.combat_mode == 'bump_leaf'
        events = fish.drain_events()
        assert [e['type'] for e in events] == ['surface_peek']
        assert fish.drain_events() == [] and game.hits == 0
        for _ in range(90):
            step(fish, game)
            events += fish.drain_events()
        assert sum(e['type'] == 'bump_leaf' for e in events) == 1
        assert fish.bumped and fish.kind == 'jump'
        assert fish.action in ('breach_launch', 'airborne_arc', 'surface_fall')

        fish, game = setup()
        game.support = None
        game.y, game.vx, game.vy = 330., 80., -180.
        prediction = fish.intercept(game, .16)
        assert prediction and prediction[0] > game.x
        fish.step(game, STEP)
        assert fish.combat_mode == 'lead_breach'
        assert fish.warning_duration == .16
        actions = set()
        for _ in range(100):
            step(fish, game, ballistic=True)
            actions.add(fish.action)
        assert 'surface_snap' in actions and game.hits == 1, (actions, game.hits)
        assert fish.reentries == 1

        fish, game = setup()
        game.support = object()
        game.vx = 9.
        fish.step(game, STEP)
        assert fish.combat_mode == 'surface_peek'
        assert fish.drain_events()[0]['type'] == 'surface_peek'

        fish.phase, fish.kind = 'attack', 'jump'
        fish.mouth = (100., 320.)
        game.x = 110.
        assert fish.apply_counter(game)
        assert fish.action == 'evade_or_dive' and fish.kind == 'evade'
        assert fish.repelled and fish.repels == 1 and not fish.apply_counter(game)
        old_x, old_y = fish.mouth
        for _ in range(30):
            step(fish, game)
        assert fish.mouth[0] < old_x and fish.mouth[1] > old_y
        assert fish.hits == 0 and fish.next_attack >= 3.5
        fish.events.append({'type': 'stale'})
        world.run_epoch += 1
        fish.step(game, STEP)
        assert fish.events == [] and not fish.repelled

        fish, game = setup()
        game.x = 650.
        assert fish.intercept(game) is None
        fish.step(game, STEP, airborne=True, floating_leaf=False, surface_vibration=False)
        assert fish.phase == 'idle' and not fish.events
        for dt in (-1., float('nan'), float('inf')):
            try:
                fish.step(game, dt)
            except ValueError:
                pass
            else:
                raise AssertionError('Invalid fish dt accepted')
    return dict(passed=True, predictive_hit=True, leaf_bump_once=True,
                ripple_telegraph=True, counter_dive=True, reset_and_bounds=True)


if __name__ == '__main__':
    print(verify())
