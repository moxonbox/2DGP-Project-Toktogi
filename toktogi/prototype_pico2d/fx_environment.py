"""Explicit habitat_env_v1 placement; no implicit biology or gameplay resources."""
from hashlib import sha256
from vfx import Medium,Emitter,canonical


def configure_world(world,profile):
    if not profile.environment:return
    if not world.revision.startswith('habitat'):
        raise ValueError('REJECTED_PROFILE: habitat_env_v1 requires the registered habitat water')
    wind=tuple(getattr(getattr(world,'wind',None),'acceleration',(0.,0.))) if profile.wind else (0.,0.)
    if profile.wind and profile.external_pollen and wind!=(0.,0.):
        # Do not silently linearize curved pollen against the old linear-only solid providers.
        raise ValueError('REJECTED_PROFILE: continuous-trajectory pollen deposit providers missing')
    from stage_world import POND_SPAN, WATER_Y
    water_x0, water_x1 = POND_SPAN
    water_w = water_x1 - water_x0
    water_y = int(WATER_Y)
    water_h = 560 - water_y
    water=(world.revision,'water')
    supports=tuple(sorted(canonical(key) for key in world.platform_ids.values()))
    deposits=tuple(sorted((*supports,canonical(water))))
    # Both masks use the explicit one-pixel world grid. Static solid banks are cut out.
    air=bytes([1])*(water_w*64)
    cached=getattr(world,'fx_water_mask',None)
    if cached is not None and (type(cached) is not bytes or len(cached)!=water_w*water_h):raise ValueError('Static medium input mismatch')
    mask=bytearray(cached) if cached is not None else bytearray([1])*(water_w*water_h)
    for platform in world.course.platforms:
        if platform.y<water_y:continue
        for y in range(max(0,int(platform.y-water_y)),water_h):
            a=max(0,int(platform.x0-water_x0));b=min(water_w,int(platform.x1-water_x0)+1)
            if a<b:mask[y*water_w+a:y*water_w+b]=bytes(b-a)
    media=(Medium('habitat_air',(water_x0,water_y-64),(water_w,64),air),
           Medium('habitat_water',(water_x0,water_y),(water_w,water_h),bytes(mask),water))
    rows=(('shore_mist','mist_v2','habitat_air',(water_x0+50,384,water_x0+110,396),101),
          ('litter_air','organic_air_v2','habitat_air',(water_x0+150,352,water_x0+190,388),102),
          ('pond_speck','organic_water_v2','habitat_water',(water_x0+320,420,water_x0+380,450),103),
          ('pond_disturbance','turbidity_v2','habitat_water',(water_x0,water_y,water_x0+4,water_y+4),104))
    if profile.external_pollen:
        rows+= (('external_pollen','pollen_v2','habitat_air',(water_x0+820,348,water_x0+880,380),105),)
    if profile.wind:
        names={'mist_v2':'mist_wind_v3','organic_air_v2':'organic_air_wind_v3','pollen_v2':'pollen_wind_v3'}
        rows=tuple((key,names.get(preset,preset),medium,rect,seed) for key,preset,medium,rect,seed in rows)
    # external_pollen is deliberately absent until its external-source condition is explicit.
    emitters=tuple(Emitter(key,world.run_epoch,preset,medium,rect,seed=seed,
        deposits=deposits if preset in ('pollen_v2','pollen_wind_v3') else (),enabled=True,
        wind_snapshot=wind if preset.endswith('_wind_v3') else (0.,0.)) for key,preset,medium,rect,seed in rows)
    world.fx_media=media;world.fx_emitters=emitters
    world.fx_placement_stamp=sha256(canonical((profile.revision,rows,
        tuple(m.revision for m in media),deposits,water,wind,'analytic_exp_lambda2_beta002_v3')).encode()).hexdigest()


def finalize_static_medium(game,art):
    """Complete initial registration using the exact placed A03 bank/A06 litter coverage, before tick1."""
    image=getattr(art,'fx_static_medium',None)
    if image is None:raise ValueError('REJECTED_PROFILE: static medium coverage unavailable')
    water=game.water;fx=water.fx
    if water.tick or fx.tick or fx.particles or fx.bundles or fx.queue:raise ValueError('FX media is immutable after startup')
    raw=image.tobytes();old=fx.media['habitat_water']
    game.world.fx_water_mask=bytes(int(bool(a) and not b) for a,b in zip(old.mask,raw))
    configure_world(game.world,game._presentation_profile)
    # Clearing occupied cells cannot enlarge a medium or change its water/layer/deposit registrations.
    for medium in game.world.fx_media:
        previous=fx.media[medium.key]
        if (medium.origin,medium.size,medium.water)!=(previous.origin,previous.size,previous.water):
            raise ValueError('Static medium topology mismatch')
        fx.media[medium.key]=medium
    image.close();art.fx_static_medium=None


