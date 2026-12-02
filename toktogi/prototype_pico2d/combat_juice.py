"""Render-only combat hit-stop, tremor, impact shockwaves, wall-bounce FX and AI fairness."""
from array import array
from collections import OrderedDict, deque
from dataclasses import dataclass
from math import cos, exp, floor, isfinite, radians, sin, sqrt
from weakref import WeakKeyDictionary

HITSTOP_LIGHT = 0.045
HITSTOP_HEAVY = 0.075
HITSTOP_HURT = 0.065

RING_CAP = 8
BOUNCE_CAP = 4
BOUNCE_PARTICLES = 4
BOUNCE_LIFE = 0.20

ATTACK_BUDGET = 2
ATTACK_WEIGHT = {
    'C281': 2,
    'C261': 2,
    'C211': 1, 'C212': 1, 'C213': 1,
    'C221': 1, 'C222': 1, 'C231': 1,
    'C241': 1, 'C251': 1, 'C271': 1,
}
HEAVY_ACTORS = frozenset(('C281', 'C261'))

SEPARATION_DIST = 18.0
SEPARATION_SPEED = 18.0
HARD_LAND_IMPACT = 370.0

_STRIKE_ACTIONS = frozenset((
    'strike_grasp', 'bite', 'grasp', 'bite_hold', 'probe', 'rostrum_probe',
    'pierce_probe', 'labium_strike', 'mandible_strike', 'chelicera_bite',
    'tongue_strike',
))

_RING_DEFAULTS = {
    'attack_hit': (0.19, 5.0, 22.0, (252, 232, 148), (164, 156, 108)),
    'heavy':      (0.23, 6.0, 28.0, (255, 244, 186), (194, 162, 102)),
    'hurt':       (0.22, 6.0, 26.0, (248, 138, 96),  (164, 92, 78)),
    'landing':    (0.20, 6.0, 24.0, (196, 232, 152), (116, 146, 112)),
}

_BOUNCE_ANGLES = (-52.0, -18.0, 18.0, 52.0)
_BOUNCE_SPEEDS = (56.0, 72.0, 66.0, 48.0)

_STATES = WeakKeyDictionary()
_FALLBACK_STATES = OrderedDict()
_FALLBACK_CAP = 16


@dataclass(slots=True)
class HitstopEntry:
    remaining: float
    duration: float


@dataclass(slots=True)
class ShockwaveRing:
    x: float
    y: float
    age: float
    life: float
    r0: float
    r1: float
    kind: str


@dataclass(slots=True)
class DustParticle:
    x: float
    y: float
    vx: float
    vy: float


@dataclass(slots=True)
class WallBounce:
    x: float
    y: float
    normal_x: int
    age: float
    life: float
    particles: tuple


class _OffsetCamera:
    """Lightweight display-only camera wrapper; never mutates actor or camera state."""
    __slots__ = ('camera', 'dx', 'dy')

    def __init__(self, camera, dx, dy):
        self.camera = camera
        self.dx = dx
        self.dy = dy

    def point(self, x, y):
        px, py = self.camera.point(x, y)
        return px + self.dx, py + self.dy

    def __getattr__(self, name):
        return getattr(self.camera, name)


def shifted_camera(camera, dx, dy):
    return _OffsetCamera(camera, dx, dy)


class _JuiceState:
    __slots__ = (
        'epoch', 'hitstops', 'held_visual', 'rings', 'bounces', 'seen_events',
        'initialized', 'prev_hurt_until', 'prev_attack_hits', 'prev_repels',
        'prev_support', 'prev_vy', 'prev_vx', 'prev_x',
        'last_hurt_event_until', 'last_attack_hits', 'last_repel_count',
        'last_landing_time', 'wall_bounce_stamp',
    )

    def __init__(self, epoch):
        self.seen_events = deque(maxlen=64)
        self.hitstops = {}
        self.rings = []
        self.bounces = []
        self.reset(epoch)

    def reset(self, epoch):
        self.epoch = epoch
        self.hitstops.clear()
        self.held_visual = None
        self.rings.clear()
        self.bounces.clear()
        self.seen_events.clear()
        self.initialized = False
        self.prev_hurt_until = 0.0
        self.prev_attack_hits = 0
        self.prev_repels = 0
        self.prev_support = None
        self.prev_vy = 0.0
        self.prev_vx = 0.0
        self.prev_x = 0.0
        self.last_hurt_event_until = -1.0
        self.last_attack_hits = 0
        self.last_repel_count = 0
        self.last_landing_time = -1.0
        self.wall_bounce_stamp = -1.0


