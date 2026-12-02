"""Timed combat for water-surface predators, soil mites and frogs.

Trees choose intent. These committed sequences own physics and contact windows;
existing authored clips remain the source of ordinary attack socket positions.
"""
from math import hypot, sqrt, sin

from combat_runtime import start, move, attack, touches, latch, clear_source, effects, shockwave
from physics import CAP_HEIGHT, GRAVITY
from stage_world import POND_SPAN, WATER_Y

CODES = {'C221', 'C222', 'C231', 'C241', 'C251', 'C271', 'C281'}
ATTACKS = {'rostrum_skewer', 'overhang_ambush', 'pierce_probe', 'rostrum_probe',
           'labium_harpoon', 'mandible_strike', 'chelicera_bite', 'tongue_strike'}
TIMED = ATTACKS | {'orient_prey', 'tongue_reel', 'swallow', 'ambush_pop',
                   'ankle_latch', 'feint_sprint', 'dive_reposition', 'burrow_retreat',
                   'kite_back', 'skim_evade', 'evade_reset', 'surfactant_jet'}


def reset(actor):
    actor.burrow_until = actor.tongue_counter_until = 0.
    actor.landing_shaken = False
    actor.ambush_probes = 0
    actor.intercept_target = actor.dive_bank = None
    actor.combat_aim = (actor.x, actor.y)


def landing_target(game):
    """Predict the descending capsule foot crossing an actual platform surface."""
    gravity = GRAVITY
    candidates = []
    for platform in game.world.course.platforms:
        left, right = game.world.surface_bounds(platform)
        disc = game.vy * game.vy + 2 * gravity * (platform.y - game.y)
        if disc < 0:
            continue
        seconds = (-game.vy + sqrt(disc)) / gravity
        if not 0 < seconds <= 1.8:
            continue
        x = game.x + game.vx * seconds
        if left <= x <= right:
            candidates.append((seconds, x, platform))
    return min(candidates, key=lambda row: row[0]) if candidates else None


def sense(actor, game, facts):
    if actor.code not in CODES:
        return
    dx, dy = game.x - actor.x, game.y - actor.y
    near = '유효표적' in facts
    ready = actor.cooldown <= 0
    supported = '유효지지' in facts or actor.in_water
    def add(test, words):
        if test:
            facts.update(words.split())
    add(ready, '쿨다운0')
    add(near and actor.code == 'C251', '정렬필요')
    add(near and abs(dx) < 24 and abs(dy) < 30, '근접위협')
    add(near and 31 < abs(dx) <= (58 if actor.code == 'C251' else 115), '중거리')
    add(near and game.action == 'Combat', 'C011_공격활성')
    add(POND_SPAN[0] <= actor.x <= POND_SPAN[1] and
        (actor.in_water or abs(actor.y - WATER_Y) < 45), '수면경계')
    # Landing ripples remain observable even when prey is behind vegetation.
    ripple = any(game.time - row[0] < .5 and
                 abs(row[1] - actor.x) < 180 for row in game.landings.values())
    add(ripple and POND_SPAN[0] <= game.x <= POND_SPAN[1], '수면진동')
    add(not near, '시야밖')
    if supported and near and abs(dy) < 32:
        reach = 76 if actor.code == 'C281' else 58 if actor.code == 'C251' else 43
        add(24 <= abs(dx) <= reach, '주둥이사거리')
        add(abs(dx) <= 76 and actor.code == 'C281', '혀사거리')
        add(abs(dx) <= 24 and actor.code == 'C271', '협각사거리')
    if actor.code == 'C241':
        prediction = landing_target(game) if game.support is None and near else None
        actor.intercept_target = prediction
        add(prediction is not None, 'C011_공중 착지예측가능')
    if actor.code == 'C222' and abs(dx) > 65:
        facts.discard('근거리단서')
    if actor.code == 'C231':
        others = getattr(getattr(game, 'npcs', None), 'actors', {}).values()
        flank = game.x - (1 if game.view == 'right' else -1) * 42
        add(abs(actor.x - flank) > 9 and any(other is not actor and abs(other.x - game.x) < 110 and
                (getattr(other, 'behavior', None) in ATTACKS or other.captured > 0)
                for other in others), '아군교전신호')
    if actor.code == 'C271':
        hidden = game.time < getattr(actor, 'burrow_until', 0.)
        add(hidden, '매복중')
        add(near and '토양틈지지' in facts, '토양경로')
        add(hidden and abs(dx) < 23 and -48 < dy < 5 and abs(game.vx) > 8,
            'C011_머리위통과')
        facing = dx * (1 if game.view == 'right' else -1) < 0
        add(near and facing and not hidden, 'C011_정면주목')
        if hidden:
            facts.discard('협각사거리')
    if actor.code == 'C281':
        add(game.time < getattr(actor, 'tongue_counter_until', 0.), '혀반격피격')
        add(actor.captured > 0, '혀포획성공')


