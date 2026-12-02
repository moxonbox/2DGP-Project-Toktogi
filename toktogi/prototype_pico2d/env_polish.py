"""Local foliage brush sway, wet-surface footprints, grounded contact shadows, and additive glow accents."""
from dataclasses import dataclass, field
from math import ceil, cos, exp, floor, hypot, isfinite, pi
from weakref import WeakKeyDictionary
from PIL import Image, ImageChops, ImageDraw

from gpu_frame import draw as draw_frame
from stage_art import MID_PLANTS
from stage_world import WATER_Y

MAX_SWAY_IMPULSES = 8
SWAY_LIFETIME = 0.65
SWAY_BRUSH_RADIUS = 22.0
SWAY_RETRIGGER_AGE = 0.18

WET_DURATION = 2.4
WET_WATER_MARGIN = 6.0
WET_SURFACES = frozenset({'A01', 'A08', 'A13', 'A14', 'A04', 'A06'})
FOOTPRINT_SURFACES = frozenset({'A03', 'A04', 'A05', 'A06', 'A07'})
FOOTPRINT_STEP_PX = 12.0
MAX_FOOTPRINTS = 12
FOOTPRINT_LIFETIME = 1.8

SHADOW_MAX_LIFT = 96.0
GLOW_MAX_TILE = 32


@dataclass
class _SwayImpulse:
    key: object
    x: float
    y: float
    direction: int
    amplitude: float
    age: float
    seq: int
    seed: int


@dataclass
class _Footprint:
    x: float
    y: float
    age: float
    wide: bool


@dataclass
class _EnvState:
    epoch: object = None
    wet_until: float = -1e9
    wet_remaining: float = 0.0
    footprints: list = field(default_factory=list)
    impulses: dict = field(default_factory=dict)
    actor_prev: dict = field(default_factory=dict)
    prev_support: object = None
    last_print_pos: tuple = None
    step_count: int = 0
    seq: int = 0
    initialized: bool = False
    anchors_source: tuple = None
    anchors: tuple = ()

    def clear(self, epoch):
        self.epoch = epoch
        self.wet_until = -1e9
        self.wet_remaining = 0.0
        self.footprints.clear()
        self.impulses.clear()
        self.actor_prev.clear()
        self.prev_support = None
        self.last_print_pos = None
        self.step_count = 0
        self.seq = 0
        self.initialized = False
        self.anchors_source = None
        self.anchors = ()


_STATES = WeakKeyDictionary()


def _world_epoch(game):
    world = getattr(game, 'world', None)
    return getattr(world, 'run_epoch', None) if world is not None else None


def _get_state(game, *, create=True):
    epoch = _world_epoch(game)
    state = _STATES.get(game)
    if state is None:
        if not create:
            return None
        state = _EnvState(epoch=epoch)
        _STATES[game] = state
    elif state.epoch != epoch:
        state.clear(epoch)
    return state


def _visible_bounds(frame, camera):
    width, height = frame.size
    vl, vt, vr, vb = getattr(camera, 'visible', (0, 0, width, height))
    x0 = max(0, ceil(vl))
    y0 = max(0, ceil(vt))
    x1 = min(width, floor(vr))
    y1 = min(height, floor(vb))
    return x0, y0, x1, y1


def _support_asset(game, support):
    if support is None:
        return None
    world = getattr(game, 'world', None)
    if world is not None:
        pids = getattr(world, 'platform_ids', None)
        surface_art = getattr(world, 'surface_art', None)
        if pids is not None and surface_art is not None:
            pid = pids.get(id(support))
            if pid is not None:
                binding = surface_art.get(pid)
                if isinstance(binding, dict):
                    return binding.get('asset')
    return getattr(support, 'asset', None)


def _deterministic_seed(key, x):
    acc = round(x * 7) & 0xFFFF
    for ch in repr(key):
        acc = (acc * 31 + ord(ch)) & 0xFFFF
    return acc


