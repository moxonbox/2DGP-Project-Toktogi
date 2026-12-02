"""Game collision policy: boxes/capsules; preserve Work/Hurt and authored mask IDs."""
from math import isfinite

def is_box(vertices):
    if len(vertices)!=4:return False
    edges=[(vertices[(i+1)%4][0]-p[0],vertices[(i+1)%4][1]-p[1]) for i,p in enumerate(vertices)]
    return (all(x*x+y*y>1e-12 for x,y in edges)
            and all(abs(edges[i][0]*edges[(i+1)%4][0]+edges[i][1]*edges[(i+1)%4][1])<=1e-8 for i in range(4))
            and abs(edges[0][0]+edges[2][0])+abs(edges[0][1]+edges[2][1])<=1e-8
            and abs(edges[1][0]+edges[3][0])+abs(edges[1][1]+edges[3][1])<=1e-8)

def contains_box(outer,inner):
    for p in inner:
        cross=[(b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0]) for a,b in zip(outer,(*outer[1:],outer[0]))]
        if not (all(v>=-1e-8 for v in cross) or all(v<=1e-8 for v in cross)):return False
    return True


def compact_rows(rows):
    result=[];layers={}
    for original in rows:
        name=original.get('part_id','');role=original['role'];row=original
        # Separate ankle sensors have no consumer; leg shafts and Work claws remain.
        if role=='Sense' and name.startswith('Leg_') and name.endswith('_Ankle'):continue
        if row['kind']=='capsule':
            a,b,r=row['a'],row['b'],row['radius']
            length=((a[0]-b[0])**2+(a[1]-b[1])**2)**.5
            if length<.0001:
                if not all(isfinite(v) for v in (*a,*b,r)) or r<=0:raise ValueError('Invalid point collider')
                mx,my=(a[0]+b[0])/2,(a[1]+b[1])/2
                ux,uy=((b[0]-a[0])/length,(b[1]-a[1])/length) if length else (1.,0.)
                row={**row,'a':(mx-ux*.00005,my-uy*.00005),'b':(mx+ux*.00005,my+uy*.00005)}
        elif row['kind']=='poly' and not is_box(row['vertices']):
            if not row['vertices'] or not all(isfinite(v) for p in row['vertices'] for v in p):raise ValueError('Invalid box source')
            xs,ys=zip(*row['vertices']);a,b,c,d=min(xs),min(ys),max(xs),max(ys)
            if a>=c or b>=d:raise ValueError('Degenerate box source')
            row={**row,'vertices':[(a,b),(c,b),(c,d),(a,d)]}
        # Procedural fill and outline layers describe the same body/head sensor.
        family=name.split('/')[0]
        if role=='Sense' and family in ('body','head') and row['kind']=='poly':
            xs,ys=zip(*row['vertices']);box=(min(xs),min(ys),max(xs),max(ys))
            previous=layers.get(family)
            if previous:
                index,outer=previous
                if contains_box(outer,row['vertices']):continue
                if contains_box(row['vertices'],outer):
                    result[index]=row;layers[family]=(index,row['vertices']);continue
            layers[family]=(len(result),row['vertices'])
        result.append(row)
    return result
