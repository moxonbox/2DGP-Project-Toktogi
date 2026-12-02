"""Pond test view: procedural leaves are provisional, not production lotus assets."""
import math
from functools import partial
from PIL import Image, ImageDraw, ImageChops
from camera import Camera
from fish_assets import FishAssets, HABITAT_ACTIONS
import combat_juice
import env_polish
import polish_art
import play_view
from play_view import FIELD, PLAY_CLEAR, draw_jump_gauge, hurt_flash_active, draw_player
from health_ui import draw_hp_bars
from depth import DrawItem, draw_items
from gpu_frame import draw as draw_frame
from gpu_rig import GpuRig
_RIG_OCCLUSION=GpuRig.set_occlusion


class PondView:
    clear_before_draw = True
    def __init__(self, assets, world, pond, asset_root=None, *, make_leaves=True):
        self.assets, self.world, self.pond = assets, world, pond
        self.camera = Camera(world)
        from scene_feedback import ArrivalScore
        self.arrival_score=ArrivalScore()
        self.environment = None
        extra = HABITAT_ACTIONS if hasattr(pond,'tree') else ()
        self.fish = FishAssets(asset_root,extra)
        if hasattr(assets.renderer,'device'):self.fish.enable_gpu(assets.renderer.device)
        pond.fx_art = self.fish
        if extra:
            pond.art = self.fish
        self.fish_tiles={}
        self.leaves = {}
        self.distant_leaves = None
        self.object_depths = {}
        self.closed = False
        from water_render import WaterPainter
        self.water_painter=WaterPainter(assets.renderer)
        for index,platform in enumerate(world.course.platforms if make_leaves else ()):
            width = max(8, round(platform.x1 - platform.x0))
            leaf = Image.new('RGBA', (width + 2, 44))
            draw = ImageDraw.Draw(leaf)
            draw.ellipse((0, 8, width, 42), fill=(35, 72, 51, 210))
            draw.ellipse((0, 3, width, 35), fill=(78, 124, 66, 255), outline=(145, 176, 93, 255), width=2)
            center = (width // 2, 19)
            yaw=(220,315,145,255,45,190)[index%6]
            def rim(angle,rx,ry):
                t=math.radians(yaw+angle)
                return round(center[0]+rx*math.cos(t)),round(center[1]+ry*math.sin(t))
            for angle in (24,57,103,146,187,231,272,313):
                draw.line((center,rim(angle,width/2-5,14)),fill=(117,155,82,255),width=1)
            draw.polygon((center,rim(-8,width/2+3,24),rim(8,width/2+3,24)),fill=(0,0,0,0))
            self.leaves[id(platform)] = leaf
        if self.leaves:
            from environment import DistantLeaves
            self.distant_leaves=DistantLeaves(tuple(self.leaves.values()),(
                (-40,391,88),(34,398,47),(305,388,77),(367,395,48),
                (675,389,83),(744,396,41),(1030,387,93),(1104,394,54)))

    def step(self, game, dt):
        # A new simulation still shares the renderer's resident resources before its first tick.
        if game.water and self.water_painter.memory_world is not game.water:
            self.water_painter.memory_world=game.water
            self.water_painter.memory_contact=(self.fish.contact_geometry,getattr(self.pond,'fx_previous_pose',None))
            self.water_painter.memory_contact_scratch=self.fish.contact_scratch_bytes
            self.water_painter.memory_guard()
        self.camera.step(game, dt)
        self.arrival_score.step(game)
        combat_juice.step(game, dt)
        env_polish.step(game, dt)
        vis = combat_juice.display_visual(game)
        self.assets.maps(vis)
        live = game.visual()
        if live != vis:
            self.assets.maps(live)

    def paint_environment(self, frame, game, over):
        paint = env_polish.paint_over_actors if over else env_polish.paint_under_actors
        if getattr(frame, 'is_gpu_viewport', False):
            return paint(frame, game, self.camera)
        # Pillow RGBA primitives replace alpha; composite the decoration instead.
        with Image.new('RGBA', frame.size) as layer:
            result = paint(layer, game, self.camera)
            if result: frame.alpha_composite(layer)
        return result

    def _fish(self, frame):
        if getattr(self.pond, 'dead', False):return
        pfx=getattr(getattr(self.fish_game,'presentation_fx',None),'render_cache',None)
        if pfx:frame=pfx.frame_for(frame,'C261')
        self.fish.sample_actor(self.pond)
        anchor=self.fish.anchor();x,y=self.camera.point(*self.pond.mouth)
        origin=round(x-anchor[0]),round(y-anchor[1]);size=self.fish.rig.canvas
        tx,ty=combat_juice.tremor_offset(self.fish_game,'C261')
        if tx or ty:origin=origin[0]+tx,origin[1]+ty
        if getattr(self.pond, 'dying', False):
            from death_runtime import visual,DeathFrame
            frame=DeathFrame(frame,visual(self.pond)[3])
            dx, dy, _, _ = visual(self.pond)
            origin = round(origin[0]+dx), round(origin[1]+dy)
        if origin[0]-6>=frame.width or origin[0]+size[0]+6<=0 or origin[1]-6>=frame.height or origin[1]+size[1]+6<=0:return
        l,t,r,b=self.camera.visible
        if origin[0]+size[0]+6<=l or origin[0]-6>=r or origin[1]+size[1]+6<=t or origin[1]-6>=b:return
        bounds=self.fish.player.projected_bounds()
        if bounds is not None:
            left,top,right,bottom=bounds
            if origin[0]+left>=r or origin[1]+top>=b or origin[0]+right<=l or origin[1]+bottom<=t:return
        light,power,ambient=self.fish_lighting
        gpu=self.fish.player.gpu
        self.fish.player.prepare(light=(light[0]-origin[0],origin[1]-light[1]),power=power,ambient=ambient,emission=True,bloom=True)
        if gpu and hasattr(self,'emission_occlusion') and gpu.requires_emission_mask():
            with self.emission_occlusion.mask(origin,size,game=self.fish_game,surfaces=True,player=True) as mask:gpu.set_occlusion(mask.tobytes() if mask.getbbox() else None)
            if type(gpu) is not GpuRig or getattr(gpu.set_occlusion,'__func__',None) is not _RIG_OCCLUSION or not gpu.prepared:self.fish.player.prepare(light=(light[0]-origin[0],origin[1]-light[1]),power=power,ambient=ambient,emission=True,bloom=True)
        water=self.camera.point(0,self.pond.water_y)[1]
        if gpu:
            gpu.paint(frame,origin,waterline=water)
        else:
            with self.fish.player.tile.copy() as image:
                split=max(0,min(image.height,water-origin[1]))
                with image.getchannel('A') as alpha:
                    if split<image.height:
                        with alpha.crop((0,split,image.width,image.height)).point(lambda v:round(v*.35)) as submerged:alpha.paste(submerged,(0,split))
                    image.putalpha(alpha)
                frame.alpha_composite(image,origin)
        return

    def item(self,identifier,depth,paint,**batch):
        return DrawItem(identifier,self.object_depths.get(identifier,depth),paint,**batch)

    def warning(self,frame):
        draw = draw_frame(frame)
        if self.pond.phase == 'warn':
            x, y = self.camera.point(self.pond.target_x, self.pond.water_y)
            radius = 13 + round(6 * math.sin(self.pond.time * 12))
            draw.ellipse((x-radius, y-5, x+radius, y+5), outline=(226, 213, 133, 255), width=2)
            draw.ellipse((x-radius-10, y-8, x+radius+10, y+8), outline=(143, 183, 171, 255), width=1)

    def targets(self,frame,game):
        draw = draw_frame(frame)
        ready = game.ready_work()
        for entity in self.world.entities:
            value = self.world.states[entity.key]
            x, y = self.camera.point(*entity.point)
            tx, ty = self.camera.point(*entity.touch)
            color = (212, 238, 163, 255) if entity.key in ready else (214, 190, 123, 255)
            if entity.kind == 'food':
                for index in range(value):
                    px = tx + index * 5 - 7
                    draw.line((px + 3, ty + 3, px + 3, y), fill=(118, 141, 83, 255))
                    draw.ellipse((px, ty-5, px+5, ty+2), fill=color)
            elif entity.kind == 'beacon':
                draw.line((tx, ty, x, y-24), fill=(113, 147, 103, 255), width=3)
                draw.rounded_rectangle((tx-5,ty-3,tx+5,ty+3),2,fill=color if not value else (113,147,103,255),
                                       outline=(47,69,54,255))
                draw.polygon(((x, y-33), (x+8, y-24), (x, y-15), (x-8, y-24)),
                             fill=(212, 238, 163, 255) if value else (145, 149, 124, 255))
            elif entity.kind == 'collect' and not value:
                draw.ellipse((tx-4, ty-3, tx+4, ty+2), fill=color)
            elif entity.kind == 'shell' and value:
                draw.polygon(((x-16, y), (x-10, y-10), (x-4, y-5), (x, y-15),
                              (x+5, y-5), (x+12, y-10), (x+16, y)), fill=(196, 126, 94, 255))
        goal = next(platform for platform in self.world.course.platforms if platform.kind == 'goal')
        x, y = self.camera.point(self.world.course.goal_span[1]-30, goal.y)
        draw.line((x, y, x, y-27), fill=(184, 214, 151, 255), width=2)
        draw.polygon(((x, y-27), (x+14, y-22), (x, y-17)),
                     fill=(240, 246, 223, 255) if self.world.goal_ready() else (140, 158, 116, 255))

    def draw(self, screen, game):
        if self.closed:
            raise RuntimeError('PondView is closed.')
        controller=getattr(self.assets.renderer.device,'canvas_driver',None) if hasattr(self.assets.renderer,'device') else None
        gpu=bool(controller and controller.eligible(self,game))
        if controller:controller.view_mode(self,gpu)
        x,y=self.camera.point(game.x,game.y)
        if game.water:y+=round(game.water.player_offset)
        tx,ty=combat_juice.tremor_offset(game,'C011')
        origin=x-self.assets.pivot[0]+tx,y-self.assets.pivot[1]+ty
        light,power,ambient=self.light(game)
        self.fish_lighting=(light,power,ambient);self.fish_game=game
        key=combat_juice.display_visual(game)
        if getattr(game,'presentation_fx',None) is not None and game.presentation_fx.render_cache is None:
            from presentation_hooks import frame_context
            frame_context(game,self)
        pfx=getattr(getattr(game,'presentation_fx',None),'render_cache',None)
        self.e01_leaf_requests=self.water_leaf_requests(game,light,power,ambient)
        if game.water:
            from vfx_render import frame_plan
            leaf_boxes=[]
            for maps,at,*_ in self.e01_leaf_requests:
                # Shader 5 evaluates the complete leaf target even when partly outside the viewport.
                leaf_boxes.append((0,0,maps['sprite'].width,maps['sprite'].height+36))
            ready=frame_plan(game.water,self.camera,FIELD.size,getattr(self,'e01_leaf_boxes',leaf_boxes))
            if gpu:
                from canvas_render import frame_plan as gpu_frame_plan
                ready=gpu_frame_plan(ready)
            fx_skipped,fx_shaded=ready.skipped,ready.pixels
            self.water_painter.frame_plan=ready
            self.water_painter.fx_metrics={'emitted':dict(game.water.fx.counts),'shaded_pixels_bound':fx_shaded,
                'skip_reason':{identifier:'shading_budget' for identifier in fx_skipped},'submitted_ids':[],
                'painted_ids':[],'rendered_ids':[],'rendered_frames':{},'visibility_status':'NOT_RUN'}
        if pfx:pfx.prepare(FIELD.size,self.camera,base_pixels=ready.pixels if game.water else 0)
        self.fungal_protection=None
        prepare_fungal=getattr(self,'prepare_fungal_fx',None)
        if prepare_fungal is not None:prepare_fungal(game,pfx)
        if gpu:controller.begin(FIELD.size)
        if game.water and hasattr(self,'water_painter'):
            self.water_painter.memory_contact=(self.fish.contact_geometry,getattr(self.pond,'fx_previous_pose',None))
            self.water_painter.memory_contact_scratch=self.fish.contact_scratch_bytes
            self.water_painter.memory_world=game.water
            self.water_painter.memory_guard()
        self.prepare_water(game,light,power,ambient)
        self.assets.renderer.prepare_lit(key,light[0]-origin[0],origin[1]-light[1],
                                        power=power,ambient=ambient,bloom=self.bloom_enabled())
        if game.water:self.water_painter.prepare_drops(game.water,self.camera,FIELD.size,light,power,ambient)
        if self.clear_before_draw:screen.paste(PLAY_CLEAR, (0, 0, *screen.size))
        frame = self.background(game)
        if gpu and not getattr(frame,'is_gpu_viewport',False):
            background=frame
            try:frame=controller.viewport(background)
            finally:background.close()
        shadow = Image.new('RGBA', (64, 12))
        ImageDraw.Draw(shadow).ellipse((2, 2, 61, 9), fill=(10, 24, 22, 90))
        sprite = self.assets.render(key, 'lit', origin, light, power=power, ambient=ambient)
        if hurt_flash_active(game,pfx):
            if gpu:sprite.add_rgb=(30,6,0)
            else:sprite = ImageChops.add(sprite, Image.new('RGBA', sprite.size, (30, 6, 0, 0)))
        from water_surface import paint as paint_water_surface
        items=[self.item('water_surface',-2,partial(paint_water_surface,frame,game,self.camera,(light[0]+self.camera.x,light[1]+self.camera.y),power,self.water_painter)),
               self.item('environment_under',-1,partial(self.paint_environment,frame,game,False)),
               self.item('environment_over',18,partial(self.paint_environment,frame,game,True)),
               self.item('fish',30,partial(self._fish,frame)),
               *self.surface_items(frame,game),
               self.item('warning',15,partial(self.warning,frame)),
               self.item('combat_juice',15,partial(combat_juice.paint_juice,frame,game,self.camera,light=light,power=power,ambient=ambient,bloom=self.bloom_enabled())),
               self.item('targets',10,partial(self.targets,frame,game)),
               self.item('player',0,partial(draw_player,pfx.frame_for(frame,'C011') if pfx else frame,sprite,origin,game))]
        if pfx:items.extend(pfx.items(frame,self.camera,light,power,ambient))
        if game.water:
            items.append(self.item('e01/ripples',21,partial(self.water_painter.ripples,frame,game.water,self.camera,power,ambient,light)))
            for supported,depth in ((True,19.5),(False,16.5)):
                drops=tuple(d for d in game.water.drops.values() if bool(d.ref)==supported)
                if drops:items.append(self.item(f'e01/drops/{supported}',depth,
                    partial(self.water_painter.group,frame,game.water,self.camera,drops,light,power,ambient)))
        if game.water:
            from vfx import render_id
            from vfx_render import paint_particle,paint_bundle
            import vfx_render
            batch_particle=getattr(vfx_render,'paint_particles',None)
            if batch_particle:
                self.water_painter.memory_particle_scratch=vfx_render.PARTICLE_BATCH_SCRATCH_BYTES
            fx=game.water.fx
            protection=Image.new('L',FIELD.size)
            protect_draw=ImageDraw.Draw(protection)
            for platform in self.world.course.platforms:
                x0,y0=self.camera.point(platform.x0,platform.y);x1,_=self.camera.point(platform.x1,platform.y)
                protect_draw.rectangle((x0,y0-2,x1,y0+2),fill=255)
            if self.pond.phase=='warn':
                wx,wy=self.camera.point(self.pond.target_x,self.pond.water_y)
                protect_draw.rectangle((wx-45,wy-12,wx+45,wy+12),fill=255)
            for entity in self.world.entities:
                ex,ey=self.camera.point(*entity.point)
                protect_draw.rectangle((ex-18,ey-40,ex+18,ey+40),fill=255)
            protected=(protection.tobytes(),protection.size)
            self.fungal_protection=protected
            particle_batch=(partial(batch_particle,frame,fx=fx,camera=self.camera,light=light,power=power,
                                    ambient=ambient,protect=protected) if batch_particle else None)
            for particle in fx.particles:
                identifier=render_id('environment',particle.id)
                if identifier not in fx_skipped:
                    self.water_painter.fx_metrics['submitted_ids'].append(identifier)
                    batch=({'batch_paint':particle_batch,'batch_key':('environment',id(frame)),
                            'batch_payload':particle} if particle_batch else {})
                    items.append(self.item(identifier,particle.depth,partial(paint_particle,frame,particle,fx,self.camera,light,power,ambient,protected),**batch))
            for bundle in fx.bundles:
                identifier=render_id('surface',bundle.id)
                self.water_painter.fx_metrics['submitted_ids'].append(identifier)
                items.append(self.item(identifier,21,partial(paint_bundle,frame,bundle,fx,self.camera,self.water_painter,light,power,ambient,
                    render_id('splash',bundle.id) in fx_skipped)))
        if game.support:
            items.append(self.item('shadow',1,partial(frame.alpha_composite,shadow,(x-32,y-3))))
        try:
            if game.water and getattr(self,'verify_fx_visibility',False):
                from vfx_render import visibility_probe
                previous_probe=getattr(self.water_painter,'memory_probe_scratch',0)
                self.water_painter.memory_probe_scratch=previous_probe+FIELD.w*FIELD.h*4*8
                try:
                    self.water_painter.memory_guard()
                    identifiers={i.identifier for i in items if i.identifier.startswith(('environment','surface','e01/'))
                                 or i.identifier=='interactive_fungi/presentation'}
                    result=visibility_probe(frame,items,identifiers,lambda image:self.finish_effects(image,key,origin,light,power,game))
                    self.water_painter.fx_metrics.update(result)
                finally:
                    self.water_painter.memory_probe_scratch=previous_probe
                    self.water_painter.memory_guard()
            else:draw_items(items)
        finally:
            shadow.close()
            if game.water:protection.close()
        output=self.finish_effects(frame,key,origin,light,power,game)
        if output is not frame:frame.close();frame=output
        if game.water:self.water_painter.memory_guard()
        if not getattr(getattr(self,'story',None),'intro',False):
            jump_preview=getattr(play_view,'draw_jump_preview',None)
            if jump_preview is not None:jump_preview(frame,game,self.camera,local=True)
            wayfinding=getattr(play_view,'draw_wayfinding',None)
            if wayfinding is not None:wayfinding(frame,game,self.camera,local=True)
        draw_hp_bars(frame,game,self.camera,local=True)
        draw_jump_gauge(frame,game,self.camera,local=True)
        from scene_feedback import paint_score
        paint_score(frame,game,self.camera,self.arrival_score.rows)
        # All pond/stage backgrounds are opaque, and source-over preserves that coverage.
        if gpu:
            screen.paste((0,0,0,0),(FIELD.x,FIELD.y,FIELD.right,FIELD.bottom))
            controller.finish_view(frame,screen,self)
        else:screen.paste(frame,FIELD.topleft)
        frame.close()
        self.overlay(screen,game)

    def finish_effects(self,frame,key,origin,light,power,game):
        output=self.effects(frame,key,origin,light,power)
        self.foreground(output,game)
        return output

    def foreground(self,frame,game):pass

    def bloom_enabled(self):
        return True

    def prepare_water(self,game,light,power,ambient):pass

    def water_leaf_requests(self,game,light,power,ambient):return ()

    def prepare_fungal_fx(self,game,pfx):pass

    def background(self,game):
        frame = Image.new('RGBA', FIELD.size, (*PLAY_CLEAR, 255))
        draw = draw_frame(frame)
        water = self.camera.point(0, self.pond.water_y)[1]
        draw.rectangle((0, max(0, water), FIELD.w, FIELD.h), fill=(46, 89, 97, 255))
        if 0 <= water < FIELD.h:
            draw.line((0, water, FIELD.w, water), fill=(117, 159, 158, 255), width=2)
        if self.distant_leaves:self.distant_leaves.draw(frame,self.camera)
        # World-anchored water marks move with the same camera as actors and leaves.
        for world_x in range(-120, 2100, 120):
            x, y = self.camera.point(world_x, self.pond.water_y + 35 + (world_x // 120 % 3) * 25)
            draw.line((x, y, x + 32, y), fill=(66, 111, 119, 255), width=1)
        return frame

    def platforms(self,frame,game):
        draw_items(self.surface_items(frame,game))

    def paint_leaf(self,frame,tile,origin,game,platform):
        if game.water:
            key=self.world.platform_ids[id(platform)];source=game.water.motion_sources.get(key)
            if source is not None:
                from water_leaf import warp_rgba
                with warp_rgba(tile,origin,source) as bent:
                    frame.alpha_composite(bent,self.camera.point(origin[0],origin[1]-18))
                return
        position=self.camera.point(*origin)
        landing=game.landings.get(platform)
        if landing:
            when,contact,impact=landing
            age=game.time-when
            if 0<age<.65:
                reach=max(contact-platform.x0,platform.x1-contact,1)
                tip=round(min(16,impact*.032)*math.exp(-7*age)*math.sin(24*age))
                if tip:
                    slope=(tip if contact>(platform.x0+platform.x1)/2 else -tip)/reach
                    pad=abs(tip)+2
                    hinge=platform.y-origin[1]+2
                    mesh=[]
                    for top,bottom in ((0,hinge+pad),(hinge+pad,hinge+pad+12),
                                       (hinge+pad+12,tile.height+2*pad)):
                        top=max(0,min(tile.height+2*pad,top))
                        bottom=max(0,min(tile.height+2*pad,bottom))
                        if bottom<=top:continue
                        def source(x,y):
                            bend=max(0.,min(1.,(y-pad-hinge)/12))
                            return y-pad-slope*(x-contact+origin[0])*bend
                        mesh.append(((0,top,tile.width,bottom),
                                     (0,source(0,top),0,source(0,bottom),
                                      tile.width,source(tile.width,bottom),tile.width,source(tile.width,top))))
                    with tile.transform((tile.width,tile.height+2*pad),Image.Transform.MESH,mesh,
                                        Image.Resampling.NEAREST) as bent:
                        frame.alpha_composite(bent,(position[0],position[1]-pad))
                    return
        frame.alpha_composite(tile,position)

    def surface_items(self,frame,game):
        items=[]
        for index,platform in enumerate(self.world.course.platforms):
            items.append(self.item(f'platform/{index:03}',20,
                                   partial(self.paint_leaf,frame,self.leaves[id(platform)],
                                           (platform.x0,platform.y-9),game,platform)))
        return items

    def light(self,game):
        x,y=self.camera.point(game.x,game.y)
        return (x-45,y-87),.82,.34

    def effects(self,frame,key,origin,light,power):return frame

    def overlay(self,screen,game):pass

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.water_painter.close()
        for tile in self.fish_tiles.values():tile.close()
        self.fish_tiles.clear()
        self.fish.close()
        if self.distant_leaves:self.distant_leaves.close()
        for image in self.leaves.values():
            image.close()
        self.leaves.clear()
