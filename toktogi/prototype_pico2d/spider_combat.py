"""Timed spider combat. Tree intents select moves; physics resolves their travel."""

from math import hypot, sqrt



from combat_runtime import attack, clear_source, effects, latch, move, start, touches





def reset(actor):

    actor.silk_anchor = actor.flank_anchor = actor.combat_anchor = None

    actor.guard_until = actor.dragline_broken_until = 0.

    actor.combat_origin = actor.combat_target = (actor.x, actor.y)

    actor.shelter_side = 1





def web_target(game, a, b, radius=6., *, include_end=True):

    """Find a sheet anchor without changing state, using first circle contact."""

    actors = getattr(getattr(game, 'npcs', None), 'actors', {})

    for actor in actors.values():

        if actor.code != 'C212' or actor.web not in {'ready', 'anchored'}:

            continue

        x, y = actor.web_x, actor.web_y - 12

        dx, dy = b[0] - a[0], b[1] - a[1]

        length = dx * dx + dy * dy

        ox, oy = a[0] - x, a[1] - y

        outside = ox * ox + oy * oy - (radius + 5) ** 2

        if outside <= 0:

            t = 0.

        elif length:

            projection = ox * dx + oy * dy

            discriminant = projection * projection - length * outside

            if discriminant < 0:

                continue

            t = (-projection - sqrt(discriminant)) / length

        else:

            continue

        if 0 <= t <= 1 and (include_end or t < 1. - 1e-12):

            return actor

    return None





def cut_web(game, a, b, radius=6., *, include_end=True):

    """Cut the visible sheet anchor even when the spider is elsewhere."""

    actor = web_target(game, a, b, radius, include_end=include_end)

    if actor is not None:

        actor.web = 'damaged'

        actor.behavior = None

        actor.cooldown = max(actor.cooldown, .8)

        clear_source(game, actor)

        return True

    return False





def _anchor(actor, game, upper=False):

    candidates = []

    for platform in actor.world.course.platforms:

        left, right = actor.world.surface_bounds(platform)

        x = max(left + 5, min(right - 5, game.x - actor.direction * 30))

        y = actor.world.surface_height(platform, x)

        if y is None or hypot(x - actor.x, y - actor.y) > 150:

            continue

        if upper and y >= actor.y - 12:

            continue

        if not upper and platform is actor.platform:

            continue

        candidates.append((hypot(x - game.x, y - game.y), platform, x, y))

    return min(candidates, key=lambda row: row[0])[1:] if candidates else None





def sense(actor, game, facts):

    if actor.code not in {'C211', 'C212', 'C213'}:

        return

    near = '유효표적' in facts

    distance = hypot(game.x - actor.x, game.y - actor.y)

    medium = near and 31 < distance <= 135

    def add(test, words):

        if test:

            facts.update(words.split())

    add(actor.cooldown <= 0, '쿨다운0')

    add(medium, '중거리 중거리표적')

    add(near and abs(game.y - actor.y) <= 35, '시야확보')

    add(near and distance < 24, '근접위협')

    add(near and getattr(game, 'space_started', None) is not None, 'C011_도약충전중')

    add(near and game.support is not actor.platform, '틈새')

    add(near and abs(game.y - actor.y) > 22, '고저차')

    add(medium and actor.cooldown <= 0, '돌진기회')

    front = (game.x - actor.x) * actor.direction >= 0

    add(near and front and game.action == 'Combat', '정면공격감지')

    if actor.code == 'C212':

        actor.silk_anchor = _anchor(actor, game, upper=True)

        actor.flank_anchor = _anchor(actor, game)

        add(actor.silk_anchor is not None, '상단앵커')

        add(actor.flank_anchor is not None, '유효앵커')

        intact = actor.web == 'ready'

        add(intact and near and abs(game.y - actor.y) <= 45, '실경로')

        caught = any(row['source'] is actor for row in effects(game)['latches'])

        add(caught, 'C011_포박됨')

    if actor.code == 'C213':

        # Captures are effects, so X/Space release cannot leave a phantom bite queued.

        caught = any(row['source'] is actor for row in effects(game)['latches'])

        facts.discard('동일공격포획')

        add(caught and actor.captured > 0, '동일공격포획')





