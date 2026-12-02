"""E01 read-only contact contract. No rendering, asset loading, or gameplay collision."""
from dataclasses import dataclass
from math import pi, sqrt, tan, radians, hypot, isfinite, ceil, ulp
from typing import Protocol
from functools import lru_cache

@lru_cache(maxsize=256)
def cap_geometry(volume,theta):
    t=tan(radians(theta)/2);a=(6*volume/(pi*t*(3+t*t)))**(1/3)
    h=a*t;R=(a*a+h*h)/(2*h)
    return a,h,R,h*(4*R-h)/(4*(3*R-h))

def add(a,b):return a[0]+b[0],a[1]+b[1]
def sub(a,b):return a[0]-b[0],a[1]-b[1]
def mul(a,k):return a[0]*k,a[1]*k
def dot(a,b):return a[0]*b[0]+a[1]*b[1]
def unit(a):return mul(a,1/max(hypot(*a),1e-12))
def clamp(x,a,b):return max(a,min(b,x))

@dataclass(frozen=True)
class Shape:
    volume: float
    theta: float = 90.
    supported: bool = False

    def __post_init__(self):
        if not isfinite(self.volume) or self.volume<=0 or not 60<=self.theta<=120:
            raise ValueError('Invalid water volume/contact angle')

    @property
    def r(self):return (3*self.volume/(4*pi))**(1/3)
    @property
    def cap(self):
        return cap_geometry(self.volume,self.theta)
    @property
    def radius(self):
        a,h,R,z=self.cap
        return max(h-z,hypot(a,z)) if self.supported else self.r

@dataclass(frozen=True)
class ContactRef:
    instance_id: tuple
    part_id: str
    provider_kind: str
    geometry_id: str
    topology_id: str
    feature_key: str
    local_coord: float

    def __deepcopy__(self,memo):return self

@dataclass(frozen=True)
class Contact:
    point: tuple
    normal: tuple
    tangent: tuple
    q_t: tuple
    q_tt: tuple
    n_t: tuple
    n_tt: tuple
    curvature: float
    material: str
    ref: ContactRef
    separation: float = 0.
    toi: float = 0.

    def center(self,shape):return add(self.point,mul(self.normal,shape.cap[3]))
    def velocity(self,shape):return add(self.q_t,mul(self.n_t,shape.cap[3]))
    def acceleration(self,shape):return add(self.q_tt,mul(self.n_tt,shape.cap[3]))

class ContactSource(Protocol):
    instance_id: tuple
    provider_kind: str
    geometry_id: str
    topology_id: str
    physics_layer: int
    material: str
    valid: bool
    capabilities: frozenset
    support_id: tuple
    draw_depth: int
    pose_stamp: object
    def bounds(self,t0=0.,t1=1.):...
    def sample(self,ref,t=1.):...
    def project(self,shape,pose,t=1.,max_distance=float('inf'),filter=None):...
    def sweep(self,shape,trajectory,t0=0.,t1=1.,filter=None):...
    def overlaps(self,shape,pose,t=1.,filter=None):...
    def advance(self,shape,ref,ds_center,t=1.,*,t0=None):...
    def occluded(self,segment,t=1.,filter=None):...

