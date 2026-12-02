"""Authoritative Game hooks. The original gameplay predicates and random streams stay untouched."""
from dataclasses import replace
from math import hypot, pi
import json
from presentation_fx import PresentationFX,Profile,canonical,DT,FxContractError


def configure(game,profile):
    profile=Profile.load(profile)
    previous=getattr(game,'presentation_fx',None)
    if previous:previous.close()
    game._presentation_profile=profile
    game.presentation_fx=(PresentationFX(profile,game.world.run_epoch,game.world.revision)
                          if profile.effects or profile.environment or profile.feet else None)
    game._fx_damage_cause=None
    if game.presentation_fx:
        game.presentation_fx._last_progress=progress(game)
        game.presentation_fx.contact_bridge=None
        if profile.environment and game.water is not None:
            from fx_environment import register_force
            register_force(game)
        if game.npcs is not None:bind_actors(game)


def bind_actors(game):
    fx=game.presentation_fx
    if fx is None:return
    for actor in getattr(getattr(game,'npcs',None),'actors',{}).values():
        if fx.register(actor.code,actor.pose_generation)!='OK':raise ValueError('REJECTED_CAPACITY: actors')
    if game.pond is not None:
        generation=getattr(game.pond,'pose_generation',game.world.run_epoch)
        if fx.register('C261',generation)!='OK':raise ValueError('REJECTED_CAPACITY: fish')
    if fx.profile.feet:
        if game.npcs is None or game.water is None:raise ValueError('REJECTED_PROFILE: foot actors/water missing')
        from surface_fx_bridge import FootBridge
        fx.contact_bridge=FootBridge(game,fx.profile.feet)


def _actor_depth(key):return 30. if key=='C261' else 0. if key=='C011' else 16.


def semantic(game,kind,*,point=None,target='',source='C011',generation=None,depth=None,data=None,toi=DT,action=None):
    fx=getattr(game,'presentation_fx',None)
    if fx is None:return
    if not isinstance(source,str):source=canonical(source)
    if not isinstance(target,str):target=canonical(target)
    info=dict(data or {})
    actors=getattr(getattr(game,'npcs',None),'actors',{})
    def pose(key):
        actor=game.pond if key=='C261' else actors.get(key)
        if actor is not None:
            return getattr(actor,'pose_generation',game.world.run_epoch),(key,getattr(actor,'action',''),
                getattr(actor,'age',0.),getattr(actor,'direction',0),getattr(actor,'x',0.),getattr(actor,'y',0.))
        return game.world.run_epoch,(game.world.run_epoch,fx.game_tick,key,*game.visual())
    source_generation,source_pose=pose(source);target_generation,target_pose=pose(target)
    info.setdefault('pose_stamp',source_pose)
    if target:info.setdefault('target_pose_stamp',target_pose);info.setdefault('target_generation',target_generation)
    info.setdefault('direction',(-1. if game.view=='left' else 1.,0.))
    fx.post(kind,source=source,generation=generation,point=point or (game.x,game.y),target=target,
            depth=(_actor_depth(target or source)-.1 if depth is None else depth),
            data=info,action=fx._action_serial if action is None else action,toi=toi)


def launch(game,surface,bonus):
    fx=game.presentation_fx
    semantic(game,'launch',depth=19.,data={'support':game.world.platform_ids[id(surface)],
        'simulation_point':(game.x,game.y),'launch_seq':game.launch_count,'bonus':bool(bonus)})
    if game.growth_level!=game.launch_level:
        semantic(game,'level_up',target='C011',point=(game.x,game.y-35),data={
            'launch_seq':game.launch_count,'old':game.launch_level,'new':game.growth_level,
            'simulation_point':(game.x,game.y-35)})


def landing(game,surface,impact):
    game.presentation_fx._landing_seq+=1
    semantic(game,'landing',depth=19.,data={'support':game.world.platform_ids[id(surface)],
        'simulation_point':(game.x,game.y),'landing_seq':game.presentation_fx._landing_seq,'impact':float(impact)})
    if float(impact)>370.:
        import combat_juice
        offset=game.water.player_offset if getattr(game,'water',None) is not None else 0.
        combat_juice.on_landing(game,(game.x,game.y+offset),float(impact))