def counter(actor, game):

    """Return True only when armor deflects; runtime supplies all normal stuns."""

    front = (game.x - actor.x) * actor.direction >= 0

    recovering = actor.cooldown > 0 or getattr(actor, 'behavior', None) in {

        'grasp', 'drag_to_shelter', 'bite_hold', 'silk_bola_tether'}

    if actor.code == 'C213' and front and not recovering:

        start(actor, 'carapace_tuck')

        actor.cooldown = .8

        actor.guard_until = game.time + .25

        return True

    if (actor.code == 'C213' and front

            and game.time < getattr(actor, 'guard_until', 0)):

        return True

    if actor.code == 'C212':

        actor.web = 'damaged'

        clear_source(game, actor)

    if actor.code == 'C211' and getattr(actor, 'behavior', None) == 'dragline_pounce':

        actor.air_speed *= .25

        actor.dragline_broken_until = game.time + .9

    return False





TIMED = {

    'dragline_backstep': .38, 'sidestep_feint': .45, 'dragline_pounce': .8,

    'strike_grasp': .7, 'web_zip_escape': .6, 'web_zip_strike': .65,

    'web_rush': .65, 'bite': .65, 'web_spit': .65, 'web_grapple_move': .75,

    'carapace_tuck': .35, 'grasp': .65, 'drag_to_shelter': .55,

    'bite_hold': .55, 'silk_bola_tether': .65,

}





def _finish(actor, cooldown=.65):

    actor.cooldown = max(actor.cooldown, cooldown)

    actor.behavior = None





def _socket(actor, motions):

    when, point = motions.contact(actor)

    return max(.12, min(.38, when)), point





