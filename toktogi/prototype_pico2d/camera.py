"""One continuous camera for both levels, stepped with simulation time."""
from math import cos, exp, isfinite, sin

MAX_SPEED = 480.0
MAX_SHAKE_AMP = 5.0
MAX_SHAKE_DUR = 0.25
DAMP_X_BASE = 9.0
DAMP_X_LAUNCH = 5.5
LAUNCH_VX_THRESHOLD = 150.0
DAMP_Y_GROUND = 9.5
DAMP_Y_AIR = 4.5
LOOKAHEAD_MAX = 36.0
LOOKAHEAD_TRIGGER_DIST = 28.0
LOOKAHEAD_VX_THRESHOLD = 20.0
LOOKAHEAD_EASE_RATE = 6.5
HARD_LAND_VY = 370.0


def _damp(current, target, rate, dt, max_speed=MAX_SPEED):
    delta = (target - current) * (1.0 - exp(-rate * dt))
    cap = max_speed * dt
    if delta > cap:
        delta = cap
    elif delta < -cap:
        delta = -cap
    return current + delta


def _read_obs(game):
    hurt_until = float(getattr(game, 'hurt_until', 0.0) or 0.0)
    attack_hits = int(getattr(game, 'attack_hits', 0) or 0)
    pond = getattr(game, 'pond', None)
    repels = int(getattr(pond, 'repels', 0) or 0) if pond is not None else 0
    support = getattr(game, 'support', None)
    vy = float(getattr(game, 'vy', 0.0) or 0.0)
    return hurt_until, attack_hits, repels, support, vy