def _foliage_anchors(game, state):
    world = getattr(game, 'world', None)
    custom = getattr(world, 'foliage_anchors', None) if world is not None else None
    course = getattr(world, 'course', None) if world is not None else None
    platforms = getattr(course, 'platforms', ()) if course is not None else ()
    source_key = (id(world), id(platforms), id(custom))
    if state.anchors_source == source_key:
        return state.anchors
    anchors = []
    if world is not None:
        pids = getattr(world, 'platform_ids', {}) or {}
        surface_art = getattr(world, 'surface_art', {}) or {}
        for platform in platforms:
            pid = pids.get(id(platform))
            binding = surface_art.get(pid) if pid is not None else None
            if isinstance(binding, dict) and binding.get('asset') == 'A15':
                cx = (platform.x0 + platform.x1) * 0.5
                anchors.append((pid, float(platform.x0), float(platform.x1),
                                float(platform.y - 48.0), float(platform.y + 24.0), cx))
    if custom:
        for entry in custom:
            if len(entry) == 3:
                key, x, y = entry
                height = 72.0
            else:
                key, x, y, height = entry[:4]
            fx, fy, fh = float(x), float(y), max(16.0, float(height))
            anchors.append((key, fx, fx, fy - fh, fy, fx))
    for index, (_, x, y, height, _, _) in enumerate(MID_PLANTS):
        fx, fy, fh = float(x), float(y), float(height)
        anchors.append((('mid_plant', index), fx, fx, fy - fh, fy, fx))
    state.anchors = tuple(anchors)
    state.anchors_source = source_key
    return state.anchors


def _impulse_offset(impulse):
    if impulse.age < 0.0 or impulse.age >= SWAY_LIFETIME:
        return 0.0
    u = impulse.age / SWAY_LIFETIME
    envelope = (1.0 - u) * exp(-3.5 * u)
    return impulse.direction * impulse.amplitude * envelope * cos(u * 3.5 * pi)


def _trigger_sway(state, key, x, y, direction, speed):
    amplitude = max(2.2, min(7.5, 2.2 + speed * 0.04))
    existing = state.impulses.get(key)
    if existing is not None:
        if existing.age < SWAY_RETRIGGER_AGE and existing.direction == direction:
            existing.amplitude = max(existing.amplitude, amplitude)
            return
        state.seq += 1
        existing.x = x
        existing.y = y
        existing.direction = direction
        existing.amplitude = max(amplitude, existing.amplitude * 0.65)
        existing.age = 0.0
        existing.seq = state.seq
        return
    if len(state.impulses) >= MAX_SWAY_IMPULSES:
        oldest_key = max(state.impulses, key=lambda k: (state.impulses[k].age, -state.impulses[k].seq))
        del state.impulses[oldest_key]
    state.seq += 1
    state.impulses[key] = _SwayImpulse(
        key=key,
        x=x,
        y=y,
        direction=direction,
        amplitude=amplitude,
        age=0.0,
        seq=state.seq,
        seed=_deterministic_seed(key, x),
    )


def _iter_live_actors(game):
    gx = float(getattr(game, 'x', 0.0))
    gy = float(getattr(game, 'y', 0.0))
    gvx = float(getattr(game, 'vx', 0.0) or 0.0)
    if not getattr(game, 'dead', False):
        yield ('player',), gx, gy, gvx
    npcs = getattr(game, 'npcs', None)
    actors = getattr(npcs, 'actors', None) if npcs is not None else None
    if isinstance(actors, dict):
        for code, actor in actors.items():
            if getattr(actor, 'dead', False) or getattr(actor, 'dying', False):
                continue
            ax = float(getattr(actor, 'x', 0.0))
            ay = float(getattr(actor, 'y', 0.0))
            avx = float(getattr(actor, 'vx', 0.0) or 0.0)
            yield ('npc', code), ax, ay, avx


