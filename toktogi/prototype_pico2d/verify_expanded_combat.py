"""Headless integration checks using real assets, trees, actors, input and physics."""
from pathlib import Path
import json

from combat_runtime import constrain, effects, latch, start, update_effects
from combat_shapes import moving_hit, world_rows
from game import Game
from habitat_fish import HabitatFish
from habitat_npcs import HabitatNpcs
from materials import Assets
from npc_motion import COMBAT_CLIPS
from physics import STEP
from stage_world import habitat_world, POND_SPAN, WATER_Y


def verify():
    root = Path(__file__).resolve().parent
    asset_root = root.parents[1] / 'asset'
    assets = Assets(root / 'toktogi_assets.zip', root / 'toktogi_runtime_poses.zip')
    game = None
    npcs = None
    checks = {}
    try:
        game = Game(assets, world=habitat_world())
        npcs = HabitatNpcs(game.world, asset_root)
        game.npcs = npcs
        assert len(npcs.actors) == 10
        clip_count = 0
        for code, mappings in COMBAT_CLIPS.items():
            actor = npcs.actors[code]
            for semantic, clip in mappings.items():
                actor.behavior = None
                start(actor, semantic)
                assert actor.action == clip
                assert npcs.motion.duration(actor) > 0
                if semantic in {'web_spit', 'rostrum_skewer',
                                'overhang_ambush', 'labium_harpoon'}:
                    when, point = npcs.motion.contact(actor)
                    assert when >= 0 and len(point) == 2
                npcs.motion.kinematics(actor)
                assert npcs.motion.collision_rows(actor)
                npcs.motion.prepare(actor)
                clip_count += 1
        checks['real_motion_clip_lookups_and_CPU_samples'] = clip_count

        def setup(code, dx=45., dy=0.):
            game.reset()
            actor = npcs.actors[code]
            actor.direction = 1
            game.x, game.y = actor.x + dx, actor.y + dy
            game.vx = game.vy = 0.
            game.support = actor.platform if dy == 0 else None
            game.view = 'left'
            game.hit_until = 0.
            return actor

        def advance(actor, seconds):
            for _ in range(round(seconds / STEP)):
                game.time += STEP
                update_effects(game, STEP)
                actor.step(game, STEP, npcs.motion, at_beacon=False)

        # Real sensed facts must select expanded leaves, not just JSON-only names.
        for code, expected in [('C221', 'rostrum_skewer'), ('C222', 'overhang_ambush'),
                               ('C251', 'labium_harpoon'), ('C281', 'orient_prey')]:
            actor = setup(code)
            actor.step(game, STEP, npcs.motion, at_beacon=False)
            assert actor.intent == expected, (code, actor.intent, actor.facts)
            assert actor.behavior == expected, (code, actor.behavior)
        checks['sensed_tree_to_runtime'] = 4

        actor = setup('C211', 70.)
        game.space_started = (game.time, None)
        actor.step(game, STEP, npcs.motion, at_beacon=False)
        assert actor.behavior == 'sidestep_feint', actor.intent
        old_x = actor.x
        advance(actor, .15)
        assert actor.x < old_x
        checks['charged_jump_feint_moves'] = True

        # Existing swept strike path invokes armor policy and recovery bypass.
        actor = setup('C213', 20.)
        def sweep(actor):
            rows = world_rows(npcs.motion.hurt_rows(actor), (actor.x, actor.y))
            game.work = {'committed': False}
            game.pending_strike = (game.work, (actor.x - 35, actor.y - 7),
                                   (actor.x + 35, actor.y - 7), {actor.code: rows}, (0., 1.), True)
            game.resolve_strike()
            assert game.work['committed']
        sweep(actor)
        assert actor.behavior == 'carapace_tuck' and actor.hurt_until == 0.
        assert actor.hp == actor.max_hp
        game.time += .4
        game.x = actor.x - 20
        sweep(actor)
        assert actor.hurt_until > game.time
        from health_ui import DAMAGE
        assert actor.hp == actor.max_hp-DAMAGE['C011']
        checks['swept_armor_and_rear_counter'] = True

        actor = setup('C211', 30.)
        start(actor, 'dragline_pounce')
        actor.air_speed = 155.
        sweep(actor)
        assert actor.hurt_until >= game.time + .9
        assert actor.dragline_broken_until > game.time and actor.air_speed < 155.
        checks['swept_dragline_counter'] = True

        actor = setup('C212', 65.)
        actor.web = 'ready'
        actor.web_expires = 99.
        advance(actor, .28)
        assert actor.behavior == 'web_spit', (actor.behavior, actor.intent)
        assert len(effects(game)['projectiles']) == 1
        for _ in range(80):
            game.time += STEP
            update_effects(game, STEP)
        assert effects(game)['latches'], 'Silk projectile did not catch real capsule'
        game.edge('x', True)
        assert not effects(game)['latches'] and actor.captured == 0.
        checks['silk_projectile_and_X_release'] = True

        # Space has real input semantics and gives a directional break-free burst.
        actor = setup('C281', 40.)
        latch(actor, game, 1., 'tongue')
        game.view = 'right'
        game.edge('space', True)
        assert not effects(game)['latches'] and game.vx == 45.
        game.edge('space', False)
        assert game.prep is not None or game.vy < 0 or game.pending_jump
        checks['Space_release_keeps_jump'] = True

        actor = setup('C281', 45.)
        advance(actor, .52)
        assert effects(game)['latches'] and actor.behavior == 'tongue_reel', actor.behavior
        game.edge('x', True)
        advance(actor, .9)
        assert actor.hits == 0 and not effects(game)['latches']
        checks['tongue_break_free_prevents_swallow'] = True

        actor = setup('C251', 45.)
        start(actor, 'labium_harpoon')
        latch(actor, game, .65, 'labium')
        sweep(actor)
        assert actor.hurt_until >= game.time + .9 and not effects(game)['latches']
        checks['labium_counter_releases'] = True

        for code, behavior, active_age, length, kind in [
                ('C251', 'labium_harpoon', .22, 58., 'labium'),
                ('C281', 'tongue_strike', .12, 76., 'tongue'),
                ('C281', 'tongue_reel', 0., 76., 'tongue')]:
            actor = setup(code, length)
            start(actor, behavior)
            actor.combat_aim = (actor.x + length, actor.y - 8.)
            a = (actor.x + length, actor.y - 16.)
            b = (actor.x + length, actor.y)
            if active_age:
                actor.age = active_age - .001
                before = world_rows(npcs.motion.hurt_rows(actor), (actor.x, actor.y))
                assert moving_hit(a, b, before, before, (0., 1.)) is None
            actor.age = active_age
            local = npcs.motion.hurt_rows(actor)
            body = world_rows([row for row in local if row['part_id'] != 'CaptureExtension'],
                              (actor.x, actor.y))
            rows = world_rows(local, (actor.x, actor.y))
            assert moving_hit(a, b, body, body, (0., 1.)) is None, 'Tip sweep also hit body'
            assert moving_hit(a, b, rows, rows, (0., 1.)) is not None
            latch(actor, game, 1., kind)
            game.work = {'committed': False}
            game.pending_strike = (game.work, a, b, {code: rows}, (0., 1.), True)
            game.resolve_strike()
            assert game.work['committed'] and game.attack_hits == 1
            assert actor.hurt_until >= game.time + .9 and actor.cooldown >= 1.
            assert actor.captured == 0. and not effects(game)['latches']
            assert actor.behavior is None and not actor.committed
            if code == 'C281':
                assert actor.tongue_counter_until >= game.time + 1.8
        checks['tip_only_swept_labium_and_tongue_parry'] = 3

        actor = setup('C271')
        game.edge('space', True, at=100., tick_at=100.)
        started, stamp = game.space_started
        latch(actor, game, 1., 'ankle')
        game.time += .2
        constrain(game, .2)
        dragged_start, dragged_stamp = game.space_started
        assert abs(dragged_start - started - .12) < 1e-9
        assert abs(dragged_stamp - stamp - .12) < 1e-9
        game_elapsed = game.time - dragged_start
        event_elapsed = 100.2 - dragged_stamp
        assert abs(game_elapsed - .08) < 1e-9 and abs(event_elapsed - game_elapsed) < 1e-9
        checks['capture_drags_game_and_event_charge_clocks'] = True

        actor = setup('C251', 18.)
        actor.x, actor.y, actor.in_water = 2200., WATER_Y, True
        actor.water_target = (actor.platform, actor.x)
        game.x, game.y = actor.x + 18., WATER_Y
        game.support = None
        game.action = 'Combat'
        actor.step(game, STEP, npcs.motion, at_beacon=False)
        assert actor.behavior == 'surfactant_jet' and effects(game)['wakes']
        game.x = effects(game)['wakes'][0]['x']
        game.action = 'Jump'
        game.npcs = None
        game.step()
        assert game.recovery > 0.
        game.npcs = npcs
        checks['jet_wake_affects_Game_step'] = True

        actor = setup('C241', 35., -60.)
        game.vx, game.vy = 10., 20.
        actor.step(game, STEP, npcs.motion, at_beacon=False)
        assert actor.behavior == 'intercept_landing' and actor.intercept_target
        old_x = actor.x
        advance(actor, .1)
        assert actor.x != old_x
        checks['landing_prediction_moves_interceptor'] = True

        actor = setup('C271', 12., -20.)
        actor.burrow_until = game.time + 2.
        game.vx = 12.
        actor.step(game, STEP, npcs.motion, at_beacon=False)
        assert actor.behavior == 'ambush_pop' and actor.vy < 0., actor.intent
        checks['hidden_mite_ambush_takeoff'] = True

        actor = setup('C212')
        latch(actor, game, .05, 'silk')
        game.npcs = None
        for _ in range(8):
            game.step()
        assert not effects(game)['latches']
        game.npcs = npcs
        checks['Game_clock_expires_latch'] = True

        # Fish events pass through Game.step into a real dynamic leaf impulse.
        game.reset()
        game.npcs = None
        leaf = game.course.platforms[5]
        pose = game.physics.enable_leaf_dynamics(leaf)
        fish = HabitatFish(game.world, asset_root, active_span=POND_SPAN, water_y=WATER_Y)
        # This fixture isolates the event bridge; verify_fish_combat checks event production.
        fish.step = lambda game, dt: None
        game.pond = fish
        fish.events = [dict(type='bump_leaf', x=(leaf.x0 + leaf.x1) / 2,
                            y=WATER_Y, strength=1., cycle=1)]
        game.step()
        assert any(token[1:] == ('fish_bump', 1, game.world.platform_ids[id(leaf)])
                   for token in game.physics.impulse_tokens)
        assert fish.events == []
        assert abs(pose.body.angular_velocity) > 0 or abs(pose.body.velocity.y) > 0
        checks['fish_event_reaches_dynamic_leaf'] = True

        game.pond = None
        game.npcs = npcs
        actor = npcs.actors['C212']
        latch(actor, game, 1., 'silk')
        effects(game)['wakes'].append({'x': game.x, 'y': game.y, 'until': 99.})
        effects(game)['projectiles'].append({'source': actor})
        game.reset()
        assert effects(game) == {'latches': [], 'wakes': [], 'projectiles': []}
        assert all(actor.captured == 0. for actor in npcs.actors.values())
        checks['reset_clears_effects_and_captures'] = True
        game.pause()
        before = (game.time, npcs.actors['C221'].x)
        game.step()
        assert before == (game.time, npcs.actors['C221'].x)
        checks['pause_freezes_combat'] = True
        return dict(passed=True, checks=checks)
    finally:
        if npcs is not None:
            npcs.motion.close()
        if game is not None:
            game.physics.close()
        assets.close()


if __name__ == '__main__':
    print(json.dumps(verify(), indent=2))