def hit(game,target,fish_x,npc_x):
    cause=getattr(game,'_fx_damage_cause',None);game._fx_damage_cause=None
    if cause is not None:
        source,generation,point=cause
    elif target is not None:
        source,generation,point=target.key,game.world.run_epoch,target.point
    elif fish_x is not None:
        source,generation,point='C261',getattr(game.pond,'pose_generation',game.world.run_epoch),(fish_x,game.y-20)
    else:
        source,generation,point='World',game.world.run_epoch,(npc_x if npc_x is not None else game.x,game.y-20)
    semantic(game,'hurt',source=source,generation=generation,target='C011',point=point,
        depth=-.1,data={'cause':source})
    import combat_juice
    combat_juice.on_player_hurt(game,source=source if isinstance(source,str) else '',point=point,
        hurt_until=float(getattr(game,'time',0.))+0.36)


def attack_hit(game,target,point,*,broken=False,toi=DT):
    semantic(game,'attack_hit',point=point,target=target,toi=toi,
        depth=9.9 if broken else _actor_depth(target)-.1,
        data={'broken':bool(broken),'material':'shell' if broken else 'body'})
    import combat_juice
    combat_juice.on_attack_hit(game,target=target,point=point,broken=bool(broken))


def work_commit(game,kind,target,*,loop=0):
    point=target.touch
    data={'loop':loop,'material':'food' if kind=='consume' else 'visual','pulse_anchor':target.key}
    if kind=='consume':
        pose=game.visual();xy=game.assets.sample(pose)[0]['mouth_marker']['xy'];pivot=game.assets.pivot
        point=(game.x+xy[0]-pivot[0],game.y+xy[1]-pivot[1])
        data.update(simulation_point=point,mouth_pose=pose)
    semantic(game,kind,point=point,target=target.key,depth=9.9,data=data)


def surface_anchor(game,key,x,simulation):
    """Use the selected provider's public reference factory/query; never copy u across providers."""
    water=game.water
    if water is None:return tuple(simulation),(0.,-1.),(1.,0.),'surface'
    key=tuple(key) if isinstance(key,list) else key
    source=water.sources.get(key)
    if source is None:raise FxContractError('FX selected support snapshot is missing')
    if hasattr(source,'ref'):
        contact=source.sample(source.ref(x),1.)
    else:
        from water_geometry import Shape
        shape=Shape(4*pi*1e-12/3)
        contact=source.project(shape,(x,simulation[1]+water.player_offset),t=1.,max_distance=32.)
        if contact is None or abs(contact.point[0]-x)>1.:
            raise FxContractError('FX support display anchor cannot be projected within 1px')
    return contact.point,contact.normal,contact.tangent,contact.material


def _surface_events(game):
    fx=game.presentation_fx
    for record in fx._local_queue:
        if record['event_kind'] in ('level_up','consume') and game.water is not None:
            point=record['data']['simulation_point'];offset=game.water.player_offset
            record['point']=(point[0],point[1]+offset);record['data']['display_offset']=offset
        if record['event_kind'] not in ('launch','landing'):continue
        data=record['data']
        point,normal,tangent,material=surface_anchor(game,data['support'],data['simulation_point'][0],data['simulation_point'])
        record['point']=point;record['normal']=normal;record['material']=material
        data.update(tangent=tangent,material=material)


def progress(game):
    world=game.world
    return canonical((world.checkpoint_id,sorted(world.checkpoint_stages),
        sorted(e.key for e in world.entities if e.kind=='beacon' and world.states[e.key])))


def _observe_progress(game,was_playing):
    fx=game.presentation_fx;current=progress(game)
    if fx._last_progress!=current and game.world.checkpoint_id:
        checkpoint=next(c for c in game.world.checkpoints if c.checkpoint_id==game.world.checkpoint_id)
        anchor=checkpoint.required_beacons[-1] if checkpoint.required_beacons else checkpoint.checkpoint_id
        point=game.world.entity(anchor).point if checkpoint.required_beacons else checkpoint.point
        semantic(game,'checkpoint',source='World',point=point,target=checkpoint.checkpoint_id,depth=9.8,
                 data={'pulse_anchor':anchor,'checkpoint':checkpoint.checkpoint_id})
    fx._last_progress=current
    if was_playing and game.run=='Cleared':
        platform=next(p for p in game.course.platforms if p.kind=='goal')
        point=(game.course.goal_span[1]-30,platform.y-22)
        semantic(game,'clear',source='World',point=point,target='goal:'+game.world.stage_id,depth=9.8,
                 data={'pulse_anchor':'goal:'+game.world.stage_id})


