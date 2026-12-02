"""Bounded view-only water highlights using world-space light and wave phase."""

from math import sin,cos,hypot,floor

from gpu_frame import draw
from array import array
from math import sqrt



SPACING=23

MAX_GLINTS=96



def paint(frame,game,camera,light,power,painter=None):

 if not getattr(game,'water',None) or not game.water.waters:return

 brush=draw(frame);left,top,right,bottom=camera.visible

 water_y=getattr(game.pond,'water_y',400.)

 t=game.time;count=0

 for row in range(7):

  wy=water_y+8+row*16

  for column in range(floor((camera.x+left)/SPACING)-1,floor((camera.x+right)/SPACING)+2):

   wx=column*SPACING+sin(row*3.1)*10

   wave=sin(wx*.029+t*1.7+row*.9)

   intensity=max(0.,cos(wx*.043-row*1.9+t*.8))**10

   distance=hypot(wx-light[0],wy-light[1])

   strength=intensity*power/(1+distance*distance/160000)

   if strength<.08:continue

   x,y=camera.point(wx,wy+wave*2)

   span=2+round(min(1.,strength)*7)
   if not any(a<=wx-span and wx+span<b for _,a,b,surface in game.water.waters if abs(surface-water_y)<1):continue

   if not (left+span<=x<right-span and top<=y<bottom):continue

   # Opaque palette blending preserves CPU/GPU primitive alpha contracts.

   color=tuple(round(a+(b-a)*min(.65,strength)) for a,b in zip((29,65,72),(170,204,191)))

   if painter is None:brush.line((x-span,y,x+span,y),fill=color,width=1)
   else:
    box=(round(x-span),round(y),round(x+span+1),round(y)+1)
    slope=.18*sin(wx*.043+t*.8+row);nz=sqrt(1-slope*slope)
    normals=array('f',(v for _ in range(box[2]-box[0]) for v in (slope,0.,nz,min(.3,strength*.25))))
    with frame.crop(box) as background,painter.compose(background,normals,(light[0]-wx+span,box[1]-(light[1]-camera.y)),power,.25) as output:
     frame.paste(output,box[:2])

   count+=1

   if count>=MAX_GLINTS:return