def _epoch_of(game):
    return getattr(getattr(game, 'world', None), 'run_epoch', None)


def _water_offset(game):
    water = getattr(game, 'water', None)
    return float(getattr(water, 'player_offset', 0.0) or 0.0) if water is not None else 0.0


def _peek_state(game):
    """Read-only lookup for draw paths; never allocates or mutates state."""
    if game is None:
        return None
    try:
        state = _STATES.get(game)
    except TypeError:
        entry = _FALLBACK_STATES.get(id(game))
        state = entry[1] if entry is not None and entry[0] is game else None
    if state is None or state.epoch != _epoch_of(game):
        return None
    return state


def _get_state(game):
    epoch = _epoch_of(game)
    try:
        state = _STATES.get(game)
        if state is None:
            state = _JuiceState(epoch)
            _STATES[game] = state
        elif state.epoch != epoch:
            state.reset(epoch)
        return state
    except TypeError:
        key = id(game)
        entry = _FALLBACK_STATES.get(key)
        if entry is None or entry[0] is not game:
            state = _JuiceState(epoch)
            _FALLBACK_STATES[key] = (game, state)
            if len(_FALLBACK_STATES) > _FALLBACK_CAP:
                _FALLBACK_STATES.popitem(last=False)
        else:
            state = entry[1]
            _FALLBACK_STATES.move_to_end(key)
            if state.epoch != epoch:
                state.reset(epoch)
        return state


def reset(game):
    state = _peek_state(game)
    if state is not None:
        state.reset(_epoch_of(game))


def _sync_obs(state, game):
    pond = getattr(game, 'pond', None)
    state.prev_hurt_until = float(getattr(game, 'hurt_until', 0.0) or 0.0)
    state.prev_attack_hits = int(getattr(game, 'attack_hits', 0) or 0)
    state.prev_repels = int(getattr(pond, 'repels', 0) or 0) if pond is not None else 0
    state.prev_support = getattr(game, 'support', None)
    state.prev_vy = float(getattr(game, 'vy', 0.0) or 0.0)
    state.prev_vx = float(getattr(game, 'vx', 0.0) or 0.0)
    state.prev_x = float(getattr(game, 'x', 0.0) or 0.0)
    state.last_attack_hits = max(state.last_attack_hits, state.prev_attack_hits)
    state.last_repel_count = max(state.last_repel_count, state.prev_repels)
    state.initialized = True


def _capture_player_visual(state, game):
    if state.held_visual is not None:
        return
    if getattr(game, 'dying', False) or getattr(game, 'dead', False):
        return
    visual = getattr(game, 'visual', None)
    if callable(visual):
        state.held_visual = visual()


def trigger_hitstop(game, event_id, actors, duration):
    """Record render-only freeze/tremor for specified actors, max-merging concurrent requests."""
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not isfinite(duration) or duration <= 0.0:
        return False
    state = _get_state(game)
    if event_id is not None:
        if event_id in state.seen_events:
            return False
        state.seen_events.append(event_id)
    dur = float(duration)
    applied = False
    for code in actors:
        if not isinstance(code, str) or not code:
            continue
        existing = state.hitstops.get(code)
        if existing is None:
            state.hitstops[code] = HitstopEntry(dur, dur)
        else:
            merged = max(existing.remaining, dur)
            existing.remaining = merged
            existing.duration = max(existing.duration, merged)
        if code == 'C011':
            _capture_player_visual(state, game)
        applied = True
    return applied


def emit_shockwave(game, point, *, kind='attack_hit', life=None, r0=None, r1=None):
    """Push a bounded expanding shockwave ring (cap RING_CAP)."""
    if not isinstance(point, (tuple, list)) or len(point) != 2:
        return False
    px, py = point
    if not (isinstance(px, (int, float)) and isinstance(py, (int, float)) and isfinite(px) and isfinite(py)):
        return False
    state = _get_state(game)
    default_life, default_r0, default_r1, _, _ = _RING_DEFAULTS.get(kind, _RING_DEFAULTS['attack_hit'])
    ring_life = float(default_life if life is None else life)
    if not isfinite(ring_life) or ring_life <= 0.0:
        return False
    while len(state.rings) >= RING_CAP:
        state.rings.pop(0)
    state.rings.append(ShockwaveRing(
        float(px), float(py), 0.0, ring_life,
        float(default_r0 if r0 is None else r0),
        float(default_r1 if r1 is None else r1),
        kind,
    ))
    return True