def step(actor, game, dt, motions):

    if actor.code not in {'C211', 'C212', 'C213'}:

        return False

    intended = actor.intent

    behavior = getattr(actor, 'behavior', None)

    hurt = game.time < actor.hurt_until

    if hurt:

        escape = {'C211': 'dragline_backstep', 'C212': 'web_zip_escape',

                  'C213': 'release_escape'}[actor.code]

        if actor.code == 'C212' and not getattr(actor, 'silk_anchor', None):

            escape = 'evade_drop'

        intended = escape

    if intended in {'evade_hide','release_escape','evade_drop','web_zip_escape','carapace_tuck'} and behavior!=intended:

        clear_source(game,actor)

        actor.behavior=None;behavior=None

        actor.captured=0.

    if behavior == 'repair_web' and actor.web == 'damaged' and not hurt:

        intended = behavior

    elif behavior in TIMED and actor.age < TIMED[behavior] and not hurt:

        # Keep the windup, active window and recovery even when range facts change.

        intended = behavior

    if (behavior in {'drag_to_shelter', 'bite_hold'} and actor.captured <= 0):

        intended = 'recover'

    if intended is None:

        intended = 'idle_scan' if actor.code == 'C211' else (

            'wait_under' if actor.code == 'C212' else 'idle_shelter')

    if (actor.code=='C213' and actor.cooldown>0 and actor.captured<=0
            and intended not in {'release_escape','carapace_tuck'}):
        intended='recover'
    if intended not in set(TIMED)|{'evade_drop','release_escape','relocate','choose_site','build_sheet','repair_web','recover'}:
        actor.behavior=None
        return False
    entering = behavior != intended

    start(actor, intended)

    if entering:

        actor.direction = 1 if game.x >= actor.x else -1

        actor.combat_origin = actor.x, actor.y

        actor.combat_target = game.x, game.y

        actor.air_speed = 0.

        if intended == 'drag_to_shelter':

            actor.shelter_side = 1 if actor.home >= actor.x else -1

        if intended in {'web_zip_escape', 'web_grapple_move'}:

            actor.combat_anchor = getattr(actor, 'silk_anchor' if intended == 'web_zip_escape'

                                          else 'flank_anchor', None)

    previous = actor.age

    actor.age += dt

    action = actor.behavior

    direction = actor.direction

    speed = 0.

    if action == 'dragline_backstep':

        speed = -direction * 105 if actor.age < .26 else 0.

        clear_source(game, actor)

    elif action == 'sidestep_feint':

        speed = -direction * 85 if actor.age < .28 else direction * 30

    elif action == 'dragline_pounce':

        if previous < .18 <= actor.age and not actor.committed:

            actor.vy, actor.air_speed = -120., direction * 155.

        if actor.age >= .18:

            speed = actor.air_speed

        if .23 <= actor.age <= .58 and not actor.committed:

            if attack(actor, game, (actor.x + direction * 12, actor.y - 7), 9):

                actor.committed = True

                latch(actor, game, .35, 'grasp')

    elif action in {'web_zip_escape', 'web_grapple_move'}:

        anchor = getattr(actor, 'combat_anchor', None)

        if anchor and previous < .15 <= actor.age:

            _, x, y = anchor

            duration = .48

            actor.air_speed = max(-190., min(190., (x - actor.x) / duration))

            actor.vy = (y - actor.y) / duration - 350 * duration / 2

        if actor.age >= .15:

            speed = actor.air_speed

    elif action in {'web_zip_strike', 'web_rush'}:

        target_x, _ = actor.combat_target

        speed = direction * (155 if action == 'web_zip_strike' else 105) if (

            .12 <= actor.age < .47 and abs(target_x - actor.x) > 12) else 0.

        if actor.age >= .48:

            start(actor, 'bite')

            actor.age = 0.

    elif action == 'web_spit':

        if previous < .24 <= actor.age:

            x, y = actor.x + direction * 10, actor.y - 9

            dx, dy = actor.combat_target[0] - x, actor.combat_target[1] - 9 - y

            distance = max(1., hypot(dx, dy))

            effects(game)['projectiles'].append({'source': actor, 'x': x, 'y': y,

                'vx': dx / distance * 185, 'vy': dy / distance * 185,

                'until': game.time + .85, 'kind': 'silk'})

            actor.committed = True

    elif action in {'strike_grasp', 'bite', 'grasp', 'bite_hold', 'silk_bola_tether'}:

        when, point = _socket(actor, motions)

        if action == 'silk_bola_tether':

            when = .25

            point = actor.x + direction * min(65., abs(game.x - actor.x)), actor.y - 5

        if not actor.committed and previous < when <= actor.age:

            actor.committed = True

            if action in {'grasp', 'silk_bola_tether'}:

                if touches(game, point, 8.) and abs(game.y - actor.y) < 24:

                    latch(actor, game, 1.25 if action == 'grasp' else .45,

                          'grasp' if action == 'grasp' else 'bola')

            elif action != 'bite_hold' or actor.captured > 0:

                hit = attack(actor, game, point)

                if hit and action == 'strike_grasp':

                    latch(actor, game, .35, 'grasp')

        if action == 'grasp' and actor.committed and actor.captured > 0 and actor.age >= .35:

            start(actor, 'drag_to_shelter')

        elif action == 'bite_hold' and actor.committed:

            clear_source(game, actor)
            _finish(actor,.65)

    elif action == 'drag_to_shelter':

        speed = actor.shelter_side * 28

        if actor.age >= .5:

            start(actor, 'bite_hold')

    elif action in {'stalk', 'approach', 'inspect_target', 'orient'}:

        speed = direction * (23 if action == 'stalk' else 35) if '유효표적' in actor.facts else 0.

    elif action in {'evade_drop', 'release_escape'}:

        speed = -direction * 65 if actor.age < .35 else 0.

        clear_source(game, actor)

    elif action in {'patrol', 'roam'}:

        speed = direction * 17

    elif action == 'choose_site' and actor.age >= .35:

        actor.web = 'anchored'

        actor.web_x, actor.web_y = actor.x, actor.y

        actor.web_platform = actor.platform

        actor.web_local = actor.world.physics._surface(actor.platform).from_world((actor.x, actor.y))

    elif action in {'build_sheet', 'repair_web'} and actor.age >= .85:

        actor.web = 'ready'

        actor.web_expires = game.time + 7.

        actor.behavior = None

    elif action == 'relocate':

        speed = -direction * 20

        if actor.age >= .65:

            actor.web = 'site'

    move(actor, game, dt, speed)

    # Ordinary walking stays on its platform. Pounces and silk traversal may cross gaps.

    if action not in {'dragline_pounce', 'web_zip_escape', 'web_grapple_move'} and not actor.vy:

        left, right = actor.world.surface_bounds(actor.platform)

        actor.x = max(left, min(right, actor.x))

    if actor.behavior == action and action in TIMED and actor.age >= TIMED[action]:

        _finish(actor, 1. if action in {'web_spit', 'silk_bola_tether', 'dragline_pounce'} else .65)

    return True