def _observe_attack(game):
    fx=game.presentation_fx;work=game.work
    current=(work if work and work['key']=='x' and work['stage']=='attack_demo' and not work.get('entry') else None)
    token=canonical((current['started_at'],current['stage'])) if current is not None else None
    if current is not None:
        u=max(0.,min(1.,(current['age']-.078)/.084));direction=-1 if game.view=='left' else 1
        point=(game.x+direction*(29.55-.55*u),game.y-11.66-7.92*min(1.,u*2))
        simulation_point=point;offset=game.water.player_offset if game.water else 0.
        point=(point[0],point[1]+offset)
    if token!=fx._attack:
        if fx._attack is not None:semantic(game,'attack_end',data={
            'cause':'completed','ended_at':game.time,'active_interval':(.078,.162)})
        if current is not None:
            fx._action_serial+=1
            semantic(game,'attack_begin',point=point,data={'age':float(current['age']),
                'simulation_point':simulation_point,'display_offset':offset,'cause':'accepted',
                'active_interval':(.078,.162),'started_at':game.time-current['age']})
        fx._attack=token
    if current is not None:
        fx.move_state('V01','C011',point,data={'active':.078<=current['age']<.162,'direction':(direction,0.),
                      'simulation_point':simulation_point,'display_offset':offset,
                      'source_pose_stamp':(game.world.run_epoch,fx.game_tick,'C011',*game.visual())})


def _observe_windups(game):
    fx=game.presentation_fx
    if 'V04' not in fx.profile.effects:return
    from habitat_npcs import STRIKE
    alive=set()
    state_actors={a for _,a in fx.states}|set(fx._windups)
    pending_states=len(fx.states)+sum(1 for c in fx._windups if ('V04',c) not in fx.states)
    for actor in (getattr(getattr(game,'npcs',None),'actors',{}).values() if getattr(game,'run','Playing')=='Playing' else ()):
        if getattr(actor,'hp',1)<=0 or getattr(actor,'dying',False) or getattr(actor,'dead',False):continue
        if actor.action not in STRIKE:continue
        when,point=game.npcs.motion.contact(actor)
        if actor.age>=when or game.time<actor.hurt_until:continue
        token=canonical((actor.pose_generation,actor.action,round((game.time-actor.age)/DT),when))
        action_instance=max(0,round((game.time-actor.age)/DT))+1
        if fx._windups.get(actor.code)!=token:
            if actor.code not in fx._windups:
                unregistered=((actor.code,actor.pose_generation) not in fx.sources
                              and (len(fx.sources)>=32 or (actor.code not in fx.generations and len(fx.generations)>=32)))
                if (unregistered or pending_states>=16
                        or (actor.code not in state_actors and len(state_actors)>=8)
                        or len(fx.queue)+len(fx._local_queue)>=60):
                    continue
                pending_states+=1
                state_actors.add(actor.code)
            elif len(fx.queue)+len(fx._local_queue)>=60:
                alive.add(actor.code)
                continue
            if actor.code in fx._windups:
                old=json.loads(fx._windups[actor.code])
                semantic(game,'npc_windup_end',source=actor.code,generation=old[0],action=max(0,old[2])+1,
                    data={'cause':'replaced','ended_at':game.time,'active_interval':(0.,old[3])})
            semantic(game,'npc_windup_begin',source=actor.code,generation=actor.pose_generation,
                point=point,depth=15.9,action=action_instance,data={'remaining':when-actor.age,
                    'cause':'windup','active_interval':(0.,when),'started_at':max(0.,game.time-actor.age)})
            fx._windups[actor.code]=token
        alive.add(actor.code)
        fx.move_state('V04',actor.code,point,data={'direction':(actor.direction,0.),
            'source_pose_stamp':(actor.code,actor.action,actor.age,actor.direction,actor.x,actor.y)})
    for code in tuple(fx._windups):
        if code not in alive:
            if len(fx.queue)+len(fx._local_queue)>=64:continue
            old=json.loads(fx._windups[code])
            semantic(game,'npc_windup_end',source=code,generation=old[0],action=max(0,old[2])+1,
                data={'cause':'ended_or_cancelled','ended_at':game.time,'active_interval':(0.,old[3])})
            fx._windups.pop(code)