def _emit_wall_bounce(state, x, y, normal_x):
    while len(state.bounces) >= BOUNCE_CAP:
        state.bounces.pop(0)
    base_dir = 1 if normal_x >= 0 else -1
    particles = []
    for angle_deg, speed in zip(_BOUNCE_ANGLES, _BOUNCE_SPEEDS):
        rad = radians(angle_deg)
        vx = base_dir * cos(rad) * speed
        vy = sin(rad) * speed - 18.0
        particles.append(DustParticle(float(x), float(y), vx, vy))
    state.bounces.append(WallBounce(float(x), float(y), base_dir, 0.0, BOUNCE_LIFE, tuple(particles)))


def on_attack_hit(game, *, target='', point=None, broken=False):
    state = _get_state(game)
    hits = int(getattr(game, 'attack_hits', 0) or 0)
    is_actor = isinstance(target, str) and len(target) == 4 and target[0] == 'C' and target[1:].isdigit()
    is_heavy = bool(broken) or target in HEAVY_ACTORS or not is_actor
    duration = HITSTOP_HEAVY if is_heavy else HITSTOP_LIGHT
    actors = ('C011', target) if (is_actor and target != 'C011') else ('C011',)
    event_id = ('attack_hit', hits, str(target)) if hits > 0 else None
    if trigger_hitstop(game, event_id, actors, duration):
        if point is None:
            direction = -1 if getattr(game, 'view', 'right') == 'left' else 1
            point = (float(getattr(game, 'x', 0.0)) + direction * 26.0,
                     float(getattr(game, 'y', 0.0)) - 16.0 + _water_offset(game))
        emit_shockwave(game, point, kind='heavy' if is_heavy else 'attack_hit')
    state.last_attack_hits = max(state.last_attack_hits, hits)
    state.prev_attack_hits = max(state.prev_attack_hits, hits)
    if target == 'C261':
        pond = getattr(game, 'pond', None)
        repels = int(getattr(pond, 'repels', 0) or 0) if pond is not None else 0
        state.last_repel_count = max(state.last_repel_count, repels)
        state.prev_repels = max(state.prev_repels, repels)


def on_player_hurt(game, *, source='', point=None, hurt_until=None):
    state = _get_state(game)
    stamp = float(hurt_until if hurt_until is not None else getattr(game, 'hurt_until', 0.0) or 0.0)
    is_actor = isinstance(source, str) and len(source) == 4 and source[0] == 'C' and source[1:].isdigit()
    actors = ('C011', source) if (is_actor and source != 'C011') else ('C011',)
    event_id = ('hurt', round(stamp, 5))
    if trigger_hitstop(game, event_id, actors, HITSTOP_HURT):
        if point is None:
            point = (float(getattr(game, 'x', 0.0)),
                     float(getattr(game, 'y', 0.0)) - 20.0 + _water_offset(game))
        emit_shockwave(game, point, kind='hurt')
    state.last_hurt_event_until = max(state.last_hurt_event_until, stamp)


def on_landing(game, point, impact):
    if isinstance(impact, bool) or not isinstance(impact, (int, float)) or not isfinite(impact):
        return
    if float(impact) <= HARD_LAND_IMPACT:
        return
    state = _get_state(game)
    now = float(getattr(game, 'time', 0.0) or 0.0)
    event_id = ('landing', round(now, 5))
    if event_id in state.seen_events:
        return
    state.seen_events.append(event_id)
    emit_shockwave(game, point, kind='landing')
    state.last_landing_time = max(state.last_landing_time, now)


def _infer_attack_target(game):
    now = float(getattr(game, 'time', 0.0) or 0.0)
    work = getattr(game, 'work', None)
    if isinstance(work, dict) and work.get('target') is not None:
        target = work['target']
        if isinstance(target, tuple):
            return target, None, True
    probes = getattr(game, 'collision_probes', None)
    if probes:
        for probe in reversed(probes):
            if isinstance(probe, dict) and probe.get('hit') and probe.get('target') not in (None, 'C011'):
                target = probe['target']
                end = probe.get('end') or probe.get('start')
                return target, end, isinstance(target, tuple)
    npcs = getattr(game, 'npcs', None)
    if npcs is not None:
        actors = getattr(npcs, 'actors', {})
        best = None
        for actor in actors.values():
            hu = float(getattr(actor, 'hurt_until', 0.0) or 0.0)
            if hu > now and (best is None or hu > best[0]):
                best = (hu, actor.code, (float(actor.x), float(actor.y) - 12.0))
        if best is not None:
            return best[1], best[2], False
    probe = getattr(game, 'attack_probe', None)
    if isinstance(probe, tuple) and len(probe) == 2:
        return '', probe[1], False
    return '', None, False


