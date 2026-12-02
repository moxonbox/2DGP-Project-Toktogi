"""Pico2D pond scene for verifying authored NPC motion with the player in frame."""
from functools import partial
from pathlib import Path
from PIL import ImageDraw, ImageFont
from play_view import FIELD
from pond_view import PondView
from predator_assets import FOLDERS, MotionSequence
from rig_assets import GalleryRig
from gpu_device import native_library
from game_font import resolve_font

PLACEMENT={'C221':(435,397,'left'),'C281':(548,323,'right')}

class PredatorView(PondView):
    def __init__(self,assets,world,pond,asset_root=None):
        super().__init__(assets,world,pond,asset_root)
        self.actors={}
        try:
            root=Path(asset_root) if asset_root is not None else Path(__file__).resolve().parents[2]/'asset'
            for code in FOLDERS:
                self.actors[code]=MotionSequence(GalleryRig(root,code,native_library(),getattr(assets.renderer,'device',None)))
            self.font=ImageFont.truetype(str(resolve_font()),16)
        except BaseException:
            self.close()
            raise
        self.tick=-1
        self.epoch=world.run_epoch
        self.latest_event={}
        self.event_count={code:0 for code in self.actors}
        self.focus='C221'

    def focus_next(self):
        self.focus='C281' if self.focus=='C221' else 'C221'
        self.focus_camera()

    def focus_camera(self):
        code=self.focus
        x,y,view=PLACEMENT[code]
        actor=self.actors[code]
        name,index,dx,dy=actor.at(max(0,self.tick),view)
        track=actor.assets.clips[name]['views'][view]
        left,top,right,bottom=track['samples'][index]['bbox']
        px,py=track['pivot']
        self.camera.x=max(x+dx-px+right-FIELD.w+12,min(self.camera.x,x+dx-px+left-12))
        self.camera.y=max(y+dy-py+bottom-FIELD.h+12,min(self.camera.y,y+dy-py+top-12))

    def step(self,game,dt):
        super().step(game,dt)
        if self.epoch!=self.world.run_epoch:
            self.epoch=self.world.run_epoch
            self.tick=-1
            self.latest_event.clear()
            self.event_count=dict.fromkeys(self.event_count,0)
        if game.run!='Playing':
            return
        current=int(game.time*24+1e-7)
        for code,actor in self.actors.items():
            for cycle,name,event in actor.crossed(self.tick,current):
                self.latest_event[code]=(cycle,name,event['name'])
                self.event_count[code]+=1
        self.tick=current
        self.focus_camera()

    def surface_items(self,frame,game):
        items=super().surface_items(frame,game)
        for code,(x,y,view) in PLACEMENT.items():
            sequence=self.actors[code]
            name,index,dx,dy=sequence.at(max(0,self.tick),view)
            track=sequence.assets.clips[name]['views'][view]
            ax,ay=self.camera.point(x+dx,y+dy)
            origin=(round(ax-track['pivot'][0]),round(ay-track['pivot'][1]))
            if -track['size'][0]<origin[0]<frame.width and -track['size'][1]<origin[1]<frame.height:
                items.append(self.item(code,18,partial(self.paint_actor,frame,sequence,name,index,origin,view)))
        return items

    @staticmethod
    def paint_actor(frame,sequence,name,index,origin,view):
        image,sample=sequence.assets.frame(name,view,index)
        with image:
            frame.alpha_composite(image,origin)
        event=sequence.assets.clips[name]['event']
        if event and event['marker'] and abs(index-event['sample'])<=1:
            x,y=sample['markers'][event['marker']]['xy']
            x+=origin[0];y+=origin[1]
            ImageDraw.Draw(frame).ellipse((x-4,y-4,x+4,y+4),outline=(255,224,143),width=1)

    def background(self,game):
        frame=super().background(game)
        bank=[(430,413),(455,338),(507,284),(710,332),(1040,395),(1660,635),
              (1630,1020),(1380,928),(1030,708),(785,550),(561,463)]
        draw=ImageDraw.Draw(frame)
        draw.polygon([self.camera.point(*v) for v in bank],fill=(94,96,69))
        draw.line([self.camera.point(*v) for v in bank[4:]+bank[:1]],fill=(115,129,84),width=2)
        return frame

    def overlay(self,screen,game):
        draw=ImageDraw.Draw(screen)
        draw.text((FIELD.x,22),f'연못 행동 검수   ·   카메라 {self.focus}',font=self.font,fill=(236,244,220))
        for index,(code,sequence) in enumerate(self.actors.items()):
            name,frame,*_=sequence.at(max(0,self.tick),'left')
            phase=sequence.assets.clips[name]['views']['left']['samples'][frame]['phase']
            at=(FIELD.x+480*index,FIELD.bottom+14)
            event=self.latest_event.get(code)
            summary=f'{code}  {name}  {phase}  {frame+1}'
            if event:summary+=f'  ·  {event[-1]} {self.event_count[code]}'
            draw.text(at,summary,font=self.font,fill=(236,244,220))
        draw.text((FIELD.x,FIELD.bottom+42),'A/D 이동 · F3 검수 대상 전환 · P 일시정지 · R 재시작',font=self.font,fill=(174,195,172))

    def close(self):
        for actor in self.actors.values():actor.assets.close()
        self.actors.clear()
        super().close()
