"""Verify reference integrity, offline resources, source links, and actual frame data."""
from base64 import b64decode
from collections import Counter
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlsplit
import json
import hashlib
import re
import ast
import argparse

from PIL import Image

HERE=Path(__file__).resolve().parent
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--candidate',action='store_true')
parser.add_argument('--project',type=Path,default=HERE.parents[2])
parser.add_argument('--input',type=Path,help='Generated HTML to verify before publishing.')
args=parser.parse_args()
PROJECT=args.project.resolve()
artifact=PROJECT/'document'/('Architecture.html' if args.candidate else 'Architecture_Legacy.html')
doc=(args.input or artifact).read_text(encoding='utf8')


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids=Counter()
        self.links=[]
        self.resources=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if 'id' in attrs:self.ids[attrs['id']]+=1
        if tag=='a' and 'href' in attrs:self.links.append(attrs['href'])
        if 'src' in attrs:self.resources.append(attrs['src'])
        if tag=='link' and 'href' in attrs:self.resources.append(attrs['href'])


parsed=Document();parsed.feed(doc)
assert all(count==1 for count in parsed.ids.values())
assert all(src.startswith('data:image/') for src in parsed.resources)
assert not re.search(r'@@[A-Z_]+@@',doc)

spec = PROJECT/'document/markdown/game-design/001_toktogi_game_design_spec.md'
contract = spec.read_text(encoding='utf8').split('<a id="atlas-sources"></a>', 1)[1]
sources = {}
for section, target in re.findall(r'^\| (\w+) \| \[[^\]]+\]\(([^)]+)\) \|', contract, re.M):
    ref = urlsplit(target)
    path = (spec.parent / unquote(ref.path)).resolve() if ref.path else spec
    sources[section] = path, ref.fragment

if args.candidate:
    candidate=PROJECT/'toktogi/prototype_pico2d'
    sources.update((section,(candidate/name,'')) for section,name in {'architecture':'main.py','files':'main.py','motion':'ToktogiMotionPreview.html','evidence':'acceptance.json'}.items())
    sources['framework']=(sources['framework'][0],'atlas-pico-framework')
else:
    legacy=PROJECT/'toktogi/prototype'
    sources.update((section,(legacy/name,'')) for section,name in {'architecture':'Start-Toktogi.cmd','files':'main.py','motion':'ToktogiMotionPreview.html','evidence':'verification.json'}.items())
    sources['motion']=(PROJECT/'asset/C/C011_toktogi/ToktogiMotionPreview.html','')
    sources['framework']=(sources['framework'][0],'atlas-framework')
    sources['states']=(sources['states'][0],'atlas-legacy-states')

sections = dict(re.findall(r'<section id="([^"]+)"[^>]*>(.*?)</section>', doc, re.S))
assert sections.keys() == sources.keys()
for section, (path, anchor) in sources.items():
    markup = Document()
    markup.feed(sections[section])
    assert any(
        (artifact.parent / unquote(ref.path)).resolve() == path and ref.fragment == anchor
        for ref in map(urlsplit, markup.links) if ref.path
    ), section

game = sources['files'][0].parent
module_files={p.name for p in game.glob('*.py')}
for link in parsed.links:
    ref=urlsplit(link)
    assert not ref.scheme and not ref.netloc
    if ref.path:
        path = artifact.parent / unquote(ref.path)
        assert path.is_file(),link
        if ref.fragment and path.suffix == '.md':
            assert f'<a id="{ref.fragment}"></a>' in path.read_text(encoding='utf8'), link
    elif '/~' in ref.fragment:
        page,detail=ref.fragment.split('/~',1)
        assert page in sections and page+'-'+detail in parsed.ids,link
    elif ref.fragment.startswith('files/'):
        assert 'files' in parsed.ids and ref.fragment[6:] in module_files,link
    else:assert ref.fragment in parsed.ids,link

specs_markup = sections['specs']
specs_html = Document()
specs_html.feed(specs_markup)
_, *card_links = [
    ((artifact.parent / unquote(ref.path)).resolve(), ref.fragment)
    for ref in map(urlsplit, specs_html.links)
]
map_path, map_anchor = sources['specs']
spec_map = map_path.read_text(encoding='utf8').split(f'<a id="{map_anchor}"></a>', 1)[1].split('\n## ', 2)[1]
assert re.findall(r'<h3>([^<]+)</h3>', specs_markup) == [
    escape(title) for title in re.findall(r'^### (.+)', spec_map, re.M)]