def _detect_wall_bounce(state, game, dt, hurt_until, now, support, gx, gy, vx):
    if now >= hurt_until or support is not None:
        return
    # Require at least one prior tick under this hurt_until so initial hit reversal never false-triggers.
    if abs(state.prev_hurt_until - hurt_until) > 1e-6:
        return
    if abs(state.wall_bounce_stamp - hurt_until) <= 1e-6:
        return
    prev_vx = state.prev_vx
    if abs(prev_vx) < 40.0:
        return
    abrupt = (
        abs(prev_vx) >= 50.0
        and (prev_vx * vx < 0.0 or abs(vx) <= 20.0 or abs(vx) < abs(prev_vx) * 0.35)
    )
    near_bound = False
    if not abrupt and abs(gx - state.prev_x) < abs(prev_vx) * dt * 0.5:
        course = getattr(getattr(game, 'world', None), 'course', None)
        if course is not None:
            for platform in getattr(course, 'platforms', ()):
                if platform.y - 6.0 <= gy - 12.0 and gy - 46.0 <= platform.bottom + 6.0:
                    if prev_vx > 0.0 and abs((platform.x0 - 14.0) - gx) <= 4.0:
                        near_bound = True
                        break
                    if prev_vx < 0.0 and abs((platform.x1 + 14.0) - gx) <= 4.0:
                        near_bound = True
                        break
    if abrupt or near_bound:
        normal_x = -1 if prev_vx > 0.0 else 1
        contact_x = gx - normal_x * 12.0
        contact_y = gy - 20.0 + _water_offset(game)
        state.wall_bounce_stamp = hurt_until
        _emit_wall_bounce(state, contact_x, contact_y, normal_x)


def step(game, dt):
    """Advance combat juice timers and observe read-only game combat transitions."""
    state = _get_state(game)
    if getattr(game, 'run', 'Playing') != 'Playing':
        return
    if isinstance(dt, bool) or not isinstance(dt, (int, float)) or not isfinite(dt) or dt <= 0.0:
        _sync_obs(state, game)
        return
    step_dt = float(dt)
    for code in tuple(state.hitstops):
        entry = state.hitstops[code]
        entry.remaining -= step_dt
        if entry.remaining <= 1e-9:
            del state.hitstops[code]
    if 'C011' not in state.hitstops:
        state.held_visual = None
    else:
        _capture_player_visual(state, game)

    if state.rings:
        kept_rings = []
        for ring in state.rings:
            ring.age += step_dt
            if ring.age < ring.life - 1e-9:
                kept_rings.append(ring)
        state.rings = kept_rings
    if state.bounces:
        kept = []
        for bounce in state.bounces:
            bounce.age += step_dt
            if bounce.age < bounce.life - 1e-9:
                for p in bounce.particles:
                    p.x += p.vx * step_dt
                    p.y += p.vy * step_dt
                    p.vy += 120.0 * step_dt
                kept.append(bounce)
        state.bounces = kept

    if not state.initialized:
        _sync_obs(state, game)
        return

    now = float(getattr(game, 'time', 0.0) or 0.0)
    pond = getattr(game, 'pond', None)
    hurt_until = float(getattr(game, 'hurt_until', 0.0) or 0.0)
    attack_hits = int(getattr(game, 'attack_hits', 0) or 0)
    repels = int(getattr(pond, 'repels', 0) or 0) if pond is not None else 0
    support = getattr(game, 'support', None)
    gx = float(getattr(game, 'x', 0.0) or 0.0)
    gy = float(getattr(game, 'y', 0.0) or 0.0)
    vx = float(getattr(game, 'vx', 0.0) or 0.0)
    vy = float(getattr(game, 'vy', 0.0) or 0.0)

    if hurt_until > state.prev_hurt_until + 1e-6 and abs(hurt_until - state.last_hurt_event_until) > 1e-5:
        on_player_hurt(game, hurt_until=hurt_until)

    if repels > state.prev_repels and repels > state.last_repel_count:
        mouth = tuple(pond.mouth) if pond is not None and hasattr(pond, 'mouth') else None
        on_attack_hit(game, target='C261', point=mouth, broken=False)
        state.last_repel_count = repels
        state.last_attack_hits = max(state.last_attack_hits, attack_hits)
    elif attack_hits > state.prev_attack_hits and attack_hits > state.last_attack_hits:
        target, point, broken = _infer_attack_target(game)
        on_attack_hit(game, target=target, point=point, broken=broken)

    if support is not None:
        landings = getattr(game, 'landings', None)
        entry = landings.get(support) if isinstance(landings, dict) else None
        if entry is not None and len(entry) >= 3:
            when, lx, impact = entry[0], entry[1], float(entry[2])
            if impact > HARD_LAND_IMPACT and when > state.last_landing_time + 1e-6:
                on_landing(game, (float(lx), gy + _water_offset(game)), impact)
        elif state.prev_support is None and state.prev_vy > HARD_LAND_IMPACT and now > state.last_landing_time + 1e-6:
            on_landing(game, (gx, gy + _water_offset(game)), state.prev_vy)

    _detect_wall_bounce(state, game, step_dt, hurt_until, now, support, gx, gy, vx)

    state.prev_hurt_until = hurt_until
    state.prev_attack_hits = attack_hits
    state.prev_repels = repels
    state.prev_support = support
    state.prev_vy = vy
    state.prev_vx = vx
    state.prev_x = gx