def _spawn_footprint(state, x, y, *, wide):
    if len(state.footprints) >= MAX_FOOTPRINTS:
        state.footprints.pop(0)
    state.footprints.append(_Footprint(x=float(x), y=float(y), age=0.0, wide=wide))
    state.last_print_pos = (float(x), float(y))
    state.step_count += 1


def reset(game):
    """Clear all environmental visual polish state for a game instance."""
    epoch = _world_epoch(game)
    state = _STATES.get(game)
    if state is not None:
        state.clear(epoch)


def step(game, dt):
    """Advance sway impulses, wetness tracking, and wet-surface footprints."""
    state = _get_state(game, create=True)
    if getattr(game, 'run', 'Playing') != 'Playing':
        return
    if not (isinstance(dt, (int, float)) and not isinstance(dt, bool) and isfinite(dt)) or dt <= 0.0:
        return
    dt = float(dt)

    # Decay existing sway impulses and footprints using simulation dt.
    expired_sway = []
    for key, impulse in state.impulses.items():
        impulse.age += dt
        if impulse.age >= SWAY_LIFETIME:
            expired_sway.append(key)
    for key in expired_sway:
        del state.impulses[key]

    if state.footprints:
        alive_prints = []
        for fp in state.footprints:
            fp.age += dt
            if fp.age < FOOTPRINT_LIFETIME:
                alive_prints.append(fp)
        state.footprints = alive_prints

    if state.wet_remaining > 0.0:
        state.wet_remaining = max(0.0, state.wet_remaining - dt)

    now = float(getattr(game, 'time', 0.0) or 0.0)
    gx = float(getattr(game, 'x', 0.0))
    gy = float(getattr(game, 'y', 0.0))
    support = getattr(game, 'support', None)
    asset = _support_asset(game, support)

    # Acquire wetness from pond water or wet leaves / wet wood / leaf litter.
    if gy >= WATER_Y - WET_WATER_MARGIN or (support is not None and asset in WET_SURFACES):
        state.wet_until = max(state.wet_until, now + WET_DURATION)
        state.wet_remaining = WET_DURATION

    # Spawn wet-surface footprints on landing or stepping >= 12px on solid surfaces.
    is_wet = now < state.wet_until and state.wet_remaining > 0.0
    if support is not None:
        floor_y = float(getattr(support, 'y', gy))
        if not state.initialized:
            state.last_print_pos = (gx, floor_y)
        elif is_wet and asset in FOOTPRINT_SURFACES:
            landed = state.prev_support is None
            if landed:
                _spawn_footprint(state, gx, floor_y, wide=True)
            else:
                if state.last_print_pos is None:
                    state.last_print_pos = (gx, floor_y)
                elif hypot(gx - state.last_print_pos[0], floor_y - state.last_print_pos[1]) >= FOOTPRINT_STEP_PX:
                    _spawn_footprint(state, gx, floor_y, wide=(state.step_count % 2 == 0))
    state.prev_support = support

    # Trigger local foliage sway when C011 or alive NPCs brush horizontally near anchors.
    anchors = _foliage_anchors(game, state)
    seen_actors = set()
    for actor_id, ax, ay, avx in _iter_live_actors(game):
        seen_actors.add(actor_id)
        prev = state.actor_prev.get(actor_id)
        if prev is None:
            prev_x = ax - avx * dt if abs(avx) >= 12.0 else ax
        else:
            prev_x = prev[0]
        state.actor_prev[actor_id] = (ax, ay)
        move_dx = ax - prev_x
        if abs(move_dx) < 1e-6 and abs(avx) >= 12.0:
            move_dx = avx * dt
        if abs(move_dx) < 0.5:
            continue
        direction = 1 if move_dx > 0.0 else -1
        speed = max(abs(avx), abs(move_dx) / dt)
        seg_lo = min(prev_x, ax) - SWAY_BRUSH_RADIUS
        seg_hi = max(prev_x, ax) + SWAY_BRUSH_RADIUS
        for key, ax_min, ax_max, y_top, y_bot, center_x in anchors:
            if seg_hi < ax_min or seg_lo > ax_max:
                continue
            if not (y_top - 24.0 <= ay <= y_bot + 20.0):
                continue
            rustle_x = ax if ax_min < ax_max else center_x
            rustle_y = max(y_top + 10.0, min(y_bot - 8.0, ay - 10.0))
            _trigger_sway(state, key, rustle_x, rustle_y, direction, speed)

    for stale in list(state.actor_prev):
        if stale not in seen_actors:
            del state.actor_prev[stale]

    state.initialized = True


