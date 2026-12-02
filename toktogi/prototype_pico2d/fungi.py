"""Authored fungal attachments and a fixed-step, visual-only contact response."""
from dataclasses import dataclass
from math import isfinite
from physics import CAP_HEIGHT, CAP_RADIUS, segment_box

@dataclass(frozen=True)
class Attachment:
    code: str
    point: tuple[int,int]
    yaw: int
    scale: float
    substrate: str
    instance: str
    contact: tuple[int,int,int,int]  # local left, top, right, bottom of stem/head region

PLACEMENTS=(
    Attachment('A09',(248,380),0,.36,'fallen_hardwood_branch','shore_log_1',(-11,-63,12,-10)),
    Attachment('A10',(936,380),60,.37,'decayed_hardwood','shore_log_2',(-11,-67,11,-8)),
    Attachment('A11',(5085,338),30,.42,'fallen_dead_reed_leaf','reeds_litter_1',(-10,-63,11,-7)),
    Attachment('A12',(4500,389),0,.53,'standing_dead_reed_culm','reeds_dead_culm_1',(0,-94,37,-15)),
)
VALID_CODES=tuple(p.code for p in PLACEMENTS)
REVISION='fungi-r01'
REACTION_TIME=.4

def step_contacts(game, previous):
    # A contact sensor has no collision or gameplay side effects.
    for placement in getattr(game.world,'fungi_attachments',()):
        left,top,right,bottom=placement.contact
        x,y=placement.point
        box=(x+left-CAP_RADIUS,y+top,x+right+CAP_RADIUS,y+bottom+CAP_HEIGHT)
        ended_inside=box[0]<=game.x<=box[2] and box[1]<=game.y<=box[3]
        held,start,direction=game.fungi_contacts.get(placement.code,(False,None,1))
        if start is not None and game.time>=start+REACTION_TIME:
            start=None
        if not held and start is None and segment_box(previous,(game.x,game.y),box):
            start=game.time
            direction=1 if previous[0] <= x+(left+right)/2 else -1
        game.fungi_contacts[placement.code]=(ended_inside,start,direction)

def asset_directories(asset_root):
    for code in VALID_CODES:
        folders=sorted((asset_root/'A').glob(code+'_*'))
        if len(folders)>1:
            raise ValueError(f'Ambiguous fungus folder for {code}')
        if folders and (folders[0]/'2D'/REVISION/'manifest.json').is_file():
            yield folders[0]

def sprite_sample(game,code,times):
    state=getattr(game,'fungi_contacts',{}).get(code)
    if state is None or state[1] is None:
        return 0,0
    _,start,direction=state
    age=game.time-start
    if not 0<=age<times[-1]:
        return 0,0
    for sample,midpoint in enumerate((a+b for a,b in zip(times,times[1:])),0):
        if 2*age<midpoint:
            return direction,sample
    return 0,0
