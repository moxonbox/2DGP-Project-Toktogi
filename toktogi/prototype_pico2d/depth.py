"""Back-to-front display ordering and coverage masks, independent of physics."""
from dataclasses import dataclass
from math import isfinite
from collections.abc import Callable
from PIL import ImageChops


@dataclass(frozen=True)
class DrawItem:
    identifier: str
    depth: float
    paint: Callable[[], None]
    batch_paint: Callable | None = None
    batch_key: object = None
    batch_payload: object = None

    def __post_init__(self):
        if not isinstance(self.identifier,str) or not self.identifier:
            raise ValueError('DrawItem requires a stable nonempty string ID.')
        if isinstance(self.depth,bool) or not isinstance(self.depth,(int,float)) or not isfinite(self.depth):
            raise ValueError('DrawItem depth must be finite.')
        if not callable(self.paint):
            raise ValueError('DrawItem paint must be callable.')
        if self.batch_paint is not None:
            if not callable(self.batch_paint) or self.batch_key is None:
                raise ValueError('Batch paint requires a callable and a stable key.')
            try:hash(self.batch_key)
            except TypeError:raise ValueError('Batch key must be hashable.') from None


def draw_items(items):
    items=tuple(items)
    if len({item.identifier for item in items})!=len(items):
        raise ValueError('Duplicate DrawItem ID in one frame.')
    ordered=sorted(items,key=lambda item:(-item.depth,item.identifier))
    cursor=0
    while cursor<len(ordered):
        item=ordered[cursor];end=cursor+1
        if item.batch_paint is not None:
            while end<len(ordered):
                following=ordered[end]
                if following.batch_paint is not item.batch_paint or following.batch_key!=item.batch_key:break
                end+=1
        # Only adjacent commands share a call; the canonical layer/ID order never changes.
        if end-cursor>1:item.batch_paint(tuple(row.batch_payload for row in ordered[cursor:end]))
        else:item.paint()
        cursor=end
    return tuple(item.identifier for item in ordered)


def mask_behind(image,front_alpha,offset):
    if image.mode!='RGBA' or front_alpha.mode!='L':
        raise ValueError('Display masking requires RGBA and an L coverage mask.')
    if len(offset)!=2 or any(isinstance(n,bool) or not isinstance(n,int) for n in offset):
        raise ValueError('Mask offset must contain two integer pixels.')
    x,y=offset
    covered=front_alpha.crop((x,y,x+image.width,y+image.height))
    inverse=ImageChops.invert(covered)
    source=image.getchannel('A')
    alpha=ImageChops.multiply(source,inverse)
    try:
        result=image.copy()
        result.putalpha(alpha)
        return result
    finally:
        covered.close();inverse.close();source.close();alpha.close()
