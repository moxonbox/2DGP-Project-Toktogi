"""Pose timing shared by authored rigs and the procedural NPCs."""
from math import pi, sin


def ease(progress):
    progress = min(1., max(0., progress))
    return progress * progress * (3 - 2 * progress)


def turn_step(progress, group):
    """Return a planted yaw goal and lift for one alternating leg group."""
    sample = progress * 16
    goal = 0.
    for start in range(2 * group, 16, 4):
        end = start + 2
        target = min(16, end + 1) / 16 if end + 2 < 16 else 1.
        if sample <= start:
            break
        if sample < end:
            swing = (sample - start) / 2
            return goal + (target - goal) * ease(swing), sin(pi * swing)**2
        goal = target
    return goal, 0.