def sway_offset(game, key):
    """Return deterministic damped horizontal sway offset in pixels (0.0 when inactive)."""
    state = _get_state(game, create=False)
    if state is None or not state.impulses:
        return 0.0
    impulse = state.impulses.get(key)
    if impulse is None and isinstance(key, (int, float)) and not isinstance(key, bool):
        target_x = float(key)
        best = None
        best_dist = SWAY_BRUSH_RADIUS + 6.0
        for candidate in state.impulses.values():
            dist = abs(candidate.x - target_x)
            if dist <= best_dist:
                best = candidate
                best_dist = dist
        impulse = best
    elif impulse is None and isinstance(key, tuple) and len(key) >= 2 and isinstance(key[1], (int, float)):
        target_x = float(key[1])
        for candidate in state.impulses.values():
            if abs(candidate.x - target_x) <= 2.0:
                impulse = candidate
                break
    return _impulse_offset(impulse) if impulse is not None else 0.0


def paint_under_actors(frame, game, camera):
    """Draw fading wet-surface footprints beneath actors, clipped to camera.visible."""
    state = _get_state(game, create=False)
    if state is None or not state.footprints:
        return 0
    vl, vt, vr, vb = _visible_bounds(frame, camera)
    if vl >= vr or vt >= vb:
        return 0
    brush = draw_frame(frame)
    drawn = 0
    for fp in state.footprints:
        u = fp.age / FOOTPRINT_LIFETIME
        if u < 0.0 or u >= 1.0:
            continue
        fade = (1.0 - u) * (1.0 - u)
        alpha = round(148.0 * fade)
        if alpha <= 0:
            continue
        sx, sy = camera.point(fp.x, fp.y)
        x0 = sx - (2 if fp.wide else 1)
        x1 = sx + 1
        y0 = sy - 1
        y1 = sy
        if x0 < vl or x1 >= vr or y0 < vt or y1 >= vb:
            continue
        brush.ellipse((x0, y0, x1, y1), fill=(18, 34, 38, alpha))
        glint_alpha = round(175.0 * fade * (1.0 - u))
        if glint_alpha > 0:
            brush.point((x0 + 1, y0), fill=(142, 198, 204, glint_alpha))
        drawn += 1
    return drawn


def paint_over_actors(frame, game, camera):
    """Draw subtle pixel reed-tip and droplet rustle arcs for active foliage sway impulses."""
    state = _get_state(game, create=False)
    if state is None or not state.impulses:
        return 0
    vl, vt, vr, vb = _visible_bounds(frame, camera)
    if vl >= vr or vt >= vb:
        return 0
    brush = draw_frame(frame)
    drawn = 0
    for impulse in state.impulses.values():
        u = impulse.age / SWAY_LIFETIME
        if u < 0.0 or u >= 1.0:
            continue
        fade = (1.0 - u) * (1.0 - u)
        arc_alpha = round(144.0 * fade)
        if arc_alpha <= 0:
            continue
        sx, sy = camera.point(impulse.x, impulse.y)
        offset = _impulse_offset(impulse)
        p0 = (sx, sy + 6)
        p1 = (round(sx + offset * 0.6), sy)
        p2 = (round(sx + offset * 1.25), sy - 6)
        if all(vl <= px < vr and vt <= py < vb for px, py in (p0, p1, p2)):
            brush.line((p0, p1, p2), fill=(158, 198, 122, arc_alpha), width=1)
            drawn += 1
        for idx in (0, 1):
            drop_alpha = round((164.0 - idx * 32.0) * fade)
            if drop_alpha <= 0:
                continue
            phase = ((impulse.seed + idx * 7) % 5) - 2
            dx = impulse.direction * (3.0 + idx * 3.0 + 10.0 * u) + phase * 0.5
            dy = -4.0 - idx * 3.0 - 7.5 * u + 15.0 * u * u
            px, py = round(sx + dx), round(sy + dy)
            if vl <= px < vr and vt <= py < vb:
                brush.point((px, py), fill=(182, 224, 214, drop_alpha))
    return drawn


