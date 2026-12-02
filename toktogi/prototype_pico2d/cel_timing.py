"""Decoupled display pose clock for stepped cel animation cadences.

Simulation stays fixed at 120Hz (STEP = 1/120). Display pose sampling
quantizes to stepped cel cadences (12Hz, 24Hz, or 60Hz bypass) without
altering simulation time, physics integration, or combat hit windows.
"""
from math import floor, isfinite

SIM_HZ = 120
STEP = 1.0 / SIM_HZ
CEL_CADENCES = {'12hz': 12.0, '24hz': 24.0, '60hz': 60.0}
_EPS = 1e-9


def _check_finite(name: str, value: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f'{name} must be a finite number, not bool.')
    val = float(value)
    if not isfinite(val):
        raise ValueError(f'{name} must be finite, got {value!r}.')
    return val


def _check_positive(name: str, value: float) -> float:
    val = _check_finite(name, value)
    if val <= 0.0:
        raise ValueError(f'{name} must be > 0, got {value!r}.')
    return val


def stepped_time(sim_time: float, *, fps: float = 12, phase: float = 0.0) -> float:
    """Quantize sim_time onto monotonic step boundaries at fps."""
    t = _check_finite('sim_time', sim_time)
    rate = _check_positive('fps', fps)
    offset = _check_finite('phase', phase)
    return floor((t + offset) * rate + _EPS) / rate


def sample_cel_index(
    age: float,
    duration: float,
    frame_count: int,
    *,
    fps: float = 12,
    hold_window: tuple[float, float, int] | None = None,
    loop: bool = False,
) -> int:
    """Map continuous clip age into a stepped integer frame index [0, frame_count - 1].

    Optional hold_window=(start_s, end_s, frame_index) pins a deliberate
    anticipation or impact keyframe across [start_s, end_s) while keeping
    pre- and post-hold segments stepped and monotonic.
    """
    t_raw = _check_finite('age', age)
    dur = _check_positive('duration', duration)
    rate = _check_positive('fps', fps)
    if isinstance(frame_count, bool) or not isinstance(frame_count, int) or frame_count < 1:
        raise ValueError(f'frame_count must be an int >= 1, got {frame_count!r}.')

    t = (t_raw % dur) if loop else min(max(0.0, t_raw), dur)

    if hold_window is not None:
        if len(hold_window) != 3:
            raise ValueError('hold_window must be (start_s, end_s, frame_index).')
        start_s = _check_finite('hold_window.start_s', hold_window[0])
        end_s = _check_finite('hold_window.end_s', hold_window[1])
        hold_frame = hold_window[2]
        if start_s >= end_s:
            raise ValueError('hold_window requires start_s < end_s.')
        if (isinstance(hold_frame, bool) or not isinstance(hold_frame, int)
                or not (0 <= hold_frame < frame_count)):
            raise ValueError(f'hold_window frame_index out of range [0, {frame_count - 1}].')

        if start_s <= t < end_s:
            return hold_frame
        if t < start_s:
            if hold_frame == 0 or start_s <= 0.0:
                return 0
            q = min(start_s, max(0.0, stepped_time(t, fps=rate)))
            return min(hold_frame - 1, max(0, int(floor((q / start_s) * hold_frame + _EPS))))

        post_frames = frame_count - 1 - hold_frame
        post_span = dur - end_s
        if post_frames <= 0 or post_span <= 0.0:
            return hold_frame
        q = max(0.0, stepped_time(t - end_s, fps=rate))
        offset = int(floor(min(1.0, q / post_span) * post_frames + _EPS))
        return hold_frame + 1 + min(post_frames - 1, max(0, offset))

    q = max(0.0, stepped_time(t, fps=rate))
    if loop:
        q %= dur
    index = int(floor((q / dur) * frame_count + _EPS))
    return min(frame_count - 1, max(0, index))


def cadence_histogram(
    fps: float,
    output_hz: float = 60,
    seconds: float = 1.0,
    *,
    phase: float = 0.0,
) -> dict[str, object]:
    """Measure exact per-step output frame hold runs and counts."""
    rate = _check_positive('fps', fps)
    out_hz = _check_positive('output_hz', output_hz)
    span = _check_positive('seconds', seconds)
    offset = _check_finite('phase', phase)

    total_frames = int(round(out_hz * span))
    if total_frames < 1:
        raise ValueError('output_hz * seconds must cover at least 1 output frame.')

    runs: list[int] = []
    prev_step = None
    for frame in range(total_frames):
        cur_step = stepped_time(frame / out_hz, fps=rate, phase=offset)
        if prev_step is not None and abs(cur_step - prev_step) <= 1e-12:
            runs[-1] += 1
        else:
            runs.append(1)
            prev_step = cur_step

    counts: dict[int, int] = {}
    for length in runs:
        counts[length] = counts.get(length, 0) + 1

    return {
        'fps': rate,
        'output_hz': out_hz,
        'frames': total_frames,
        'runs': tuple(runs),
        'counts': dict(sorted(counts.items())),
    }