def register_force(game):
    fx=game.water.fx
    if fx.register_source('scene_water_force',game.world.run_epoch,'contact')!='OK':
        raise ValueError('REJECTED_CAPACITY: scene water force')


def disturbance(game,point,episode):
    """Called only by an authoritative external-force adapter, never by draw/continuous spawn."""
    water=game.water;fx=water.fx
    if not getattr(game.world,'fx_placement_stamp',None):raise ValueError('No placement profile')
    if not isinstance(episode,str) or not episode:raise ValueError('Missing force episode')
    row=next(w for w in water.waters if w[1]<=point[0]<=w[2] and point[1]>=w[3])
    emitter=next(e for e in fx.emitters.values() if e.key=='pond_disturbance' and not e.draining)
    fx.make_requests('scene_water_force',game.world.run_epoch,[dict(preset_revision='turbidity_v2',
        emitter_key='pond_disturbance',emitter_generation=emitter.generation,cycle_id=episode,
        kind='disturbance',water_id=row[0],physics_layer=0,toi=0.,point=tuple(point),N=(0.,-1.),
        v_relative=(0.,0.),pose_stamp=canonical((game.world.run_epoch,game.time,point)),
        geometry_id='external_force_point_v1',topology_id='point')],water.tick+1)


def bridge_reentries(water):
    """Inside the water candidate: actual C261 reentry is an authored external force.

    Validate the original contact normally in the same transaction. No burst,
    clip marker, initial overlap or renderer can fabricate this force record.
    """
    fx=water.fx;owner=('scene_water_force',water.epoch)
    if owner not in fx.sources or fx.sources[owner]['draining']:return
    emitters=[e for e in fx.emitters.values() if e.key=='pond_disturbance' and not e.draining]
    if not emitters:return
    if len(emitters)!=1:raise ValueError('Ambiguous scene disturbance emitter')
    emitter=emitters[0];medium=fx.media[emitter.medium];records=[];seen={}
    for q in tuple(fx.queue):
        if q.get('source_id')!='C261' or q.get('kind')!='reentry':continue
        source=fx.sources.get((q.get('source_id'),q.get('source_generation')))
        if source is None or source['draining'] or q.get('event_seq',0)<=source['last']:continue
        proof=(q['source_id'],q['source_generation'],q['event_seq'])
        if (source['kind']!='fish' or q.get('run_epoch')!=water.epoch
                or q.get('world_id')!=fx.world or q.get('delivery_epoch')!=fx.delivery_epoch
                or q.get('tick')!=water.tick or fx.proofs.get(proof)!=canonical(q)):
            raise ValueError('Missing committed reentry force proof')
        if proof in seen:
            if seen[proof]!=canonical(q):raise ValueError('Conflicting reentry force proof')
            continue
        seen[proof]=canonical(q)
        if medium.water!=q['water_id'] or not medium.contains(q['point']):
            continue  # A valid fish crossing can be outside the authored turbidity medium.
        records.append(dict(kind='disturbance',toi=q['toi'],water_id=q['water_id'],
            point=tuple(q['point']),N=tuple(q['N']),v_relative=tuple(q['v_relative']),
            cycle_id=canonical(('C261_reentry',*proof,q['cycle_id'])),
            preset_revision='turbidity_v2',physics_layer=q['physics_layer'],
            pose_stamp=q['pose_stamp'],geometry_id=q['geometry_id'],topology_id=q['topology_id'],
            emitter_key=emitter.key,emitter_generation=emitter.generation))
    if records:
        # One ordered source batch, including any explicit authoritative force submitted this tick.
        queued=[q for q in fx.queue if (q.get('source_id'),q.get('source_generation'))==owner]
        for q in queued:
            if (q['tick']!=water.tick or q.get('run_epoch')!=water.epoch or q.get('world_id')!=fx.world
                    or q.get('delivery_epoch')!=fx.delivery_epoch
                    or fx.proofs.get((*owner,q['event_seq']))!=canonical(q)):
                raise ValueError('Scene force proof/tick mismatch')
            if q['event_seq']<=fx.sources[owner]['last']:continue
            fx.proofs.pop((*owner,q['event_seq']),None)
            records.append({k:v for k,v in q.items() if k not in
                ('schema','run_epoch','world_id','source_id','source_generation','event_seq','tick','delivery_epoch')})
        fx.queue=[q for q in fx.queue if (q.get('source_id'),q.get('source_generation'))!=owner]
        fx.make_requests(*owner,records,water.tick)
