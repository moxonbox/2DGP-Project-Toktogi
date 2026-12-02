"""Render a rigid leaf with the exact native support transform and nearest sampling."""
import math
from PIL import Image


def paint_surface(frame,tile,origin,camera,pose):
    angle=pose.angle
    if abs(angle)<1e-8:
        dx,dy=pose.translation;frame.alpha_composite(tile,camera.point(origin[0]+dx,origin[1]+dy));return
    # Inverse affine around the same local origin used by contacts and food anchors.
    c,s=math.cos(angle),math.sin(angle);pad=max(8,math.ceil(max(tile.size)*abs(math.sin(angle)))+2)
    width,height=tile.size;ox,oy=origin[0]-pose.platform.x0,origin[1]-pose.platform.y
    center=pose.to_world((ox,oy));at=(center[0]-pad,center[1]-pad)
    # Global output pixel to source pixel; world +Y down matches Pillow.
    inv=(c,s,-c*pad-s*pad,-s,c,s*pad-c*pad)
    with tile.transform((width+2*pad,height+2*pad),Image.Transform.AFFINE,inv,Image.Resampling.NEAREST) as transformed:
        frame.alpha_composite(transformed,camera.point(*at))
