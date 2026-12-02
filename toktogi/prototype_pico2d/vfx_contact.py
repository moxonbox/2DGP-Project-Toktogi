"""Independent scalar oracle for a moving triangle mesh against a finite water segment."""
from math import sqrt,copysign,isfinite,inf

def crossings(previous,current,water,indices=()):
    if len(previous)!=len(current) or not previous:raise ValueError('Invalid contact trajectory')
    y,lo,hi=water[3],water[1],water[2]
    result=[min(p[1] for p in previous),max(p[1] for p in previous),
            min(p[1] for p in current),max(p[1] for p in current),inf,0.,0.,0.,inf,0.,0.,0.,inf,-inf,inf,0.,0.,0.]
    air_lo,air_hi=0.,1.
    for a,b in zip(previous,current):
        dy=b[1]-a[1]
        if dy<0:air_lo=max(air_lo,(y-a[1])/dy)
        elif dy>0:air_hi=min(air_hi,(y-a[1])/dy)
        elif a[1]>=y:air_hi=-inf
    if air_lo<air_hi:result[12:14]=air_lo,air_hi
    def accept(u,x,vx,vy):
        if not all(map(isfinite,(u,x,vx,vy))):raise ValueError('Nonfinite contact trajectory')
        if not 0<u<=1 or not lo<=x<=hi or vy==0:return
        offset=4 if vy<0 else 8
        if (u,x,vx,vy)<tuple(result[offset:offset+4]):result[offset:offset+4]=u,x,vx,vy
        if vy>0 and result[12]<result[13] and u>result[12] and (u,x,vx,vy)<tuple(result[14:18]):result[14:18]=u,x,vx,vy
    for a,b in zip(previous,current):
        dx,dy=b[0]-a[0],b[1]-a[1]
        if dy:
            u=(y-a[1])/dy;accept(u,a[0]+dx*u,dx*120,dy*120)
    if isinstance(indices,bytes):indices=memoryview(indices).cast('I')
    cross=lambda a,b:a[0]*b[1]-a[1]*b[0]
    edges={tuple(sorted((indices[i+j],indices[i+(j+1)%3]))) for i in range(0,len(indices),3) for j in range(3)}
    for ia,ib in edges:
        a,b=previous[ia],previous[ib];da=tuple(current[ia][k]-a[k] for k in range(2));db=tuple(current[ib][k]-b[k] for k in range(2))
        for x in (lo,hi):
            aq=(a[0]-x,a[1]-y);bq=(b[0]-x,b[1]-y)
            aa=cross(da,db);bb=cross(da,bq)+cross(aq,db);cc=cross(aq,bq)
            if aa==0:roots=() if bb==0 else (-cc/bb,)
            else:
                discriminant=bb*bb-4*aa*cc
                if discriminant<0:continue
                q=-.5*(bb+copysign(sqrt(discriminant),bb))
                roots=(-bb/(2*aa),) if q==0 else (q/aa,cc/q)
            for u in roots:
                if not 0<u<=1:continue
                ax,ay=(a[k]+u*da[k] for k in range(2));ex,ey=(b[k]+u*db[k]-(ax,ay)[k] for k in range(2));length=ex*ex+ey*ey
                if length<=1e-24:continue
                v=((x-ax)*ex+(y-ay)*ey)/length
                if -1e-9<=v<=1+1e-9:
                    v=max(0.,min(1.,v));accept(u,x,((1-v)*da[0]+v*db[0])*120,((1-v)*da[1]+v*db[1])*120)
    return result
