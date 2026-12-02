"""Opt-in coyote time, input buffering, and ledge corner correction for C011.

Disabled by default (Game(..., input_forgiveness=False)) so strict v3 behavior
and existing deterministic replays remain unchanged.
"""
from math import isfinite
from typing import NamedTuple

from growth import NORMAL_JUMP_POWER
from physics import capsule_overlaps

COYOTE_WINDOW = 0.075   # 9 ticks at 120Hz
BUFFER_WINDOW = 0.100   # 12 ticks at 120Hz
CORNER_NUDGE_PX = 3.0
EPS = 1e-9


class BufferedAction(NamedTuple):
    action: str
    queued_at: float
    expires_at: float


def in_water(game):
    """Return True when C011 has entered a water volume or pond waterline."""
    if getattr(game, 'in_water', False):
        return True
    water = getattr(game, 'water', None)
    if water is not None:
        for _, left, right, water_y in getattr(water, 'waters', ()):
            if left <= game.x <= right and game.y >= water_y:
                return True
    pond = getattr(game, 'pond', None)
    if pond is not None and game.y >= pond.water_y:
        span = getattr(pond, 'active_span', None)
        if span is None or span[0] <= game.x <= span[1]:
            return True
    return False


class InputForgiveness:
    """Bounded opt-in coyote grace and single-slot input buffer state."""

    def __init__(self, *, coyote_window=COYOTE_WINDOW, buffer_window=BUFFER_WINDOW,
                 corner_nudge_px=CORNER_NUDGE_PX):
        if not isfinite(coyote_window) or coyote_window < 0:
            raise ValueError('Coyote window must be finite and nonnegative.')
        if not isfinite(buffer_window) or buffer_window < 0:
            raise ValueError('Buffer window must be finite and nonnegative.')
        if not isfinite(corner_nudge_px) or corner_nudge_px < 0:
            raise ValueError('Corner nudge must be finite and nonnegative.')
        self.coyote_window = float(coyote_window)
        self.buffer_window = float(buffer_window)
        self.corner_nudge_px = float(corner_nudge_px)
        self.reset()

    def reset(self):
        self.coyote_platform = None
        self.coyote_left_at = None
        self.coyote_prep_platform = None
        self.buffered = None
        self.buffered_power = NORMAL_JUMP_POWER
        self.last_invalidation = None

    @property
    def pending_action(self):
        return None if self.buffered is None else self.buffered.action

    def record_walk_off(self, game, platform):
        """Record coyote grace only on unlaunched, unhurt, dry walk/slide-off."""
        if (platform is None or game.support is not None
                or game.vy < 0 or getattr(game, 'launched', False)
                or game.time < getattr(game, 'hurt_until', 0.)
                or getattr(game, 'run', 'Playing') != 'Playing'
                or getattr(game, 'hp', 100) <= 0
                or in_water(game)):
            self.clear_coyote('ineligible_walk_off')
            return False
        self.coyote_platform = platform
        self.coyote_left_at = float(game.time)
        self.coyote_prep_platform = None
        return True

    def clear_coyote(self, reason=None):
        self.coyote_platform = None
        self.coyote_left_at = None
        self.coyote_prep_platform = None
        if reason is not None:
            self.last_invalidation = reason

    def clear_buffer(self, reason=None):
        self.buffered = None
        self.buffered_power = NORMAL_JUMP_POWER
        if reason is not None:
            self.last_invalidation = reason

    def invalidate(self, reason='invalidated'):
        """Immediately invalidate both coyote grace and any buffered action."""
        self.coyote_platform = None
        self.coyote_left_at = None
        self.coyote_prep_platform = None
        self.buffered = None
        self.buffered_power = NORMAL_JUMP_POWER
        self.last_invalidation = reason

    def coyote_support(self, game):
        """Return the grace platform if coyote time is still valid, else None."""
        if self.coyote_platform is None or self.coyote_left_at is None:
            return None
        if game.support is not None:
            self.clear_coyote('grounded')
            return None
        if (getattr(game, 'launched', False)
                or game.time < getattr(game, 'hurt_until', 0.)
                or getattr(game, 'run', 'Playing') != 'Playing'
                or getattr(game, 'hp', 100) <= 0
                or in_water(game)):
            self.clear_coyote('invalid_state')
            return None
        elapsed = game.time - self.coyote_left_at
        if elapsed < -EPS or elapsed > self.coyote_window + EPS:
            # Expire the walk-off grace without clearing an already-armed coyote prep.
            self.coyote_platform = None
            self.coyote_left_at = None
            return None
        return self.coyote_platform

    def arm_coyote_prep(self, platform):
        self.coyote_prep_platform = platform

    def can_launch_coyote(self, game, surface):
        return (surface is not None
                and self.coyote_prep_platform is surface
                and getattr(game, 'run', 'Playing') == 'Playing'
                and getattr(game, 'hp', 100) > 0
                and game.time >= getattr(game, 'hurt_until', 0.)
                and not in_water(game))

    def queue(self, action, now, *, power=NORMAL_JUMP_POWER):
        """Buffer at most one pending action (latest wins)."""
        if not isfinite(now):
            raise ValueError('Buffer timestamp must be finite.')
        now = float(now)
        self.buffered = BufferedAction(action, now, now + self.buffer_window)
        self.buffered_power = float(power)
        return self.buffered

    def consume(self, now, predicate=None):
        """Consume and return the buffered action once valid and eligible, else None."""
        if self.buffered is None:
            return None
        action, queued_at, expires_at = self.buffered
        if now < queued_at - EPS or now > expires_at + EPS:
            self.clear_buffer('expired')
            return None
        if predicate is not None and not predicate(action):
            return None
        self.buffered = None
        return action


