"""One shared vertical deformation for authored material maps and E01 contact surfaces."""
from PIL import Image
from array import array
from lighting import fields,shade,calc,srgb,radiance_channels
from math import floor
from sprite_renderer import SRGB
from copy import copy

def render_pose(source):
    # One shared visual sample: total displacement error is at most 3/16px.
    pose=copy(source);pose.a=[round(a*8)/8 for a in source.a]
    return pose

def warp_rgba(image,origin,source,offsets=None):
    mesh=[];height=image.height+36
    for x in range(0,image.width,4):
        right=min(x+4,image.width)
        a=offsets[x] if offsets is not None else source.height(origin[0]+x)-source.y
        b=offsets[min(right,len(offsets)-1)] if offsets is not None else source.height(origin[0]+right)-source.y
        mesh.append(((x,0,right,height),(x,-18-a,x,height-18-a,right,height-18-b,right,-18-b)))
    return image.transform((image.width,height),Image.Transform.MESH,mesh,Image.Resampling.NEAREST)

def material_leaf(maps,origin,source,light,power,ambient,baseline=None):
    source=render_pose(source)
    width=maps['sprite'].width
    offsets=[source.height(origin[0]+x)-source.y for x in range(width)]
    warped={name:warp_rgba(image,origin,source,offsets) for name,image in maps.items()}
    try:
        f=list(fields(warped,(),SRGB));original=list(f);box=f[-1];size=f[4].size
        slopes=[(source.height(origin[0]+x+.02)-source.height(origin[0]+x-.02))/.04 for x in range(box[0],box[2])]
        with Image.frombytes('F',size,array('f',slopes*size[1]).tobytes()) as slope:
            nx=calc(lambda v:v['x']+v['s']*v['y'],x=f[4],s=slope,y=f[5])
        inv=calc(lambda v:(v['x']*v['x']+v['y']*v['y']+v['z']*v['z'])**-.5,x=nx,y=f[5],z=f[6])
        f[4:7]=[calc(lambda v:v['a']*v['b'],a=n,b=inv) for n in (nx,f[5],f[6])]
        if baseline is None:return shade(f,light[0]-origin[0],origin[1]-18-light[1],None,None,power,True,ambient,1.)
        shifts=[]
        for x in range(box[0],box[2]):
            a=x//4*4;b=min(a+4,width)
            d=offsets[a]+(offsets[min(b,width-1)]-offsets[a])*(x-a+.5)/(b-a)
            shifts.append(-floor(.5-d))
        with Image.frombytes('F',size,array('f',shifts*size[1]).tobytes()) as d:
            original[3]=calc(lambda v:v['y']-v['d'],y=f[3],d=d)
        args=(light[0]-origin[0],origin[1]-18-light[1],None,None,power,True,ambient,1.)
        current=radiance_channels(f,*args)[0]
        reference=radiance_channels(original,*args)[0]
        base=warp_rgba(baseline,origin,source,offsets)
        try:
            channels=[]
            crop=base.crop(box)
            for channel,a,b in zip('RGB',current,reference):
                c=crop.getchannel(channel).point(list(SRGB),'F')
                delta=calc(lambda v:v['c']+v['a']-v['b'],a=a,b=b,c=c)
                channels.append(srgb(delta))
            color=Image.merge('RGBA',(*channels,crop.getchannel('A')))
            base.paste(Image.composite(color,crop,f[1]),box[:2])
            return base.copy()
        finally:
            for channel in (*current,*reference):channel.close()
            base.close()
    finally:
        for image in warped.values():image.close()
