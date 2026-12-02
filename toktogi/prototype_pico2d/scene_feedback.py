"""Tunable stage presentation and itemized arrival scores."""
from functools import lru_cache
from PIL import Image,ImageDraw,ImageFont
from game_font import resolve_font

DARKNESS_START=.90
DARKNESS_END=.40
ARRIVAL_MARGIN=40
SCORES={'beacon':100,'collect':50,'bites':10,'counter':100,'completion':300}

def darkness(game):
 level=next(level for level in game.world.levels if level.level_id==game.world.level_id)
 left,_,right,_=level.bounds
 progress=max(0.,min(1.,(game.x-left)/max(1.,right-left)))
 return DARKNESS_START+(DARKNESS_END-DARKNESS_START)*progress

def arrival_rows(game):
 level=next(level for level in game.world.levels if level.level_id==game.world.level_id)
 if game.x<level.bounds[2]-ARRIVAL_MARGIN and game.run!='Cleared':return ()
 entities=[e for e in game.world.entities if e.level_id==level.level_id]
 lamps=sum(bool(game.world.states[e.key]) for e in entities if e.kind=='beacon')
 seeds=sum(bool(game.world.states[e.key]) for e in entities if e.kind=='collect')
 values=(('등불',lamps*SCORES['beacon']),('수집',seeds*SCORES['collect']),
         ('섭식',game.bites*SCORES['bites']),('반격',getattr(game.pond,'repels',0)*SCORES['counter']),
         ('도착',SCORES['completion']))
 return (*values,('합계',sum(value for _,value in values)))

@lru_cache(maxsize=8)
def score_tile(rows):
 image=Image.new('RGBA',(260,24*len(rows)+12))
 draw=ImageDraw.Draw(image);font=ImageFont.truetype(str(resolve_font()),20)
 for i,(label,value) in enumerate(rows):
  draw.text((6,6+i*24),f'{label}  {value}',font=font,fill='white',stroke_width=1,stroke_fill=(17,26,27,240))
 return image

class ArrivalScore:
 def __init__(self):
  self.epoch=None;self.seen=set();self.rows=();self.until=0.
 def step(self,game):
  if self.epoch!=game.world.run_epoch:
   self.epoch=game.world.run_epoch;self.seen.clear();self.rows=();self.until=0.
  rows=arrival_rows(game)
  if rows and game.world.level_id not in self.seen:
   self.seen.add(game.world.level_id);self.rows=rows;self.until=game.time+8.
  if rows and (game.time<self.until or game.run=='Cleared'):self.rows=rows
  if game.time>=self.until and game.run!='Cleared':self.rows=()

def paint_score(frame,game,camera,rows):
 if rows:
  left,top,_,_=camera.visible
  frame.alpha_composite(score_tile(rows),(round(left+12),round(top+12)))


class DarknessTransition:
 """Keep repeated draws and pause stable; ease only a level change."""
 def __init__(self):self.epoch=None;self.level=None;self.value=None;self.origin=None;self.start=0.
 def sample(self,game):
  target=darkness(game);epoch=game.world.run_epoch
  if self.epoch!=epoch or self.value is None:
   self.epoch=epoch;self.level=game.world.level_id;self.value=target;self.origin=target;self.start=game.time-.35
  elif self.level!=game.world.level_id:
   self.level=game.world.level_id;self.origin=self.value;self.start=game.time
  t=max(0.,min(1.,(game.time-self.start)/.35));t=t*t*(3-2*t)
  self.value=self.origin+(target-self.origin)*t
  return self.value
