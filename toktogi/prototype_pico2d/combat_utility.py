"""Deterministic combat utility scoring for hybrid BT offense branches.

Scores competing actions inside an already-permitted BT combat branch.
Never overrides top-level BT safety, evade, hurt, or fall guards.
"""
from collections.abc import Mapping, Sequence
from math import exp, hypot, isfinite


def clamp01(value: float) -> float:
    """Clamp value into [0.0, 1.0], treating NaN as 0.0."""
    val = float(value)
    if not isfinite(val):
        return 1.0 if val > 0.0 else 0.0
    if val <= 0.0:
        return 0.0
    if val >= 1.0:
        return 1.0
    return val


def linear_curve(value: float, start: float, end: float, *, invert: bool = False) -> float:
    """Linearly map value from start->0.0 to end->1.0, clamped to [0.0, 1.0]."""
    val, lo, hi = float(value), float(start), float(end)
    if not (isfinite(lo) and isfinite(hi)):
        raise ValueError('linear_curve endpoints must be finite.')
    if lo == hi:
        raw = 1.0 if val >= hi else 0.0
    else:
        raw = (val - lo) / (hi - lo)
    score = clamp01(raw)
    return 1.0 - score if invert else score


def bell_curve(value: float, center: float, width: float) -> float:
    """Smooth Gaussian response peaking at 1.0 when value == center."""
    val, mid, sigma = float(value), float(center), float(width)
    if not (isfinite(mid) and isfinite(sigma)) or sigma <= 0.0:
        raise ValueError('bell_curve requires finite center and positive finite width.')
    if not isfinite(val):
        return 0.0
    z = (val - mid) / sigma
    return clamp01(exp(-0.5 * z * z))


def inv_logistic(value: float, midpoint: float, steepness: float = 1.0) -> float:
    """Smooth decreasing logistic curve: 1.0 below midpoint, 0.0 above midpoint."""
    val, mid, slope = float(value), float(midpoint), float(steepness)
    if not (isfinite(mid) and isfinite(slope)) or slope <= 0.0:
        raise ValueError('inv_logistic requires finite midpoint and positive finite steepness.')
    if not isfinite(val):
        return 0.0 if val > 0.0 or val != val else 1.0
    z = max(-60.0, min(60.0, slope * (val - mid)))
    return clamp01(1.0 / (1.0 + exp(z)))


