"""Offline alpha-to-convex coverage, with explicit part labels and strict sidecars."""
from math import isfinite
import hashlib,json
from pathlib import Path
from PIL import Image, ImageDraw
import pymunk
from pymunk import autogeometry as auto


def _cross(a,b,c):return (b[0]-a[0])*(c[1]-b[1])-(b[1]-a[1])*(c[0]-b[0])


def _area(v):return abs(sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(v,v[1:]+v[:1])))/2


def _hull(points):
    points=sorted(set(points));lower=[];upper=[]
    for p in points:
        while len(lower)>1 and _cross(lower[-2],lower[-1],p)<=1e-8:lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper)>1 and _cross(upper[-2],upper[-1],p)<=1e-8:upper.pop()
        upper.append(p)
    return lower[:-1]+upper[:-1]


def _raster(polygons,size):
    image=Image.new('L',size);draw=ImageDraw.Draw(image)
    # Rasterize at pixel centres, with scan lines rather than inclusive PIL edges.
    for polygon in polygons:
        for y in range(size[1]):
            intersections=[]
            for a,b in zip(polygon,polygon[1:]+polygon[:1]):
                if min(a[1],b[1])<=y+.5<max(a[1],b[1]):
                    intersections.append(a[0]+(y+.5-a[1])*(b[0]-a[0])/(b[1]-a[1]))
            intersections.sort()
            for x0,x1 in zip(intersections[::2],intersections[1::2]):
                from math import ceil
                left,right=ceil(x0-.5),ceil(x1-.5)-1
                if left<=right:draw.line((left,y,right,y),fill=255)
    return image


def _has_holes(mask):
    outside=mask.copy()
    # Never bridge an enclosed transparent island, even below the IoU threshold.
    for x in range(mask.width):
        for y in (0,mask.height-1):
            if outside.getpixel((x,y))==0:ImageDraw.floodfill(outside,(x,y),127)
    for y in range(mask.height):
        for x in (0,mask.width-1):
            if outside.getpixel((x,y))==0:ImageDraw.floodfill(outside,(x,y),127)
    return 0 in outside.tobytes()


def _compact_hull(mask):
    from PIL import ImageChops,ImageFilter
    if _has_holes(mask):return None
    points=[]
    for y in range(mask.height):
        for x in range(mask.width):
            if mask.getpixel((x,y))>=128:points.extend(((x,y),(x+1,y),(x+1,y+1),(x,y+1)))
    hull=_hull(points)
    while len(hull)>16:
        index=min(range(len(hull)),key=lambda i:abs(_cross(hull[i-1],hull[i],hull[(i+1)%len(hull)])))
        hull.pop(index)
    candidate=_raster([hull],mask.size)
    a=sum(v>=128 for v in mask.tobytes());b=sum(v>=128 for v in candidate.tobytes())
    intersection=sum(v>=128 for v in ImageChops.darker(mask,candidate).tobytes())
    if intersection/max(1,a+b-intersection)<.95:return None
    if ImageChops.subtract(mask,candidate.filter(ImageFilter.MaxFilter(3))).getbbox():return None
    if ImageChops.subtract(candidate,mask.filter(ImageFilter.MaxFilter(3))).getbbox():return None
    if len(hull)<=8:return [hull]
    return [[hull[0],*hull[i:min(i+6,len(hull)-1)+1]] for i in range(1,len(hull)-1,6)]


def _capsule(mask,*,review=True):
    from math import atan2,cos,sin,hypot
    from PIL import ImageChops,ImageFilter
    pixels=[(x+.5,y+.5) for y in range(mask.height) for x in range(mask.width) if mask.getpixel((x,y))>=128]
    if len(pixels)<3:return None
    mx=sum(p[0] for p in pixels)/len(pixels);my=sum(p[1] for p in pixels)/len(pixels)
    xx=sum((x-mx)**2 for x,y in pixels);yy=sum((y-my)**2 for x,y in pixels);xy=sum((x-mx)*(y-my) for x,y in pixels)
    theta=.5*atan2(2*xy,xx-yy);c,s=cos(theta),sin(theta)
    along=[x*c+y*s for x,y in pixels];across=[-x*s+y*c for x,y in pixels]
    radius=(max(across)-min(across)+1)/2;v=(max(across)+min(across))/2
    lo,hi=min(along)-.5+radius,max(along)+.5-radius
    if lo>hi:return None
    a=(lo*c-v*s,lo*s+v*c);b=(hi*c-v*s,hi*s+v*c)
    dx,dy=b[0]-a[0],b[1]-a[1];length=dx*dx+dy*dy
    image=Image.new('L',mask.size)
    for y in range(mask.height):
        for x in range(mask.width):
            t=max(0,min(1,((x+.5-a[0])*dx+(y+.5-a[1])*dy)/max(1e-10,length)))
            if hypot(x+.5-a[0]-t*dx,y+.5-a[1]-t*dy)<=radius:image.putpixel((x,y),255)
    n=sum(v>=128 for v in image.tobytes());overlap=sum(v>=128 for v in ImageChops.darker(mask,image).tobytes())
    if review:
        if overlap/max(1,len(pixels)+n-overlap)<.90:return None
        if ImageChops.subtract(mask,image.filter(ImageFilter.MaxFilter(3))).getbbox():return None
        if ImageChops.subtract(image,mask.filter(ImageFilter.MaxFilter(3))).getbbox():return None
    return a,b,radius