def is_hitstopped(game, code):
    """Return True while display-only hit-stop is active for actor code."""
    state = _peek_state(game)
    if state is None:
        return False
    entry = state.hitstops.get(code)
    return bool(entry is not None and entry.remaining > 1e-9)


def tremor_offset(game, code):
    """Return deterministic render-only horizontal tremor (dx, 0) in [-2, 2] x [0]."""
    if getattr(game, 'run', 'Playing') != 'Playing':
        return (0, 0)
    state = _peek_state(game)
    if state is None:
        return (0, 0)
    entry = state.hitstops.get(code)
    if entry is None or entry.remaining <= 1e-9:
        return (0, 0)
    ratio = max(0.0, min(1.0, entry.remaining / max(entry.duration, 1e-6)))
    mag = round(2.0 * ratio)
    if mag <= 0:
        return (0, 0)
    now = float(getattr(game, 'time', 0.0) or 0.0)
    phase = int(floor(now * 90.0)) + (0 if code == 'C011' else 1)
    sign = 1 if (phase & 1) == 0 else -1
    return (sign * min(2, mag), 0)


def display_visual(game):
    """Return held C011 visual cell during hit-stop, else live game.visual()."""
    if (getattr(game, 'run', 'Playing') == 'Playing'
            and not getattr(game, 'dying', False)
            and not getattr(game, 'dead', False)):
        state = _peek_state(game)
        if state is not None and state.held_visual is not None:
            entry = state.hitstops.get('C011')
            if entry is not None and entry.remaining > 1e-9:
                return state.held_visual
    return game.visual()


def _lerp_rgb(start, end, u):
    k = max(0.0, min(1.0, u))
    return (
        round(start[0] + (end[0] - start[0]) * k),
        round(start[1] + (end[1] - start[1]) * k),
        round(start[2] + (end[2] - start[2]) * k),
        255,
    )


_VFX_LOOK = {
    # (tint_r, tint_g, tint_b, emissive_gain, bloom_gain, chroma, spec_gain, wrap_light)
    'attack_hit': (1.06, 1.00, 0.72, 1.20, 1.18, 0.14, 0.55, 0.00),
    'heavy':      (1.18, 1.05, 0.80, 1.48, 1.48, 0.24, 0.72, 0.00),
    'hurt':       (1.42, 0.52, 0.40, 1.32, 1.32, 0.28, 0.50, 0.00),
    'landing':    (0.76, 1.12, 0.92, 0.88, 0.90, 0.06, 0.42, 0.00),
    'dust':       (1.02, 1.00, 0.94, 0.45, 0.42, 0.00, 0.35, 0.35),
}


def _filmic(v):
    return v if v <= 0.90 else 0.90 + 0.10 * (1.0 - exp(-(v - 0.90) * 2.5))