def paint_contact_shadow(frame, camera, world_x, floor_y, lift, *, width=36, light_dx=0.0):
    """Draw a two-ring grounded contact shadow (tight inner core + softer outer penumbra)."""
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(v)
               for v in (world_x, floor_y, lift, width, light_dx)):
        return False
    lift_val = max(0.0, float(lift))
    base_width = max(4.0, float(width))
    fade = max(0.0, 1.0 - lift_val / SHADOW_MAX_LIFT)
    if fade <= 0.0:
        return False
    outer_alpha = round(72.0 * (fade ** 1.25))
    inner_fade = max(0.0, 1.0 - lift_val / 44.0)
    inner_alpha = round(148.0 * (inner_fade ** 1.6))
    if outer_alpha <= 0 and inner_alpha <= 0:
        return False

    vl, vt, vr, vb = _visible_bounds(frame, camera)
    if vl >= vr or vt >= vb:
        return False

    sx, sy = camera.point(world_x, floor_y)
    shift = max(-16, min(16, round(float(light_dx) * 0.035 * min(1.0, lift_val / 30.0))))
    cx = sx + shift
    cy = sy

    scale = 0.52 + 0.48 * fade
    outer_rx = max(2, round(base_width * 0.5 * scale))
    outer_ry = max(1, round(max(2.0, base_width * 0.11) * scale))
    inner_rx = max(1, round(base_width * 0.27 * (0.45 + 0.55 * inner_fade)))
    inner_ry = max(1, round(max(1.0, base_width * 0.065) * (0.45 + 0.55 * inner_fade)))

    bx0, by0 = cx - outer_rx, cy - outer_ry
    bx1, by1 = cx + outer_rx + 1, cy + outer_ry + 1
    cx0, cy0 = max(vl, bx0), max(vt, by0)
    cx1, cy1 = min(vr, bx1), min(vb, by1)
    if cx0 >= cx1 or cy0 >= cy1:
        return False

    if hasattr(frame, 'alpha_composite'):
        tw, th = bx1 - bx0, by1 - by0
        with Image.new('RGBA', (tw, th)) as tile:
            draw = ImageDraw.Draw(tile)
            if outer_alpha > 0:
                draw.ellipse((0, 0, tw - 1, th - 1), fill=(12, 22, 20, outer_alpha))
            if inner_alpha > 0:
                ix0 = outer_rx - inner_rx
                iy0 = outer_ry - inner_ry
                ix1 = outer_rx + inner_rx
                iy1 = outer_ry + inner_ry
                draw.ellipse((ix0, iy0, ix1, iy1), fill=(8, 15, 14, inner_alpha))
            crop = (cx0 - bx0, cy0 - by0, cx1 - bx0, cy1 - by0)
            if crop == (0, 0, tw, th):
                frame.alpha_composite(tile, (cx0, cy0))
            else:
                with tile.crop(crop) as visible:
                    frame.alpha_composite(visible, (cx0, cy0))
        return True

    brush = draw_frame(frame)
    if outer_alpha > 0:
        brush.ellipse((cx0, cy0, cx1 - 1, cy1 - 1), fill=(12, 22, 20, outer_alpha))
    if inner_alpha > 0:
        ix0 = max(vl, cx - inner_rx)
        iy0 = max(vt, cy - inner_ry)
        ix1 = min(vr - 1, cx + inner_rx)
        iy1 = min(vb - 1, cy + inner_ry)
        if ix0 <= ix1 and iy0 <= iy1:
            brush.ellipse((ix0, iy0, ix1, iy1), fill=(8, 15, 14, inner_alpha))
    return True