def _decompose(loop):
    """Bounded ear clipping avoids recursive native decomposition on touching loops."""
    points=list(loop[:-1]) if loop[0]==loop[-1] else list(loop)
    if len(set(points))!=len(points):return None
    while len(points)>3:
        flat=next((i for i in range(len(points)) if abs(_cross(points[i-1],points[i],points[(i+1)%len(points)]))<1e-8),None)
        if flat is None:break
        points.pop(flat)
    polygons=[]
    while len(points)>3:
        for i,b in enumerate(points):
            a,c=points[i-1],points[(i+1)%len(points)]
            if _cross(a,b,c)<=1e-8:continue
            if any(_cross(a,b,p)>=-1e-8 and _cross(b,c,p)>=-1e-8 and _cross(c,a,p)>=-1e-8
                   for j,p in enumerate(points) if j not in ((i-1)%len(points),i,(i+1)%len(points))):continue
            polygons.append([a,b,c]);points.pop(i);break
        else:return None
    if _area(points)>1e-8:polygons.append(points)
    changed=True
    while changed:
        changed=False
        for i in range(len(polygons)):
            for j in range(i+1,len(polygons)):
                a,b=polygons[i],polygons[j]
                if len(set(a)&set(b))<2:continue
                hull=_hull(a+b)
                if len(hull)<=8 and abs(_area(hull)-_area(a)-_area(b))<1e-6:
                    polygons[i]=hull;polygons.pop(j);changed=True;break
            if changed:break
    return polygons


def convex_coverage(mask,threshold=128,tolerance=1.):
    pixels=mask.load();w,h=mask.size
    def sample(p):
        x,y=round(p[0]),round(p[1])
        return pixels[x,y] if 0<=x<w and 0<=y<h else 0
    loops=list(auto.march_hard(pymunk.BB(-1,-1,w,h),w+2,h+2,threshold-.5,sample))
    def area(v):return sum(a.x*b.y-a.y*b.x for a,b in zip(v,v[1:]))/2
    # Opposite-winding loops denote holes; exact runs are safer than filling them.
    if not loops or any(area(v)<0 for v in loops) and any(area(v)>0 for v in loops):return None
    polygons=[]
    for loop in loops:
        if area(loop)<0:loop=list(reversed(loop))
        simplified=list(auto.simplify_curves(loop,tolerance))
        if len(simplified)<4:continue
        pieces=_decompose([tuple(p) for p in simplified])
        if pieces is None:return None
        for poly in pieces:polygons.append([(x+.5,y+.5) for x,y in poly])
    return polygons


def rectangles(mask, threshold=128):
    """Exact run rectangles preserve holes and one-pixel organs without a hull."""
    if mask.mode!='L':raise ValueError('Collision coverage must be grayscale')
    if not 1<=threshold<=255:raise ValueError('Invalid alpha threshold')
    spans={};finished=[];pixels=mask.load()
    for y in range(mask.height):
        runs=[];x=0
        while x<mask.width:
            if pixels[x,y]<threshold:x+=1;continue
            start=x
            while x<mask.width and pixels[x,y]>=threshold:x+=1
            runs.append((start,x))
        active={}
        for key in runs:active[key]=(spans.pop(key,(key[0],y,key[1],y))[0:3]+(y+1,))
        finished.extend(spans.values());spans=active
    return finished+list(spans.values())


