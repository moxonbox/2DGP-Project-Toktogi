"""Analytic wind trajectory for optional air presets. No player/physical-water coupling."""
from math import exp,expm1,log,isfinite,hypot


def trajectory(point,velocity,base,wind,dt):
    if not all(type(v) in (int,float) and isfinite(v) for v in (*point,*velocity,*base,*wind,dt)) or not 0<=dt<=1/120+1e-10:
        raise ValueError('Invalid environmental wind trajectory')
    if hypot(*wind)>200.+1e-10:raise ValueError('Environmental wind magnitude')
    if wind==(0.,0.):
        # Deliberately keep the old v2 arithmetic path, including float operation order.
        return tuple(point[i]+velocity[i]*dt for i in range(2)),velocity
    e=exp(-2*dt);one=1-e;force=tuple(.02*w/2 for w in wind)
    end=tuple(point[i]+base[i]*dt+(velocity[i]-base[i])*one/2+force[i]*(dt-one/2) for i in range(2))
    speed=tuple(base[i]+(velocity[i]-base[i])*e+force[i]*one for i in range(2))
    if hypot(*speed)>8.+1e-10:raise ValueError('Environmental wind speed exceeds 8px/s')
    return end,speed


_DEFAULT_TRAJECTORY=trajectory


def rectangle_exit(point,velocity,base,wind,dt,medium):
    """First crossing of a full rectangular medium, including an interior turning extremum."""
    if not medium.full:raise ValueError('Wind medium requires a continuous-trajectory mask provider')
    lower=medium.origin;upper=tuple(lower[i]+medium.size[i] for i in range(2))
    from vfx import Medium
    vectors=(point,velocity,base,wind)
    if (trajectory is _DEFAULT_TRAJECTORY and type(medium) is Medium and all(type(v) is tuple and len(v)==2 for v in vectors)
            and type(dt) in (int,float) and 0<dt<=1/120+1e-10
            and all(type(v) in (int,float) and isfinite(v) for values in vectors for v in values)
            and hypot(*wind)<=200.+1e-10 and hypot(*velocity)<=7.
            and hypot(base[0]+.01*wind[0],base[1]+.01*wind[1])<=7.
            and all(abs(v)<=1e6 for v in (*point,*lower,*upper))
            and all(lower[i]+1<point[i]<upper[i]-1 for i in (0,1))):
        # Speed stays <=7 through this <.009s interval. Boundary cases keep the exact solver.
        return None
    split={0.,dt}
    if wind!=(0.,0.):
        for i in range(2):
            terminal=base[i]+.01*wind[i];decay=velocity[i]-terminal
            ratio=-terminal/decay if decay else -1
            if ratio>0:
                t=-log(ratio)/2
                if 0<t<dt:split.add(t)
    times=sorted(split)
    def inside(t):
        p=trajectory(point,velocity,base,wind,t)[0]
        return all(lower[i]<=p[i]<upper[i] for i in range(2))
    for a,b in zip(times,times[1:]):
        if not inside(a):return a
        if not inside(b):
            for _ in range(48):
                m=(a+b)/2
                if inside(m):a=m
                else:b=m
            return b
    return None