def _finish(actor, cooldown=.7):
    actor.cooldown = max(actor.cooldown, cooldown)
    actor.behavior = None
    actor.committed = False


def _switch(actor, action):
    actor.behavior = None
    start(actor, action)


def _socket_attack(actor, game, motions):
    when, point = motions.contact(actor)
    if actor.age >= max(.16, when) and not actor.committed:
        actor.committed = True
        attack(actor, game, point)
    return actor.age >= max(.65, motions.duration(actor))


def _line_contact(actor, game, length):
    origin = (actor.x, actor.y - 8)
    aim = actor.combat_aim
    distance = hypot(aim[0] - origin[0], aim[1] - origin[1])
    scale = min(1., length / max(distance, .001))
    end = (origin[0] + (aim[0] - origin[0]) * scale,
           origin[1] + (aim[1] - origin[1]) * scale)
    count = max(1, int(hypot(end[0] - origin[0], end[1] - origin[1]) / 4))
    return any(touches(game, (origin[0] + (end[0] - origin[0]) * i / count,
                              origin[1] + (end[1] - origin[1]) * i / count), 3.)
               for i in range(count + 1))


def step(actor, game, dt, motions):
    if actor.code not in CODES:
        return False
    previous_behavior = getattr(actor, 'behavior', None)
    if (actor.code == 'C281' and actor.intent == 'orient_prey' and
            previous_behavior not in TIMED and
            ('혀사거리' not in actor.facts or actor.cooldown > 0)):
        actor.behavior = None
        return False
    # Legacy frog takeoff, collision and landing poses must finish without reset.
    if actor.code == 'C281' and actor.action in ('long_jump', 'ground_hop', 'fall_land'):
        if actor.landing_clip and actor.action == 'long_jump' and not getattr(actor, 'landing_shaken', False):
            shockwave(actor, game)
            actor.landing_shaken = True
        if actor.vy or actor.landing_clip:
            return False
    if game.time < actor.hurt_until and actor.intent != 'dive_reposition':
        clear_source(game, actor)
        actor.behavior = None
        return False
    from habitat_npcs import ESCAPE
    from npc_motion import combat_clip
    if combat_clip(actor.code,actor.intent) in ESCAPE and actor.intent!=previous_behavior:
        clear_source(game,actor)
        actor.behavior=None;previous_behavior=None
    action = previous_behavior if previous_behavior in TIMED else actor.intent
    # Counter or break-free cancels every outstanding capture before damage.
    if previous_behavior in ('tongue_reel', 'swallow', 'ankle_latch') and actor.captured <= 0:
        clear_source(game, actor)
        _finish(actor, 1.)
        return True
    if actor.intent == 'dive_reposition':
        action = 'dive_reposition'
    handled = TIMED | {'kite_back', 'ripple_lock', 'skim_evade', 'pincer_flank',
                       'skate_circle', 'intercept_landing', 'surface_cross',
                       'evade_reset', 'surfactant_jet', 'align_capture',
                       'burrow_retreat', 'litter_creep'}
    if action not in handled:
        actor.behavior = None
        if actor.code == 'C281' and actor.intent == 'long_jump':
            actor.landing_shaken = False
        return False
    beginning = action != previous_behavior
    start(actor, action)
    actor.age += dt
    side = 1 if game.x >= actor.x else -1
    if beginning:
        actor.direction = side
        actor.combat_aim = (game.x, game.y - CAP_HEIGHT * .5)
    age = actor.age
    if action in ('kite_back', 'skim_evade', 'evade_reset', 'surfactant_jet'):
        speed = {'kite_back': 50., 'skim_evade': 115., 'evade_reset': 65., 'surfactant_jet': 155.}[action]
        move(actor, game, dt, -side * speed)
        if action == 'surfactant_jet' and beginning:
            effects(game)['wakes'].append({'source': actor, 'x': actor.x, 'y': WATER_Y,
                                          'until': game.time + 2., 'radius': 55.})
        if age >= .38:
            _finish(actor, .55)
    elif action == 'ripple_lock':
        move(actor, game, dt, side * 28.)
    elif action in ('pincer_flank', 'skate_circle', 'surface_cross'):
        facing = 1 if game.view == 'right' else -1
        target = game.x - facing * (42 if action == 'pincer_flank' else 58)
        if action == 'skate_circle':
            target = game.x + sin(game.time * 2.4) * 58
        delta = target - actor.x
        speed = 82 if action == 'pincer_flank' else 46
        move(actor, game, dt, max(-speed, min(speed, delta * 4.)))
    elif action == 'intercept_landing':
        target = getattr(actor, 'intercept_target', None)
        if target:
            seconds, x, _ = target
            move(actor, game, dt, max(-110., min(110., (x - actor.x) / max(.15, seconds))))
    elif action == 'align_capture':
        if abs(game.y - actor.y) <= 32:
            move(actor, game, dt, side * 24.)
    elif action == 'feint_sprint':
        move(actor, game, dt, actor.direction * (90 if age < .18 else -35))
        if age >= .3:
            _switch(actor, 'mandible_strike')
    elif action in ('rostrum_skewer', 'rostrum_probe', 'pierce_probe', 'mandible_strike', 'chelicera_bite'):
        done = _socket_attack(actor, game, motions)
        if done:
            if action == 'pierce_probe':
                actor.cooldown = max(actor.cooldown, .9)
                _switch(actor, 'skim_evade')
            else:
                _finish(actor, 1.15 if action == 'rostrum_skewer' else .8)
    elif action == 'overhang_ambush':
        # Two distinct active windows, both followed by visible retraction.
        index = int(getattr(actor, 'ambush_probes', 0))
        if beginning:
            index = actor.ambush_probes = 0
        if index < 2 and age >= (.22, .48)[index]:
            _, point = motions.contact(actor)
            attack(actor, game, point)
            actor.ambush_probes = index + 1
        if age >= .95:
            _finish(actor, 1.2)
    elif action == 'labium_harpoon':
        if age >= .22 and not actor.committed:
            actor.committed = True
            if _line_contact(actor, game, 58):
                latch(actor, game, .65, 'labium')
        if age >= .85:
            if actor.captured > 0:
                attack(actor, game, (actor.x + actor.direction * 12, actor.y - 7), 12.)
            clear_source(game, actor)
            _finish(actor, 1.15)
    elif action == 'burrow_retreat':
        actor.burrow_until = game.time + 2.
        move(actor, game, dt, -side * 36. if age < .28 else 0.)
        if age >= .35:
            _finish(actor, .4)
    elif action == 'litter_creep':
        hidden = game.time < getattr(actor, 'burrow_until', 0.)
        move(actor, game, dt, 0. if hidden else side * 16.)
    elif action == 'ambush_pop':
        if beginning:
            actor.vy = -65.
            actor.burrow_until = 0.
        move(actor, game, dt, actor.direction * 44.)
        if age >= .16:
            if touches(game, (actor.x + actor.direction * 10, actor.y - 5), 9.):
                latch(actor, game, .8, 'ankle')
                _switch(actor, 'ankle_latch')
            elif age >= .45:
                _finish(actor)
    elif action == 'ankle_latch':
        move(actor, game, dt, 0.)
        if age >= .45:
            attack(actor, game, (actor.x + actor.direction * 10, actor.y - 5), 9.)
            clear_source(game, actor)
            _finish(actor, .9)
    elif action == 'orient_prey':
        if age >= .32:
            _switch(actor, 'tongue_strike')
    elif action == 'tongue_strike':
        if age >= .12 and not actor.committed:
            actor.committed = True
            if _line_contact(actor, game, 76):
                latch(actor, game, 1.35, 'tongue')
                _switch(actor, 'tongue_reel')
        if actor.behavior == action and age >= .7:
            _finish(actor, 1.4)
    elif action == 'tongue_reel':
        if age >= .7:
            _switch(actor, 'swallow')
    elif action == 'swallow':
        if age >= .2:
            if actor.captured > 0:
                # Reel must actually bring prey into mouth range before swallowing.
                attack(actor, game, (actor.x + actor.direction * 12, actor.y - 9), 13.)
            clear_source(game, actor)
            _finish(actor, 1.8)
    elif action == 'dive_reposition':
        if beginning:
            actor.dive_bank = None
            if not actor.in_water:
                actor.vy = -108.
        center = sum(POND_SPAN) * .5
        if not actor.in_water:
            move(actor, game, dt, 100. if actor.x < center else -100.)
        else:
            actor.action = 'swim'
            if actor.dive_bank is None:
                candidates = [p for p in actor.world.course.platforms
                              if p is not actor.platform and POND_SPAN[0] <=
                              sum(actor.world.surface_bounds(p)) * .5 <= POND_SPAN[1]]
                if candidates:
                    actor.dive_bank = max(candidates, key=lambda p: abs(sum(actor.world.surface_bounds(p)) * .5 - actor.x))
            bank = actor.dive_bank
            if bank is not None:
                target = sum(actor.world.surface_bounds(bank)) * .5
                move(actor, game, dt, max(-65., min(65., (target - actor.x) * 4)))
                if abs(target - actor.x) < 3:
                    actor.bank_entry = (bank, target, actor.y, 0.)
                    actor.tongue_counter_until = 0.
                    _finish(actor, 1.5)
            elif age >= 2.:
                _finish(actor, 1.5)
    # Keep gravity/contact resolution active while stationary attack clips play.
    if action in ATTACKS | {'orient_prey', 'tongue_reel', 'swallow'} and not actor.in_water:
        move(actor, game, dt, 0.)
    return True