def corner_nudge(game, prev_x, prev_y, platforms, *, max_nudge=CORNER_NUDGE_PX):
    """Return (nudged_x, platform) when descending misses a platform edge by <= max_nudge px."""
    if getattr(game, 'support', None) is not None or game.vy <= 0 or in_water(game):
        return None
    curr_x, curr_y = float(game.x), float(game.y)
    prev_x, prev_y = float(prev_x), float(prev_y)
    if not all(map(isfinite, (prev_x, prev_y, curr_x, curr_y))) or curr_y < prev_y - EPS:
        return None
    physics = getattr(game, 'physics', None)
    surfaces = getattr(physics, '_surfaces', None) if physics is not None else None
    best = None
    for p in platforms:
        x0, x1, py = float(p.x0), float(p.x1), float(p.y)
        pose = surfaces.get(id(p)) if surfaces is not None else None
        if pose is not None and (pose.body.angle != 0. or pose.translation != (0., 0.)):
            bx0, _, bx1, _ = pose.bounds
            x0, x1 = float(bx0), float(bx1)
        if x0 <= curr_x <= x1:
            continue
        if x0 - max_nudge - EPS <= curr_x < x0:
            miss = x0 - curr_x
            nudged_x = min(x0 + 0.5, 0.5 * (x0 + x1))
        elif x1 < curr_x <= x1 + max_nudge + EPS:
            miss = curr_x - x1
            nudged_x = max(x1 - 0.5, 0.5 * (x0 + x1))
        else:
            continue
        edge_y = py
        if pose is not None:
            height = pose.height_at(nudged_x)
            if height is None:
                continue
            edge_y = float(height)
        if not (prev_y <= edge_y + EPS and curr_y >= edge_y - EPS):
            continue
        if any(capsule_overlaps(other, nudged_x, edge_y) for other in platforms if other is not p):
            continue
        candidate = (miss, edge_y, nudged_x, p)
        if best is None or candidate[:2] < best[:2]:
            best = candidate
    return None if best is None else (best[2], best[3])


def step_forgiveness(game):
    """Apply water invalidation and consume one eligible buffered action."""
    fg = game.forgiveness
    if game.run != 'Playing' or getattr(game, 'hp', 100) <= 0:
        fg.invalidate('inactive')
        return None
    if in_water(game):
        fg.invalidate('water')
        if game.prep is not None and game.support is None:
            game.prep = None
        return None
    if fg.buffered is None:
        return None

    def eligible(action):
        if game.support is None or game.prep is not None or game.time < game.hurt_until:
            return False
        if action == 'space':
            return game.work is None and game.transition is None
        if action in ('x', 'f'):
            return (not (game.work and game.work['key'] == 'x')
                    and not (game.transition and game.transition_kind != 'feed_return'))
        return False

    power = fg.buffered_power
    action = fg.consume(game.time, eligible)
    if action == 'space':
        fg.buffered_power = NORMAL_JUMP_POWER
        game.jump_request(power)
    elif action in ('x', 'f'):
        game.start_work(action)
    return action
