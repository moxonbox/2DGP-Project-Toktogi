"""Scene composition and input ownership; native SDL stays behind Backend."""
from pathlib import Path
from time import perf_counter,sleep
from PIL import Image
from course import COURSE
from game import Game
from input_clock import Event,EventClock,CTRL
from materials import Assets
from motion_viewer import Viewer,MODES
from physics import STEP
from play_view import PlayView,SCREEN
from replays import game_replays,world_replays
from timeline import FixedStepTimeline
from stage_menu import StageMenu

ROOT=Path(__file__).resolve().parent
GAME_KEYS={'a':'left','d':'right','w':'down','s':'up','space':'space','e':'e','f':'x','x':'x','q':'q','z':'z'}
GAME_KEYS.update(lctrl='shift',rctrl='shift',lshift='run',rshift='run')
CONTROL_KEYS=('p','escape','r','f1','f2','tab','m','/','slash')

def route_event(event,bindings=GAME_KEYS):
    if event.type=='focus_gained' or event.type in ('key_down','key_up') and event.key in bindings:return 'tick'
    if event.type in ('quit','focus_lost') or event.type=='key_down' and event.key in CONTROL_KEYS and event.key not in ('f1','f2'):return 'close'
    return 'after'

def _write_diagnostic(name,record):
    import json,tempfile
    for folder in (ROOT,Path(tempfile.gettempdir())/'Toktogi'):
        try:
            folder.mkdir(parents=True,exist_ok=True)
            (folder/name).write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
            return
        except (OSError,TypeError,ValueError):continue

