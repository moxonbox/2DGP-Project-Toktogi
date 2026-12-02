"""Build the behavior explorer from the game trees and frame sources."""
from base64 import b64decode
from contextlib import closing
from html import escape, unescape
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import json
import re
import sys
from collections import defaultdict

from PIL import Image, ImageDraw


TOKTOGI_MOTIONS = {
    'combat': 'game_attack_demo_right', 'interact_activate': 'interact_activate_right',
    'interact_collect': 'interact_collect_right', 'feed': 'sequence-transition_feed',
    'groom': 'sequence-transition_antenna_furca', 'jump': 'replay_jump_land',
    'brake': 'brake', 'recovery_walk': 'recovery_walk', 'run': 'replay_diagonal_run_brake',
    'walk': 'walk', 'turn': 'game_ground_spin_right', 'idle': 'idle',
}

FLIGHT_ROLL_LABELS = {
    'runtime_flight_roll_left': '게임 공중제비 · 왼쪽',
    'runtime_flight_roll_right': '게임 공중제비 · 오른쪽',
}


def annotate_jump(clip, trace, sheets):
    ticks = trace['ticks']
    step_ms = trace['tick_seconds'] * 1000
    points = [row[:2] for row in ticks]
    xs, ys = zip(*points)
    sheet, x, y, width, height, *_ = clip['frames'][0]
    with Image.open(BytesIO(b64decode(sheets[sheet].split(',', 1)[1]))) as atlas:
        with atlas.crop((x, y, x + width, y + height)).convert('RGBA') as pose:
            foot_row = pose.getbbox()[3]
    clip['trajectory'] = dict(points=points, step_ms=step_ms, ground_y=ticks[-1][1],
                              bounds=[min(xs), min(ys), max(xs), max(ys)], foot_row=foot_row)
    clip['kind'] = '게임 입력 리플레이 · 도약 궤적'
    event_labels = {'launch': '발사', 'land': '착지'}
    clip['events'] = [(event_labels.get(name, name), time) for name, time in clip['events']]
    phases = {
        'idle': '대기', 'jump_release': '발사', 'air_rise': '상승',
        'air_apex': '정점', 'air_fall': '하강', 'land_soft': '착지', 'land_hard': '착지',
    }
    time = 0.
    for frame in clip['frames']:
        name = ticks[round(time / step_ms)][6][0]
        if name.startswith('flight_roll_'):
            frame[6] = '공중제비'
        elif name.endswith('jump_pre'):
            frame[6] = '도약 준비'
        else:
            frame[6] = phases.get(name, '접지 · 회복')
        time += frame[5]


