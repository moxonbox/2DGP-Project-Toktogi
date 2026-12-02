"""Stable gameplay hit volumes, shared by queries and F2 rendering."""
NPC_HURT=(-14.,-27.,14.,1.)
FISH_HURT=(-18.,-18.,18.,18.)
def attack_path(game):
    """The stationary X trajectory used for contextual eligibility, split at its bend."""
    direction=-1 if game.view=='left' else 1
    return tuple((game.x+direction*x,game.y+y) for x,y in ((29.55,-11.66),(29.275,-19.58),(29.,-19.58)))

ATTACK_RADIUS=8.
NPC_REACH=12.
FISH_REACH=14.

def hurt_row(box):
    a,b,c,d=box
    return {'part_id':'Body','role':'Hurt','kind':'poly','vertices':[(a,b),(c,b),(c,d),(a,d)]}

def attack_row(point,radius):
    return {'part_id':'attack_socket','role':'Work','kind':'capsule','a':point,'b':point,'radius':radius}


def world_rows(rows,position):
    result=[]
    for row in rows:
        r=dict(row)
        if r['kind']=='capsule':
            for k in ('a','b'):r[k]=tuple(row[k][i]+position[i] for i in (0,1))
        else:r['vertices']=[tuple(v[i]+position[i] for i in (0,1)) for v in row['vertices']]
        result.append(r)
    return result

def moving_hit(a,b,previous,current,fractions=(0.,1.),radius=ATTACK_RADIUS):
    """Conservative advancement of a point against linearly moving capsules/polygons."""
    from math import hypot
    def mix(x,y,u):return tuple(x[i]+(y[i]-x[i])*u for i in (0,1))
    def distance(p,a,b):
        dx,dy=b[0]-a[0],b[1]-a[1];den=dx*dx+dy*dy
        t=max(0.,min(1.,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/den)) if den else 0.
        return hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)
    old={r['part_id']:r for r in previous};best=None
    def snapshot(t):
        result=[]
        for row in current:
            before=old.get(row['part_id'],row);r=dict(row)
            if r['kind']=='capsule':
                for k in ('a','b'):r[k]=mix(before[k],row[k],t)
                r['radius']=before['radius']+(row['radius']-before['radius'])*t
            else:r['vertices']=[mix(v,w,t) for v,w in zip(before['vertices'],row['vertices'])]
            result.append(r)
        return result
    for now in current:
        if now['role']!='Hurt':continue
        was=old.get(now['part_id'],now);cap=now['kind']=='capsule'
        points=lambda r:[r['a'],r['b']] if cap else r['vertices']
        x,y=points(was),points(now)
        if len(x)!=len(y):continue
        start=[mix(v,w,fractions[0]) for v,w in zip(x,y)];end=[mix(v,w,fractions[1]) for v,w in zip(x,y)]
        r0=was.get('radius',0.);r1=now.get('radius',0.)
        low=r0+(r1-r0)*fractions[0];high=r0+(r1-r0)*fractions[1]
        speed=hypot(b[0]-a[0],b[1]-a[1])+max(hypot(q[0]-p[0],q[1]-p[1]) for p,q in zip(start,end))+abs(high-low)
        if cap:
            from combat_native import capsule,UNSUPPORTED
            found=capsule(a,b,start,end,low,high,radius,speed)
            if found is not UNSUPPORTED:
                if found is not None and (best is None or found<best[0]):
                    t=fractions[0]+(fractions[1]-fractions[0])*found;best=(found,snapshot(t))
                continue
        u=0.
        for _ in range(512):
            vertices=[mix(v,w,u) for v,w in zip(start,end)];point=mix(a,b,u)
            if cap:gap=distance(point,*vertices)-(low+(high-low)*u)-radius
            else:
                signs=[(q[0]-v[0])*(point[1]-v[1])-(q[1]-v[1])*(point[0]-v[0]) for v,q in zip(vertices,vertices[1:]+vertices[:1])]
                inside=all(v>=0 for v in signs) or all(v<=0 for v in signs)
                gap=-radius if inside else min(distance(point,v,q) for v,q in zip(vertices,vertices[1:]+vertices[:1]))-radius
            if gap<=1e-4:
                t=fractions[0]+(fractions[1]-fractions[0])*u
                if best is None or u<best[0]:best=(u,snapshot(t))
                break
            if speed==0 or u+gap/speed>1.:break
            u+=gap/speed
        else:raise RuntimeError('Combat continuous query did not converge')
    return best

def record_probe(game,a,b,radius,*,target=None,hit=False,rows=(),fraction=1.):
    game.collision_probes.append({'a':a,'b':b,'radius':radius,'target':target,'hit':hit,
        'tick':game.physics.tick+1,'fraction':fraction,'time':game.time-getattr(game,'combat_dt',0.)*(1-fraction),'rows':rows})
