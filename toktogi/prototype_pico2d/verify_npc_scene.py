"""Headless integration checks using the playable Pico2D habitat, its sprites and fixed tick."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import patch
from PIL import Image
from app import App
from physics import STEP
from habitat_npcs import STRIKE, ESCAPE, APPROACH, STENUS_PROFILES, WATER, SPAWNS
from asset_behaviors import ASSETS
from input_clock import Event

def verify(asset_root=None):
    app=App(profile='habitat', renderer='cpu', asset_root=asset_root)
    try:
        g=app.game
        traces = {}

        def record(actor, scenario):
            code = getattr(actor, 'code', 'C261')
            intent = getattr(actor, 'intent', actor.action)
            record = {
                'scenario': scenario,
                'second': round(actor.time if code == 'C261' else g.time, 3),
                'facts': sorted(actor.facts),
                'intent': intent,
                'action': actor.action,
                'hits': actor.hits,
            }
            if code == 'C261':
                record.update(mouth_y=round(actor.mouth[1], 1), body_y=round(actor.body_y, 1),
                              reentries=actor.reentries)
            else:
                record['contacts'] = actor.events
            traces.setdefault(code, {})[scenario, intent, actor.action, actor.hits] = record
        actors=g.npcs.actors
        assert set(actors)==set(SPAWNS) and g.pond.tree.tree.root.name=='C261'
        assert not g.npcs.excluded_codes
        def place(a,dx,kind='Idle'):
            from death_runtime import reset as reset_death
            from health_ui import reset_hp
            reset_death(g);reset_hp(g)
            g.x,g.support=a.x+dx,a.platform
            height=g.world.surface_height(a.platform,g.x)
            g.y=a.platform.y if height is None else height
            g.vx=g.vy=0.
            g.action=kind
            g.run='Playing'
        def tick(a,n=1):
            for _ in range(n):
                g.time+=STEP
                a.step(g,STEP,g.npcs.motion)
        def settled(a):
            tick(a)
            for _ in range(85):
                if a.action and not (a.turn.origin or a.retraction):
                    return
                tick(a)
            raise AssertionError((a.code,a.intent,'turn or retraction did not settle'))
        def signature(a):
            g.npcs.motion.prepare(a)
            class LocalCamera:
                def point(self,x,y):return 130,120
            with Image.new('RGBA',(260,200)) as frame:
                g.npcs.motion.prepare(a)
                g.npcs.motion.paint(frame,a,LocalCamera())
                assert frame.getbbox(),a.code
                return frame.tobytes()
        for a in actors.values():
            a.reset()
            g.time=0.
            g.landings.clear()
            place(a,550)
            settled(a)
            far=a.action
            first=signature(a)
            offset = {'C221':56,'C222':32,'C231':32,'C241':32,'C251':44,'C281':40}.get(a.code,20)
            record(a, '표적 없음')
            if a.code=='C212':
                # Web hunting is exercised with an established web and a vibration below.
                continue
            place(a,offset)
            g.view='right' if a.code=='C271' else 'left'
            settled(a)
            for _ in range(90):
                if a.action in STRIKE:break
                tick(a)
            assert a.action in STRIKE,(a.code,far,a.action)
            record(a, '정지 표적 접근')
            # Inspect the authored core contact, rather than an arbitrary early anticipation tick.
            from math import ceil
            when,_=g.npcs.motion.contact(a)
            tick(a,max(17,ceil((when-a.age)/STEP)+1))
            assert a.action!=far and signature(a)!=first,(a.code,a.action)
            place(a,offset,'Combat')
            g.landings[a.platform]=(g.time,a.x,100)
            settled(a)
            assert a.action in ESCAPE,(a.code,a.action)
            record(a, '플레이어 공격 위협')
        for side in (-1, 1):
            a = actors['C221']
            a.reset()
            g.hit_until = 0
            place(a, side * 18)
            settled(a)
            assert a.action in ESCAPE,(side,a.action)
            record(a,'정지 표적 근접 방어')
            a.reset()
            place(a,side*56)
            settled(a)
            assert a.action in STRIKE | APPROACH,(side,a.action)
            for _ in range(240):
                tick(a)
                if a.action == 'probe':
                    record(a, '정지 표적 주둥이 정렬')
                if a.hits:
                    break
            assert a.hits == a.events == 1, (side, a.x, a.action, a.events, a.hits)
            record(a, '정지 표적 주둥이 명중')
            tick(a)
            assert a.intent != a.action and a.action == 'probe'
            record(a, '명중 뒤 공격 모션 유지')

        if 'C213' in actors:
            a = actors['C213']
            for escape in (False, True):
                a.reset()
                g.hit_until = 0
                place(a, 22)
                for _ in range(40):
                    tick(a)
                    record(a, '붙잡기 후 표적 이탈' if escape else '붙잡기와 물기')
                    if a.captured:
                        break
                assert a.captured and a.events == 1 and a.hits == 0
                if escape:
                    place(a, 100)
                    settled(a)
                    assert a.action == 'release_escape' and a.hits == 0 and a.captured == 0
                    record(a, '붙잡기 후 표적 이탈')
                else:
                    phases=set()
                    for _ in range(150):
                        phases.add(a.behavior)
                        if a.behavior=='bite_hold':break
                        tick(a)
                    assert 'drag_to_shelter' in phases,phases
                    assert a.behavior=='bite_hold'
                    record(a, '붙잡기와 물기')
                    for _ in range(60):
                        if a.hits:break
                        tick(a)
                    assert a.hits == 1 and a.events == 3, (a.action, a.hits, a.events)
                    record(a, '붙잡기와 물기')
                    for _ in range(80):
                        tick(a)
                        if a.action == 'recover':
                            break
                    assert a.action == 'recover'
                    record(a, '붙잡기와 물기')

        a = actors['C281']
        for jump, offset in (('long_jump', 130), ('ground_hop', 500)):
            a.reset()
            place(a, offset)
            if jump == 'ground_hop':
                g.time = 0
            launch = g.npcs.motion.event_time(a, jump)
            for n in range(round(launch / STEP)):
                tick(a)
                assert a.action == jump, (a.action, jump)
                assert (a.vy < 0) == (n+1 == round(launch / STEP))
            record(a, '제작 클립 이륙 표본')
        a.reset()
        place(a,500)
        a.x=(a.platform.x0+a.platform.x1)/2
        a.y=a.platform.y-14
        a.vy=40.
        for _ in range(60):
            tick(a)
            if a.action=='fall_land':
                record(a,'도약 없는 지지 상실과 착지')
            if a.landing_clip:
                break
        assert a.landing_clip and a.y==a.platform.y,(a.action,a.y)

        # Markers are candidates; a player leaving the reach before contact must escape.
        a=actors['C281']
        a.reset()
        place(a,64)
        for _ in range(90):
            tick(a)
            if a.action in STRIKE:break
        assert a.action in STRIKE,a.action
        when,(mx,my)=g.npcs.motion.contact(a)
        place(a,400)
        tick(a,int(when/STEP)+4)
        assert not a.hits
        a.reset()
        place(a,64)
        for _ in range(90):
            tick(a)
            if a.action in STRIKE:break
        assert a.action in STRIKE,a.action
        when,(mx,my)=g.npcs.motion.contact(a)
        g.x,g.y=mx,my+12
        g.hit_until=0
        for _ in range(240):
            g.step(STEP)
            if a.hits:break
        assert a.hits==1 and not g.support,(a.action,a.events,a.hits,mx,my)
        tick(a,24)
        assert a.hits==1
        for code, actor in actors.items():
            actor.reset()
            place(actor, 700)
            g.time = actor.prey.ready_at
            observed = set()
            for _ in range(1550):
                tick(actor)
                observed.add(actor.action)
                if actor.action in {'feed', 'feed_or_scavenge', 'suck_feed', 'feed_scavenge', 'swallow', 'relocate'}:
                    record(actor, '서식지 먹이·그물')
            assert observed & {'feed', 'feed_or_scavenge', 'suck_feed', 'feed_scavenge', 'swallow'}, (code, observed)
            if code == 'C212':
                assert 'relocate' in observed

        for code in sorted((WATER | {'C271', 'C281'}) & actors.keys()):
            actor = actors[code]
            actor.reset()
            g.time = 0.
            place(actor, 700)
            actor.x = g.world.surface_bounds(actor.platform)[1] - .1
            actor.y = actor.surface_y()
            actor.direction = 1
            if code == 'C281':
                actor.vy = -40
                actor.air_speed = 34
            previous_bank = actor.platform
            was_falling = False
            for _ in range(600):
                tick(actor)
                record(actor, '발판 경계 접근')
                if {'공중낙하', '지지상실', '수중'} & actor.facts or actor.in_water:
                    was_falling = True
                    record(actor, '발판 이탈과 지지 회복')
                if actor.platform is not previous_bank:
                    record(actor, '새 발판 지지')
                    break
            assert was_falling, (code, actor.x, actor.action)
            if code in ('C221', 'C222', 'C231'):
                assert actor.platform is not previous_bank, (code, actor.x, actor.y, actor.action, actor.water_target)

        for actor in actors.values():
            for offset, same, moving in ((49, True, False), (58, True, False), (120, True, False),
                                         (90, False, False), (220, True, True), (700, False, False)):
                actor.reset()
                place(actor, offset)
                if not same:
                    g.support = None
                g.vx = 45 if moving else 0.
                g.time = 0.
                g.hit_until = 999.
                for _ in range(390):
                    tick(actor)
                    record(actor, f'감지 거리 {offset}px · ' + ('같은 발판' if same else '다른 지지 상태'))

        if 'C212' in actors:
            a = actors['C212']
            a.reset()
            place(a, 700)
            g.time = 0.
            tick(a, 145)
            assert a.web == 'ready', a.web
            g.x, g.vx = a.web_x - 25, 45.
            web_actions = set()
            for _ in range(150):
                tick(a)
                web_actions.add(a.action)
                record(a, '고정 그물 접촉')
            assert {'detect_vibration', 'web_rush'} <= web_actions, web_actions
            from spider_combat import cut_web
            assert cut_web(g,(a.web_x-20,a.web_y-12),(a.web_x+20,a.web_y-12))
            g.action, g.view = 'Combat', 'right'
            for _ in range(90):
                tick(a)
                record(a, '그물 위협 및 낙하')
            assert a.web == 'damaged'
            g.action = 'Idle'
            g.x += 600
            for _ in range(130):
                tick(a)
                if a.action=='repair_web':break
            assert a.action == 'repair_web', a.action
            record(a, '고정 그물 손상 후 보수')
            g.vx = 0.
            g.hit_until = 0.

        if 'C251' in actors:
            a = actors['C251']
            for profile, expected in [('mandible', 'mandible_strike'), ('agile', 'fast_run_variant')]:
                a.reset()
                a.profile = STENUS_PROFILES[profile]
                place(a, 20 if profile == 'mandible' else 600)
                g.time = 0
                tick(a)
                assert a.action == expected, (profile, a.action)
                record(a, 'C251 프로필 ' + profile)
            a.profile = STENUS_PROFILES['labium']

        # The fish's geometry decides whether to snap, breach, or abandon its lock.
        g.vx=0.;g.hit_until=0.;g.run='Playing'
        fish=g.pond
        for height,action in ((30,'surface_snap'),(110,'breach_launch'),(220,'surface_submerge')):
            g.action='Idle'
            fish.reset()
            g.x=fish.mouth[0]
            g.y=fish.water_y-30
            fish.next_attack=0
            g.vx=9.
            fish.step(g,STEP)
            for _ in range(66):
                if fish.phase=='warn':break
                fish.step(g,STEP)
            assert fish.phase=='warn'
            g.vx=0.
            g.y=fish.water_y-height
            observed = set()
            for _ in range(250):
                fish.step(g,STEP)
                observed.add(fish.action)
                if fish.action == 'surface_peek':
                    assert fish.mouth[1] < fish.water_y <= fish.body_y
                record(fish, f'표적 높이 {height}px')
            assert action in observed, (height, action, observed)
            assert {'surface_rise', 'surface_peek', 'surface_gape'} <= observed
            if height == 110:
                assert fish.reentries == 1
                assert {'airborne_arc', 'surface_fall', 'water_reentry'} <= observed
            assert app.play_view.fish.frame(fish.action,fish.clip_u)[0].getbbox()
        for scenario in ('수중 먹이', '수역 이탈', '공격 위협', '수중 추적'):
            app.restart_game()
            g.x, g.y = 100, 420
            g.action = 'Idle'
            if scenario == '수역 이탈':
                fish.mouth = fish.active_span[0] - 20, fish.water_y - 6
            elif scenario == '공격 위협':
                g.x = fish.mouth[0] + 20
                g.action = 'Combat'
            elif scenario == '수중 추적':
                g.x = fish.mouth[0] + 140
            observed = set()
            for _ in range(1250 if scenario == '수중 먹이' else 100):
                fish.step(g, STEP)
                observed.add(fish.action)
                record(fish, scenario)
            required = {'수중 먹이': {'forage_cruise', 'swallow'},
                        '수역 이탈': {'out_of_water'}, '공격 위협': {'evade_or_dive'}, '수중 추적': {'cruise'}}
            assert required[scenario] <= observed, (scenario, observed, g.x, g.run, fish.time,
                                                     fish.facing, fish.mouth, fish.turn_center)

        # Normal App entry: fixed-step update, complete frame, pause, restart.
        app.stage_menu.hide()
        app.restart_game()
        hunter=actors['C221']
        place(hunter,0)
        g.view='right'
        app.update(STEP)
        assert hunter.intent=='kite_back',hunter.intent
        app.event(Event('key_down',key='f'))
        for _ in range(4):app.update(STEP)
        assert g.action=='Combat' and hunter.intent in {'withdraw','kite_back'},(g.action,hunter.intent)
        record(hunter, '게임 키 F')
        for _ in range(65):
            app.update(STEP)
        # Current 8px melee reaches the actual weighted CoreHurt +1px, once; feet are not Hurt targets.
        assert g.attack_hits == 1, g.attack_hits
        hits=[p for p in g.collision_probes if p['target']=='C221' and p['hit']]
        assert hits and all(p['radius']==8. and all(row['part_id'].startswith('Core_') and row['role']=='Hurt'
                                                for row in p['rows']) for p in hits)
        app.event(Event('key_up',key='f'))
        app.restart_game()
        def snapshot():
            return [(a.x,a.y,a.age,a.action,a.events) for a in actors.values()]
        app.update(1/30)
        assert any(a.age for a in actors.values())
        before=snapshot()
        with patch.object(ZipFile, 'read', side_effect=AssertionError('ZIP read during draw')):
            app.draw()
        assert before==snapshot()
        g.pause()
        app.update(1/30)
        assert before==snapshot()
        app.restart_game()
        assert all(a.x==a.home and not a.events and not a.hits for a in actors.values())
        asset_dir = Path(asset_root) / 'C' if asset_root else ASSETS
        for definition in asset_dir.glob('C*/behavior_tree.json'):
            spec = json.loads(definition.read_bytes())
            code = spec['code']
            if code == 'C011':
                continue
            if code not in actors and code!='C261':
                assert code in g.npcs.excluded_codes,code
                continue
            observed = {row['action'] for row in traces[code].values()}
            missing = {branch['action'] for branch in spec['branches']} - observed
            from npc_motion import COMBAT_CLIPS
            supplemental=set(COMBAT_CLIPS.get(code,{}))|{'dying'}
            if code=='C261':supplemental|={'lead_breach','bump_leaf'}
            # Unobserved definitions still require executable guards and supported clips.
            # This is contract coverage, distinct from the natural observations above.
            from asset_behaviors import AssetBehavior
            for branch in spec['branches']:
                if branch['action'] not in missing:continue
                for facts in branch['any_of']:
                    assert AssetBehavior(spec).tick(facts) is not None,(code,branch['action'],facts)
                if branch['action']=='dying':continue
                from npc_motion import combat_clip
                clip=combat_clip(code,branch['action'])
                if code!='C261':
                    actor=actors[code];saved=actor.action
                    try:
                        actor.action=clip
                        assert g.npcs.motion.duration(actor)>0,(code,clip)
                    finally:actor.action=saved
            traces[code]['definition_contract_coverage']={'scenario':'definition contract; not natural play observation','missing_natural_actions':sorted(missing)}
        from verify_spider_combat import verify as spiders
        from verify_species_combat import verify as species
        from verify_fish_combat import verify as fish_combat
        spiders();species();assert fish_combat()['passed']
        return {code: list(rows.values()) for code, rows in sorted(traces.items())}
    finally:
        app.close()

if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trace', type=Path)
    args = parser.parse_args()
    traces = verify()
    if args.trace:
        args.trace.write_text(json.dumps(traces, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(f'{len(traces)} NPCs: {sum(map(len, traces.values()))} observed decisions, contacts, motion and app checks passed')
