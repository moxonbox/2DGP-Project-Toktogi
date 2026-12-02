"""Temporary storyboard presentation over the prepared habitat course."""
from gpu_frame import draw as draw_frame, OwnedTextureImage
from math import sin, hypot
from functools import lru_cache
from struct import pack
from PIL import Image, ImageChops, ImageDraw, ImageFilter
from stage_view import StageView
from play_view import FIELD
from depth import mask_behind

TEST_STAGE = 'storyboard_test'
INTRO_END = 8.3
IMPACT = 4.2
EYES_OPEN = 6.6


@lru_cache(maxsize=64)
def gain_table(gain):
    return tuple(min(255,round(value*gain)) for value in range(256))


class Story:
    def __init__(self, world):
        self.world = world
        self.active = False
        self.time = 0.
        self.points = tuple((p.x1-35,p.y) for p in world.course.platforms)
        platform = world.course.platforms[1]
        self.start = ((platform.x0+platform.x1)/2,float(platform.y))
        self.pulses = [0.]*len(self.points)
        self.audio_status = ''

    @property
    def intro(self):
        return self.active and self.time < INTRO_END

    def reset(self, game, active):
        self.active = active
        self.time = 0.
        self.pulses = [0.]*len(self.points)
        if active:
            # The second shore platform places the sleeping character near the screen center.
            game.support = self.world.course.platforms[1]
            game.x = (game.support.x0+game.support.x1)/2
            game.y = float(game.support.y)
            if not game.stable_feet(game.assets.tracks['idle','right']):
                raise ValueError('Storyboard start needs a supported idle pose.')

    def step(self, dt):
        self.time += dt
        self.pulses = [max(0.,pulse-dt) for pulse in self.pulses]

    def firefly(self):
        t = self.time
        target = (self.start[0]+23,self.start[1]-26)
        if t < 1.2:
            return None
        if t < IMPACT:
            u = (t-1.2)/(IMPACT-1.2)
            return 1000+(target[0]-1000)*u,target[1]+sin(u*4*3.14159)*25*(1-u)
        if t < 4.9:
            u = (t-IMPACT)/.7
            return target[0]-42*sin(u*1.5708),target[1]-36*sin(u*1.5708)
        if t < EYES_OPEN:
            return target[0]-42+sin(t*5)*4,target[1]-36+sin(t*3)*7
        if t < INTRO_END:
            u = (t-EYES_OPEN)/(INTRO_END-EYES_OPEN)
            return target[0]-42+600*u,target[1]-36+sin(u*9)*13
        return None

    def strength(self, game, index):
        x,y = self.points[index]
        proximity = max(0.,1-hypot(game.x-x,game.y-y)/135)
        return 1+1.8*proximity+2.5*min(1.,self.pulses[index]/.25)

    def interaction_slot(self, game):
        if self.intro:
            return None
        index = min(range(len(self.points)),key=lambda i:hypot(game.x-self.points[i][0],game.y-self.points[i][1]))
        if hypot(game.x-self.points[index][0],game.y-self.points[index][1]) <= 85:
            return index
        return None

    def interact(self, game):
        index = self.interaction_slot(game)
        if index is None:
            return False
        self.pulses[index] = 1.2
        return True