def before_water(game):
    fx=getattr(game,'presentation_fx',None)
    if fx is not None and fx.contact_bridge is not None:fx.contact_bridge.current(game)


def _sync_actors(game):
    fx=game.presentation_fx
    actors=dict(getattr(getattr(game,'npcs',None),'actors',{}))
    if game.pond is not None:actors['C261']=game.pond
    for (code,generation),source in tuple(fx.sources.items()):
        if len(code)==4 and code[0]=='C' and code[1:].isdigit() and code!='C011' and (
                code not in actors or generation!=getattr(actors[code],'pose_generation',game.world.run_epoch)):
            if not source['closed']:fx.delete(code,generation)
    for code,actor in actors.items():
        if fx.register(code,getattr(actor,'pose_generation',game.world.run_epoch))!='OK':
            raise FxContractError('actor source capacity/generation')


def step(game,dt,on_input,original):
    if abs(dt-DT)>1e-10:raise ValueError('Presentation FX requires 120Hz fixed ticks')
    owner=game.presentation_fx;candidate=owner.candidate()
    was_playing=game.run=='Playing'
    frozen=game.run not in ('Playing','Cleared')
    candidate.begin(playing=was_playing,frozen=frozen)
    game.presentation_fx=candidate
    try:
        if candidate.profile.feet and candidate.contact_bridge is None:bind_actors(game)
        if candidate.contact_bridge is not None and was_playing:candidate.contact_bridge.previous(game)
        original(dt,on_input)
        if game.presentation_fx is not candidate or game.world.run_epoch!=candidate.epoch:
            return
        if not frozen:
            _sync_actors(game)
            _surface_events(game)
            _observe_attack(game);_observe_windups(game)
            _observe_progress(game,was_playing)
            if game.run=='Playing':candidate.periodic()
        external=(game.world.run_epoch,game.time,game.x,game.y,game.visual())
        # The outer hook already owns rollback; standalone finish keeps its own transaction.
        if (type(candidate) is PresentationFX and
                all(getattr(getattr(candidate,name),'__func__',None) is method for name,method in _FINISH_DEFAULTS)):
            candidate._playing=game.run=='Playing'
            candidate._finish(advance=not frozen,external=external)
        else:candidate.finish(advance=not frozen,playing=game.run=='Playing',external=external)
        if not frozen and game.run=='Playing' and game.launched and (
                game.launch_power>=.75 or abs(game.vx)>=100):
            offset=game.water.player_offset if game.water else 0.
            candidate.capture(game.visual(),(game.x,game.y+offset))
    except BaseException:
        candidate.abort();game.presentation_fx=owner
        raise
    owner.__dict__.update(candidate.__dict__)
    game.presentation_fx=owner


def frame_context(game,view):
    fx=getattr(game,'presentation_fx',None)
    if fx is None:return
    if fx.render_cache is None:
        from presentation_render import PresentationRenderer
        fx.render_cache=PresentationRenderer(game,view)
    if hasattr(view,'water_painter'):
        view.water_painter.memory_presentation=fx.render_cache.reserved_bytes
        view.water_painter.memory_guard()
    fx.render_cache.expire()
    if not fx.histories:return
    light,power,ambient=view.light(game)
    origin=view.camera.point(game.x,game.y+(game.water.player_offset if game.water else 0.))
    origin=(origin[0]-game.assets.pivot[0],origin[1]-game.assets.pivot[1])
    def history_origin(history):
        px,py=view.camera.point(*history.point)
        return px-game.assets.pivot[0],py-game.assets.pivot[1]
    fx.bind_history_context({'light':light,'power':power,'ambient':ambient,'origin':origin},origin_for=history_origin)
    fx.render_cache.capture()

_FINISH_DEFAULTS=tuple((name,getattr(PresentationFX,name)) for name in ('candidate','finish','_finish','_consume','_expire','receive'))
