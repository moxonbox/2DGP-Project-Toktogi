"""Small world-anchored HP bars using the jump gauge's drawing palette."""
from math import cos, hypot
from polish_art import HP

MAX_HP = 100
# Game balance values follow documented body-size examples; species damage is unspecified.
DAMAGE = {'C011': 20, 'C211': 30, 'C212': 24, 'C213': 21, 'C221': 36,
          'C222': 34, 'C231': 22, 'C241': 26, 'C251': 28, 'C261': 44, 'C271': 21, 'C281': 50}
NEAR_DISTANCE = 165.
PLAYER_DAMAGE_BY_LEVEL = (20, 25, 32, 40, 50)
TRAIL_HOLD = 0.08
TRAIL_DECAY = 0.32
FLASH_DURATION = 0.12
SHAKE_DURATION = 0.14
TRAIL_COLOR = (245, 224, 178, 220)


def player_attack_damage(level):
    if type(level) is not int or not 1 <= level <= 5:
        raise ValueError('Invalid player attack level')
    return PLAYER_DAMAGE_BY_LEVEL[level-1]


def _trail_ratio(actor, now, current_ratio):
    prev = float(getattr(actor, 'hp_prev_ratio', current_ratio))
    if prev <= current_ratio:
        return current_ratio
    elapsed = now - float(getattr(actor, 'hp_hit_at', -1e9))
    if elapsed <= TRAIL_HOLD:
        return prev
    t = min(1., (elapsed - TRAIL_HOLD) / TRAIL_DECAY)
    eased = 1. - (1. - t) ** 3
    return prev + (current_ratio - prev) * eased


def reset_hp(actor):
    actor.max_hp = MAX_HP
    actor.hp = MAX_HP
    actor.hp_visible_until = 0.
    actor.hp_prev_ratio = 1.0
    actor.hp_hit_at = -1e9
    actor.hp_flash_until = 0.0
    actor.hp_shake_until = 0.0


def damage_hp(actor, time, source_code='C011', source_level=1):
    now = float(time)
    actor.max_hp = getattr(actor, 'max_hp', MAX_HP)
    maximum = max(1, actor.max_hp)
    old_hp = getattr(actor, 'hp', actor.max_hp)
    old_ratio = max(0., min(1., old_hp / maximum))
    actor.hp_prev_ratio = _trail_ratio(actor, now, old_ratio)
    amount = player_attack_damage(source_level) if source_code == 'C011' else DAMAGE.get(source_code, 20)
    actor.hp = max(0, old_hp - amount)
    actor.hp_visible_until = now + 2.
    actor.hp_hit_at = now
    actor.hp_flash_until = now + FLASH_DURATION
    actor.hp_shake_until = now + SHAKE_DURATION


def bar_entries(game):
    """Return visible actors and their world-space bar anchors."""
    enemies = []
    for actor in getattr(getattr(game, 'npcs', None), 'actors', {}).values():
        if getattr(actor, 'dead', False):continue
        near = hypot(actor.x-game.x, actor.y-game.y) <= NEAR_DISTANCE
        active = game.time < max(getattr(actor, 'combat_until', 0.),
                                 getattr(actor, 'hp_visible_until', 0.))
        if near or active:
            enemies.append((actor, actor.x, actor.y+5., False))
    fish = getattr(game, 'pond', None)
    if fish is not None and not getattr(fish, 'dead', False):
        x, y = fish.mouth
        near = hypot(x-game.x, y-game.y) <= NEAR_DISTANCE
        active = (fish.phase in ('warn', 'attack')
                  or game.time < getattr(fish, 'hp_visible_until', 0.))
        if near or active:
            enemies.append((fish, x, getattr(fish, 'body_y', y)+12., False))
    active = (game.action == 'Combat' or game.time < getattr(game, 'hp_visible_until', 0.)
              or game.time < getattr(game, 'hurt_until', 0.))
    if enemies or active:
        offset = getattr(getattr(game, 'water', None), 'player_offset', 0.)
        return [(game, game.x, game.y+offset+5., True), *enemies]
    return []


def draw_hp_bars(frame, game, camera, *, local=False):
    from gpu_frame import draw,paint_over
    from play_view import FIELD, LIME
    brush = draw(frame)
    left, top, right, bottom = getattr(camera, 'visible', (0, 0, *FIELD.size))
    offset_x, offset_y = (0, 0) if local else FIELD.topleft
    width, height = 48, 6
    now = float(getattr(game, 'time', 0.))
    for actor, world_x, world_y, player in bar_entries(game):
        x, y = camera.point(world_x, world_y)
        if not left <= x <= right or not top <= y <= bottom:
            continue
        shake_until = float(getattr(actor, 'hp_shake_until', 0.))
        shake_x = 0
        if now < shake_until:
            rem = max(0., min(1., (shake_until - now) / SHAKE_DURATION))
            hit_at = float(getattr(actor, 'hp_hit_at', now))
            shake_x = round(cos((now - hit_at) * 85.) * 2. * rem)
        x = round(max(left+2, min(right-width-2, x-width/2+shake_x)))+offset_x
        y = round(max(top+2, min(bottom-height-2, y)))+offset_y
        flashing = now < float(getattr(actor, 'hp_flash_until', 0.))
        frame.alpha_composite(HP,(x,y))
        brush.rounded_rectangle(
            (x, y, x+width, y+height), 2,
            fill='#364b57' if flashing else None,
            outline='#e8f0dc' if flashing else None,
        )
        brush.rectangle((x+2, y+2, x+width-2, y+height-2), fill='#455661')
        maximum = max(1, getattr(actor, 'max_hp', MAX_HP))
        ratio = max(0., min(1., getattr(actor, 'hp', maximum)/maximum))
        trail = _trail_ratio(actor, now, ratio)
        filled = round((width-4)*ratio)
        trail_filled = round((width-4)*trail)
        if trail_filled > filled:
            paint_over(frame,'rectangle',(x+2+filled, y+2, x+1+trail_filled, y+height-2), fill=TRAIL_COLOR)
        if filled:
            fill_color = ((232, 248, 196, 245) if player else '#dfac98') if flashing else ((*LIME, 230) if player else '#c38b78')
            paint_over(frame,'rectangle',(x+2, y+2, x+1+filled, y+height-2), fill=fill_color)