expected = []
for prefix, label, target, suffix in re.findall(r'^- (.*?)\[([^\]]+)\]\(([^)]+)\)(.*)$', spec_map, re.M):
    ref = urlsplit(target)
    expected.append(((spec.parent / unquote(ref.path)).resolve() if ref.path else spec, ref.fragment))
    assert f'<li>{escape(prefix)}<a ' in specs_markup
    assert f'>{escape(label)}</a>{escape(suffix)}</li>' in specs_markup
assert card_links == expected and card_links


def payload(s,id):
    return json.loads(re.search(fr'<script id="{id}" type="application/json">(.*?)</script>',s,re.S)[1])


data=payload(doc,'atlas-data')
if args.candidate:
    selection=data['currentSnapshot'].get('assetSelection_sha256')
    assert selection,'Missing asset selection snapshot'
    for rel,expected in selection.items():
        path=(PROJECT/rel).resolve();assert path.is_relative_to(PROJECT)
        assert hashlib.sha256(path.read_bytes()).hexdigest()==expected,('Stale asset selection',rel)
original=payload(sources['motion'][0].read_text(encoding='utf8'),'motion-data')
motion_names = original['motions']
for prefix, label in [('game_', '실제 게임 시간표'), ('replay_', '입력 리플레이')]:
    assert f'{label} {sum(name.startswith(prefix) for name in motion_names)}개' in sections['motion']
assert f'총 {len(motion_names)}항목' in sections['motion']

state_text = sources['states'][0].read_text(encoding='utf8')
current_states = state_text.split(f'<a id="{sources["states"][1]}"></a>', 1)[1]
edges = re.search(r'~~~mermaid\nstateDiagram-v2\n(.*?)\n~~~', current_states, re.S)[1]
assert data['initialState'] == re.search(r'\[\*\] --> (\w+)', edges)[1]
for name, (_, _, actual) in data['states'].items():
    expected = [f'{condition} → {dest}' for dest, condition in re.findall(fr'^\s*{name} --> (\w+): (.+)$', edges, re.M)]
    assert actual == expected, name
    summary = re.search(fr'<th scope="row">{name}</th><td>(.*?)</td>', sections['states'])[1]
    assert summary.replace('<kbd>', '[').replace('</kbd>', ']') == escape(' · '.join(expected)), name
assert any(edge.endswith('→ Combat') and ('[F]' if args.candidate else '[X]') in edge for edge in data['states']['Interact'][2])

materials = sources['materials'][0].read_text(encoding='utf8')
for name in (() if args.candidate else ('Normal', 'Bloom')):
    row = re.search(fr'^\|[ \t]*{name}[ \t]*\|.*?\|([^|\n]+)\|[ \t]*$', materials, re.M)
    assert row is not None, f'Missing material status for {name}'
    status = row[1].strip()
    assert f'<td>{escape(status)}</td>' in sections['materials']
