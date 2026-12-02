"""Shared, game-clock combat effects and physics for habitat predators."""
from math import hypot
from combat_shapes import NPC_REACH, record_probe
from physics import CAP_HEIGHT, CAP_RADIUS
from stage_world import POND_SPAN, WATER_Y


def effects(game):
    if not hasattr(game, 'combat_effects'):
        game.combat_effects = {'latches': [], 'wakes': [], 'projectiles': []}
    return game.combat_effects


def start(actor, action):
    """Keep semantic intent separate from the existing render/collision clip."""
    if getattr(actor, 'behavior', None) != action:
        from npc_motion import combat_clip
        actor.behavior = action
        actor.action = combat_clip(actor.code, action)
        actor.age = 0.
        actor.committed = False
        actor.landing_clip = False
        actor.events += 1


def move(actor, game, dt, speed):
    """Signed horizontal velocity; physics owns solids and landing contacts."""
    p = actor.platform
    if actor.in_water:
        actor.x = max(POND_SPAN[0], min(POND_SPAN[1], actor.x + speed * dt))
        actor.y = WATER_Y
        return
    grounded = p if not actor.vy and abs(actor.y-actor.surface_y()) < .5 else None
    result = game.physics._move_npc(actor.code, position=(actor.x, actor.y),
                                   velocity=(speed, actor.vy), grounded=grounded, dt=dt)
    actor.x, actor.y, actor.vy = result.x, result.y, result.vy
    if result.contact:
        actor.platform = result.contact
        actor.vy = 0.
    if actor.code in {'C221','C222','C231','C241','C251','C281'} and actor.y >= WATER_Y and POND_SPAN[0] <= actor.x <= POND_SPAN[1]:
        actor.in_water = True
        actor.y, actor.vy = WATER_Y, 0.
        actor.water_target = actor.platform, sum(actor.world.surface_bounds(actor.platform))/2
    if actor.y > actor.world.course.fail_bounds[2]:
        actor.platform = actor.home_platform
        actor.x, actor.y, actor.vy = actor.home, actor.home_platform.y, 0.
        actor.in_water = False


def touches(game, point, radius=NPC_REACH):
    y = max(game.y-CAP_HEIGHT+CAP_RADIUS, min(game.y-CAP_RADIUS, point[1]))
    return hypot(game.x-point[0], y-point[1]) <= CAP_RADIUS+radius


def attack(actor, game, point, radius=NPC_REACH):
    contact = touches(game, point, radius)
    rows = [{'part_id':'Body','role':'Hurt','kind':'capsule',
             'a':(game.x,game.y-CAP_HEIGHT+CAP_RADIUS),
             'b':(game.x,game.y-CAP_RADIUS),'radius':CAP_RADIUS}]
    record_probe(game, point, point, radius, target='C011', hit=contact, rows=rows)
    if contact and game.time >= game.hit_until:
        actor.hits += 1
        game._fx_damage_cause = (actor.code, actor.pose_generation, tuple(point))
        game.hit(npc_x=actor.x, source_code=actor.code)
        return True
    return False


def latch(actor, game, duration, kind):
    rows = effects(game)['latches']
    rows[:] = [row for row in rows if row['source'] is not actor]
    rows.append({'source':actor, 'until':game.time+duration, 'kind':kind})
    actor.captured = duration


def release(game, burst=False):
    rows = effects(game)['latches']
    had = bool(rows)
    for row in rows:
        actor = row['source']
        actor.captured = 0.
        actor.cooldown = max(actor.cooldown, .65)
        actor.snare_broken_until = game.time+.8
    rows.clear()
    if had and burst:
        game.vx += 45 if game.view == 'right' else -45
    return had


def clear_source(game, actor):
    state = effects(game)
    state['latches'][:] = [row for row in state['latches'] if row['source'] is not actor]
    state['projectiles'][:] = [row for row in state['projectiles'] if row['source'] is not actor]
    actor.captured = 0.


def update_effects(game, dt):
    state = effects(game)
    state['latches'][:] = [row for row in state['latches'] if row['until'] > game.time
                           and game.time >= row['source'].hurt_until]
    state['wakes'][:] = [row for row in state['wakes'] if row['until'] > game.time]
    for shot in tuple(state['projectiles']):
        if game.time >= shot['until']:
            state['projectiles'].remove(shot)
            continue
        previous = shot['x'], shot['y']
        shot['x'] += shot['vx']*dt
        shot['y'] += shot.get('vy',0.)*dt
        from physics import segment_box
        if segment_box(previous, (shot['x'], shot['y']),
                       (game.x-CAP_RADIUS-4, game.y-CAP_HEIGHT-4,
                        game.x+CAP_RADIUS+4, game.y+4)):
            latch(shot['source'],game,.9,'silk')
            state['projectiles'].remove(shot)