def build_part(mask,part_id,role,*,pivot=(0.,0.),scale=1.,threshold=128,max_shapes=48,simplify=True):
    if role not in ('Hurt','Sense','Work','Foot','Block'):raise ValueError('Invalid collision role')
    if not isinstance(part_id,str) or not part_id or not isfinite(scale) or scale<=0:raise ValueError('Invalid part profile')
    boxes=rectangles(mask,threshold)
    mask=mask.point(lambda v:255 if v>=threshold else 0)
    if not boxes:raise ValueError('Empty collision coverage: '+part_id)
    holes=_has_holes(mask)
    capsule=_capsule(mask) if not holes and simplify and part_id.startswith(('Leg_','Antenna_')) else None
    if capsule is not None:
        a,b,radius=capsule
        return [{'shape_id':part_id+':coverage:0','part_id':part_id,'role':role,'kind':'capsule',
                 'a':[(a[i]-pivot[i])*scale for i in range(2)],'b':[(b[i]-pivot[i])*scale for i in range(2)],'radius':radius*scale}]
    polygons=_compact_hull(mask) if not holes and simplify and len(boxes)>8 else None
    if polygons is None:polygons=convex_coverage(mask,threshold) if not holes and simplify and len(boxes)>8 else None
    if polygons is None:polygons=[[(x0,y0),(x1,y0),(x1,y1),(x0,y1)] for x0,y0,x1,y1 in boxes]
    if len(polygons)>max_shapes:raise ValueError(f'Collision budget exceeded: {part_id}: {len(polygons)}>{max_shapes}; author a reviewed mask')
    result=[]
    for i,vertices in enumerate(polygons):
        result.append({'shape_id':f'{part_id}:coverage:{i}','part_id':part_id,'role':role,'kind':'poly',
                       'vertices':[[round((x-pivot[0])*scale,6),round((y-pivot[1])*scale,6)]
                                   for x,y in vertices]})
    return result


def validate_shapes(rows):
    ids=set()
    for row in rows:
        key=row['shape_id']
        if key in ids:raise ValueError('Duplicate shape ID')
        ids.add(key)
        if row['role'] not in ('Hurt','Sense','Work','Foot','Block'):raise ValueError('Invalid role')
        if row['kind']=='poly':
            vertices=row['vertices']
            if not 3<=len(vertices)<=8 or any(len(p)!=2 or not all(isfinite(v) for v in p) for p in vertices):raise ValueError('Invalid vertices')
            points=[tuple(p) for p in vertices]
            if len(set(points))!=len(points):raise ValueError('Duplicate polygon vertex')
            def between(a,b,c):
                return abs(_cross(a,b,c))<1e-8 and min(a[0],b[0])-1e-8<=c[0]<=max(a[0],b[0])+1e-8 and min(a[1],b[1])-1e-8<=c[1]<=max(a[1],b[1])+1e-8
            for i,a in enumerate(points):
                b=points[(i+1)%len(points)]
                for j in range(i+1,len(points)):
                    if j==i+1 or i==0 and j==len(points)-1:continue
                    c,d=points[j],points[(j+1)%len(points)]
                    if (_cross(a,b,c)*_cross(a,b,d)<0 and _cross(c,d,a)*_cross(c,d,b)<0 or
                            between(a,b,c) or between(a,b,d) or between(c,d,a) or between(c,d,b)):
                        raise ValueError('Self-intersecting polygon')
            turns=[]
            for i,a in enumerate(vertices):
                b,c=vertices[(i+1)%len(vertices)],vertices[(i+2)%len(vertices)]
                turns.append((b[0]-a[0])*(c[1]-b[1])-(b[1]-a[1])*(c[0]-b[0]))
            if not (all(t>=-1e-8 for t in turns) or all(t<=1e-8 for t in turns)) or not any(abs(t)>1e-8 for t in turns):raise ValueError('Nonconvex/degenerate shape')
        elif row['kind']=='capsule':
            if row['radius']<=0 or not all(isfinite(v) for v in (*row['a'],*row['b'],row['radius'])):raise ValueError('Invalid capsule')
        else:raise ValueError('Unknown shape kind')
    return rows


def load_sidecar(path,source_hash,*,allow_shadow=False):
    data=json.loads(Path(path).read_text(encoding='utf8'))
    if data['schema']!=1 or data['coordinate_space']!='root_world_px' or data['source_sha256']!=source_hash:raise ValueError('Collision sidecar source/schema mismatch')
    if data.get('status')!='approved' and not (allow_shadow and data.get('status')=='shadow_only_unapproved_profiles'):raise ValueError('Unapproved collision profiles cannot control gameplay')
    for rows in data['poses'].values():
        if len(rows)>48:raise ValueError('Collision actor budget exceeded')
        validate_shapes(rows)
    return data