# Legacy comparison counters are separate from the linked current CPU acceptance.
evidence = json.loads((candidate/'verification.json' if args.candidate else sources['evidence'][0]).read_bytes())
summary = sections['evidence'].split('<div class="quick evidence-metrics"',1)[1].split('<article',1)[0]
regression_groups = ('review_regressions','gameplay_r2','gameplay_r3','gameplay_r4','framework_r1')
spin_path = PROJECT/'asset/C/C011_toktogi/3D/framework-r4/spin_interkey_validation.json'
spin = json.loads(spin_path.read_bytes())
assert re.findall(r'<strong>([0-9,]+)</strong>', summary) == [
    str(sum(len(evidence[key]) for key in regression_groups)),
    str(len(evidence['requirement_trace'])),
    f"{sum(side['sampled_poses_2p5ms'] for side in spin.values()):,}",
]
open_png=lambda uri:Image.open(BytesIO(b64decode(uri.split(',')[1]))).convert('RGBA')
count=0
if args.candidate:
    explorer=payload(doc,'behavior-data')
    source_trees={
        tree['code']:tree
        for path in PROJECT.glob('asset/C/*/behavior_tree.json')
        for tree in [json.loads(path.read_bytes())]
    }
    assert {tree['code'] for tree in explorer['trees']}==set(source_trees)
    for tree in explorer['trees']:
        code=tree['code']
        catalog=explorer['catalogs'][code]
        branches=[{k:v for k,v in branch.items() if k!='motion'} for branch in tree['branches']]
        assert branches==source_trees[code]['branches'],code
        assert all(branch['motion']=='' or branch['motion'] in catalog for branch in tree['branches']),code
        for name,clip in catalog.items():
            assert clip['frames'] and all(row[0] in explorer['sheets'] and row[5]>0 for row in clip['frames'])
            if code=='C011':
                track=motion_names[name]['tracks'][clip['view']]
                assert [row[:3]+[row[5]] for row in clip['frames']]==track,name
                assert all(explorer['sheets'][row[0]]==original['atlases'][row[0]]
                           and row[3:5]==[128,128] for row in clip['frames']),name
                count+=len(track)
    assert set(explorer['catalogs']['C011'])==set(motion_names)
    player=explorer['catalogs']['C011']
    flight_previews=[key for key in motion_names if key.startswith('sequence-air_turn_')]
    assert len(flight_previews)==4
    for key in (*flight_previews, 'sequence-transition_flight', 'sequence-transition_elastic_soft',
                'runtime_flight_roll_left', 'runtime_flight_roll_right', 'replay_jump_land'):
        assert not player[key]['loop'],key
    for side in ('left','right'):
        roll=player['runtime_flight_roll_'+side]['frames']
        assert len(roll)==42 and abs(sum(row[5] for row in roll)-330)<1e-6
    jump=player['replay_jump_land']
    trace=motion_names['replay_jump_land']['trace']
    points=jump['trajectory']['points']
    assert points==[row[:2] for row in trace['ticks']]
    assert min(y for _,y in points)<points[0][1]==points[-1][1]==jump['trajectory']['ground_y']
    assert jump['trajectory']['step_ms']==trace['tick_seconds']*1000
    sheet,x,y,width,height,*_=jump['frames'][0]
    with open_png(explorer['sheets'][sheet]) as image:
        with image.crop((x,y,x+width,y+height)) as sprite:
            assert jump['trajectory']['foot_row']==sprite.getbbox()[3]
    assert points[-1][0]>points[0][0]
    assert [name for name,_ in jump['events']]==['발사','착지']
    rolling=[row[6][0]=='flight_roll_right' for row in trace['ticks']]
    assert sum(b and not a for a,b in zip([False,*rolling],rolling))==1
    assert all(b[6][2]>=a[6][2] for a,b in zip(trace['ticks'],trace['ticks'][1:])
               if a[6][0]==b[6][0]=='flight_roll_right')
    phase_order=list(dict.fromkeys(row[-1] for row in jump['frames']))
    phases=['도약 준비','발사','공중제비','하강','착지','접지 · 회복']
    offsets=[phase_order.index(phase) for phase in phases]
    assert offsets==sorted(offsets)
    # C211 must contain the complete source cycle, not half sampled at 24Hz.
    import sys
    from types import SimpleNamespace
    from behavior_section import pack
    sys.path.insert(0,str(game))
    from npc_motion import NpcMotion,SCALE,SPIDER_DIR
    meta=json.loads((PROJECT/'asset'/SPIDER_DIR/'manifest.json').read_bytes())
    clip=explorer['catalogs']['C211']['idle_scan']
    count_rig=meta['clips']['idle_scan']['count'];duration=meta['clips']['idle_scan']['duration']
    assert len(clip['frames'])==count_rig
    assert abs(sum(row[5] for row in clip['frames'])-duration*1000)<1e-6
    renderer=NpcMotion(PROJECT/'asset');images=[]
    for i in range(count_rig):
        frame=Image.new('RGBA',(128,128));actor=SimpleNamespace(code='C211',action='idle_scan',x=64,y=76,direction=1,age=i*duration/count_rig,turn=SimpleNamespace(origin=None,progress=0.),platform=SimpleNamespace(y=76),in_water=False)
        renderer.prepare(actor);renderer.paint(frame,actor,SimpleNamespace(point=lambda x,y:(x,y)));images.append(frame)
    expected,rects=pack(images,lambda image:image.copy(),224)
    actual=open_png(explorer['sheets'][clip['frames'][0][0]])
    assert actual.tobytes()==expected.tobytes()
    assert [row[1:5] for row in clip['frames']]==[list(rect) for rect in rects]
    count+=count_rig
    for image in [*images,actual,expected]:image.close()
    renderer.close()
    # Reassemble the current source poses, with no old PNG bundle dependency.
    import copy
    from behavior_section import preview_data
    rebuilt=preview_data(PROJECT,copy.deepcopy(explorer['trees']),original,sources['motion'][0],lambda image:image.copy())
    for code,catalog in explorer['catalogs'].items():
        if code=='C011':continue
        assert set(catalog)==set(rebuilt['catalogs'][code]),code
        for key,clip in catalog.items():
            expected_clip=json.loads(json.dumps(rebuilt['catalogs'][code][key]))
            assert clip==expected_clip,(code,key,'clock or metadata')
            for sheet_id in {row[0] for row in clip['frames']}:
                actual=open_png(explorer['sheets'][sheet_id]);expected=rebuilt['sheets'][sheet_id]
                assert actual.size==expected.size and actual.tobytes()==expected.tobytes(),(code,key,'pose')
                actual.close()
            count+=len(clip['frames'])
        for key in ('turn_lr','turn_rl'):
            assert abs(sum(row[5] for row in catalog[key]['frames'])-550)<1e-7,(code,key)
        assert len(catalog['camera_360']['frames'])==32,code
    for sheet in rebuilt['sheets'].values():
        if isinstance(sheet,Image.Image):sheet.close()
    frog=explorer['catalogs']['C281']
    for key in ('ground_hop','long_jump','evade_hide','fall_land'):
        clip=frog[key]
        assert not clip['loop'] and clip['events'][-1][0]=='착지'
        assert any(row[-1]=='공중' for row in clip['frames'])
        assert clip['frames'][-1][-1]=='접지 · 복귀'
    bank=frog['bank_exit']['frames']
    assert bank[0][-1]=='유영' and bank[-1][-1]=='접지 · 대기'
    assert abs(sum(row[5] for row in bank[6:-1])-650)<1e-7
    clip_count=sum(map(len,explorer['catalogs'].values()))