class StoryView(StageView):
    def __init__(self, assets, world, pond, asset_root=None,*,prepared_art=None):
        super().__init__(assets,world,pond,asset_root,prepared_art=prepared_art)
        self.story = Story(world)
        self.story_game = None
        self.visibility_key=None
        self.visibility=None
        self.visibility_rgba=None
        self.visibility_patches=[]
        self.pool_tiles={}
        self.mushrooms={}
        self.overlay_key=None
        self.overlay_parts=[]
        self.light_pool = Image.new('L',(256,256))
        ImageDraw.Draw(self.light_pool).ellipse((60,60,196,196),fill=255)
        blurred = self.light_pool.filter(ImageFilter.GaussianBlur(26))
        self.light_pool.close()
        self.light_pool = blurred

    def step(self, game, dt):
        self.story_game = game
        game.fungal_launch.intro=self.story.intro
        super().step(game,dt)

    def light(self, game):
        story = self.story
        if not story.active:
            return super().light(game)
        fly = story.firefly()
        if story.time < 1.2:
            return self.camera.point(game.x,game.y-30),0.,0.
        if story.intro and fly:
            flash = max(0.,1-abs(story.time-IMPACT)/.35)
            return self.camera.point(*fly),.85+2*flash,0.
        index = min(range(len(story.points)),key=lambda i:hypot(game.x-story.points[i][0],game.y-story.points[i][1]))
        x,y = story.points[index]
        return self.camera.point(x,y-20),.6*story.strength(game,index),.012

    def _eyelids(self, frame, key, origin, light, power):
        if self.story.time >= EYES_OPEN:
            return
        # Only this 128px eyelid sample needs a CPU image; keep the world on Canvas.
        image = self.assets.renderer.lit(key,light[0]-origin[0],origin[1]-light[1],
                                         None,None,power,True,0.)
        box = self.assets.maps(key)['emissive'].convert('RGB').getbbox()
        if box is None:
            return
        x0,y0,x1,y1 = box
        cx,cy = (x0+x1)//2,(y0+y1)//2
        skin = image.getpixel((max(0,x0-3),cy))
        ox,oy = origin
        draw = draw_frame(frame)
        draw.ellipse((ox+x0-2,oy+y0-1,ox+x1+2,oy+y1+1),fill=skin)
        opening = max(0.,min(1.,(self.story.time-4.9)/(EYES_OPEN-4.9)))
        half = round((y1-y0+4)*opening/2)
        if half:
            patch = image.crop((x0-2,cy-half,x1+3,cy+half+1))
            frame.alpha_composite(patch,(ox+x0-2,oy+cy-half))
            patch.close()
        else:
            draw.line((ox+x0,oy+cy,ox+x1,oy+cy),fill=(5,8,8,255))

    def bloom_enabled(self):
        return not self.story.active or self.story.time >= EYES_OPEN

    def foreground_tile(self,tile,at):
        if not self.story.active:return tile
        pools,baseline=self.foreground_visibility
        local=[((point[0]-at[0],point[1]-at[1]),table) for point,table in pools]
        renderer=self.assets.renderer
        if hasattr(renderer,'shade_visibility'):
            return renderer.shade_visibility(tile,self.light_pool,local,baseline)
        from gpu_frame import visibility_mask
        with visibility_mask(renderer,tile.size,self.light_pool,local,baseline) as mask:
            with Image.new('L',tile.size,255) as opaque,Image.merge('RGBA',(mask,mask,mask,opaque)) as rgba:
                return ImageChops.multiply(tile,rgba)

    def foreground(self,frame,game):
        if not self.story.active:return super().foreground(frame,game)
        cache=self.water_painter.composites
        pools,baseline=self.foreground_visibility
        device=getattr(self.assets.renderer,'device',None)
        controller=getattr(device,'shared_context',None) if device else None
        canvas=getattr(frame,'canvas',None) if getattr(frame,'is_gpu_viewport',False) else None
        gpu_cache=bool(canvas is not None and controller and controller.canvas is canvas and controller.generating)
        owner_key=id(device) if gpu_cache else None
        visible_ids={i for i,(tile,origin) in enumerate(self.art.front_tiles)
                     for x,y in (self.camera.point(*origin),)
                     if x<frame.width and y<frame.height and x+tile.width>0 and y+tile.height>0}
        for old in list(cache):
            if old[0]=='story_foreground' and old[4] not in visible_ids:cache.pop(old).close()
        for tile_index,(tile,origin) in enumerate(self.art.front_tiles):
            x,y=self.camera.point(*origin)
            box=(max(0,-x),max(0,-y),min(tile.width,frame.width-x),min(tile.height,frame.height-y))
            if box[0]>=box[2] or box[1]>=box[3]:continue
            # Shade in tile coordinates before cropping; camera movement alone changes no source pixels.
            local=[((point[0]-x,point[1]-y),table) for point,table in pools
                   if point[0]+128>x and point[0]-128<x+tile.width and point[1]+128>y and point[1]-128<y+tile.height]
            parameters=bytes([baseline])+b''.join(pack('<ii',*point)+bytes(table) for point,table in local)
            cost=tile.width*tile.height*8+len(parameters)+4096
            key=('story_foreground',tile.tobytes(),parameters,tile.size,tile_index,owner_key) if cost<=512*1024 and max(tile.size)<=1024 else None
            shaded=cache.get(key) if key is not None else None
            if shaded is None and key is not None:
                used=lambda:sum(len(k[1])+len(k[2])+im.width*im.height*4+4096 for k,im in cache.items() if k[0]=='story_foreground')
                for old in list(cache):
                    if old[0]=='story_foreground' and old[4]==tile_index:cache.pop(old).close()
                from vfx_memory import LIMIT
                self.water_painter.memory_guard()
                if used()+cost<=1024*1024 and len(cache)<16 and self.water_painter.memory_guard_bytes+cost<=LIMIT:
                    texture_cost=tile.width*tile.height*12 if gpu_cache else 0
                    use_texture=gpu_cache and self.water_painter.memory_guard_bytes+cost+texture_cost<=LIMIT
                    # Keep the source key, temporary shaded image, upload/staging and GPU target in the peak.
                    self.water_painter.memory_guard(cost+(texture_cost if use_texture else 0))
                    shaded=self.foreground_tile(tile,(x,y))
                    if use_texture:
                        from gpu_renderer import _pixel_source
                        texture=None
                        try:
                            texture=self.water_painter.allocate_texture(device,tile.size,_pixel_source(shaded),readonly=True)
                            cached=OwnedTextureImage(device,texture,canvas.texture_revision(texture),tile.size,
                                                     accounting=self.water_painter)
                        except BaseException:
                            if texture is not None:
                                device.release(texture);self.water_painter.owned_textures.pop(texture,None)
                            raise
                        finally:shaded.close()
                        shaded=cached
                    cache[key]=shaded
                    self.water_painter.memory_guard()
            if shaded is not None:
                cache.move_to_end(key)
                if isinstance(shaded,OwnedTextureImage):
                    with shaded.region(box) as visible:frame.alpha_composite(visible,(x+box[0],y+box[1]))
                else:
                    with shaded.crop(box) as visible:frame.alpha_composite(visible,(x+box[0],y+box[1]))
            else:
                with tile.crop(box) as visible:
                    temporary=self.foreground_tile(visible,(x+box[0],y+box[1]))
                    try:frame.alpha_composite(temporary,(x+box[0],y+box[1]))
                    finally:
                        if temporary is not visible:temporary.close()

    def effects(self, frame, key, origin, light, power):
        if not self.story.active:
            return super().effects(frame,key,origin,light,power)
        game = self.story_game
        story = self.story
        self._eyelids(frame,key,origin,light,power)
        fly = story.firefly()
        reveal = max(0.,min(1.,(story.time-4.5)/1.0))
        pools=[]
        if fly:
            flash=max(0.,1-abs(story.time-IMPACT)/.35)
            pools.append((self.camera.point(*fly),.55+2*flash))
        if reveal:
            for index,point in enumerate(story.points):
                if abs(point[0]-self.camera.x-FIELD.w/2)<FIELD.w/2+128:
                    pools.append((self.camera.point(*point),reveal*(.35+.15*story.strength(game,index))))
        from scene_feedback import darkness
        baseline=round(255*(1-darkness(game)))
        pools=[(point,gain_table(gain)) for point,gain in pools]
        self.foreground_visibility=(tuple(pools),baseline)
        if hasattr(self.assets.renderer,'shade_visibility'):
            frame=self.assets.renderer.shade_visibility(frame,self.light_pool,pools,baseline)
        else:
            visibility_key=(frame.size,baseline,tuple(pools))
            cached=visibility_key==self.visibility_key
            visibility=self.visibility if cached else Image.new('L',frame.size,baseline)

            boxes=[] if not cached else self.visibility_boxes

            def pool(point, table):
                x,y = point
                left,top = max(0,x-128),max(0,y-128)
                right,bottom = min(frame.width,x+128),min(frame.height,y+128)
                if left >= right or top >= bottom:
                    return
                boxes.append((left,top,right,bottom))
                if table not in self.pool_tiles:
                    if len(self.pool_tiles)>=16:
                        self.pool_tiles.pop(next(iter(self.pool_tiles))).close()
                    self.pool_tiles[table]=self.light_pool.point(table)
                tile = self.pool_tiles[table].crop((left-x+128,top-y+128,right-x+128,bottom-y+128))
                previous = visibility.crop((left,top,right,bottom))
                combined = ImageChops.lighter(previous,tile)
                visibility.paste(combined,(left,top))
                previous.close();tile.close();combined.close()

            if not cached:
                for point,table in pools:pool(point,table)
            if not cached:
                if self.visibility:self.visibility.close()
                self.visibility=visibility;self.visibility_key=visibility_key
                for _,patch in self.visibility_patches:patch.close()
                self.visibility_patches=[]
                for box in boxes:
                    with visibility.crop(box) as mask,Image.new('L',(box[2]-box[0],box[3]-box[1]),255) as opaque:
                        self.visibility_patches.append((box,Image.merge('RGBA',(mask,mask,mask,opaque))))
            if not cached:self.visibility_boxes=boxes
            baseline=baseline
            shaded=frame.point([v*baseline//255 for v in range(256)]*3+list(range(256)))
            for box,rgba in self.visibility_patches:
                with frame.crop(box) as original,ImageChops.multiply(original,rgba) as patch:
                    shaded.paste(patch,box[:2])
            frame=shaded
        draw = draw_frame(frame)
        actor_alpha = self.assets.maps(key)['sprite'].getchannel('A')
        if reveal:
            for index,(wx,wy) in enumerate(story.points):
                x,y = self.camera.point(wx,wy)
                if not -24<x<frame.width+24:
                    continue
                gain = story.strength(game,index)
                if index in self.interactive_fungi.glow:
                    mushroom,point=self.interactive_fungi.glow_frame(index,gain)
                    mx,my=self.camera.point(*point)
                    masked=mask_behind(mushroom,actor_alpha,(mx-origin[0],my-origin[1]))
                    if reveal<1:
                        with masked.getchannel('A') as alpha:masked.putalpha(alpha.point(lambda v:round(v*reveal)))
                    frame.alpha_composite(masked,(mx,my));masked.close()
                    continue
                color = (round(80*reveal),round(min(255,100+38*gain)*reveal),round(min(255,95+38*gain)*reveal),255)
                mushroom_key=(color,round(255*reveal),tuple(round(c*reveal) for c in (48,87,72,198,255,217)))
                mushroom=self.mushrooms.get(mushroom_key)
                if mushroom is None:
                    mushroom=self.make_mushroom(color,reveal)
                    if len(self.mushrooms)>=64:
                        for old in self.mushrooms.values():old.close()
                        self.mushrooms.clear()
                    self.mushrooms[mushroom_key]=mushroom
                masked=mask_behind(mushroom,actor_alpha,(x-16-origin[0],y-29-origin[1]))
                frame.alpha_composite(masked,(x-16,y-29));masked.close()
        actor_alpha.close()
        if fly:
            x,y = self.camera.point(*fly)
            frame.alpha_composite(self.fly_glow(),(x-21,y-21))
            draw.ellipse((x-4,y-2,x+4,y+2),fill=(224,255,157,255))
            draw.ellipse((x-6,y-6,x,y-1),fill=(134,176,149,180))
            draw.ellipse((x,y-6,x+6,y-1),fill=(134,176,149,180))
            flash = max(0.,1-abs(story.time-IMPACT)/.22)
            if flash:
                draw.ellipse((x-12,y-12,x+12,y+12),fill=(255,255,220,round(255*flash)))
        if story.time >= EYES_OPEN:
            self.assets.renderer.composite_bloom(frame,key,origin,light=light,power=power,in_place=True)
        return frame

    @staticmethod
    def make_mushroom(color,reveal):
        mushroom = Image.new('RGBA',(32,30))
        cap = ImageDraw.Draw(mushroom)
        cap.rectangle((14,10,18,29),fill=tuple(round(c*reveal) for c in (48,87,72))+(255,))
        cap.ellipse((1,3,31,18),fill=color)
        cap.line((4,17,28,17),fill=(153,255,211,round(255*reveal)),width=2)
        for dx,dy in ((-7,-20),(4,-23),(8,-17)):
            cap.point((16+dx,29+dy),fill=tuple(round(c*reveal) for c in (198,255,217))+(255,))
        return mushroom

    def fly_glow(self):
        if not hasattr(self,'cached_fly_glow'):
            glow=Image.new('RGBA',(42,42))
            ImageDraw.Draw(glow).ellipse((9,9,33,33),fill=(172,231,87,100))
            self.cached_fly_glow=glow.filter(ImageFilter.GaussianBlur(7));glow.close()
        return self.cached_fly_glow

    def overlay(self,screen,game):
        if not self.story.active:return super().overlay(screen,game)
        if self.story.time<1.2:
            screen.paste((0,0,0,255),(0,0,*screen.size))
            return
        key=(self.story.intro,game.run,self.story.audio_status)
        if key!=self.overlay_key:
            for image,_ in self.overlay_parts:image.close()
            layer=Image.new('RGBA',screen.size)
            self._story_overlay(layer,game)
            boxes=((0,0,screen.width,FIELD.y+1),(0,FIELD.bottom,screen.width,screen.height),
                   (0,FIELD.y,FIELD.x+1,FIELD.bottom+1),(FIELD.right,FIELD.y,screen.width,FIELD.bottom))
            self.overlay_parts=[(layer.crop(box),box[:2]) for box in boxes]
            layer.close();self.overlay_key=key
        for image,origin in self.overlay_parts:screen.paste(image,origin)

    def _story_overlay(self, screen, game):
        if not self.story.active:
            return super().overlay(screen,game)
        # Keep the opening frame fully black, including the usual HUD and outer clear color.
        if self.story.time < 1.2:
            screen.paste((0,0,0,255),(0,0,*screen.size))
        else:
            draw = ImageDraw.Draw(screen)
            for box in ((0,0,screen.width,FIELD.y),(0,FIELD.bottom,screen.width,screen.height),
                        (0,FIELD.y,FIELD.x+1,FIELD.bottom+1),(FIELD.right,FIELD.y,screen.width,FIELD.bottom)):
                draw.rectangle(box,fill=(0,0,0,255))
            draw.text((FIELD.x,20),'스토리보드 #1 · 임시 테스트',font=self.font,fill=(173,198,180))
            message = '' if self.story.intro else '빛나는 버섯을 따라 이동하세요. 가까이 다가가거나 E / F를 누르면 더 밝아집니다.'
            if game.run == 'Paused':
                message = '일시정지 · P / Esc 계속'
            elif game.run in ('Failed','Cleared'):
                message = 'R 처음부터 다시 보기 · M 기존 스테이지 선택'
            draw.text((FIELD.x,FIELD.bottom+12),message,font=self.font,fill=(199,218,201))
        if self.story.time < 1.2:
            return
        draw = ImageDraw.Draw(screen)
        draw.text((FIELD.x,screen.height-28),'M 스테이지 선택 · R 연출 재시작 · P 일시정지'+self.story.audio_status,
                  font=self.small_font,fill=(126,153,135))

    def close(self):
        for _,patch in getattr(self,'visibility_patches',[]):patch.close()
        self.visibility_patches=[]
        for tile in getattr(self,'pool_tiles',{}).values():tile.close()
        self.pool_tiles={}
        if getattr(self,'visibility_rgba',None):self.visibility_rgba.close();self.visibility_rgba=None
        if getattr(self,'visibility',None):self.visibility.close();self.visibility=None
        for image in getattr(self,'mushrooms',{}).values():image.close()
        if hasattr(self,'mushrooms'):self.mushrooms.clear()
        for image,_ in getattr(self,'overlay_parts',[]):image.close()
        self.overlay_parts=[]
        if hasattr(self,'cached_fly_glow'):self.cached_fly_glow.close()
        if hasattr(self,'light_pool'):
            self.light_pool.close()
        super().close()