def constrain(game, dt):
    state = effects(game)
    if state['latches']:
        game.vx *= max(0.,1.-dt*12.)
        for row in state['latches']:
            if row['kind'] in ('tongue','grasp','bola','labium'):
                game.vx += max(-65.,min(65.,(row['source'].x-game.x)*3.))*dt*8.
        if getattr(game,'space_started',None):
            started, stamp = game.space_started
            delay = dt*.6
            game.space_started = (started+delay, stamp+delay if stamp is not None else None)
    if any(abs(game.x-row['x'])<row.get('radius',45.) and abs(game.y-row['y'])<22 for row in state['wakes']):
        game.vx *= max(0.,1.-dt*1.8)
        game.recovery = max(getattr(game,'recovery',0.),.12)


def shockwave(actor, game, strength=85.):
    for p in actor.world.course.platforms:
        if abs(sum(actor.world.surface_bounds(p))/2-actor.x) <= 135:
            game.physics.landing_impulse(p,(actor.x,actor.y),strength,actor=actor.code)
    if hypot(game.x-actor.x,game.y-actor.y)<65 and game.support is not None:
        game.vy = -75.
        game.lose_support()


def apply_counter(actor, game):
    """One policy for swept strikes and direct counter queries."""
    if getattr(actor, 'hp', 100) <= 0 or game.time < actor.hurt_until:
        return False
    if actor.code in {'C211','C212','C213'}:
        from spider_combat import counter
        if counter(actor,game):
            return True
    behavior = getattr(actor,'behavior',None)
    stun = .9 if behavior in ('dragline_pounce','labium_harpoon','tongue_strike','tongue_reel') else .45
    actor.hurt_until = game.time+stun
    from health_ui import damage_hp
    damage_hp(actor, game.time, source_level=getattr(game, 'growth_level', 1))
    actor.cooldown = max(actor.cooldown,1.)
    if actor.code == 'C281' and behavior in ('tongue_strike','tongue_reel'):
        actor.tongue_counter_until = game.time+1.8
    clear_source(game,actor)
    actor.behavior = None
    actor.committed = False
    return True


def fish_events(game, events):
    """Consume fish telegraphs and apply each ram to nearby floating supports."""
    for event in events:
        x, y = event['x'], event['y']
        if event['type'] == 'bump_leaf':
            for platform in game.world.course.platforms:
                key = game.world.platform_ids.get(id(platform))
                asset = game.world.surface_art.get(key, {}).get('asset')
                left, right = game.world.surface_bounds(platform)
                if asset in ('A01', 'A13', 'A14') and left-16 <= x <= right+16:
                    game.physics.landing_impulse(platform, (x, platform.y),
                                                 100*event['strength'], actor='C261',
                                                 token=(game.physics.tick, 'fish_bump', event['cycle'], key))
        water = getattr(game, 'water', None)
        if water and len(water.ripples) < 32:
            from water_physics import Ripple
            for water_id, left, right, height in water.waters:
                if left <= x <= right:
                    water.ripples.append(Ripple(('C261', event['cycle'], event['type']),
                                                x, height, 5., 30*event['strength'], water_id))
                    break


def paint(frame, game, camera):
    """Keep attack tells visible using the existing CPU/GPU drawing interface."""
    from gpu_frame import draw
    brush = draw(frame)
    state = effects(game)
    for shot in state['projectiles']:
        x, y = camera.point(shot['x'], shot['y'])
        brush.line((x-shot['vx']*.035,y-shot.get('vy',0.)*.035,x,y),fill='#26362e',width=6)
        brush.line((x-shot['vx']*.035,y-shot.get('vy',0.)*.035,x,y),fill='#eefbd9',width=3)
        brush.ellipse((x-4, y-4, x+4, y+4), fill='#26362e')
        brush.ellipse((x-2, y-2, x+2, y+2), fill='#f4ffe4')
    for row in state['latches']:
        source = row['source']
        a = camera.point(source.x, source.y-7)
        b = camera.point(game.x, game.y-10)
        brush.line((*a, *b), fill='#26362e', width=5)
        brush.line((*a, *b), fill='#e6efa0' if row['kind'] == 'tongue' else '#eefbd9', width=3)
        brush.ellipse((b[0]-5,b[1]-5,b[0]+5,b[1]+5),outline='#f4ffe4',width=2)
    for wake in state['wakes']:
        x, y = camera.point(wake['x'], wake['y'])
        radius = wake.get('radius', 45.)
        brush.line((x-radius, y, x+radius, y), fill='#26362e', width=5)
        brush.line((x-radius, y, x+radius, y), fill='#b4e4c5', width=2)
