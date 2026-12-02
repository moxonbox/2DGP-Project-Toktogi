"""Game-tuned growth and ballistic display plans, not species measurements."""
from math import ceil, isfinite
from physics import GRAVITY

# Successful launches; a threshold affects the following jump, never the current impulse.
JUMP_THRESHOLDS = (0, 5, 12, 24, 40)
VERTICAL_SCALE = (1., 1.05, 1.10, 1.15, 1.20)
HORIZONTAL_SCALE = (1., 1.04, 1.08, 1.12, 1.16)
JUMP_SPEED = 426.
ELASTIC_SPEED = 541.
NORMAL_JUMP_POWER = .75
JUMP_HOLD_SECONDS = .30
JUMP_GAUGE_MIN = .35
JUMP_GAUGE_HALF_SECONDS = .80
JUMP_GAUGE_FIRST_MAX_SECONDS = JUMP_GAUGE_HALF_SECONDS*(1-NORMAL_JUMP_POWER)/(1-JUMP_GAUGE_MIN)


def gauge_power(elapsed):
    if not isfinite(elapsed) or elapsed<0:raise ValueError('Invalid jump gauge time.')
    start=(NORMAL_JUMP_POWER-JUMP_GAUGE_MIN)/(1-JUMP_GAUGE_MIN)
    phase=(elapsed/JUMP_GAUGE_HALF_SECONDS+start)%2
    value=JUMP_GAUGE_MIN+(1-JUMP_GAUGE_MIN)*(phase if phase<=1 else 2-phase)
    return round(value*100+1e-9)/100


def level_for(jumps):
    if type(jumps) is not int or jumps < 0:
        raise ValueError('Successful jump count must be a nonnegative integer.')
    return sum(jumps >= threshold for threshold in JUMP_THRESHOLDS)


def launch_velocity(level, speed, bonus, recovery, aim, direction, *, strength=1.):
    if type(level) is not int or not 1 <= level <= 5 or not isfinite(speed):
        raise ValueError('Invalid growth level or launch speed.')
    if aim not in (-1, 0, 1) or direction not in (-1, 1):
        raise ValueError('Invalid launch orientation.')
    if type(strength) not in (int,float) or not isfinite(strength) or not JUMP_GAUGE_MIN<=strength<=1:
        raise ValueError('Invalid jump strength.')
    power = .82 if recovery and not bonus else 1.
    kick = (148 + (20 if bonus else 0) - aim * 29) * power * HORIZONTAL_SCALE[level-1]
    upward = ((ELASTIC_SPEED if bonus else JUMP_SPEED) * power + aim * 21) * VERTICAL_SCALE[level-1]
    return speed + direction * (kick*strength), -(upward*strength)


def flight_plan(vx, vy, delay, cycle, recovery=False, *, wind=(0.,0.)):
    """Return height, same-altitude range, planned turns and period. Contacts can interrupt."""
    if not all(isfinite(v) for v in (vx, vy, delay, cycle)) or delay < 0 or cycle <= 0:
        raise ValueError('Invalid flight plan.')
    if len(wind)!=2 or not all(isfinite(v) for v in wind) or GRAVITY+wind[1]<=0:raise ValueError('Invalid flight wind.')
    gravity=GRAVITY+wind[1]
    duration = max(0., -2 * vy / gravity)
    height = max(0., -vy) ** 2 / (2 * gravity)
    distance = abs(vx*duration+.5*wind[0]*duration*duration)
    available = max(0, int((duration - delay - .10 + 1e-9) / cycle))
    requested = min(4, max(1, ceil(height / 120 + distance / 250 - .8)))
    turns = 0 if recovery and height < 100 else min(requested, available)
    return height, distance, turns, cycle