def pack(frames, png_uri, limit):
    """Use an identical crop for every frame so the preview keeps its pivot."""
    bounds = frames[0].getbbox()
    for frame in frames[1:]:
        box = frame.getbbox()
        if box and bounds:
            bounds = (min(bounds[0], box[0]), min(bounds[1], box[1]),
                      max(bounds[2], box[2]), max(bounds[3], box[3]))
        elif box:
            bounds = box
    if not bounds:
        raise ValueError('Empty preview track')
    scale = min(1, limit / max(bounds[2] - bounds[0], bounds[3] - bounds[1]))
    width = max(1, round((bounds[2] - bounds[0]) * scale))
    height = max(1, round((bounds[3] - bounds[1]) * scale))
    columns = min(8, len(frames))
    sheet = Image.new('RGBA', (width * columns, height * ((len(frames) + columns - 1) // columns)))
    rects = []
    for i, frame in enumerate(frames):
        x, y = i % columns * width, i // columns * height
        with frame.crop(bounds) as tile:
            sheet.paste(tile.resize((width, height), Image.Resampling.NEAREST), (x, y))
        rects.append([x, y, width, height])
    return png_uri(sheet), rects


def preview_data(project, trees, motions, motion_html, png_uri):
    game = project / 'toktogi/prototype_pico2d'
    sys.path.insert(0, str(game))
    from npc_motion import NpcMotion
    from motion_extras import HalfTurn
    from fish_assets import FishAssets, HABITAT_ACTIONS, TRANSITIONS
    from habitat_npcs import FROG_JUMPS, NPC_GRAVITY, action_speed
    from physics import STEP

    art = project / 'asset'
    sheets, catalogs = {}, {}
    source = motion_html.read_text(encoding='utf8')
    labels = {
        unescape(key): unescape(label)
        for label, key in re.findall(r'<h3>(.*?)</h3><p class="motion-id">([^<]+)</p>', source)
    }
    catalogs['C011'] = {}
    for key, motion in motions['motions'].items():
        side = 'right' if 'right' in motion['tracks'] else next(iter(motion['tracks']))
        track = motion['tracks'][side]
        for name, *_ in track:
            sheets[name] = motions['atlases'][name]
        flight_sequence = key.startswith('sequence-air_turn_') or key in (
            'sequence-transition_flight', 'sequence-transition_elastic_soft')
        clip = catalogs['C011'][key] = dict(
            label=labels.get(key, key), view=side, loop=motion['loop'], kind='톡토기 원본 타임라인',
            frames=[[name, x, y, 128, 128, ms, ''] for name, x, y, ms in track],
            events=motion.get('events', []))
        if flight_sequence:
            clip.update(loop=False, kind='톡토기 제작 시퀀스')
        elif key in FLIGHT_ROLL_LABELS:
            clip.update(label=FLIGHT_ROLL_LABELS[key], kind='게임 공중제비 · 고정 위치 자세')
        elif key == 'replay_jump_land':
            annotate_jump(clip, motion['trace'], sheets)
        elif key == 'replay_world_air_cross':
            clip.update(label='공중 발판 경계 통과', kind='게임 입력 리플레이 · 경계 통과 구간')

    def save(code, key, images, timings, notes, *, loop, kind, view='right', label=None, events=()):
        sheet_id = f'{code}/{key}'
        sheets[sheet_id], rects = pack(images, png_uri, 224)
        catalogs[code][key] = dict(
            label=label or key, view=view, loop=loop, kind=kind, events=list(events),
            frames=[[sheet_id, *rect, ms, note] for rect, ms, note in zip(rects, timings, notes, strict=True)])
        for frame in images:
            frame.close()

    camera = SimpleNamespace(point=lambda x, y: (x, y))

    def render_actor(renderer, actor, *, surface=None, small=False):
        frame = Image.new('RGBA', (128, 128) if small else (512, 384))
        if surface is not None:
            ImageDraw.Draw(frame).line((148, surface, 364, surface), fill='#899287')
        renderer.prepare(actor)
        renderer.paint(frame, actor, camera)
        return frame

    def frog_flight(renderer, actor, clip):
        """Sample a flat-landing replay on the game's fixed physics tick."""
        x, ground = actor.x, actor.y
        duration = clip['frames']/24
        action = actor.action
        launch = clip['event']['sample'] / 24 if action in FROG_JUMPS else 0.
        touch = clip['boundaries'][1] / 24
        horizontal = 0.
        frames, notes, events = [], [], []
        airborne = launched = landed = False
        actor.vy = 0.
        if action == 'fall_land':
            actor.y -= 14
            actor.vy = 40.
            airborne = launched = True
        for tick in range(360):
            if not launched and actor.age+1.e-9 >= launch:
                actor.vy, horizontal = FROG_JUMPS[action]
                airborne = launched = True
                events.append(('이륙', tick*STEP))
            if tick % 5 == 0:
                frames.append(render_actor(renderer, actor, surface=ground))
                notes.append('공중' if airborne else '접지 · 복귀' if landed else '준비')
                if landed and actor.age >= duration:
                    break
            actor.age += STEP
            if airborne:
                actor.x += horizontal*STEP
                actor.vy += NPC_GRAVITY*STEP
                actor.y += actor.vy*STEP
                if actor.y >= ground:
                    airborne = False
                    landed = actor.landing_clip = True
                    actor.y, actor.vy, actor.age = ground, 0., touch
                    events.append(('착지', (tick+1)*STEP))
        assert landed,(action,x)
        return frames, notes, events

    with closing(NpcMotion(art)) as renderer:
        for tree in trees:
            code = tree['code']
            if code in ('C011', 'C261'):
                continue
            catalogs[code] = {}
            for branch in tree['branches']:
                if branch.get('motion')=='':continue
                key = branch['action']
                loop = key in {'idle_scan', 'patrol', 'stalk', 'rush', 'roam', 'surface_walk', 'scurry',
                               'leaf_walk', 'ground_search', 'creep', 'wait', 'rest', 'rest_leaf',
                               'rest_scan', 'wait_under', 'hide_in_litter'}
                rate, count = 24, 24 if loop else 16
                times, timings = None, None
                kind = '게임 primitive 2D 리그 · 고정 위치 자세'
                notes, events = [], []
                if code == 'C211':
                    track=renderer.rig_player.rig.clips[key]
                    count,loop,rate=track['count'],track['loop'],track['fps']
                    kind='게임 2D Live Rig · live-rig-r02 · CPU 기준판'
                    if track['event'] is not None:events=[('attack_socket',track['event']/rate)]
                elif code in renderer.authored:
                    asset = renderer.authored[code]
                    clip = asset.clips[key]
                    count, loop = clip['frames'], clip['loop']
                    kind = '게임 weighted 2D 리그 · 원본 motion-r02 시간 · 고정 위치 자세'
                    notes = [' · '.join(filter(None, (sample['phase'], sample['event'])))
                             for sample in clip['views']['right']['samples']]
                    if clip['event']:
                        events = [(clip['event']['name'], clip['event']['sample'] / rate)]
                    extra = ('surface_walk_cycle' if code == 'C221' and key == 'surface_walk'
                             else 'swim_cycle' if code == 'C281' and key == 'swim' else None)
                    if extra:
                        track = renderer.extras[code].tracks[extra, 'right']
                        count, loop = len(track['samples']), track['loop']
                        notes = ['mid'] * count
                        kind = '게임 weighted 2D 리그 · 원본 보조 시간 · ' + extra
                elif code in renderer.weighted:
                    track=renderer.weighted[code].rig.clips[key]
                    times=track['sample_times']
                    count,loop=len(times),track['loop']
                    duration=track['duration']
                    ends=[*times[1:], duration] if loop else [*((a+b)/2 for a,b in zip(times,times[1:])), duration]
                    timings=[1000*(b-a) for a,b in zip([0.,*ends[:-1]],ends)]
                    event=track['event']
                    notes=['접촉' if event and i==event['sample'] else '' for i in range(count)]
                    if event:events=[('attack_socket',event['time_s'])]
                    kind='게임 weighted 2D 리그 · 제작 타임라인 · 고정 위치 자세'
                if not notes:
                    if code in renderer.primitive_metadata:
                        track=renderer.primitive_metadata[code]['clips'][key]
                        count,loop,rate=track['count'],track['loop'],track['fps']
                        if track.get('event_time') is not None:events=[('작업 소켓',track['event_time'])]
                    notes = ['접촉' if events and i == round(events[0][1]*rate) else '' for i in range(count)]
                web = {'choose_site':'site', 'build_sheet':'site', 'repair_web':'damaged',
                       'relocate':'site'}.get(key, 'ready')
                small = code == 'C211' and key == 'idle_scan'
                x, y = (64, 76) if small else (192, 270)
                actor = SimpleNamespace(code=code, action=key, x=x, y=y, direction=1,
                                        age=0., platform=SimpleNamespace(y=y), web_x=x, web=web,
                                        turn=HalfTurn(), bank_entry=None, retraction=None, landing_clip=False)
                if code=='C281' and key in (*FROG_JUMPS,'fall_land'):
                    images, notes, events = frog_flight(renderer,actor,clip)
                    save(code,key,images,[1000/24]*len(images),notes,loop=False,
                         kind='게임 물리 · 준비에서 착지 복귀까지',events=events)
                    continue
                images = []
                displaced = False
                for i in range(count):
                    actor.age = times[i] if times else i/rate
                    distance = renderer.walk_distance(actor,0.,actor.age)
                    if distance is None:
                        distance = action_speed(key)*actor.age
                    actor.x = x+distance
                    displaced |= bool(distance)
                    images.append(render_actor(renderer,actor,small=small))
                if displaced:
                    kind = kind.replace('고정 위치 자세','이동 궤적') + ' · 게임 이동'
                save(code, key, images, timings or [1000/rate]*count, notes, loop=loop and not displaced,
                     kind=kind, events=events)

            # Both arcs use the same timer as the game. Endpoint cells each occupy
            # half an interval because HalfTurn selects the nearest baked sample.
            for origin, key, label in ((1, 'turn_rl', '180° 선회 · 오른쪽에서 왼쪽'),
                                       (-1, 'turn_lr', '180° 선회 · 왼쪽에서 오른쪽')):
                frames = []
                weighted=renderer.weighted.get(code)
                count = weighted.rig.clips[key]['count'] if weighted and weighted.metadata is None else 17
                for i in range(count):
                    actor = SimpleNamespace(code=code, action=None, x=256, y=270, direction=origin,
                                            age=i/24, turn=HalfTurn(), bank_entry=None, retraction=None,
                                            web='ready', web_x=256, platform=SimpleNamespace(y=270))
                    actor.turn.origin, actor.turn.progress = origin, i/(count-1)
                    frame = Image.new('RGBA', (512, 384))
                    renderer.prepare(actor)
                    renderer.paint(frame, actor, camera)
                    frames.append(frame)
                timings = [1000*HalfTurn.duration/(count-1)]*count
                timings[0] /= 2
                timings[-1] /= 2
                save(code, key, frames, timings, [f'{180*i/(count-1):g}°' for i in range(count)],
                     loop=False, view='arc', label=label,
                     kind='게임 선회 · 2D 리그 · 0.55초')
            if code == 'C281':
                images, notes = [], []
                actor = SimpleNamespace(code=code, action='swim', x=256, y=300, direction=1,
                                        age=0., turn=HalfTurn(), bank_entry=None, retraction=None)
                for i in range(6):
                    actor.age=i/24
                    actor.x=256-28*(6-i)/24
                    images.append(render_actor(renderer,actor,surface=270))
                    notes.append('유영')
                actor.x=256
                for i in range(17):
                    u=i/16
                    actor.y=300-30*u*u*(3-2*u)
                    actor.bank_entry=(None,256,300,.65*u)
                    images.append(render_actor(renderer,actor,surface=270))
                    notes.append('물가 지지 복귀')
                actor.action,actor.bank_entry,actor.age='rest_crouch',None,0.
                images.append(render_actor(renderer,actor,surface=270))
                notes.append('접지 · 대기')
                travel=[650/16]*17
                travel[0]/=2
                travel[-1]/=2
                save(code, 'bank_exit', images, [1000/24]*6+travel+[1000/24], notes,
                     loop=False, kind='게임 연결 · 유영에서 접지까지', label='유영 → 물가 복귀 → 대기')

        catalogs['C261'] = {}
        with closing(FishAssets(art, HABITAT_ACTIONS)) as fish:
            for tree in trees:
                if tree['code'] != 'C261':
                    continue
                for branch in tree['branches']:
                    if branch.get('motion')=='':continue
                    key = branch['action']
                    if key == 'turn':
                        continue
                    frames, timings, notes = [], [], []
                    phases = ('pre', 'mid', 'end') if key in TRANSITIONS else ('mid',)
                    for phase in phases:
                        cells = fish.tracks[key, phase, 'right']
                        for i,sample in enumerate(cells):
                            image,mouth=fish.frame(key,sample['u'],1,phase)
                            delta=fish.body_offsets[key,phase,'right'][i]
                            frame=Image.new('RGBA',(768,512))
                            frame.alpha_composite(image, (round(384-mouth[0]-delta[0]),
                                                          round(256-mouth[1]-delta[1])))
                            frames.append(frame)
                        timings.extend([1000*fish.periods[key, phase]/len(cells)]*len(cells))
                        notes.extend([phase]*len(cells))
                    save('C261', key, frames, timings, notes,
                         loop=key in ('hover_or_school', 'cruise', 'forage_cruise', 'surface_gape'),
                         kind='원본 r04 시간표 · weighted 2D 리그')
            for origin, key, label in ((1, 'turn_rl', '180° 선회 · 오른쪽에서 왼쪽'),
                                       (-1, 'turn_lr', '180° 선회 · 왼쪽에서 오른쪽')):
                extra = fish.turns
                track = extra.tracks[key, 'arc']
                frames = []
                for i,sample in enumerate(track['samples']):
                    turn=HalfTurn();turn.origin=origin;turn.progress=i/(len(track['samples'])-1)
                    fish.sample_turn(turn);fish.player.prepare();tile=fish.player.tile
                    px,py=fish.rig.pivot;point=fish.player.sampled.metadata['markers']['body_ref'];x,y=point[0]+px,point[1]+py
                    frame=Image.new('RGBA',(768,512))
                    frame.alpha_composite(tile,(round(384-x),round(256-y)))
                    frames.append(frame)
                count = len(frames)
                timings = [1000*HalfTurn.duration/(count-1)]*count
                timings[0] /= 2
                timings[-1] /= 2
                save('C261', key, frames, timings, [f'{180*i/(count-1):g}°' for i in range(count)],
                     loop=False, kind='게임 선회 · weighted 2D 리그 · 0.55초', view='arc', label=label)
            catalogs['C261']['turn'] = dict(catalogs['C261']['turn_rl'], label='turn')

    from rig_preview import RigPreview
    with closing(RigPreview(SimpleNamespace())) as preview:
        for code,folder in preview.rows.items():
            idle=next((n for n in preview.names if preview.catalog[n]['code']==code and preview.info[code]['clips'][preview.catalog[n]['clip']]['loop']),None)
            if idle is None:continue
            frames=[];views=list(preview.views[code]);base=[v for v in views if v.startswith('yaw_')]
            for i in range(32):
                view=base[i*len(base)//32];track=preview.tracks[idle,view];seconds=i/24
                key=track.cells[track.index(seconds)];frames.append(preview.render(key,seconds,'sprite',(0,0),1.))
            save(code,'camera_360',frames,[1000/24]*32,[f'{i*360/32:g}°' for i in range(32)],loop=False,
                 kind='동일 포즈·상대 카메라 방위 · 8방향 · 판정 불변',label='카메라 상대 360°')

    for code in catalogs:
        if code == 'C011':
            continue
        shared = defaultdict(list)
        for key, track in catalogs[code].items():
            signature = tuple((frame[0], frame[5]) for frame in track['frames'])
            shared[signature].append(key)
        for keys in shared.values():
            if len(keys) > 1:
                for key in keys:
                    catalogs[code][key]['shared'] = [other for other in keys if other != key]
    for tree in trees:
        code = tree['code']
        for branch in tree['branches']:
            if branch.get('motion')=='':continue
            action = branch['action']
            branch['motion'] = TOKTOGI_MOTIONS[action] if code == 'C011' else action
            if branch['motion'] not in catalogs[code]:
                raise ValueError(f'Missing behavior preview: {code}/{action}')
    return dict(trees=trees, sheets=sheets, catalogs=catalogs)


def section(project, href, motions, motion_html, png_uri, *, reuse=None):
    folder = Path(__file__).resolve().parent
    traces = json.loads((folder/'habitat_behavior_trace.json').read_bytes())
    trees, sources = [], []
    for path in sorted((project/'asset/C').glob('C[0-9][0-9][0-9]_*/behavior_tree.json')):
        tree = json.loads(path.read_bytes())
        tree['trace'] = traces.get(tree['code'], [])
        trees.append(tree)
        links = {**tree.pop('sources'), '트리 정의': path.name}
        sources.append('<div class="bt-sources" data-asset="'+escape(tree['code'])+'" hidden>'+
                       ' · '.join(f'<a href="{escape(href(path.parent/target))}">{escape(label)}</a>'
                                  for label, target in links.items())+'</div>')
    if reuse:
        import hashlib
        original=reuse.read_text(encoding='utf8')
        data=json.loads(re.search(r'<script id="behavior-data" type="application/json">(.*?)</script>',original,re.S)[1])
        old={t['code']:t for t in data['trees']}
        for tree in trees:
            for branch in tree['branches']:
                if branch.get('motion')=='':continue
                branch['motion']=TOKTOGI_MOTIONS.get(branch['action'],'') if tree['code']=='C011' else branch['action']
                if branch['motion'] not in data['catalogs'][tree['code']]:branch['motion']=''
            tree['trace']=old.get(tree['code'],{}).get('trace',[])
        data['trees']=trees
        data['provenance']={'reused':True,'preview_html_sha256':hashlib.sha256(reuse.read_bytes()).hexdigest(),'current_render_verified':False}
    else:
        data = preview_data(project, trees, motions, motion_html, png_uri)
    markup = (folder/'behavior_section.html').read_text(encoding='utf8')
    if reuse:markup='<p class="callout">행동 조건은 현재 정의입니다. 모션 영상·실행 기록은 기존 제작 표본을 보존했으며, 최신 게임 재생·실행 증거로 사용하지 않습니다.</p>'+markup
    payload = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')
    script = (folder/'behavior_section.js').read_text(encoding='utf8')
    return markup.replace('<!-- asset sources -->', ''.join(sources)) + (
        f'<script id="behavior-data" type="application/json">{payload}</script>'
        f'<script type="module">\n{script}\n</script>')