class GeneratedSurface:
    provider_kind='generated'
    topology_id='open-top-v1'
    physics_layer=0
    draw_depth=20
    valid=True
    capabilities=frozenset(('bounds','sample','project','sweep','overlaps','advance','occluded','open_surface'))

    def __eq__(self,other):return type(other) is type(self) and self.__dict__==other.__dict__

    def __deepcopy__(self,memo):
        if type(self) is GeneratedSurface:
            clone=GeneratedSurface.__new__(GeneratedSurface);clone.__dict__=self.__dict__.copy()
        else:
            from copy import copy
            clone=copy(self)
        memo[id(self)]=clone
        clone.a=self.a[:];clone.v=self.v[:];clone.acc=self.acc[:]
        clone.previous=tuple(values[:] for values in self.previous)
        return clone

    def __init__(self,key,left,right,y,*,elastic=False,material='leaf',slope=0.):
        if not all(map(isfinite,(left,right,y,slope))) or right<=left:raise ValueError('Invalid water surface')
        self.instance_id=self.support_id=tuple(key)
        self.left,self.right,self.y,self.slope=left,right,y,slope
        self.elastic,self.material=elastic,material
        self.geometry_id=repr(('generated-v1',left,right,y,slope,elastic,material))
        self.a=[0.,0.,0.];self.v=[0.,0.,0.];self.acc=[0.,0.,0.]
        self.previous=(self.a[:],self.v[:],self.acc[:])
        self.pose_stamp=0

    def basis(self,x):
        w=(self.right-self.left)/2
        return [max(0.,1-((x-(self.left+(self.right-self.left)*f))/w)**2)**2 for f in (.25,.5,.75)]

    def deformation(self,x):
        d=self.slope*(x-(self.left+self.right)/2);s=self.slope;w=(self.right-self.left)/2
        for a,f in zip(self.a,(.25,.5,.75)):
            if not a:continue
            u=(x-(self.left+2*w*f))/w
            if abs(u)<1:d+=a*(1-u*u)**2;s-=a*4*u*(1-u*u)/w
        return d,s

    def step(self,dt,foot=None,impact=None):
        self.previous=(self.a[:],self.v[:],self.acc[:]);self.pose_stamp+=1
        if not self.elastic:return
        if foot is None and not impact and not any(self.a) and not any(self.v):return
        if impact:
            x,force=impact;b=self.basis(x);den=sum(k*k for k in b)
            if den>=1e-6:
                self.v=[v+clamp(force,0,500)*k/den for v,k in zip(self.v,b)]
        b=self.basis(foot) if foot is not None else [0.]*3;den=sum(k*k for k in b)
        eq=[8*k/den if den>=1e-6 else 0. for k in b]
        for j in range(3):
            self.acc[j]=-14*self.v[j]-625*(self.a[j]-eq[j])
            self.v[j]+=self.acc[j]*dt;self.a[j]+=self.v[j]*dt
        peak=sum(abs(a) for a in self.a)
        if peak>16:
            factor=16/peak;self.a=[x*factor for x in self.a]
            self.v=[0. if x*v>0 else v for x,v in zip(self.a,self.v)]

    def height(self,x,t=1.,derivative=0):
        if not any(self.a) and not any(self.previous[0]) and not derivative:
            return self.y+self.slope*(x-(self.left+self.right)/2)
        values=[self.previous[derivative][j]*(1-t)+(self.a,self.v,self.acc)[derivative][j]*t for j in range(3)]
        value=sum(k*b for k,b in zip(values,self.basis(x)))
        return value+(self.y+self.slope*(x-(self.left+self.right)/2) if derivative==0 else 0.)

    def _frame(self,x,t):
        values=self._evaluate(x,t)
        return values[1],values[2],values[-1]

    def _evaluate(self,x,t):
        y=self.y+self.slope*(x-(self.left+self.right)/2);slope=self.slope;second=yt=ytt=st=stt=0.
        width=self.right-self.left;w=width/2
        for j,f in enumerate((.25,.5,.75)):
            u=(x-(self.left+width*f))/w
            if abs(u)>=1:continue
            b=(1-u*u)**2;bx=-4*u*(1-u*u)/w;bxx=(-4+12*u*u)/(w*w)
            a=self.previous[0][j]*(1-t)+self.a[j]*t
            v=self.previous[1][j]*(1-t)+self.v[j]*t
            acc=self.previous[2][j]*(1-t)+self.acc[j]*t
            y+=a*b;slope+=a*bx;second+=a*bxx;yt+=v*b;ytt+=acc*b;st+=v*bx;stt+=acc*bx
        D=1+slope*slope;inv=D**-.5;n=(slope*inv,-inv);T=(inv,slope*inv)
        d15=D**1.5;d25=D**2.5
        ns=(1/d15,slope/d15);nss=(-3*slope/d25,(1-2*slope*slope)/d25)
        return (x,y),n,T,(0.,yt),(0.,ytt),mul(ns,st),add(mul(ns,stt),mul(nss,st*st)),second/d15

    def _position_frame(self,x,t):
        y=self.y+self.slope*(x-(self.left+self.right)/2);s=self.slope;w=(self.right-self.left)/2
        for j,f in enumerate((.25,.5,.75)):
            a=self.previous[0][j]*(1-t)+self.a[j]*t
            if not a:continue
            u=(x-(self.left+2*w*f))/w
            if abs(u)<1:y+=a*(1-u*u)**2;s-=a*4*u*(1-u*u)/w
        inv=(1+s*s)**-.5
        return (x,y),(s*inv,-inv),(inv,s*inv)

    def _center_at(self,x,shape,t):
        q,n,T=self._position_frame(x,t)
        return add(q,mul(n,shape.cap[3])),T

    def ref(self,x):return ContactRef(self.instance_id,'surface',self.provider_kind,self.geometry_id,self.topology_id,'top',(x-self.left)/(self.right-self.left))

    def sample(self,ref,t=1.):
        if (not self.valid or ref.instance_id!=self.instance_id or ref.provider_kind!=self.provider_kind or
            ref.geometry_id!=self.geometry_id or ref.topology_id!=self.topology_id or ref.part_id!='surface' or
            ref.feature_key!='top' or not 0<=ref.local_coord<=1 or not 0<=t<=1):
            raise ValueError('E01 stale contact reference')
        x=self.left+ref.local_coord*(self.right-self.left)
        if not any(self.a) and not any(self.previous[0]) and not any(self.v) and not any(self.previous[1]):
            n,T=unit((self.slope,-1.)),unit((1.,self.slope))
            return Contact((x,self.y+self.slope*(x-(self.left+self.right)/2)),n,T,(0.,0.),(0.,0.),(0.,0.),(0.,0.),0.,self.material,ref)
        point,n,T,qt,qtt,nt,ntt,k=self._evaluate(x,t)
        return Contact(point,n,T,qt,qtt,nt,ntt,k,self.material,ref)

    def bounds(self,t0=0.,t1=1.):
        # Sum of absolute mode coefficients bounds every intermediate point, not just sampled extrema.
        d=max(sum(abs(a) for a in self.previous[0]),sum(abs(a) for a in self.a))
        tilt=abs(self.slope)*(self.right-self.left)/2
        return self.left,self.y-d-tilt,self.right,self.y+d+tilt

    def project(self,shape,pose,t=1.,max_distance=float('inf'),filter=None):
        if filter is not None and filter!=self.physics_layer:return None
        x=clamp(pose[0],self.left,self.right)
        flat=not any(self.a) and not any(self.previous[0])
        for _ in range(1 if flat else 6):
            target,T=self._center_at(x,shape,t)
            x=clamp(x+dot(sub(pose,target),T)*T[0],self.left,self.right)
        c=self.sample(self.ref(x),t)
        if hypot(*sub(c.center(shape),pose))>max_distance:return None
        return self._support_contact(shape,c,t)

    def _support_contact(self,shape,c,t):
        x=c.point[0];a=shape.cap[0]
        if x-a*c.tangent[0]<self.left or x+a*c.tangent[0]>self.right:return None
        if not any(self.a) and not any(self.previous[0]):return c
        w=(self.right-self.left)/2
        curvature_bound=8*sum(max(abs(a),abs(b)) for a,b in zip(self.previous[0],self.a))/(w*w)
        if curvature_bound*a*a/2<=.25:return c
        # Reject cap penetration against the whole curved footprint.
        aa,h,R,z=shape.cap;origin=add(c.point,mul(c.normal,h-R))
        for i in range(9):
            xx=x-a+2*a*i/8
            yy=self.height(xx,t);p=(xx,yy)
            if dot(sub(p,c.point),c.normal)>.25 and hypot(*sub(p,origin))<R-.25:return None
        return c

    def _gap(self,shape,pose,t):
        x=clamp(pose[0],self.left,self.right)
        for _ in range(20):
            point,normal,T=self._position_frame(x,t)
            nx=clamp(x+dot(sub(pose,point),T)*T[0],self.left,self.right)
            if abs(nx-x)<1e-10:x=nx;break
            x=nx
        else:raise RuntimeError('E01 nearest surface point did not converge')
        c=self.sample(self.ref(x),t)
        if shape.supported:
            # Cap footprint is checked separately by project; broad sweep uses its conservative envelope.
            r=shape.radius
        else:r=shape.r
        delta=sub(pose,c.point)
        if x==self.left or x==self.right:
            from dataclasses import replace
            n=unit(delta) if hypot(*delta)>1e-12 else c.normal
            return hypot(*delta)-r,replace(c,normal=n,tangent=(-n[1],n[0]))
        return dot(delta,c.normal)-r,c

    def overlaps(self,shape,pose,t=1.,filter=None):
        if filter is not None and filter!=self.physics_layer:return ()
        gap,c=self._gap(shape,pose,t)
        return (c,) if gap<-.25 and dot(sub(pose,c.point),c.normal)>=0 else ()

    def _sweep_speed_bound(self,start,end,t0,t1,u):
        """Bound signed distance speed, including a possible nearest endpoint.

        A point at clamped query x bounds nearest distance and hence nearest x.
        Interior distance changes along N=(s,-1)/sqrt(1+s*s); endpoint distance
        uses the full relative velocity only when its derivative can be minimal.
        """
        delta=sub(end,start);p=add(start,mul(delta,u));at=t0+(t1-t0)*u
        aa=[a+(b-a)*at for a,b in zip(self.previous[0],self.a)]
        bb=[a+(b-a)*t1 for a,b in zip(self.previous[0],self.a)]
        rate=[(b-a)*(t1-t0) for a,b in zip(self.previous[0],self.a)]
        half=(self.right-self.left)/2;tilt=abs(self.slope)*half
        ymin=self.y-tilt+sum(min(0.,a,b) for a,b in zip(aa,bb))
        ymax=self.y+tilt+sum(max(0.,a,b) for a,b in zip(aa,bb))
        qxmin,qxmax=sorted((p[0],end[0]));qymin,qymax=sorted((p[1],end[1]))
        distance=hypot(max(0.,self.left-qxmin,qxmax-self.right),max(abs(ymin-qymax),abs(ymax-qymin)))+1e-8
        lo=max(self.left,qxmin-distance);hi=min(self.right,qxmax+distance)
        def product(a,b,c,d):
            values=(a*c,a*d,b*c,b*d);return min(values),max(values)
        def basis(x,center):return max(0.,1-((x-center)/half)**2)**2
        def derivative(x,center):
            q=(x-center)/half;return -4*q*(1-q*q)/half if abs(q)<1 else 0.
        slo=shi=self.slope;hlo=hhi=0.
        for j,f in enumerate((.25,.5,.75)):
            center=self.left+2*half*f;a,b=basis(lo,center),basis(hi,center)
            bmin=min(a,b);bmax=max(a,b,1. if lo<=center<=hi else 0.)
            h0,h1=product(rate[j],rate[j],bmin,bmax);hlo+=h0;hhi+=h1
            extrema=[0.,derivative(lo,center),derivative(hi,center)]
            for x in (center-half/sqrt(3),center+half/sqrt(3)):
                if lo<=x<=hi:extrema.append(derivative(x,center))
            s0,s1=product(min(aa[j],bb[j]),max(aa[j],bb[j]),min(extrema),max(extrema));slo+=s0;shi+=s1
        v0,v1=product(slo,shi,delta[0],delta[0])
        speed=max(abs(v0-delta[1]+hlo),abs(v1-delta[1]+hhi))
        for endpoint,is_left in ((self.left,True),(self.right,False)):
            if not lo<=endpoint<=hi:continue
            bases=[basis(endpoint,self.left+2*half*f) for f in (.25,.5,.75)]
            slopes=[derivative(endpoint,self.left+2*half*f) for f in (.25,.5,.75)]
            heights=[self.y+self.slope*(endpoint-(self.left+self.right)/2)+sum(a*b for a,b in zip(values,bases)) for values in (aa,bb)]
            slope_values=[self.slope+sum(a*b for a,b in zip(values,slopes)) for values in (aa,bb)]
            vertical=(heights[0]-p[1],heights[1]-end[1])
            d0,d1=product(min(vertical),max(vertical),min(slope_values),max(slope_values))
            may_be_nearest=(endpoint-qxmin+d1>=0) if is_left else (endpoint-qxmax+d0<=0)
            if may_be_nearest:speed=max(speed,hypot(delta[0],delta[1]-sum(a*b for a,b in zip(rate,bases))))
        return speed*(1+1e-5)+1e-9

    def sweep(self,shape,trajectory,t0=0.,t1=1.,filter=None):
        if filter is not None and filter!=self.physics_layer:return ()
        start,end=trajectory;delta=sub(end,start)
        gap,c=self._gap(shape,start,t0)
        if dot(sub(start,c.point),c.normal)<-1e-9:return ()
        if gap<-.001:
            from dataclasses import replace
            return (replace(c,toi=0.,separation=gap),)
        if not any(self.a) and not any(self.previous[0]):
            from dataclasses import replace
            candidates=[];r=shape.r
            n,T,_=self._frame(self.left,1.);a=(self.left,self.height(self.left));b=(self.right,self.height(self.right))
            g=dot(sub(start,a),n)-r;vn=dot(delta,n)
            if vn < -1e-10:
                u=max(0.,-g/vn);p=add(start,mul(delta,u));q=sub(p,mul(n,r))
                if 0<=u<=1 and self.left<=q[0]<=self.right:candidates.append(replace(self.sample(self.ref(q[0])),toi=u,point=q))
            A=dot(delta,delta)
            if A>1e-18:
                for q in (a,b):
                    d=sub(start,q);B=2*dot(d,delta);C=dot(d,d)-r*r;disc=B*B-4*A*C
                    if disc<0:continue
                    u=(-B-sqrt(disc))/(2*A)
                    if -1e-8<=u<=1:
                        u=max(0.,u);N=unit(sub(add(start,mul(delta,u)),q))
                        if dot(delta,N)<-1e-9:candidates.append(replace(self.sample(self.ref(q[0])),toi=u,point=q,normal=N,tangent=(-N[1],N[0])))
            return (min(candidates,key=lambda c:c.toi),) if candidates else ()
        u=0.
        for _ in range(256):
            pose=add(start,mul(delta,u));gap,c=self._gap(shape,pose,t0+(t1-t0)*u)
            if gap<=.001:
                if dot(sub(delta,mul(c.q_t,1/120)),c.normal)>=-1e-9 and u==0:return ()
                from dataclasses import replace
                return (replace(c,toi=u,separation=gap),)
            motion=self._sweep_speed_bound(start,end,t0,t1,u)
            u+=max(1e-7,gap/motion*.8)
            if u>1:return ()
        raise RuntimeError('E01 surface sweep did not converge')

    def advance(self,shape,ref,ds_center,t=1.,*,t0=None):
        """Return the last supported contact, signed centre distance used/left, and its time.

        With t0, surface motion and relative travel advance together over [t0,t].
        Contact.toi is the absolute surface time, including at a footprint boundary.
        """
        from dataclasses import replace
        if t0 is None:t0=t
        if not isfinite(ds_center) or not 0<=t0<=t<=1:raise ValueError('Invalid surface advance')
        self.sample(ref,t0)
        x=self.left+ref.local_coord*(self.right-self.left)
        initial=self._support_contact(shape,self.sample(ref,t0),t0)
        if initial is None:return None,0.,ds_center
        if ds_center==0.:
            a=shape.cap[0];half=(self.right-self.left)/2
            curve_bound=8*sum(max(abs(p),abs(q)) for p,q in zip(self.previous[0],self.a))/(half*half)
            # The complete footprint stays in bounds and below the penetration rejection threshold.
            safe=self.left+a<=x<=self.right-a and curve_bound*a*a/2<=.25
            if self.previous[0]==self.a or safe:
                return replace(self.sample(ref,t),toi=t),0.,0.
        if not any(self.a) and not any(self.previous[0]):
            metric=sqrt(1+self.slope*self.slope);margin=shape.cap[0]/metric
            nx=clamp(x+ds_center/metric,self.left+margin,self.right-margin)
            used=(nx-x)*metric
            fraction=clamp(used/ds_center,0.,1.) if ds_center else 1.
            at=t0+(t-t0)*fraction;c=self.sample(self.ref(nx),at)
            return replace(c,toi=at),used,ds_center-used
        # Bound centre chords to 0.25px and moving-pose intervals to 1/32 tick.
        moving=t0!=t and self.previous[0]!=self.a
        steps=max(1,ceil(abs(ds_center)/.25),32 if moving else 1)
        if steps>256:raise RuntimeError('E01 surface advance budget')
        a=shape.cap[0];half=(self.right-self.left)/2
        curve_bound=8*sum(max(abs(p),abs(q)) for p,q in zip(self.previous[0],self.a))/(half*half)
        # metric >= .1 bounds every centre x; low curvature certifies the complete footprint.
        travel=10*abs(ds_center)+(steps+2)*ulp(max(abs(self.left),abs(self.right),abs(x),1.))
        contact_certified=(type(self) is GeneratedSurface and not any(name in self.__dict__ for name in
                           ('sample','ref','_evaluate','_support_contact','_position_frame','_center_at'))
                           and x-travel-a>=self.left and x+travel+a<=self.right
                           and curve_bound*a*a/2<=.25)
        if contact_certified:
            from surface_native import advance as native_advance
            result=native_advance(self,x,shape.cap[3],ds_center,t0,t,steps)
            if result is not None:
                x,at=result
                c=self.sample(self.ref(x),at)
                return replace(c,toi=t),ds_center,0.
        c=initial
        for index in range(steps):
            u0=index/steps;u1=(index+1)/steps;tm=t0+(t-t0)*(u0+u1)/2
            center,_=self._center_at(x,shape,tm);e=.001
            x2=x+e if x+e<=self.right else x-e
            metric=max(.1,hypot(*sub(self._center_at(x2,shape,tm)[0],center))/abs(x2-x))
            nx=clamp(x+ds_center/steps/metric,self.left,self.right)
            at=t0+(t-t0)*u1
            candidate=True if contact_certified else self._support_contact(shape,self.sample(self.ref(nx),at),at)
            if candidate is None or nx==x and ds_center:
                lo,hi=0.,1.
                for _ in range(32):
                    mid=(lo+hi)/2;at=t0+(t-t0)*(u0+(u1-u0)*mid)
                    candidate=self._support_contact(shape,self.sample(self.ref(x+(nx-x)*mid),at),at)
                    if candidate is None:hi=mid
                    else:lo=mid
                fraction=u0+(u1-u0)*lo;at=t0+(t-t0)*fraction
                c=self.sample(self.ref(x+(nx-x)*lo),at)
                used=ds_center*fraction
                return replace(c,toi=at),used,ds_center-used
            x=nx
            if not contact_certified:c=candidate
        if contact_certified:c=self.sample(self.ref(x),at)
        return replace(c,toi=t),ds_center,0.

    def occluded(self,segment,t=1.,filter=None):
        return self._occluded(segment,t,filter,self.height)

    def occluded_many(self,segments,t=1.,filter=None):
        if type(self).occluded is not GeneratedSurface.occluded:
            return tuple(self.occluded(segment,t,filter) for segment in segments)
        if filter is not None and filter!=self.physics_layer:return tuple(False for _ in segments)
        if not 0<=t<=1:raise ValueError('E01 invalid query time')
        cache={}
        def height(x,at):
            if x in cache:return cache[x]
            value=self.height(x,at)
            if len(cache)<4096:cache[x]=value
            return value
        half=(self.right-self.left)/2
        geometry=(self.bounds(),8*sum(abs(p*(1-t)+q*t) for p,q in zip(self.previous[0],self.a))/(half*half))
        return tuple(self._occluded(segment,t,filter,height,geometry) for segment in segments)

    def _occluded(self,segment,t,filter,height,geometry=None):
        if filter is not None and filter!=self.physics_layer:return False
        if not 0<=t<=1:raise ValueError('E01 invalid query time')
        a,b=segment
        bounds=self.bounds() if geometry is None else geometry[0]
        if max(a[0],b[0])<bounds[0] or min(a[0],b[0])>bounds[2] or max(a[1],b[1])<bounds[1]:return False
        dx,dy=sub(b,a);lo,hi=0.,1.
        if abs(dx)<1e-12:
            if not self.left<=a[0]<=self.right:return False
        else:
            enter,leave=sorted(((self.left-a[0])/dx,(self.right-a[0])/dx))
            lo,hi=max(lo,enter),min(hi,leave)
            if hi<=lo:return False
        def gap(u):return a[1]+dy*u-height(a[0]+dx*u,t)
        # An open surface blocks crossings, not all empty space underneath it.
        if lo>0 and abs(gap(lo))<=1e-9 or hi<1 and abs(gap(hi))<=1e-9:return True
        inset=min(1e-6,(hi-lo)/4)
        lo+=inset;hi-=inset;fa,fb=gap(lo),gap(hi)
        w=(self.right-self.left)/2
        curvature=(8*sum(abs(p*(1-t)+q*t) for p,q in zip(self.previous[0],self.a))/(w*w) if geometry is None else geometry[1])*dx*dx
        if not curvature:return fa*fb<0 or abs(fa)<=1e-9 and abs(fb)<=1e-9
        stack=[(lo,hi,fa,fb,0)]
        while stack:
            left,right,ga,gb,depth=stack.pop();error=curvature*(right-left)**2/8
            if min(ga,gb)>error+1e-9 or max(ga,gb)<-error-1e-9:continue
            middle=(left+right)/2;gm=gap(middle)
            if ga*gm<0 or gm*gb<0 or abs(gm)<=1e-9:return True
            if depth>=12:return True
            stack.extend(((left,middle,ga,gm,depth+1),(middle,right,gm,gb,depth+1)))
        return False
