"""Viewport-local interaction prompts and top-of-screen status labels."""
from functools import lru_cache
import math
from pathlib import Path
from weakref import WeakKeyDictionary
from PIL import Image, ImageDraw, ImageFont

KEY_E_ICON = Path(__file__).with_name('ui') / 'interaction_key_e.png'
ICON_OPACITY = .20
POP_IN_DURATION = .12
POP_IN_OFFSET = 5
IDLE_BOB_SPEED = 4.5
REJECT_DURATION = .18

_HINT_STATE = WeakKeyDictionary()
_FALLBACK_STATE = {}


@lru_cache(maxsize=8)
def tile(label):
    if label == 'E':
        with Image.open(KEY_E_ICON) as icon:
            rgba = icon.convert('RGBA')
            with rgba.getchannel('A') as alpha:
                rgba.putalpha(alpha.point(lambda v: round(v * ICON_OPACITY)))
            return rgba
    from game_font import resolve_font
    font = ImageFont.truetype(str(resolve_font()), 20)
    width = round(font.getlength(label)) + 16
    image = Image.new('RGBA', (width, 34))
    draw = ImageDraw.Draw(image)
    draw.fontmode = '1'
    draw.text((width // 2, 17), label, anchor='mm', font=font, fill='white',
              stroke_width=2, stroke_fill=(24, 34, 29, 180))
    return image


def interaction_anchor(app):
    game = app.game
    story = app.story
    controller = game.fungal_launch
    if (controller.intro or (story and story.intro) or 'story_glow' in app.physical_keys.values()
            or game.work or game.prep or game.space_pressed or game.jump_gauge_at is not None
            or game.time < game.hurt_until or controller.pending):
        return None
    if app.contextual_e:
        command, target = game.interaction_selection()
    else:
        _, key, _ = game.work_candidate('e')
        command, target = 'e', game.world.entity(key) if key is not None else None
    if command == 'fungal_launch' and target is not None:
        _, bounds = controller.sensor(target, game.time)
        left, top, right, _ = bounds
        return (left + right) / 2, top
    if command in ('e', 'f') and target is not None:
        x, y = target.point
        return x, y - {'beacon': 30, 'collect': 21, 'food': 32}.get(target.kind, 20)
    if command == 'x' and target is not None:
        x, y = target
        return x, y - 39
    if command == 'g' and story and story.active:
        slot = story.interaction_slot(game)
        if slot is not None:
            art = getattr(app.play_view, 'interactive_fungi', None)
            if art and slot in art.glow:
                mushroom, (left, top) = art.glow_frame(slot, story.strength(game, slot))
                return left + mushroom.width / 2, top
            x, y = story.points[slot]
            return x, y - 30
    return None


def keycap_position(camera, anchor, size):
    x, y = camera.point(*anchor)
    left, top, right, bottom = camera.visible
    width, height = size
    if not (left <= x < right and top <= y < bottom):
        return None
    if right - left < width + 8 or bottom - top < height + 8:
        return None
    position_x = max(left + 4, min(right - width - 4, x - width // 2))
    position_y = max(top + 4, min(bottom - height - 4, y - height - 4))
    return round(position_x), round(position_y)


def _clear_state(app):
    try:
        _HINT_STATE.pop(app, None)
    except TypeError:
        _FALLBACK_STATE.pop(id(app), None)


def _keycap_offset(app, anchor, game):
    now = game.time
    try:
        state = _HINT_STATE.get(app)
        weak_ok = True
    except TypeError:
        state = _FALLBACK_STATE.get(id(app))
        weak_ok = False
    if (state is None or now < state[1]
            or abs(anchor[0] - state[0][0]) > 1.0 or abs(anchor[1] - state[0][1]) > 1.0):
        state = (anchor, now)
        if weak_ok:
            _HINT_STATE[app] = state
        else:
            _FALLBACK_STATE[id(app)] = state
    reject_until = getattr(game, 'reject_until', 0.0)
    if now < reject_until:
        remaining = reject_until - now
        damp = min(1.0, remaining / REJECT_DURATION)
        dx = round(math.cos((REJECT_DURATION - remaining) * 70.0) * 2.0 * damp)
        return dx, 0
    elapsed = now - state[1]
    if elapsed <= POP_IN_DURATION + 1e-9:
        t = min(1.0, elapsed / POP_IN_DURATION)
        ease = t * t * (3.0 - 2.0 * t)
        return 0, round(POP_IN_OFFSET * (1.0 - ease))
    return 0, round(math.sin(now * IDLE_BOB_SPEED))


def paint_hint(app):
    game = app.game
    camera = app.play_view.camera
    left, top, right, bottom = camera.visible
    if game.run == 'Paused':
        label = '일시정지 · P / Esc 계속'
    elif game.run == 'Failed':
        label = 'R · 체크포인트 재시작'
    elif game.run == 'Cleared':
        label = '완료 · R 다시 시작'
    elif game.run == 'Playing' and app.timeline.wall_time < getattr(app, 'restart_notice_until', -1):
        label = app.restart_notice
    elif game.run == 'Playing':
        anchor = interaction_anchor(app)
        if anchor is None:
            _clear_state(app)
            return
        label = 'E'
    else:
        _clear_state(app)
        return
    image = tile(label)
    if label == 'E':
        position = keycap_position(camera, anchor, image.size)
        if position is None:
            _clear_state(app)
            return
        dx, dy = _keycap_offset(app, anchor, game)
        x = max(math.ceil(left), min(math.floor(right - image.width), position[0] + dx))
        y = max(math.ceil(top), min(math.floor(bottom - image.height), position[1] + dy))
    else:
        _clear_state(app)
        x = round(max(left + 8, min(right - image.width - 8, (left + right - image.width) / 2)))
        y = round(max(top + 8, min(bottom - image.height - 8, top + 28)))
    from play_view import FIELD
    if app.gpu_frame and app.gpu_frame.generating:
        app.gpu_frame.canvas.source_over(image.tobytes(), image.size, (x, y))
    else:
        app.screen.alpha_composite(image, (FIELD.x + x, FIELD.y + y))