else:
    clip_count=len(data['videos'])
    atlas=open_png(data['atlas']);others={}
    for clip in data['videos']:
        source=original['motions'][clip['id']]
        frames=next(iter(source['tracks'].values()))
        assert len(clip['frames'])==len(frames) and clip['events']==source.get('events',[])
        for (tile,ms),(name,x,y,duration) in zip(clip['frames'],frames):
            if name not in others:others[name]=open_png(original['atlases'][name])
            i,j=128*(tile%data['columns']),128*(tile//data['columns'])
            assert ms==duration and atlas.crop((i,j,i+128,j+128)).tobytes()==others[name].crop((x,y,x+128,y+128)).tobytes()
            count+=1
assert {m['file'] for m in data['modules']}==module_files
classes=methods=imports=0
definition_types=(ast.FunctionDef,ast.AsyncFunctionDef)
for module in data['modules']:
    tree=ast.parse((game/module['file']).read_text(encoding='utf8'))
    source_classes=[n for n in tree.body if isinstance(n,ast.ClassDef)]
    assert [(c.name,c.lineno) for c in source_classes]==[(c['name'],c['line']) for c in module['classes']]
    assert [(n.name,n.lineno) for n in tree.body if isinstance(n,definition_types)]==[
        (n['name'],n['line']) for n in module['functions']]
    for c,entry in zip(source_classes,module['classes']):
        assert [(n.name,n.lineno) for n in c.body if isinstance(n,definition_types)]==[
            (n['name'],n['line']) for n in entry['methods']]
        methods+=len(entry['methods'])
    classes+=len(source_classes)
    source_imports=[]
    for n in ast.walk(tree):
        if isinstance(n,ast.ImportFrom) and n.module and not n.level:
            source_imports.append((n.module,n.lineno))
        elif isinstance(n,ast.Import):
            source_imports.extend((a.name,n.lineno) for a in n.names)
    expected=Counter((name.split('.')[0]+'.py',line) for name,line in source_imports
                     if name.split('.')[0]+'.py' in module_files)
    assert expected==Counter((i['file'],i['line']) for i in module['imports']),module['file']
    imports+=len(module['imports'])
refs=[s for node in data['nodes'].values() for s in node['refs']]
for r in refs:
    assert r['symbol'] in (artifact.parent/r['path']).read_text(encoding='utf8').splitlines()[r['line']-1]

print(json.dumps({'verified_static_links':len(parsed.links),'verified_source_lines':len(refs),
                  'verified_modules':len(data['modules']),'classes':classes,'methods':methods,'imports':imports,
                  'pixel_and_timing_matches':count,'clips':clip_count}))
