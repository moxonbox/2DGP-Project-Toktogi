"""Habitat composition, world-space light pools, and contextual action guidance."""
import combat_juice
from gpu_frame import draw as draw_frame
from math import sin
from functools import partial
from game_font import resolve_font
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from pond_view import PondView
from play_view import FIELD
from stage_art import StageArt
from stage_world import world_light
from depth import draw_items
from camera import Camera


class StageView(PondView):
    # Field and cached overlays cover every pixel; a full clear repeats those writes.
    clear_before_draw = False
    def __init__(self,assets,world,pond,asset_root=None,*,prepared_art=None):
        super().__init__(assets,world,pond,asset_root,make_leaves=False)
        self.art=None; self.halo=None;self.landscape_data=None;self.water_mark=None
        self.hud_key=None;self.hud_parts=[]
        self.background_parallax=.85
        self.background_key=None
        self.background_frame=None
        self.water_leaf_cache={}
        self.leaf_inputs_cache={}
        try:
            self.art=prepared_art if prepared_art is not None else StageArt(world,asset_root)
            from interactive_fungus_art import InteractiveFungusArt
            self.interactive_fungi=InteractiveFungusArt(world)
            self.water_painter.fungal_dll=self.fish.player.dll
            self.water_mark=Image.new('RGBA',(25,1),(83,143,147,120))
            if hasattr(self.assets.renderer,'prepare_landscape'):
                self.landscape_data=self.assets.renderer.prepare_landscape(self.art.distant,self.art.image)
            font=resolve_font()
            self.font=ImageFont.truetype(str(font),20)
            self.title_font=ImageFont.truetype(str(font),28)
            self.small_font=ImageFont.truetype(str(font),18)
            self.halo=Image.new('RGBA',(120,120))
            ImageDraw.Draw(self.halo).ellipse((34,34,86,86),fill=(174,223,115,105))
            blurred=self.halo.filter(ImageFilter.GaussianBlur(16));self.halo.close();self.halo=blurred
        except BaseException:
            self.close();raise

    def background(self,game):
        x,y=round(self.camera.x),round(self.camera.y)
        px,py=self.camera.parallax_point(0,0,self.background_parallax)
        cache_key=(x,y,px,py)
        controller=getattr(getattr(self.assets.renderer,'device',None),'canvas_driver',None)
        frame=(controller.landscape_view(self.landscape_data,x,y,px,py,FIELD.size)
               if controller and controller.generating and self.landscape_data is not None else None)
        if frame is None:
            if cache_key!=self.background_key:
                if self.background_frame:self.background_frame.close()
                self.background_frame=self.landscape(x,y,px,py)
                self.background_key=cache_key
            frame=self.background_frame.copy()
        # Subtle world-anchored water motion; physics and pause use game time.
        for wx in range(0,self.art.image.width,100):
            px,py=self.camera.point(wx+sin(game.time+wx)*5,415+(wx//100%4)*29)
            if -25<px<frame.width and 0<=py<frame.height:
                frame.alpha_composite(self.water_mark,(px,py))
        for e in self.world.targets('beacon'):
            if self.world.states[e.key]:
                x,y=self.camera.point(e.point[0],e.point[1]-24)
                frame.alpha_composite(self.halo,(x-60,y-60))
        return frame

    def landscape(self,x,y,px,py):
        if self.landscape_data is not None and hasattr(self.assets.renderer,'compose_landscape'):
            frame=self.assets.renderer.compose_landscape(self.landscape_data,x,y,px,py,FIELD.size)
            if frame is not None:return frame
        from scene_atmosphere import crop_clamped
        with crop_clamped(self.art.distant,(-px,-py,-px+FIELD.w,-py+FIELD.h)) as distant, self.art.image.crop((x,y,x+FIELD.w,y+FIELD.h)) as middle:
            return Image.alpha_composite(distant,middle)

    def stage_preview(self,level):
        left,top,right,_=level.bounds
        camera=Camera(self.world)
        camera.x=max(0,min(self.art.image.width-FIELD.w,(left+right-FIELD.w)/2))
        camera.y=top
        frame=self.landscape(round(camera.x),round(camera.y),
                             *camera.parallax_point(0,0,self.background_parallax))
        for frames in self.art.platform_frames:
            tile,origin=frames[2]
            frame.alpha_composite(tile,camera.point(*origin))
        for fungus in self.art.fungi:
            if fungus.host:
                host,point=fungus.host
                frame.alpha_composite(host,camera.point(*point))
            tile,origin=fungus.frames['static_attached',0]
            frame.alpha_composite(tile,camera.point(*origin))
        for binding in (*self.world.fungal_bindings,*self.world.fungal_glow_slots.values()):
            tile,origin=self.interactive_fungi.frame(binding,'ready')
            frame.alpha_composite(tile,camera.point(*origin))
        for tile,origin in self.art.front_tiles:
            frame.alpha_composite(tile,camera.point(*origin))
        return frame

    def step(self,game,dt):
        super().step(game,dt)
        if dt==0:self.prefetch_frame(game)

    def prefetch_frame(self,game):
        if getattr(game,'npcs',None):
            for actor in game.npcs.actors.values():
                if self.actor_visible(game,actor,tight=False):
                    game.npcs.motion.kinematics(actor)
                else:game.npcs.motion.prefetch(actor)

    def actor_visible(self,game,actor,*,tight=True):
        motion=game.npcs.motion
        weighted=motion.weighted.get(actor.code)
        rig=weighted.rig if weighted else motion.rig_player.rig if actor.code=='C211' else None
        x,y=self.camera.point(actor.x,actor.y)
        if rig is None:return -160<x<FIELD.w+160 and -160<y<FIELD.h+160
        size,pivot=rig.canvas,rig.pivot;x,y=round(x-pivot[0]),round(y-pivot[1])
        if x-6>=FIELD.w or y-6>=FIELD.h or x+size[0]+6<=0 or y+size[1]+6<=0:return False
        l,t,r,b=self.camera.visible
        if x+size[0]+6<=l or x-6>=r or y+size[1]+6<=t or y-6>=b:return False
        if tight and weighted:
            motion.kinematics(actor)
            bounds=weighted.player.projected_bounds()
            if bounds is not None:
                left,top,right,bottom=bounds
                if x+left>=r or y+top>=b or x+right<=l or y+bottom<=t:return False
        return True

    def platforms(self,frame,game):
        draw_items(self.surface_items(frame,game))

    def leaf_inputs(self,index,game,phase):
        from math import floor,ceil
        platform=self.world.course.platforms[index]
        key=self.world.platform_ids[id(platform)]
        maps,at=self.art.dynamic_leaves[key]
        tile,tile_at=self.art.platform_frames[index][phase]
        x,_=self.camera.point(*at)
        left,_,right,_=self.camera.visible
        # 64-column blocks retain four-column deformation alignment while reducing camera churn.
        box=maps['sprite'].getbbox()
        x0=max(0,64*floor(max(box[0],left-x)/64))
        x1=min(maps['sprite'].width,64*ceil(min(box[2],right-x)/64))
        if x1<=x0:return maps,at,tile
        signature=(x0,x1,id(tile))
        cached=self.leaf_inputs_cache.get(key)
        if cached is None or cached[0]!=signature:
            if cached:
                for image in cached[1].values():image.close()
                cached[3].close()
            clipped={name:image.crop((x0,0,x1,image.height)) for name,image in maps.items()}
            origin=(at[0]+x0,at[1])
            bx=round(origin[0]-tile_at[0]);by=round(origin[1]-tile_at[1])
            baseline=tile.crop((bx,by,bx+x1-x0,by+maps['sprite'].height))
            cached=(signature,clipped,origin,baseline);self.leaf_inputs_cache[key]=cached
        return cached[1:]

    def paint_leaf(self,frame,tile,origin,game,platform):
        key=self.world.platform_ids[id(platform)]
        if game.water and key in self.art.dynamic_leaves and key in game.water.motion_sources:
            from water_leaf import material_leaf
            source=game.water.motion_sources[key]
            if not any(round(a*8) for a in source.a) and not source.slope:
                frame.alpha_composite(tile,self.camera.point(*origin));return
            index=self.world.course.platforms.index(platform)
            phase=round(2*sin(game.time*.8))+2
            maps,at,tile=self.leaf_inputs(index,game,phase)
            light,power,ambient=self.light(game)
            world_light=(light[0]+round(self.camera.x),light[1]+round(self.camera.y))
            signature=(tuple(round(a*8) for a in source.a),source.slope,world_light,power,ambient,id(tile),at,maps['sprite'].size)
            cached=self.water_leaf_cache.get(key)
            if cached is None or cached[0]!=signature:
                if cached:cached[1].close()
                image=self.water_painter.leaf(maps,at,source,world_light,power,ambient,baseline=tile)
                cached=(signature,image);self.water_leaf_cache[key]=cached
            frame.alpha_composite(cached[1],self.camera.point(at[0],at[1]-18))
            return
        from surface_render import paint_surface
        paint_surface(frame,tile,origin,self.camera,game.physics._surface(platform))

    def prepare_water(self,game,light,power,ambient):
        # Prepare the committed display pose even when only the camera changes.
        if not hasattr(self,'emission_occlusion'):
            from emission_occlusion import EmissionOcclusion
            self.emission_occlusion=EmissionOcclusion(self)
        px,py=self.camera.point(game.x,game.y)
        if game.water:py+=round(game.water.player_offset)
        with self.emission_occlusion.mask((px-64,py-88),(128,128)) as mask:self.assets.renderer.set_occlusion(mask)
        if getattr(game,'npcs',None):
            for actor in game.npcs.actors.values():
                sx,sy=self.camera.point(actor.x,actor.y)
                if self.actor_visible(game,actor):
                    motion=game.npcs.motion
                    native=motion.rig_player.gpu if actor.code=='C211' else motion.weighted[actor.code].player.gpu if actor.code in motion.weighted else None
                    rig=motion.rig_player.rig if actor.code=='C211' else motion.weighted[actor.code].rig if actor.code in motion.weighted else None
                    motion.prepare(actor,light=(light[0]-sx,sy-light[1]),power=power,ambient=ambient)
                    if native and rig and native.requires_emission_mask():
                        with self.emission_occlusion.mask((sx-rig.pivot[0],sy-rig.pivot[1]),rig.canvas,game=game,player=True) as mask:native.set_occlusion(mask.tobytes() if mask.getbbox() else None)
                        motion.prepare(actor,light=(light[0]-sx,sy-light[1]),power=power,ambient=ambient)
        if not game.water or not hasattr(self.assets.renderer,'device'):return
        self.water_painter.prepare_leaves(self.e01_leaf_requests)

    def water_leaf_requests(self,game,light,power,ambient):
        self.e01_leaf_boxes=[]
        if not game.water:return ()
        world_light=(light[0]+round(self.camera.x),light[1]+round(self.camera.y))
        requests=[];visible=set()
        phase=round(2*sin(game.time*.8))+2
        for index,platform in enumerate(self.world.course.platforms):
            key=self.world.platform_ids[id(platform)]
            if key not in self.art.dynamic_leaves or key not in game.water.motion_sources:continue
            maps,at=self.art.dynamic_leaves[key]
            x,y=self.camera.point(*at)
            if x>=FIELD.w or x+maps['sprite'].width<=0:continue
            visible.add(key)
            source=game.water.motion_sources[key]
            if not any(round(a*8) for a in source.a) and not source.slope:continue
            maps,at,tile=self.leaf_inputs(index,game,phase)
            self.e01_leaf_boxes.append((0,0,maps['sprite'].width,maps['sprite'].height+36))
            signature=(tuple(round(a*8) for a in source.a),source.slope,world_light,power,ambient,id(tile),at,maps['sprite'].size)
            cached=self.water_leaf_cache.get(key)
            if cached is None or cached[0]!=signature:requests.append((maps,at,source,world_light,power,ambient,tile))
        # Cached GPU images borrow leaf targets; retire both owners before the next allocation.
        for key in self.water_leaf_cache.keys()-visible:
            self.water_leaf_cache.pop(key)[1].close()
        self.water_painter.retain_leaves(visible)
        for old in self.leaf_inputs_cache.keys()-visible:
            cached=self.leaf_inputs_cache.pop(old)
            for image in cached[1].values():image.close()
            cached[3].close()
        self.water_painter.memory_view_leaf=sum(4*image.width*image.height for cached in self.leaf_inputs_cache.values() for image in (*cached[1].values(),cached[3]))
        return tuple(requests)

    def surface_items(self,frame,game):
        items=[]
        phase=round(2*sin(game.time*.8))+2
        for index,frames in enumerate(self.art.platform_frames):
            tile,origin=frames[phase]
            x,y=self.camera.point(*origin)
            if x<frame.width and x+tile.width>0:
                paint=partial(frame.alpha_composite,tile,(x,y))
                if index in self.art.leaf_platforms:
                    tile,origin=self.art.leaf_platforms[index].frame(game)
                    paint=partial(frame.alpha_composite,tile,self.camera.point(*origin))
                elif self.art.bindings[index]['asset']=='A01':
                    platform=self.world.course.platforms[index]
                    paint=partial(self.paint_leaf,frame,tile,origin,game,platform)
                items.append(self.item(f'platform/{index:03}',20,paint))
        for index,(key,(tile,origin)) in enumerate(self.art.food_tiles):
            if self.world.food.eligible(key):
                tile=self.art.food_stock_tiles[index][self.world.states[key]]
                original=next(e for e in self.world.entities if e.key==key)
                live=self.world.entity(key);origin=(origin[0]+live.point[0]-original.point[0],origin[1]+live.point[1]-original.point[1])
                items.append(self.item(f'food/{index:03}',19,partial(frame.alpha_composite,tile,self.camera.point(*origin))))
        for fungus in self.art.fungi:
            tile,origin=fungus.frame(game)
            x,y=self.camera.point(*origin)
            if x<frame.width and x+tile.width>0 and y<frame.height and y+tile.height>0:
                items.append(self.item('fungi/'+fungus.placement.code,18,partial(frame.alpha_composite,tile,(x,y))))
                if fungus.host:
                    host,point=fungus.host
                    items.append(self.item('host/'+fungus.placement.code,19,
                                           partial(frame.alpha_composite,host,self.camera.point(*point))))
        for key,(tile,origin) in self.interactive_fungi.bodies(game):
            x,y=self.camera.point(*origin)
            if x<frame.width and x+tile.width>0 and y<frame.height and y+tile.height>0:
                items.append(self.item('interactive_fungi/'+key,18,partial(frame.alpha_composite,tile,(x,y))))
        if not getattr(getattr(self,'story',None),'active',False):
            for slot in self.interactive_fungi.glow:
                tile,origin=self.interactive_fungi.glow_frame(slot,1.)
                items.append(self.item('interactive_fungi/glow/'+str(slot),18,partial(frame.alpha_composite,tile,self.camera.point(*origin))))
        items.append(self.item('interactive_fungi/presentation',17,partial(self.paint_fungal_fx,frame,game)))
        if getattr(game,'npcs',None):
            for actor in game.npcs.actors.values():
                prey = actor.prey
                if not prey.caught and game.time >= prey.ready_at:
                    px, py = self.camera.point(prey.x, prey.y)
                    if 0 <= px < frame.width and 0 <= py < frame.height:
                        paint = partial(draw_frame(frame).ellipse, (px-2,py-2,px+2,py+2),
                                        fill='#b7a279' if prey.kind == 'insect' else '#756457')
                        items.append(self.item(f'{actor.code}/prey', 17, paint))
                sx,sy=self.camera.point(actor.x,actor.y)
                if self.actor_visible(game,actor):
                    pfx=getattr(getattr(game,'presentation_fx',None),'render_cache',None)
                    target=pfx.frame_for(frame,actor.code) if pfx else frame
                    tx,ty=combat_juice.tremor_offset(game,actor.code)
                    cam=combat_juice.shifted_camera(self.camera,tx,ty) if (tx or ty) else self.camera
                    items.append(self.item(actor.code,16,partial(game.npcs.motion.paint,target,actor,cam)))
        if getattr(game, 'combat_effects', None):
            from combat_runtime import paint as paint_combat
            items.append(self.item('combat_effects', 17, partial(paint_combat, frame, game, self.camera)))
        return items

    def prepare_fungal_fx(self,game,pfx):
        from fungal_fx_render import prepare,EXTRA_PIXELS,RESERVED_BYTES
        if not hasattr(self,'emission_occlusion'):
            from emission_occlusion import EmissionOcclusion
            self.emission_occlusion=EmissionOcclusion(self)
        self.fungal_fx_plan=prepare(game.fungal_launch,game.time,self.camera,FIELD.size,
            available=max(0,EXTRA_PIXELS-(pfx.plan.pixels if pfx else 0)),
            surface_boxes=lambda b:self.emission_occlusion.surface_evaluations(b[:2],(b[2]-b[0],b[3]-b[1]),game))
        self.fungal_fx_metrics=dict(revision='fungal_commit_material_r02',pixels=self.fungal_fx_plan.pixels,
                                   skipped=self.fungal_fx_plan.skipped,evaluations=self.fungal_fx_plan.evaluations)
        self.water_painter.memory_presentation=(pfx.reserved_bytes if pfx else 0)+RESERVED_BYTES
        self.water_painter.memory_guard()

    def paint_fungal_fx(self,frame,game):
        light,power,ambient=self.light(game)
        def occlusion(box):
            return self.emission_occlusion.mask(box[:2],(box[2]-box[0],box[3]-box[1]),
                                                game=game,surfaces=True,foreground=False)
        self.interactive_fungi.presentation(frame,game,self.camera,plan=self.fungal_fx_plan,
            painter=self.water_painter,light=light,power=power,ambient=ambient,
            protection=self.fungal_protection,occlusion=occlusion)

    def _fish(self,frame):
        if self.pond.phase!='idle' or hasattr(self.pond,'tree'):super()._fish(frame)

    def light(self,game):
        light=world_light(game.x)
        # Quantized moving light keeps the existing material cache bounded/useful.
        drift=20*round(2*sin(game.time*.8))
        return self.camera.point(light[0]+drift,light[1]),1.15,.25

    def foreground(self,frame,game):
        # Composite once after Bloom; foreground coverage must block the blurred output too.
        for tile,origin in self.art.front_tiles:
            x,y=self.camera.point(*origin)
            box=(max(0,-x),max(0,-y),min(tile.width,frame.width-x),min(tile.height,frame.height-y))
            if box[0]>=box[2] or box[1]>=box[3]:continue
            at=(x+box[0],y+box[1])
            with tile.crop(box) as visible:
                shaded=self.foreground_tile(visible,at)
                try:frame.alpha_composite(shaded,at)
                finally:
                    if shaded is not visible:shaded.close()

    def foreground_tile(self,tile,at):return tile

    def effects(self,frame,key,origin,light,power):
        return self.assets.renderer.composite_bloom(frame,key,origin,light=light,power=power,in_place=True)

    def overlay(self,screen,game):
        if game.run=='Paused' or not getattr(self,'show_info',True):
            for box in ((0,0,screen.width,FIELD.y),(0,FIELD.bottom,screen.width,screen.height),
                        (0,FIELD.y,FIELD.x,FIELD.bottom),(FIELD.right,FIELD.y,screen.width,FIELD.bottom)):
                screen.paste((12,23,27,255),box)
            return
        key=(screen.size,tuple(self.camera.visible),game.wind,self.world.level_id,tuple(self.world.states.values()),game.bites,
             game.launch_count,self.pond.repels,game.run,self.pond.phase,game.interaction_command(),
             tuple(sorted(game.ready_work())),game.notice if game.notice_priority and game.time<game.notice_until else None)
        from play_view import dialog_bounds
        dialog=dialog_bounds(self.camera)
        if key!=self.hud_key:
            for image,_ in self.hud_parts:image.close()
            layer=Image.new('RGBA',screen.size)
            self._paint_overlay(layer,game)
            boxes=[(0,0,screen.width,FIELD.y),(0,FIELD.bottom,screen.width,screen.height),
                   (0,FIELD.y,FIELD.x,FIELD.bottom),(FIELD.right,FIELD.y,screen.width,FIELD.bottom)]
            self.hud_parts=[(layer.crop(box),box[:2]) for box in boxes]
            layer.close();self.hud_key=key
        for image,at in self.hud_parts:
            if at==dialog[:2]:
                mask=image.getchannel('A').point([0]+[255]*255)
                screen.paste(image,at,mask);mask.close()
            else:screen.paste(image,at)

    def _paint_overlay(self,screen,game):
        draw=ImageDraw.Draw(screen)
        draw.rectangle((0,FIELD.y,FIELD.x-1,FIELD.bottom),fill=(12,23,27,255))
        draw.rectangle((FIELD.right,FIELD.y,screen.width,FIELD.bottom),fill=(12,23,27,255))
        draw.rectangle((0,0,screen.width,FIELD.y-1),fill=(12,23,27,255))
        draw.rectangle((0,FIELD.bottom,screen.width,screen.height),fill=(12,23,27,255))
        index,level=next((i,level) for i,level in enumerate(self.world.levels,1)
                         if level.level_id==self.world.level_id)
        draw.text((FIELD.x,14),'TOKTOGI  /  이슬의 길',font=self.title_font,fill=(225,237,203))
        draw.text((FIELD.x+600,25),f'{index:02d}  {level.title or level.level_id}',font=self.font,fill=(177,211,171))
        beacons=self.world.targets('beacon'); seeds=self.world.targets('collect')
        lamps=sum(bool(self.world.states[e.key]) for e in beacons)
        collected=sum(bool(self.world.states[e.key]) for e in seeds)
        draw.text((FIELD.x,51),f'바람 {game.wind.direction_degrees:.1f}° / {game.wind.strength:.1f}px/s²    등불 {lamps}/{len(beacons)}    씨앗 {collected}/{len(seeds)}    섭식 {game.bites}    도약 {game.launch_count}    반격 {self.pond.repels}',font=self.small_font,fill=(185,208,198))
        count=len(self.world.levels)
        step=300//max(1,count)
        for i in range(count):
            x=FIELD.x+600+i*step
            draw.line((x,80,x+step-16,80),fill=(190,225,145) if i<index else (48,69,66),width=3)
        command=game.interaction_command()
        prompt=level.prompt
        if game.run=='Paused': prompt='일시정지  ·  P / Esc 계속하기  ·  R 체크포인트 재시작'
        elif game.run=='Failed': prompt='물에 떨어졌습니다. R로 마지막 쉼터에서 다시 시작하세요.'
        elif game.run=='Cleared': prompt=f'이슬의 길 완료! {len(beacons)}개의 등불이 숲과 연못을 잇습니다.  R 다시 시작'
        elif self.pond.phase=='warn': prompt='물결 경고!  Space 도약으로 피하거나, 입이 올라올 때 E / F로 반격하세요.'
        elif game.notice_priority and game.time<game.notice_until: prompt=game.notice
        elif command=='x':prompt='E / F  ·  반격 / 공격'
        elif command=='fungal_launch':prompt='E  ·  버섯 분출 준비 / 위로 상승'
        elif command in ('e','f') and game.ready_work():
            kinds={self.world.entity(k).kind for k in game.ready_work()}
            prompt='E 유지: 이끼 섭식' if kinds=={'food'} else 'E: 등불 켜기 / 씨앗 수집'
        draw.text((FIELD.x,FIELD.bottom+12),prompt,font=self.font,fill=(224,232,201))
        for row,label in enumerate(('A/D 이동 · W/S 조준 · Space 도약 · Ctrl 제동/회전 · Shift 달리기 · E 상호작용 · F 공격',
                                    'Q/Z 회전 · P 정지 · M 메뉴 · / 검수 · F1 정보 · F2 콜리전')):
            draw.text((FIELD.x,FIELD.bottom+45+row*24),label,font=self.small_font,fill=(185,208,198))

    def close(self):
        for cached in getattr(self,'leaf_inputs_cache',{}).values():
            for image in cached[1].values():image.close()
            cached[3].close()
        self.leaf_inputs_cache={}
        if getattr(self,'interactive_fungi',None):self.interactive_fungi.close()
        if hasattr(self,'emission_occlusion'):self.emission_occlusion.close()
        for _,image in getattr(self,'water_leaf_cache',{}).values():image.close()
        self.water_leaf_cache={}
        self.landscape_data=None
        if getattr(self,'background_frame',None):self.background_frame.close();self.background_frame=None
        for image,_ in getattr(self,'hud_parts',[]):image.close()
        self.hud_parts=[]
        if getattr(self,'art',None):self.art.close()
        if getattr(self,'halo',None):self.halo.close();self.halo=None
        if getattr(self,'water_mark',None):self.water_mark.close();self.water_mark=None
        super().close()