class App:
    game_keys=GAME_KEYS
    contextual_e=True
    directional_yaw=True
    def __init__(self,assets_path=ROOT/'toktogi_assets.zip',course=COURSE,*,pose_path=None,native=False,profile='legacy',asset_root=None,source_path=None,renderer='auto',visible=True,stenus_profile='labium',physics_backend='pymunk',freeze_startup_graph=False,vfx_profile=None,sfx_enabled=None):
        if vfx_profile is not None:
            from presentation_fx import Profile
            vfx_profile=Profile.load(vfx_profile)
            if (vfx_profile.effects or vfx_profile.environment or vfx_profile.feet) and profile not in ('habitat','storyboard','pond_test'):
                raise ValueError('REJECTED_PROFILE: presentation FX requires habitat/storyboard/pond_test view')
        self.backend=None;self.assets=None;self.story_audio=None;self.sfx_audio=None;self.frozen_frame=None;self.gpu_frame=None
        self._owns_gc_freeze=False
        if renderer not in ('auto','cpu','gpu','gpu_canvas'):raise ValueError('Unknown material renderer.')
        if renderer=='gpu_canvas' and (not native or profile not in ('habitat','storyboard','pond_test')):raise ValueError('GPU Canvas requires a native habitat/story/pond view')
        try:
            self.screen=Image.new('RGBA',SCREEN)
            if native and renderer!='cpu':
                import ctypes
                from gpu_renderer import _owned_rgba
                self.screen.close()
                self.screen=_owned_rgba(SCREEN,(ctypes.c_ubyte*(SCREEN[0]*SCREEN[1]*4))())
            if native:
                from pico_backend import Backend
                import os
                prefer_canvas=(renderer=='auto' and profile in ('habitat','storyboard','pond_test')
                               and os.environ.get('SDL_VIDEODRIVER')!='dummy' and not os.environ.get('SDL_RENDER_DRIVER'))
                try:self.backend=Backend(*SCREEN,visible=visible,**({'renderer_driver':'direct3d11'} if renderer=='gpu_canvas' or prefer_canvas else {}))
                except Exception:
                    if not prefer_canvas:raise
                    self.backend=Backend(*SCREEN,visible=visible)
                from loading_screen import LoadingScreen
                self.loading=LoadingScreen(self.backend,self.screen,pose_path or ROOT/'toktogi_runtime_poses.zip')
                self.loading.show('톡토기 에셋 검증 중…')
            load_assets=lambda:Assets(assets_path,pose_path) if source_path is None else Assets(assets_path,pose_path,selection_path=source_path)
            self.assets=self.loading.run('톡토기 에셋 검증 중…',load_assets) if native else load_assets()
            canvas_auto=(renderer=='auto' and native and profile in ('habitat','storyboard','pond_test')
                         and self.backend.renderer_name=='direct3d11')
            if renderer=='gpu_canvas' or canvas_auto:
                try:self.gpu_frame=self.open_canvas(self.backend)
                except Exception as error:
                    if renderer=='gpu_canvas':raise
                    self.renderer_fallback=str(error)
                    print('Toktogi Canvas fallback:',error)
                else:self.backend.frame_controller=self.gpu_frame
            if native and renderer!='cpu':self.assets.enable_gpu(required=renderer in ('gpu','gpu_canvas'),**({'shared_context':self.gpu_frame} if self.gpu_frame else {}))
            if self.backend:
                self.loading.show('스테이지 준비 중…')
            from world import World
            habitat = profile in ('habitat','storyboard')
            self._habitat_audio = habitat
            walk_speed = 24.
            pond_settings = {}
            if habitat:
                from stage_world import habitat_world, WALK_SPEED, POND_SPAN, WATER_Y
                world=habitat_world()
                walk_speed = WALK_SPEED
                pond_settings = dict(active_span=POND_SPAN,water_y=WATER_Y)
            elif profile in ('pond_test','predator_test'):
                from pond import test_world
                world=test_world()
                if profile=='predator_test':
                    pond_settings=dict(active_span=(float('inf'),float('inf')))
            else:world=World.seamless() if profile=='seamless' else World(course)
            if habitat:
                from fungal_launch import configure_world
                configure_world(world,Path(asset_root) if asset_root else ROOT.parents[1]/'asset')
            self.game=Game(self.assets,world=world,walk_speed=walk_speed,directional_yaw=self.directional_yaw,physics_backend=physics_backend,vfx_profile=vfx_profile)
            self.game.defer_combat_shapes=profile in ('habitat','storyboard','pond_test')
            self.game.physics.deferred_combat=self.game.defer_combat_shapes
            if profile=='predator_test':self.game.water=None
            if habitat or profile in ('pond_test','predator_test'):
                from pond import Pond
                if habitat:
                    from habitat_fish import HabitatFish
                    from habitat_npcs import HabitatNpcs
                    habitat_root=Path(asset_root) if asset_root else ROOT.parents[1]/'asset'
                    self.game.pond=self.loading.run('물과 생물 준비 중…',lambda:HabitatFish(world,habitat_root,**pond_settings)) if native else HabitatFish(world,habitat_root,**pond_settings)
                    self.game.npcs=self.loading.run('리그와 모션 준비 중…',lambda:HabitatNpcs(world,habitat_root,stenus_profile)) if native else HabitatNpcs(world,habitat_root,stenus_profile)
                    if hasattr(self.assets.renderer,'device'):self.game.npcs.motion.enable_gpu(self.assets.renderer.device)
                else:self.game.pond=Pond(world,**pond_settings)
            if self.game.presentation_fx is not None:
                from presentation_hooks import bind_actors
                bind_actors(self.game)
            course=world.course
            if self.backend:self.loading.show('장면과 조명 준비 중…')
            if habitat:
                from story_stage import StoryView
                from stage_art import StageArt
                art=self.loading.run('배경과 깊이 효과 준비 중…',lambda:StageArt(world,asset_root)) if native else None
                self.play_view=StoryView(self.assets,world,self.game.pond,asset_root=asset_root,prepared_art=art)
            elif profile=='pond_test':
                from pond_view import PondView
                self.play_view=PondView(self.assets,world,self.game.pond,asset_root=asset_root)
            elif profile=='predator_test':
                from predator_view import PredatorView
                self.play_view=PredatorView(self.assets,world,self.game.pond,asset_root=asset_root)
            else:self.play_view=PlayView(self.assets,course,world=world,asset_root=asset_root)
            if self.game._presentation_profile is not None and self.game._presentation_profile.environment:
                from fx_environment import finalize_static_medium
                finalize_static_medium(self.game,self.play_view.art)
            if self.backend:self.loading.show('리그와 모션 준비 중…')
            models={}
            if self.game.npcs:
                models['C211']=self.game.npcs.motion.rig_player.rig
                models.update((code,actor.rig) for code,actor in self.game.npcs.motion.weighted.items())
            if hasattr(self.play_view,'fish'):models['C261']=self.play_view.fish.rig
            if self.backend:self.loading.show('검수 자료 준비 중…')
            self.viewer=Viewer(self.assets,dict(self.game.motion.game_previews()),list(game_replays(self.assets,controls=self.directional_yaw))+(list(world_replays(self.assets)) if profile=='seamless' else []),rig_models=models)
            if native:
                for code in self.viewer.rig_preview.rows:self.viewer.rig_preview.player(code)
            self.story=getattr(self.play_view,'story',None)
            if self.story:self.story.reset(self.game,active=profile=='storyboard')
            self.play_view.step(self.game,0)
            if self.game.npcs:
                # Validate/bind CPU kernels during loading, rather than the first live tick.
                from core_hurt_native import library as core_library
                from combat_native import library as combat_library
                core_library();combat_library()
            if self.game.water and getattr(self.game.pond,'art',None):
                from vfx_native import library as surface_library
                surface_library()
            if self.game.presentation_fx is not None:
                from presentation_hooks import frame_context
                frame_context(self.game,self.play_view)
            self.scene='game';self.buttons=self.viewer.buttons;self.show_info=False
            self.stage_menu=StageMenu(world,story=self.story is not None);self.stage_start=None
            self.stage_menu.prepare(self.screen.width,getattr(self.play_view,'stage_preview',None))
            self.timeline=FixedStepTimeline(STEP)
            self.running=True;self.focused=True
            self.physical_keys={};self.control_keys=set();self.viewer_keys=set()
            self.epoch=0;self.context_cutoff=float('-inf');self.dispatch_time=0.
            self.input_clock=None
            if native:self.viewer.native_text=self.backend.draw_text
            self.viewer.draw(self.screen,self.switch,header=native)
            if native:self.backend.prepare_text()
            self.buttons.clear()
            sfx_dir=(Path(asset_root) if asset_root else ROOT.parents[1]/'asset')/'E'/'SFX'
            if native:
                if self.story is not None:
                    from story_audio import StoryAudio
                    self.story_audio=StoryAudio(self.backend,sfx_dir)
            if (native if sfx_enabled is None else sfx_enabled):
                from sfx_audio import SfxAudio
                self.sfx_audio=SfxAudio(self.backend,sfx_dir)
                self.sfx_audio.reset(self.game)
            self._sync_sfx()
            if self.backend:
                if self.gpu_frame:self.gpu_frame.application=self
                if type(self) is App and self.game.npcs and hasattr(self.assets.renderer,'device'):
                    self._prepare_first_frame()
                # Finish promotion of the large immutable asset graph during loading.
                import gc
                gc.collect()
                if freeze_startup_graph and gc.get_freeze_count()==0:
                    gc.freeze();self._owns_gc_freeze=True
                if self.gpu_frame:self.gpu_frame.application=self;self.gpu_frame.end_scope()
                self.loading.close()
                self.backend.begin_frames()
        except BaseException:
            import traceback,sys
            _write_diagnostic('runtime_failure.json',{'phase':'initialization','error':str(sys.exception()),'traceback':traceback.format_exc()})
            self.close()
            raise

    def _prepare_first_frame(self):
        """Prepare the current t=0 scene while loading, without Present or clock changes."""
        present=self.backend.present;queue=self.backend.text_queue;self.backend.text_queue=[]
        self.backend.present=lambda *args,**kwargs:None
        try:
            self.draw()
            self.backend._end_gpu_frame()
            if self.backend.presentation_box is not None:
                from gpu_renderer import _pixel_source
                self.backend._nearest_layer('world',_pixel_source(self.screen),
                    [(self.backend.presentation_box,self.backend.presentation_destination())])
            self.backend.prepare_text()
        finally:
            self.backend.present=present;self.backend.text_queue=queue
            if self.gpu_frame:
                self.gpu_frame.finish_generation();self.gpu_frame.end_scope()
                self.gpu_frame.pending=None;self.gpu_frame.ready=False
            self.frozen_frame=None

    def _sync_sfx(self):
        active=self.scene=='game' and self.focused and not self.stage_menu.visible
        story=bool(self.story and self.story.active)
        if self.sfx_audio:
            self.sfx_audio.habitat_ambience=self._habitat_audio and not story
        if self.story_audio:
            self.story_audio.sync(story and active and self.game.run=='Playing',zone=self.game.world.level_id)
            self.story.audio_status=self.story_audio.error
        if self.sfx_audio:
            self.sfx_audio.sync(active=active,run=self.game.run,
                                gauge_active=self.game.jump_gauge_at is not None and self.game.support is not None)

    def _ui_sfx(self,variant):
        if self.sfx_audio:
            self.sfx_audio.emit_ui(variant,focused=self.focused)

    def close_context(self):
        self.epoch+=1;self.context_cutoff=self.dispatch_time
        self.physical_keys.clear();self.viewer_keys.clear();self.buttons.clear()
        self.game.close_input(preserve_pose=True)
        self.viewer.searching=False;self.viewer.composition=''
        if self.backend:self.backend.set_text_input(False)
        self._sync_sfx()

    def switch(self,which):
        if which!=self.scene:
            self.game.fungal_launch.cancel()
            self.scene=which;self.stage_menu.hide();self.close_context()

    def toggle_stage_menu(self):
        if self.gpu_frame:
            with self.gpu_frame.suspend():return self._toggle_stage_menu()
        return self._toggle_stage_menu()

    def _toggle_stage_menu(self):
        self.game.fungal_launch.cancel()
        if self.stage_menu.opened:
            self.stage_menu.opened=False
            self.close_context()
            self._ui_sfx('cancel')
        else:
            self.game.cancel_jump_gauge()
            self.play_view.draw(self.screen,self.game)
            self.stage_menu.open(self.screen,getattr(self.play_view,'stage_preview',None),
                                 current='storyboard_test' if self.story and self.story.active else None)
            self.close_context()
            self._ui_sfx('confirm')

    def start_stage(self):
        if self.gpu_frame:
            with self.gpu_frame.suspend():return self._start_stage()
        return self._start_stage()

    def _start_stage(self):
        selected=self.stage_menu.entries[self.stage_menu.selected].level_id
        if self.story:self.story.active=selected=='storyboard_test'
        self.stage_start=self.game.world.spawn_level if selected=='storyboard_test' else selected
        self.restart_game()
        self.play_view.draw(self.screen,self.game)
        self.stage_menu.background.close()
        self.stage_menu.background=self.screen.copy()
        self.stage_menu.opened=False
        self._sync_sfx()
        self._ui_sfx('confirm')

    def restart_game(self,checkpoint=False):
        self.close_context()
        story=bool(self.story and self.story.active)
        self.game.reset(checkpoint and not story,level_id=self.stage_start)
        if self.story:self.story.reset(self.game,active=story)
        if self.sfx_audio:self.sfx_audio.reset(self.game)
        self._sync_sfx()
        self.play_view.step(self.game,0)
        self.restart_notice_until=self.timeline.wall_time+1.2
        self.restart_notice='체크포인트에서 재시작했습니다' if checkpoint and not story else '처음부터 재시작했습니다'

    def event(self,event,*,at=None):
        event.collected_epoch=self.epoch
        event.input_time=self.timeline.wall_time if at is None else at
        if at is None:self._event(event)
        else:self.timeline.push(event,at)

    def update(self,dt):
        self.timeline.advance(dt,self._event,self.step_scene,lambda e:route_event(e,self.game_keys))
        if self.scene=='game' and not self.stage_menu.visible and hasattr(self.play_view,'prefetch_frame'):
            self.play_view.prefetch_frame(self.game)
        self.viewer.light_time+=dt
        self.stage_menu.step(dt)
        self._sync_sfx()

    def step_scene(self,dt,on_input):
        if self.scene=='game' and self.stage_menu.visible:
            on_input()
        elif self.scene=='game':
            if self.story and self.story.intro:
                on_input()
            else:
                was_playing=self.game.run=='Playing'
                self.input_tick_wall=self.timeline.tick_wall+dt
                try:self.game.step(dt,on_input if self.game.run=='Playing' else None)
                finally:del self.input_tick_wall
                if self.sfx_audio:self.sfx_audio.after_step(self.game,was_playing,dt)
            if self.story and self.story.active and self.game.run=='Playing':
                self.story.step(dt)
            self.play_view.step(self.game,dt)
            if self.game.presentation_fx is not None:
                from presentation_hooks import frame_context
                frame_context(self.game,self.play_view)
        else:self.viewer.step(dt)

    def draw(self):
        self.configure_presentation()
        frozen = self.scene=='game' and not self.stage_menu.visible and self.game.run=='Paused'
        frozen_key=(self.epoch,self.game.run,getattr(self.story,'audio_status',None),self.show_info,self.viewer.collisions) if frozen else None
        if frozen and self.frozen_frame==frozen_key:
            # SDL clears its backbuffer each Present. Re-submit the retained GPU viewport too.
            if self.gpu_frame and self.gpu_frame.ready:
                self.gpu_frame.pending=(self.screen,self.play_view)
            if self.backend:self.backend.present(self.screen,unchanged=True)
            return self.screen
        if self.gpu_frame:self.gpu_frame.pending=None;self.gpu_frame.ready=False
        self.frozen_frame=frozen_key
        self.buttons.clear()
        if self.scene=='game':
            if self.stage_menu.visible:
                self.stage_menu.draw(self.screen,self.viewer,self.start_stage,self.toggle_stage_menu)
            else:
                self.play_view.draw(self.screen,self.game)
                from interaction_hint import paint_hint
                paint_hint(self)
                if self.viewer.collisions:
                    from debug_collision import game_overlay
                    from play_view import FIELD
                    with game_overlay(self.game,self.play_view.camera,FIELD.size) as overlay:
                        if self.game.jump_gauge_power is not None:
                            from play_view import jump_gauge_bounds
                            overlay.paste((0,0,0,0),jump_gauge_bounds(self.game,self.play_view.camera,local=True))
                        box=overlay.getbbox()
                        if box:
                            with overlay.crop(box) as tile:
                                if self.gpu_frame and self.gpu_frame.generating:
                                    self.gpu_frame.canvas.source_over(tile.tobytes(),tile.size,box[:2])
                                else:self.screen.alpha_composite(tile,(FIELD.x+box[0],FIELD.y+box[1]))
        else:
            self.screen.paste((18,30,25,255),(0,0,*SCREEN))
            self.viewer.draw(self.screen,self.switch)
        if self.backend:
            self.backend.set_text_input(self.scene=='viewer' and self.viewer.searching,(34,89,306,38))
            self.backend.present(self.screen)
        if self.scene=='game':self.game.collision_probes.clear()
        return self.screen

    def configure_presentation(self):
        self.play_view.show_info=self.show_info
        if self.backend:
            from play_view import FIELD
            self.backend.set_presentation(tuple(FIELD) if self.scene=='game' and not self.stage_menu.visible else None,info=self.show_info)
            camera=self.play_view.camera
            visible=self.backend.visible_field() if self.backend.presentation_box is not None else (0.,0.,960.,560.)
            if camera.visible!=visible:
                camera.visible=visible;camera.ensure_visible(self.game);self.frozen_frame=None
            protected=[]
            if self.game.jump_gauge_power is not None:
                from play_view import jump_gauge_bounds
                protected.append(jump_gauge_bounds(self.game,self.play_view.camera))
            if self.game.run in ('Paused','Failed','Cleared'):
                from play_view import dialog_bounds
                protected.append(dialog_bounds(camera))
            self.backend.protected_boxes=protected

    def capture_frame(self):
        """Owned logical RGBA snapshot; only this explicit boundary reads a GPU viewport."""
        if self.gpu_frame and self.gpu_frame.ready:
            from play_view import FIELD
            with self.gpu_frame.capture_reservation(self.screen.size):
                image=self.screen.copy()
                try:
                    with self.gpu_frame.capture_viewport() as viewport:image.paste(viewport,FIELD.topleft)
                    return image
                except BaseException:image.close();raise
        return self.screen.copy()

    def _event(self,e):
        if e.key=='slash':e.key='/'
        self.dispatch_time=getattr(e,'input_time',self.timeline.wall_time)
        if e.type=='key_up' and e.key in CONTROL_KEYS:
            self.control_keys.discard(e.key);self.viewer_keys.discard(e.key)
            return
        contextual=e.type in ('key_down','key_up','text_input','text_editing','mouse_down','mouse_up','wheel')
        if contextual and e.timestamp is not None and e.timestamp<=self.context_cutoff:
            if e.type=='key_up':self.control_keys.discard(e.key)
            return
        if contextual and (e.epoch is not None and e.epoch!=self.epoch or getattr(e,'collected_epoch',self.epoch)<self.epoch and self.dispatch_time<=self.context_cutoff):return
        if e.type=='key_up':self.viewer_keys.discard(e.key)
        if e.type=='quit':self.running=False
        elif e.type=='render_reset':raise RuntimeError('SDL renderer reset; restart the application.')
        elif e.type=='window_changed':
            if self.backend:self.backend.refresh_coordinates()
        elif e.type=='focus_lost':
            self.focused=False;self.control_keys.clear()
            if self.scene=='game' and self.game.run=='Playing':self.game.pause()
            self.close_context()
        elif e.type=='focus_gained':self.focused=True
        elif not self.focused:return
        elif e.type in ('mouse_motion','mouse_down','mouse_up'):
            self.configure_presentation()
            if self.backend and hasattr(e,'raw_pos'):e.pos=self.backend.logical_point(e.raw_pos)
            self.viewer.pointer=e.pos
            if e.type=='mouse_down' and e.button==1:
                for rect,callback in reversed(self.buttons):
                    if rect.collidepoint(e.pos):callback();break
        elif e.type=='wheel' and self.scene=='viewer':
            before=self.viewer.selected;self.viewer.select(self.viewer.selected-e.y)
            if self.viewer.selected!=before:self._ui_sfx('move')
        elif e.type=='text_input' and self.scene=='viewer' and self.viewer.searching:
            self.viewer.search=(self.viewer.search+e.text)[:100];self.viewer.composition='';self.viewer.filter()
        elif e.type=='text_editing' and self.scene=='viewer' and self.viewer.searching:self.viewer.composition=e.text
        elif e.type in ('key_down','key_up'):
            key,down=e.key,e.type=='key_down'
            physical=e.scancode if e.scancode else key
            if key in CONTROL_KEYS:
                if not down:self.control_keys.discard(key);return
                if key in self.control_keys or e.repeat:return
                self.control_keys.add(key)
            if down and key=='f1':
                self.show_info=not self.show_info;self.frozen_frame=None
            elif down and key=='f2':
                self.viewer.collisions=not self.viewer.collisions;self.frozen_frame=None
            elif down and key in ('/','tab') and not (key=='/' and self.scene=='viewer' and self.viewer.searching):
                self.switch('viewer' if self.scene=='game' else 'game')
            elif down and key=='m' and self.scene=='game':
                self.toggle_stage_menu()
            elif self.scene=='game' and self.stage_menu.visible:
                if not down or e.repeat or key in self.viewer_keys:return
                self.viewer_keys.add(key)
                if key=='escape':
                    if self.stage_menu.opened:self.toggle_stage_menu()
                elif self.stage_menu.opened:
                    if key in ('a','left','d','right'):
                        before=self.stage_menu.selected;self.stage_menu.move(1 if key in ('d','right') else -1)
                        if self.stage_menu.selected!=before:self._ui_sfx('move')
                    elif key in ('e','return'):self.start_stage()
            elif self.scene=='viewer' and self.viewer.searching:
                if down and key in ('escape','return'):
                    self.viewer.searching=False;self.viewer.composition=''
                    if self.backend:self.backend.set_text_input(False)
                    self._ui_sfx('cancel' if key=='escape' else 'confirm')
                elif down and key=='backspace':self.viewer.search=self.viewer.search[:-1];self.viewer.filter()
            elif down and key=='escape':
                if self.scene=='viewer':self.switch('game');self._ui_sfx('cancel')
                else:
                    before=self.game.run;self.game.pause();self.close_context()
                    if self.game.run!=before:self._ui_sfx('pause' if self.game.run=='Paused' else 'resume')
            elif self.scene=='game':
                if down and key=='r':self.restart_game(self.game.checkpoint)
                elif down and key=='p':
                    before=self.game.run;self.game.pause();self.close_context()
                    if self.game.run!=before:self._ui_sfx('pause' if self.game.run=='Paused' else 'resume')
                elif down and key=='f3' and not e.repeat and hasattr(self.play_view,'focus_next'):
                    self.play_view.focus_next()
                    self.frozen_frame=None
                elif self.story and self.story.intro:return
                elif self.game.run=='Playing' and (key in self.game_keys or not down and physical in self.physical_keys):
                    if down:
                        if e.repeat or physical in self.physical_keys:return
                        if self.story and self.story.active and key in ('e','f'):
                            boosted=(key=='f' or self.command('e')=='g') and self.story.interact(self.game)
                            if boosted and self.sfx_audio:
                                slot=max(range(len(self.story.pulses)),key=self.story.pulses.__getitem__)
                                self.sfx_audio.emit_glow_activate(self.game,slot)
                            if boosted and key=='e':
                                self.physical_keys[physical]='story_glow'
                                return
                        binding=self.command(key)
                        already=binding in self.physical_keys.values()
                        self.physical_keys[physical]=binding
                        if not already:self.game.edge(binding,True,at=self.dispatch_time,tick_at=getattr(self,'input_tick_wall',self.timeline.tick_wall))
                        elif binding=='x':
                            self.game.start_work('x')
                    elif physical in self.physical_keys:
                        binding=self.physical_keys.pop(physical)
                        if binding not in self.physical_keys.values():self.game.edge(binding,False,at=self.dispatch_time,tick_at=getattr(self,'input_tick_wall',self.timeline.tick_wall))
            elif self.scene=='viewer':
                repeatable=key in ('up','down','left','right','backspace')
                if not down:self.viewer_keys.discard(key);return
                if not repeatable and (key in self.viewer_keys or e.repeat):return
                self.viewer_keys.add(key);v=self.viewer
                if key=='m':v.mode=(v.mode+1)%len(MODES);self._ui_sfx('confirm')
                elif key=='l':v.light_mode=(v.light_mode+1)%3;self._ui_sfx('confirm')
                elif key=='f3':v.markers=not v.markers
                elif key=='f' and e.mod&CTRL:v.focus_search()
                elif key in ('up','down'):
                    before=v.selected;v.select(v.selected+(1 if key=='down' else -1))
                    if not e.repeat and v.selected!=before:self._ui_sfx('move')
                elif key in ('left','right'):
                    v.move_frame(1 if key=='right' else -1)
                    if not e.repeat:self._ui_sfx('move')
                elif key=='space':v.toggle();self._ui_sfx('confirm')
                elif key=='v':v.next_view();self._ui_sfx('confirm')

    def run(self):
        if self.backend is None:raise RuntimeError('Native run requires App(native=True).')
        previous=perf_counter()
        self.input_clock=EventClock(origin=int(self.backend.sdl.SDL_GetTicks()),position_transform=self.backend.logical_point)
        try:
            while self.running:
                begin=perf_counter()
                for event in self.input_clock.events():self.event(event,at=event.timestamp)
                collected=perf_counter();dt=collected-previous;previous=collected
                self.update(dt);self.draw()
                sleep(max(0,1/60-(perf_counter()-begin)))
        except Exception as error:
            import json,traceback
            diagnostic={'error':str(error),'type':type(error).__name__,'traceback':traceback.format_exc(),
                        'actors':[{'code':a.code,'action':a.action,'age':a.age,'position':[a.x,a.y],
                                   'turn':[a.turn.origin,a.turn.progress]}
                                  for a in self.game.npcs.actors.values()] if self.game.npcs else []}
            painter=getattr(self.play_view,'water_painter',None)
            diagnostic['memory']=getattr(painter,'memory_failure',None)
            _write_diagnostic('runtime_failure.json',diagnostic)
            from water_physics import WaterFatal
            if isinstance(error,WaterFatal):
                import json
                water=self.game.water
                record={'error':str(error),'game_pose':(self.game.time,self.game.x,self.game.y,self.game.visual()),
                        'last_committed_tick':water.tick,'external_pose':water.external,
                        'volumes':(water.initial,water.created,water.absorbed,water.removed),
                        'events':water.events,'drops':[(d.id,d.p,d.v,d.volume,d.state) for d in water.drops.values()]}
                _write_diagnostic('e01_failure.json',record)
                try:self.screen.save(ROOT/'e01_last_frame.png')
                except OSError:pass
            raise
        finally:self.close()

    def close(self):
        try:self._close_resources()
        finally:
            if getattr(self,'_owns_gc_freeze',False):
                import gc
                self._owns_gc_freeze=False;gc.unfreeze()

    @staticmethod
    def open_canvas(backend):
        from single_device import SingleDeviceProof
        from canvas_driver import CanvasDriver
        from gpu_canvas import GpuCanvas
        from play_view import FIELD
        proof=SingleDeviceProof(backend);driver=None
        try:
            driver=CanvasDriver(proof,None)
            driver.canvas=GpuCanvas(proof,FIELD.size)
            return driver
        except BaseException:
            if driver:driver.close()
            if not proof.engine_closed:proof.close_engine()
            if not proof.closed:proof.close()
            raise

    def command(self,key):
        if key!='e' or not self.contextual_e:return self.game_keys[key]
        return self.game.interaction_command()

    def _close_resources(self):
        import sys
        errors=[]
        def close(owner):
            if owner is not None:
                try:owner.close()
                except BaseException as error:errors.append(error)
        game=getattr(self,'game',None)
        for owner in (getattr(self,'loading',None),getattr(game,'presentation_fx',None),getattr(game,'water',None),getattr(game,'physics',None),getattr(game,'npcs',None),getattr(self,'sfx_audio',None),getattr(self,'story_audio',None),getattr(self,'stage_menu',None)):
            close(owner)
        viewer=getattr(self,'viewer',None)
        if viewer:
            close(viewer.rig_preview)
            viewer.text_surface.cache_clear();viewer.fit_text.cache_clear()
        view=getattr(self,'play_view',None)
        close(getattr(view,'environment',None));close(view);close(getattr(self,'assets',None))
        close(getattr(self,'gpu_frame',None));close(getattr(self,'backend',None))
        self.cleanup_errors=[repr(error) for error in errors]
        if errors and sys.exc_info()[0] is None:raise errors[0]