def _flag(context: Mapping, *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in context and context[key] is not None:
            raw = context[key]
            return clamp01(1.0 if raw is True else 0.0 if raw is False else float(raw))
    return clamp01(default)


def _distance(context: Mapping) -> float:
    if 'distance' in context and context['distance'] is not None:
        return max(0.0, float(context['distance']))
    dx = float(context.get('dx', 0.0))
    dy = float(context.get('dy', 0.0))
    return hypot(dx, dy)


def _abs_dy(context: Mapping) -> float:
    if 'abs_dy' in context and context['abs_dy'] is not None:
        return abs(float(context['abs_dy']))
    return abs(float(context.get('dy', 0.0)))


def _ready(context: Mapping) -> float:
    if 'cooldown_ready' in context and context['cooldown_ready'] is not None:
        ready_flag = _flag(context, 'cooldown_ready')
        if ready_flag <= 0.0:
            return 0.0
    cooldown = max(0.0, float(context.get('cooldown', 0.0)))
    return linear_curve(cooldown, 0.6, 0.0)


def _score_c212(action: str, ctx: Mapping) -> tuple[float, dict[str, float]]:
    dist = _distance(ctx)
    abs_dy = _abs_dy(ctx)
    ready = _ready(ctx)
    los = _flag(ctx, 'los', 'line_of_sight', default=1.0)
    web_ready = _flag(ctx, 'web_ready', default=1.0)

    if action == 'web_zip_strike':
        snared = _flag(ctx, 'player_snared')
        reach = inv_logistic(dist, 150.0, 0.05)
        score = clamp01(0.98 * snared * reach * (0.25 + 0.75 * web_ready))
        return score, {'player_snared': snared, 'reach': reach, 'web_ready': web_ready}

    if action == 'web_rush':
        vibrating = _flag(ctx, 'web_vibrating')
        close_mid = inv_logistic(dist, 82.0, 0.07)
        cue = 0.25 + 0.75 * vibrating
        score = clamp01(0.92 * cue * close_mid * web_ready * ready)
        return score, {
            'web_vibrating': vibrating, 'close_mid': close_mid,
            'web_ready': web_ready, 'ready': ready,
        }

    if action == 'web_spit':
        mid_range = bell_curve(dist, 85.0, 38.0)
        score = clamp01(0.90 * mid_range * los * ready)
        return score, {'mid_range': mid_range, 'los': los, 'ready': ready}

    if action == 'web_grapple_move':
        elev = linear_curve(abs_dy, 10.0, 26.0)
        gap = _flag(ctx, 'gap')
        traversal = max(elev, gap)
        anchor = _flag(ctx, 'has_anchor', 'flank_anchor', default=1.0)
        score = clamp01(0.93 * traversal * anchor * ready)
        return score, {'elevation': elev, 'gap': gap, 'anchor': anchor, 'ready': ready}

    return 0.0, {'unknown': 0.0}


def _score_c211(action: str, ctx: Mapping) -> tuple[float, dict[str, float]]:
    dist = _distance(ctx)
    ready = _ready(ctx)
    gap = _flag(ctx, 'gap')

    if action == 'strike_grasp':
        close = inv_logistic(dist, 36.0, 0.12)
        grounded = 1.0 - 0.85 * gap
        score = clamp01(0.92 * close * grounded * ready)
        return score, {'close_range': close, 'grounded': grounded, 'ready': ready}

    if action == 'dragline_pounce':
        mid_range = bell_curve(dist, 86.0, 42.0)
        intact = _flag(ctx, 'dragline_intact', default=1.0)
        gap_boost = 0.84 + 0.14 * gap
        score = clamp01(gap_boost * mid_range * intact * ready)
        return score, {'mid_range': mid_range, 'gap': gap, 'dragline_intact': intact, 'ready': ready}

    if action == 'sidestep_feint':
        charging = _flag(ctx, 'player_charging_jump')
        threat_range = inv_logistic(dist, 125.0, 0.05)
        score = clamp01(0.95 * charging * threat_range + 0.06 * (1.0 - charging) * bell_curve(dist, 45.0, 25.0))
        return score, {'player_charging_jump': charging, 'threat_range': threat_range}

    if action == 'stalk':
        approach = 0.22 + 0.28 * linear_curve(dist, 40.0, 160.0)
        score = clamp01(approach)
        return score, {'fallback_approach': approach}

    return 0.0, {'unknown': 0.0}


def _score_c213(action: str, ctx: Mapping) -> tuple[float, dict[str, float]]:
    dist = _distance(ctx)
    ready = _ready(ctx)
    los = _flag(ctx, 'los', 'line_of_sight', default=1.0)
    captured = _flag(ctx, 'captured')

    if action == 'carapace_tuck':
        incoming = _flag(ctx, 'incoming_frontal_strike', 'frontal_attack')
        recovering = _flag(ctx, 'recovering')
        score = clamp01(0.96 * incoming * (1.0 - 0.85 * recovering))
        return score, {'incoming_frontal_strike': incoming, 'recovering': recovering}

    if action == 'bite_hold':
        score = clamp01(0.95 * captured)
        return score, {'captured': captured}

    if action == 'grasp':
        close = inv_logistic(dist, 32.0, 0.14)
        score = clamp01(0.88 * close * ready * (1.0 - 0.6 * captured))
        return score, {'close_range': close, 'ready': ready, 'captured': captured}

    if action == 'silk_bola_tether':
        mid_range = bell_curve(dist, 62.0, 28.0)
        score = clamp01(0.86 * mid_range * los * ready * (1.0 - 0.7 * captured))
        return score, {'mid_range': mid_range, 'los': los, 'ready': ready}

    return 0.0, {'unknown': 0.0}


def _score_c251(action: str, ctx: Mapping) -> tuple[float, dict[str, float]]:
    dist = _distance(ctx)
    ready = _ready(ctx)
    los = _flag(ctx, 'los', 'line_of_sight', default=1.0)
    gap = _flag(ctx, 'gap')

    if action == 'labium_harpoon':
        mid_range = bell_curve(dist, 48.0, 18.0)
        score = clamp01(0.90 * mid_range * los * ready)
        return score, {'mid_range': mid_range, 'los': los, 'ready': ready}

    if action == 'mandible_strike':
        close = inv_logistic(dist, 28.0, 0.16)
        score = clamp01(0.88 * close * ready)
        return score, {'close_range': close, 'ready': ready}

    if action == 'feint_sprint':
        closing = max(bell_curve(dist, 95.0, 42.0), 0.85 * gap)
        score = clamp01(0.82 * closing * ready)
        return score, {'gap_closing': closing, 'gap': gap, 'ready': ready}

    if action == 'surfactant_jet':
        near_water = _flag(ctx, 'near_water', 'in_water')
        threatened = _flag(ctx, 'threatened')
        if 'hp_ratio' in ctx and ctx['hp_ratio'] is not None:
            threatened = max(threatened, inv_logistic(float(ctx['hp_ratio']), 0.35, 10.0))
        score = clamp01(0.95 * near_water * threatened)
        return score, {'near_water': near_water, 'threatened': threatened}

    return 0.0, {'unknown': 0.0}


def _score_c281(action: str, ctx: Mapping) -> tuple[float, dict[str, float]]:
    dist = _distance(ctx)
    ready = _ready(ctx)
    grounded = _flag(ctx, 'grounded', default=1.0)
    latched = _flag(ctx, 'latched', 'captured')
    countered = _flag(ctx, 'tongue_countered')

    if action == 'tongue_reel':
        score = clamp01(0.98 * latched)
        return score, {'latched': latched}

    if action == 'tongue_strike':
        in_reach = inv_logistic(dist, 80.0, 0.10)
        score = clamp01(0.90 * in_reach * grounded * ready * (1.0 - 0.5 * countered))
        return score, {'tongue_reach': in_reach, 'grounded': grounded, 'ready': ready}

    if action == 'long_jump':
        jump_range = bell_curve(dist, 114.0, 32.0)
        score = clamp01(0.86 * jump_range * grounded * ready)
        return score, {'jump_range': jump_range, 'grounded': grounded, 'ready': ready}

    if action == 'dive_reposition':
        near_water = _flag(ctx, 'near_water', 'water_nearby', 'in_water')
        score = clamp01(0.94 * countered * near_water)
        return score, {'tongue_countered': countered, 'near_water': near_water}

    return 0.0, {'unknown': 0.0}


SPECIES_ACTIONS: dict[str, tuple[str, ...]] = {
    'C212': ('web_zip_strike', 'web_rush', 'web_spit', 'web_grapple_move'),
    'C211': ('strike_grasp', 'dragline_pounce', 'sidestep_feint', 'stalk'),
    'C213': ('carapace_tuck', 'bite_hold', 'grasp', 'silk_bola_tether'),
    'C251': ('labium_harpoon', 'mandible_strike', 'feint_sprint', 'surfactant_jet'),
    'C281': ('tongue_reel', 'tongue_strike', 'long_jump', 'dive_reposition'),
}

_SCORERS = {
    'C212': _score_c212,
    'C211': _score_c211,
    'C213': _score_c213,
    'C251': _score_c251,
    'C281': _score_c281,
}


def score_combat_options(
    code: str,
    context: Mapping,
    candidates: Sequence[str] | None = None,
) -> list[tuple[float, str, dict[str, float]]]:
    """Return deterministically ranked (score, action, breakdown) tuples.

    Ties break ascending by action name with zero randomness.
    """
    action_list = SPECIES_ACTIONS.get(code, ()) if candidates is None else tuple(dict.fromkeys(candidates))
    if not action_list:
        return []
    scorer = _SCORERS.get(code)
    ranked = []
    for action in action_list:
        if scorer is None:
            score, breakdown = 0.0, {'unknown_species': 0.0}
        else:
            score, breakdown = scorer(action, context)
        ranked.append((round(clamp01(score), 6), action, breakdown))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    return ranked


def choose_combat_action(
    code: str,
    context: Mapping,
    candidates: Sequence[str] | None = None,
) -> str | None:
    """Return highest-scoring candidate with score > 0, or None."""
    ranked = score_combat_options(code, context, candidates)
    if not ranked or ranked[0][0] <= 0.0:
        return None
    return ranked[0][1]


def debug_scores(
    code: str,
    context: Mapping,
    candidates: Sequence[str] | None = None,
) -> str:
    """Format ranked utility scores and factor breakdowns for inspection."""
    ranked = score_combat_options(code, context, candidates)
    if not ranked:
        return f'{code}: <no candidates>'
    lines = [f'{code} utility scores:']
    for score, action, breakdown in ranked:
        factors = ', '.join(f'{k}={v:.2f}' for k, v in breakdown.items())
        lines.append(f'  {action}: {score:.3f} ({factors})')
    return '\n'.join(lines)