def _paint_vfx_sprite(frame, sprite, cx, cy, *, kind, u, light, power, ambient, bloom):
    """Shade 2.5D VFX sprite against scene light and composite linear bloom + dispersion."""
    bw, bh = sprite.bloom_size
    ox, oy = cx - bw // 2, cy - bh // 2
    x0, y0 = max(0, ox), max(0, oy)
    x1, y1 = min(frame.width, ox + bw), min(frame.height, oy + bh)
    if x0 >= x1 or y0 >= y1:
        return False
    w, h = x1 - x0, y1 - y0
    tr, tg, tb, em_gain, bloom_gain, chroma, spec_gain, wrap = _VFX_LOOK.get(kind, _VFX_LOOK['attack_hit'])
    is_dust = wrap > 0.0
    if light is None or len(light) != 2 or not (isfinite(light[0]) and isfinite(light[1])):
        lx, ly = frame.width * 0.45, frame.height * 0.12
    else:
        lx, ly = float(light[0]), float(light[1])
    power = max(0.0, float(power)) if isfinite(power) else 1.15
    ambient = max(0.0, float(ambient)) if isfinite(ambient) else 0.25

    fade = 1.0 if u <= 0.62 else max(0.24, 1.0 - (u - 0.62) / 0.38 * 0.76)
    flash = 1.18 if (not is_dust and u < 0.22) else 1.0
    em_scale = em_gain * flash * (1.0 - 0.35 * u)

    coeff = array('d', [1.0, 0.0, 0.0, 0.0]) * (w * h)
    touched = False
    cdx, cdy = lx - cx, cy - ly
    cd2 = cdx * cdx + cdy * cdy + 13456.0
    c_att = power * 1.32 / (1.0 + cd2 / 32000.0)
    hinv = 1.0 / sqrt(2.0 + 2.0 * 116.0 / sqrt(cd2))
    lx_o, ly_o = lx - ox, ly - oy
    x_min, x_max = x0 - ox, x1 - ox
    y_min, y_max = y0 - oy, y1 - oy
    clip_full = (x_min == 0 and y_min == 0 and x_max == bw and y_max == bh)

    for _, px, py, af, br, bg, bb, nx, ny, nz, er, eg, eb in sprite.active:
        if not clip_full and not (x_min <= px < x_max and y_min <= py < y_max):
            continue
        dx = lx_o - px
        dy = py - ly_o
        d2 = dx * dx + dy * dy + 13456.0
        inv_d = 1.0 / sqrt(d2)
        ldx, ldy, ldz = dx * inv_d, dy * inv_d, 116.0 * inv_d
        att = power * 1.32 / (1.0 + d2 * 0.00003125)
        dot_nl = nx * ldx + ny * ldy + nz * ldz
        if is_dust:
            ndl = (dot_nl + wrap) / (1.0 + wrap)
            if ndl < 0.0:
                ndl = 0.0
            lit = ambient + att * ndl * 0.92 + (1.0 - nz) * att * (0.30 + 0.70 * ndl) * spec_gain
            spec = 0.0
        else:
            ndl = dot_nl if dot_nl > 0.0 else 0.0
            ndh = (nx * ldx + ny * ldy + nz * (ldz + 1.0)) * hinv
            if ndh > 0.0:
                if ndh > 1.0:
                    ndh = 1.0
                n2 = ndh * ndh
                n4 = n2 * n2
                spec = att * ndl * (n4 * n4 * n2) * spec_gain
            else:
                spec = 0.0
            lit = ambient + att * ndl * 0.88
        a = af * fade
        if a <= 1e-4:
            continue
        oi = ((py - y_min) * w + (px - x_min)) * 4
        coeff[oi] = 1.0 - a
        r_v = a * (br * lit + spec + er * em_scale) * tr
        g_v = a * (bg * lit + spec + eg * em_scale) * tg
        b_v = a * (bb * lit + spec + eb * em_scale) * tb
        coeff[oi + 1] = r_v if r_v <= 0.90 else _filmic(r_v)
        coeff[oi + 2] = g_v if g_v <= 0.90 else _filmic(g_v)
        coeff[oi + 3] = b_v if b_v <= 0.90 else _filmic(b_v)
        touched = True

    if bloom:
        if is_dust:
            b_gain = bloom_gain * fade * min(1.6, c_att * 0.85)
        else:
            b_gain = bloom_gain * flash * (1.0 - 0.40 * u) * (0.75 + 0.25 * min(1.8, ambient + c_att))
        k_bloom = 0.65 * b_gain
        if k_bloom > 1e-4:
            kr, kg, kb = k_bloom * tr, k_bloom * tg, k_bloom * tb
            use_chroma = chroma > 0.0 and u < 0.78
            c_keep = 1.0 - chroma
            c_shift = chroma * 1.15
            for bx, by, gr, gg, gb, gr_out, gb_in in sprite.bloom_active:
                if not clip_full and not (x_min <= bx < x_max and y_min <= by < y_max):
                    continue
                if use_chroma:
                    gr = gr * c_keep + gr_out * c_shift
                    gb = gb * c_keep + gb_in * c_shift
                oi = ((by - y_min) * w + (bx - x_min)) * 4
                r_v = coeff[oi + 1] + kr * gr
                g_v = coeff[oi + 2] + kg * gg
                b_v = coeff[oi + 3] + kb * gb
                coeff[oi + 1] = r_v if r_v <= 0.90 else _filmic(r_v)
                coeff[oi + 2] = g_v if g_v <= 0.90 else _filmic(g_v)
                coeff[oi + 3] = b_v if b_v <= 0.90 else _filmic(b_v)
                touched = True

    if not touched:
        return False

    if getattr(frame, 'is_gpu_viewport', False):
        frame.flush()
        frame.canvas.linear_double_patch(coeff, (w, h), (x0, y0))
        frame._changed()
        return True

    from polish_art import VFX_NATIVE_DLL
    if VFX_NATIVE_DLL is not None and getattr(frame, 'mode', None) == 'RGBA':
        from presentation_native import merge
        with frame.crop((x0, y0, x1, y1)) as bg, merge(VFX_NATIVE_DLL, bg, coeff) as out:
            frame.paste(out, (x0, y0))
        return True
    return False