class Camera:
    def __init__(self, world):
        self.world = world
        self.x = self.y = 0.
        self.epoch = None
        self.visible = (0., 0., 960., 560.)
        self.shake_x = 0.0
        self.shake_y = 0.0
        self._shake_amp = 0.0
        self._shake_dur = 0.0
        self._shake_t = 0.0
        self._shake_phase = 0.0
        self._sim_time = 0.0
        self._lookahead = 0.0
        self._lookahead_dir = 0
        self._travel_dir = 0
        self._travel_dist = 0.0
        self._base_x = 0.0
        self._last_x = None
        self._prev_x = None
        self._prev_vy = 0.0
        self._prev_support = None
        self._prev_hurt_until = 0.0
        self._prev_attack_hits = 0
        self._prev_repels = 0

    def _clear_shake(self):
        self.shake_x = 0.0
        self.shake_y = 0.0
        self._shake_amp = 0.0
        self._shake_dur = 0.0
        self._shake_t = 0.0

    def _reset_lookahead(self):
        self._lookahead = 0.0
        self._lookahead_dir = 0
        self._travel_dir = 0
        self._travel_dist = 0.0

    def _sync_obs(self, game):
        hurt_until, attack_hits, repels, support, vy = _read_obs(game)
        self._prev_x = float(game.x)
        self._prev_hurt_until = hurt_until
        self._prev_attack_hits = attack_hits
        self._prev_repels = repels
        self._prev_support = support
        self._prev_vy = vy

    def _update_shake_offset(self):
        if self._shake_dur <= 0.0 or self._shake_amp <= 0.0 or self._shake_t + 1e-9 >= self._shake_dur:
            self._clear_shake()
            return
        decay = 1.0 - self._shake_t / self._shake_dur
        env = self._shake_amp * decay * decay
        t = self._sim_time
        self.shake_x = env * sin(t * 58.0 + self._shake_phase)
        self.shake_y = env * cos(t * 47.0 + self._shake_phase * 1.37 + 0.7)

    def add_shake(self, amplitude, duration, *, seed=0):
        if not (isinstance(amplitude, (int, float)) and not isinstance(amplitude, bool) and isfinite(amplitude)):
            return
        if not (isinstance(duration, (int, float)) and not isinstance(duration, bool) and isfinite(duration)):
            return
        amp = min(MAX_SHAKE_AMP, float(amplitude))
        dur = min(MAX_SHAKE_DUR, float(duration))
        if amp <= 0.0 or dur <= 0.0:
            return
        rem_amp = 0.0
        rem_dur = 0.0
        if self._shake_dur > 0.0 and self._shake_t + 1e-9 < self._shake_dur:
            decay = 1.0 - self._shake_t / self._shake_dur
            rem_amp = self._shake_amp * decay * decay
            rem_dur = self._shake_dur - self._shake_t
        if amp >= rem_amp:
            self._shake_phase = float(seed) * 1.61803398875
        self._shake_amp = min(MAX_SHAKE_AMP, max(rem_amp, amp))
        self._shake_dur = min(MAX_SHAKE_DUR, max(rem_dur, dur))
        self._shake_t = 0.0
        self._update_shake_offset()

    def _observe(self, game):
        hurt_until, attack_hits, repels, support, vy = _read_obs(game)
        if hurt_until > self._prev_hurt_until:
            self.add_shake(3.5, 0.14, seed=1)
        if attack_hits > self._prev_attack_hits:
            self.add_shake(2.2, 0.09, seed=2)
        if repels > self._prev_repels:
            self.add_shake(3.2, 0.12, seed=3)
        if self._prev_support is None and support is not None and self._prev_vy > HARD_LAND_VY:
            self.add_shake(2.8, 0.10, seed=4)
        self._prev_hurt_until = hurt_until
        self._prev_attack_hits = attack_hits
        self._prev_repels = repels
        self._prev_support = support
        self._prev_vy = vy

    def _update_lookahead(self, game, dt, vx):
        gx = float(game.x)
        dx = 0.0 if self._prev_x is None else gx - self._prev_x
        self._prev_x = gx
        if abs(dx) > 1e-9:
            direction = 1 if dx > 0.0 else -1
            dist = abs(dx)
        elif abs(vx) > LOOKAHEAD_VX_THRESHOLD:
            direction = 1 if vx > 0.0 else -1
            dist = abs(vx) * dt
        else:
            direction = 0
            dist = 0.0
        if direction != 0:
            if direction == self._travel_dir:
                self._travel_dist += dist
            else:
                self._travel_dir = direction
                self._travel_dist = dist
            if self._travel_dist >= LOOKAHEAD_TRIGGER_DIST:
                self._lookahead_dir = self._travel_dir
        desired = self._lookahead_dir * LOOKAHEAD_MAX
        self._lookahead += (desired - self._lookahead) * (1.0 - exp(-LOOKAHEAD_EASE_RATE * dt))

    def step(self, game, dt):
        if self.world.legacy:
            self.x = self.y = 0.
            self.ensure_visible(game)
            self.x = round(self.x)
            self.y = round(self.y)
            return
        if game.run != 'Playing':
            return
        left, top, right, bottom = self.world.camera_bounds
        if self.epoch != self.world.run_epoch:
            self._clear_shake()
            self._reset_lookahead()
            self._sync_obs(game)
            target_x = max(left, min(right - 960, min(game.x - 240, max(game.x - 720, self.x))))
            target_y = max(top, min(bottom - 560, min(game.y - 140, max(game.y - 400, self.y))))
            self.x, self.y = target_x, target_y
            self.epoch = self.world.run_epoch
            self.ensure_visible(game)
            self._base_x = self.x
            self._last_x = self.x
            return
        if dt <= 0:
            self._clear_shake()
            self._reset_lookahead()
            self._sync_obs(game)
            self.ensure_visible(game)
            self._base_x = self.x
            self._last_x = self.x
            return
        if self._last_x is not None and self.x != self._last_x:
            self._base_x += self.x - self._last_x
        self._sim_time += dt
        if self._shake_dur > 0.0:
            self._shake_t += dt
            if self._shake_t + 1e-9 >= self._shake_dur:
                self._clear_shake()
        self._observe(game)
        self._update_shake_offset()
        vx = float(getattr(game, 'vx', 0.0) or 0.0)
        self._update_lookahead(game, dt, vx)
        base_target_x = max(left, min(right - 960, min(game.x - 240, max(game.x - 720, self._base_x))))
        target_x = max(left, min(right - 960, base_target_x + self._lookahead))
        target_y = max(top, min(bottom - 560, min(game.y - 140, max(game.y - 400, self.y))))
        rate_x = DAMP_X_LAUNCH if abs(vx) > LAUNCH_VX_THRESHOLD else DAMP_X_BASE
        rate_y = DAMP_Y_AIR if getattr(game, 'support', None) is None else DAMP_Y_GROUND
        self._base_x = _damp(self._base_x, base_target_x, rate_x, dt)
        self.x = _damp(self.x, target_x, rate_x, dt)
        self.y = _damp(self.y, target_y, rate_y, dt)
        self.ensure_visible(game)
        self._last_x = self.x

    def ensure_visible(self, game):
        l, t, r, b = self.visible
        left, top, right, bottom = self.world.camera_bounds
        mx, my = min(72., (r - l) / 2), min(76., (b - t) / 2)
        self.x = max(game.x - r + mx, min(game.x - l - mx, self.x))
        self.y = max(game.y - b + my, min(game.y - t - my, self.y))
        self.x = max(left - l - mx, min(right - r + mx, self.x))
        self.y = max(top - t - my, min(bottom - b + my, self.y))

    def point(self, x, y):
        return round(x - (self.x + self.shake_x)), round(y - (self.y + self.shake_y))

    def parallax_point(self, x, y, factor):
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(v)
                   for v in (x, y, self.x, self.y, self.shake_x, self.shake_y, factor)) or not 0 <= factor <= 1:
            raise ValueError('Parallax coordinates must be finite and factor must be between 0 and 1.')
        eff_x = self.x + self.shake_x
        eff_y = self.y + self.shake_y
        return round(x - eff_x * factor), round(y - eff_y * factor)

def verify():
    from world import World
    from types import SimpleNamespace
    w = World.seamless()
    c = Camera(w)
    g = SimpleNamespace(x=990., y=125., run='Playing')
    c.step(g, 1 / 120)
    before = (c.x, c.y)
    g.x = 1010
    c.step(g, 1 / 120)
    assert abs(c.x - before[0]) <= 4 and abs(c.y - before[1]) <= 4
    g.run = 'Paused'
    before = (c.x, c.y)
    g.x = 1800
    c.step(g, 1)
    assert before == (c.x, c.y)
    c.x = .6
    c.y = .4
    assert c.point(1.4, 1.2) == (1, 1)
    return {'continuous_boundary': True, 'paused_camera': True, 'single_rounding': True}
