"""Deterministic game wind. Angles: 0 right, 90 up; strength in px/s²."""
from dataclasses import dataclass,field
from math import isfinite,radians,cos,sin

MAX_WIND=200.

@dataclass(frozen=True,slots=True)
class Wind:
    direction_degrees:float=0.
    strength:float=0.
    acceleration:tuple=field(init=False)

    def __post_init__(self):
        if (type(self.direction_degrees) not in (int,float) or type(self.strength) not in (int,float)
                or not isfinite(self.direction_degrees) or not isfinite(self.strength) or not 0<=self.strength<=MAX_WIND):
            raise ValueError('Wind requires a finite angle and strength in [0, 200] px/s²')
        angle=float(self.direction_degrees)%360;strength=float(self.strength);a=radians(angle)
        object.__setattr__(self,'direction_degrees',angle);object.__setattr__(self,'strength',strength)
        object.__setattr__(self,'acceleration',(round(cos(a)*strength,12),round(-sin(a)*strength,12)))

    @property
    def arrow_width(self):return 0 if not self.strength else 1+round(4*self.strength/MAX_WIND)


def space_wind(current,rng):
    """One decision per fresh Space DOWN; three draws keep input replay reproducible."""
    change=rng.random()<.5
    angle=rng.uniform(-60.,60.);amount=rng.uniform(-40.,40.)
    if not change:return current,False
    # Reflect at the limits so a chosen strength change does not stick to a clamp.
    strength=abs(current.strength+amount)
    if strength>MAX_WIND:strength=2*MAX_WIND-strength
    return Wind(current.direction_degrees+angle,strength),True