def _composite_clamped(frame, image, cx, cy):
    ox, oy = cx - image.width // 2, cy - image.height // 2
    x0, y0 = max(0, ox), max(0, oy)
    x1, y1 = min(frame.width, ox + image.width), min(frame.height, oy + image.height)
    if x0 >= x1 or y0 >= y1:
        return
    if (x0, y0, x1, y1) == (ox, oy, ox + image.width, oy + image.height):
        frame.alpha_composite(image, (x0, y0))
    else:
        with image.crop((x0 - ox, y0 - oy, x1 - ox, y1 - oy)) as clipped:
            frame.alpha_composite(clipped, (x0, y0))


def paint_juice(frame, game, camera, *, light=None, power=1.15, ambient=0.25, bloom=True):
    """Render lit, bloomed impact shockwaves and wall-bounce FX via shared CPU/GPU draw API."""
    state = _peek_state(game)
    if state is None or (not state.rings and not state.bounces):
        return 0
    from gpu_frame import draw as draw_frame
    from polish_art import DUST_FX_LEFT, DUST_FX_RIGHT, IMPACT_FX, IMPACTS, DUST, VFX_NATIVE_DLL
    brush = draw_frame(frame)
    width, height = frame.width, frame.height
    drawn = 0
    for ring in state.rings:
        from cel_timing import stepped_time
        u = max(0.0, min(1.0, stepped_time(ring.age, fps=24) / max(ring.life, 1e-6)))
        if u >= 1.0:
            continue
        eased = 1.0 - (1.0 - u) ** 2
        radius = ring.r0 + (ring.r1 - ring.r0) * eased
        rx = max(1, round(radius))
        ry = max(1, round(radius * 0.55 if ring.kind == 'landing' else radius))
        cx, cy = camera.point(ring.x, ring.y)
        if cx + rx + 30 < 0 or cx - rx - 30 >= width or cy + ry + 30 < 0 or cy - ry - 30 >= height:
            continue
        _, _, _, c0, c1 = _RING_DEFAULTS.get(ring.kind, _RING_DEFAULTS['attack_hit'])
        color = _lerp_rgb(c0, c1, u)
        brush.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), outline=color, width=1)
        idx = min(3, int(u * 4))
        if not _paint_vfx_sprite(frame, IMPACT_FX[idx], cx, cy, kind=ring.kind, u=u,
                                 light=light, power=power, ambient=ambient, bloom=bloom):
            if VFX_NATIVE_DLL is None and not getattr(frame, 'is_gpu_viewport', False):
                _composite_clamped(frame, IMPACTS[idx], cx, cy)
        drawn += 1

    for bounce in state.bounces:
        u = max(0.0, min(1.0, bounce.age / max(bounce.life, 1e-6)))
        if u >= 1.0:
            continue
        eased = 1.0 - (1.0 - u) ** 2
        cx, cy = camera.point(bounce.x, bounce.y)
        idx = min(3, int(u * 4))
        dust_set = DUST_FX_RIGHT if bounce.normal_x >= 0 else DUST_FX_LEFT
        if not _paint_vfx_sprite(frame, dust_set[idx], cx, cy, kind='dust', u=u,
                                 light=light, power=power, ambient=ambient, bloom=bloom):
            if VFX_NATIVE_DLL is None and not getattr(frame, 'is_gpu_viewport', False):
                _composite_clamped(frame, DUST[idx], cx, cy)
        if u < 0.85:
            arc_r = 5.0 + 9.0 * eased
            pts = []
            for deg in (-60.0, -30.0, 0.0, 30.0, 60.0):
                rad = radians(deg)
                ax = round(cx + bounce.normal_x * cos(rad) * arc_r)
                ay = round(cy + sin(rad) * arc_r)
                pts.append((ax, ay))
            arc_color = _lerp_rgb((238, 242, 218), (144, 158, 138), u)
            brush.line(pts, fill=arc_color, width=2 if u < 0.45 else 1)
        dust_color = _lerp_rgb((224, 228, 202), (132, 146, 128), u)
        for p in bounce.particles:
            px, py = camera.point(p.x, p.y)
            if 0 <= px < width - 1 and 0 <= py < height - 1:
                brush.rectangle((px, py, px + 1, py + 1), fill=dust_color)
        drawn += 1
    return drawn


