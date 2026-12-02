"""Depth-layer fog baked into environment images during stage preparation."""
from math import isfinite
from PIL import Image,ImageEnhance
from scene_atmosphere import profile_at

FOG_COLOR=(87,115,117,255)
DEPTH_STRENGTH=.18

def shade(image,depth,world_x):
    if not isfinite(depth) or not 0<=depth<=1:raise ValueError('Depth must be in [0,1]')
    _,_,region_haze=profile_at(world_x)
    fog=depth*(DEPTH_STRENGTH+.006*region_haze)
    with ImageEnhance.Color(image).enhance(1-depth*.35) as color,Image.new('RGBA',image.size,FOG_COLOR) as tint:
        result=Image.blend(color,tint,fog)
    with image.getchannel('A') as alpha:result.putalpha(alpha)
    return result