def paint_glow_accent(frame, camera, world_x, world_y, radius, color, alpha):
    """Draw a soft radial glow accent strictly bounded inside a <= 32x32px tile."""
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(v)
               for v in (world_x, world_y, radius, alpha)):
        return False
    if radius <= 0.0 or alpha <= 0.0:
        return False
    if not isinstance(color, (tuple, list)) or len(color) < 3:
        return False

    cr = max(0, min(255, round(color[0])))
    cg = max(0, min(255, round(color[1])))
    cb = max(0, min(255, round(color[2])))
    if type(alpha) is float and alpha <= 1.0:
        a_byte = max(0, min(255, round(alpha * 255.0)))
    else:
        a_byte = max(0, min(255, round(alpha)))
    if a_byte <= 0 or (cr == 0 and cg == 0 and cb == 0):
        return False

    vl, vt, vr, vb = _visible_bounds(frame, camera)
    if vl >= vr or vt >= vb:
        return False

    r = max(1, min(GLOW_MAX_TILE // 2, round(float(radius))))
    sx, sy = camera.point(world_x, world_y)
    if r >= GLOW_MAX_TILE // 2:
        tx0, ty0 = sx - 16, sy - 16
        tx1, ty1 = tx0 + GLOW_MAX_TILE, ty0 + GLOW_MAX_TILE
    else:
        tx0, ty0 = sx - r, sy - r
        tx1, ty1 = sx + r + 1, sy + r + 1

    x0, y0 = max(vl, tx0), max(vt, ty0)
    x1, y1 = min(vr, tx1), min(vb, ty1)
    if x0 >= x1 or y0 >= y1:
        return False

    if isinstance(frame, Image.Image):
        w, h = x1 - x0, y1 - y0
        scale = a_byte / 255.0
        inv_r = 1.0 / float(r)
        pixels = []
        for py in range(y0, y1):
            dy = (py - sy) * inv_r
            dy2 = dy * dy
            for px in range(x0, x1):
                dx = (px - sx) * inv_r
                d2 = dx * dx + dy2
                if d2 >= 1.0:
                    pixels.append((0, 0, 0, 0))
                else:
                    falloff = (1.0 - d2 ** 0.5) ** 2
                    gain = scale * falloff
                    pixels.append((
                        round(cr * gain),
                        round(cg * gain),
                        round(cb * gain),
                        round(a_byte * falloff),
                    ))
        with Image.new('RGBA', (w, h)) as glow:
            glow.putdata(pixels)
            with frame.crop((x0, y0, x1, y1)) as region:
                with ImageChops.add(region, glow) as added:
                    frame.paste(added, (x0, y0))
        return True

    # Safe GpuViewport fallback via gpu_frame.draw clipped inside <= 32x32 tile bounds.
    brush = draw_frame(frame)
    for frac, a_frac in ((1.0, 0.25), (0.62, 0.55), (0.3, 0.9)):
        ring_alpha = round(a_byte * a_frac)
        if ring_alpha <= 0:
            continue
        rr = max(1, round(r * frac))
        rx0 = max(x0, sx - rr)
        ry0 = max(y0, sy - rr)
        rx1 = min(x1 - 1, sx + rr)
        ry1 = min(y1 - 1, sy + rr)
        if rx0 <= rx1 and ry0 <= ry1:
            brush.ellipse((rx0, ry0, rx1, ry1), fill=(cr, cg, cb, ring_alpha))
    return True