def attack_allowed(actors, actor, game):
    """Weighted attack budget gate; single-NPC scenarios always return True immediately."""
    if not actors:
        return True
    items = actors.values() if isinstance(actors, dict) else actors
    now = float(getattr(game, 'time', 0.0) or 0.0)
    active_weight = 0
    for other in items:
        if other is actor:
            continue
        if getattr(other, 'hp', 1) <= 0 or getattr(other, 'dying', False) or getattr(other, 'dead', False):
            continue
        if getattr(other, 'action', None) not in _STRIKE_ACTIONS:
            continue
        if getattr(other, 'committed', False):
            continue
        if now < float(getattr(other, 'hurt_until', 0.0) or 0.0):
            continue
        active_weight += ATTACK_WEIGHT.get(getattr(other, 'code', ''), 1)
    if active_weight == 0:
        return True
    my_weight = ATTACK_WEIGHT.get(getattr(actor, 'code', ''), 1)
    return active_weight + my_weight <= ATTACK_BUDGET


def _is_grounded_idle_npc(actor):
    if getattr(actor, 'hp', 1) <= 0 or getattr(actor, 'dying', False) or getattr(actor, 'dead', False):
        return False
    if getattr(actor, 'in_water', False) or getattr(actor, 'bank_entry', None) is not None:
        return False
    if getattr(actor, 'vy', 0.0):
        return False
    platform = getattr(actor, 'platform', None)
    if platform is None:
        return False
    if getattr(actor, 'action', None) in _STRIKE_ACTIONS or getattr(actor, 'committed', False):
        return False
    surface_y = actor.surface_y() if hasattr(actor, 'surface_y') else getattr(platform, 'y', actor.y)
    return abs(actor.y - surface_y) < 0.5


def separate_neighbors(actors, world, dt):
    """Gently nudge overlapping live grounded non-striking same-platform NPCs apart."""
    if not actors or isinstance(dt, bool) or not isinstance(dt, (int, float)) or not isfinite(dt) or dt <= 0.0:
        return ()
    items = list(actors.values()) if isinstance(actors, dict) else list(actors)
    if len(items) <= 1:
        return ()
    by_platform = {}
    for actor in items:
        if _is_grounded_idle_npc(actor):
            by_platform.setdefault(id(actor.platform), []).append(actor)
    max_step = SEPARATION_SPEED * float(dt)
    deltas = {}
    for group in by_platform.values():
        if len(group) < 2:
            continue
        for i in range(len(group)):
            a = group[i]
            for j in range(i + 1, len(group)):
                b = group[j]
                dx = b.x - a.x
                dist = abs(dx)
                if dist >= SEPARATION_DIST:
                    continue
                nudge = min(max_step, (SEPARATION_DIST - dist) * 0.5)
                if dist > 1e-6:
                    direction = 1.0 if dx > 0.0 else -1.0
                else:
                    direction = 1.0 if getattr(a, 'code', '') <= getattr(b, 'code', '') else -1.0
                deltas[id(a)] = deltas.get(id(a), 0.0) - direction * nudge
                deltas[id(b)] = deltas.get(id(b), 0.0) + direction * nudge
    if not deltas:
        return ()
    moved = []
    for actor in items:
        delta = deltas.get(id(actor))
        if not delta:
            continue
        clamped_delta = max(-max_step, min(max_step, delta))
        left, right = world.surface_bounds(actor.platform)
        new_x = max(left, min(right, actor.x + clamped_delta))
        if new_x != actor.x:
            actor.x = new_x
            moved.append(actor)
    return tuple(moved)
