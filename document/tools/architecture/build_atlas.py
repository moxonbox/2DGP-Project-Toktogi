"""Build the self-contained architecture guide from the project directory."""
from pathlib import Path
from zipfile import ZipFile
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from os.path import relpath
from datetime import datetime, timezone, timedelta
import ast
import argparse
import base64
import json
import re
import hashlib
import sys

from PIL import Image

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('output', nargs='?', type=Path)
parser.add_argument('--project', type=Path, default=HERE.parents[2], help='Project whose code and assets are described.')
parser.add_argument('--candidate', action='store_true', help='Read the published prototype_pico2d candidate, not legacy results.')
parser.add_argument('--reuse-behavior',type=Path,help='Reuse embedded authoring preview without rendering; labels it historical.')
args = parser.parse_args()
PROJECT = args.project.resolve()
DOCUMENT = PROJECT / 'document'
DEST = args.output.resolve() if args.output else DOCUMENT / ('Architecture.html' if args.candidate else 'Architecture_Legacy.html')
SPEC = DOCUMENT / 'markdown/game-design/001_toktogi_game_design_spec.md'


def read_section(path, anchor):
    marker = f'<a id="{anchor}"></a>'
    _, separator, rest = path.read_text(encoding='utf8').partition(marker)
    if not separator:
        raise ValueError(f'Missing section {marker} in {path}')
    heading, _, body = rest.lstrip().partition('\n')
    if not heading.startswith('## '):
        raise ValueError(f'Expected a level 2 heading after {marker} in {path}')
    return re.split(r'^#{1,2} |^<a id="[^"]+"></a>$', body, maxsplit=1, flags=re.M)[0]


def resolve_link(target):
    relative_path, _, anchor = target.partition('#')
    path = (SPEC.parent / relative_path).resolve() if relative_path else SPEC
    if not path.is_relative_to(PROJECT) or not path.is_file():
        raise ValueError(f'Invalid specification link: {target}')
    if anchor:
        read_section(path, anchor)
    return path, anchor


def href(path, anchor=''):
    relative = Path(relpath(path, DOCUMENT)).as_posix()
    return relative + (f'#{anchor}' if anchor else '')


def tables(markdown):
    for block in re.findall(r'^\|.*\|(?:\n\|.*\|)+', markdown, re.M):
        header, separator, *rows = [
            [cell.strip() for cell in line.strip('|').split('|')] for line in block.splitlines()
        ]
        if not rows or len(separator) != len(header) or any(len(row) != len(header) for row in rows):
            raise ValueError(f'Invalid table with header {header}')
        yield header, rows


def keys_html(value):
    return re.sub(r'\[([^\]]+)\]', r'<kbd>\1</kbd>', escape(value))


def html_table(header, rows, *, render=escape):
    columns = ''.join(f'<th scope="col">{escape(text)}</th>' for text in header)
    body = []
    for first, *cells in rows:
        values = ''.join(f'<td>{render(text)}</td>' for text in cells)
        body.append(f'<tr><th scope="row">{render(first)}</th>{values}</tr>')
    return f'<table class="thin"><thead><tr>{columns}</tr></thead><tbody>{"".join(body)}</tbody></table>'


contract = read_section(SPEC, 'atlas-sources')
_, source_rows = next(tables(contract))
sources = {}
for section, link, _ in source_rows:
    match = re.fullmatch(r'\[[^\]]+\]\(([^)]+)\)', link)
    if not match or section in sources:
        raise ValueError(f'Invalid source for HTML section {section}: {link}')
    sources[section] = resolve_link(match[1])
expected_sections = {'architecture', 'framework', 'files', 'controls', 'states', 'motion', 'materials', 'specs', 'evidence'}
if sources.keys() != expected_sections:
    raise ValueError(f'Unexpected or missing HTML sections: {sources.keys() ^ expected_sections}')
if args.candidate:
    candidate = PROJECT / 'toktogi/prototype_pico2d'
    overrides = {'architecture':'main.py', 'files':'main.py',
                 'motion':'ToktogiMotionPreview.html', 'evidence':'acceptance.json'}
    missing = [str(candidate / name) for name in (*overrides.values(), 'build_motion_preview.py', 'verification.json')
               if not (candidate / name).is_file()]
    if missing:
        raise FileNotFoundError('Publish candidate verification and motion HTML first: ' + ', '.join(dict.fromkeys(missing)))
    sources.update((section, (candidate / name, '')) for section, name in overrides.items())
if args.candidate:
    sources['framework']=(sources['framework'][0],'atlas-pico-framework')
else:
    legacy=PROJECT/'toktogi/prototype'
    sources.update((section,(legacy/name,'')) for section,name in {'architecture':'Start-Toktogi.cmd','files':'main.py','motion':'ToktogiMotionPreview.html','evidence':'verification.json'}.items())
    sources['motion']=(PROJECT/'asset/C/C011_toktogi/ToktogiMotionPreview.html','')
    sources['framework']=(sources['framework'][0],'atlas-framework')
    sources['states']=(sources['states'][0],'atlas-legacy-states')
GAME = sources['files'][0].parent
if args.candidate:
    cli=ast.parse((GAME/'main.py').read_text(encoding='utf-8-sig'))
    profile_call=next(n for n in ast.walk(cli) if isinstance(n,ast.Call) and any(isinstance(a,ast.Constant) and a.value=='--profile' for a in n.args))
    profile_choices=ast.literal_eval(next(k.value for k in profile_call.keywords if k.arg=='choices'))
    default_profile=ast.literal_eval(next(k.value for k in profile_call.keywords if k.arg=='default'))
    assert default_profile in profile_choices
    sys.path.insert(0, str(GAME))
    from environment_revision import background_revision
    background = background_revision(PROJECT/'asset')


def extract_json(path, anchor):
    raw = path.read_text(encoding='utf8')
    return json.loads(re.search(fr'<script id="{anchor}" type="application/json">(.*?)</script>', raw, flags=re.S)[1])


def png_uri(img):
    file = BytesIO()
    img.save(file, format='PNG', optimize=True)
    return 'data:image/png;base64,' + base64.b64encode(file.getvalue()).decode('ascii')


motions = extract_json(sources['motion'][0], 'motion-data')
with ZipFile(GAME / 'toktogi_assets.zip') as z:
    base = json.loads(z.read('playable_manifest.json'))
    original_cells = sum(name.endswith('.png') for name in z.namelist())
with ZipFile(GAME / 'toktogi_runtime_poses.zip') as z:
    supplemental = json.loads(z.read('runtime_poses.json'))
    supplement_cells = sum(name.endswith('.png') for name in z.namelist())
# Historical compatibility counters remain separate from current CPU acceptance.
checks = json.loads((GAME/'verification.json' if args.candidate else sources['evidence'][0]).read_bytes())
spin = json.loads((PROJECT / 'asset/C/C011_toktogi/3D/framework-r4/spin_interkey_validation.json').read_bytes())
regression = sum(len(checks[key]) for key in ('review_regressions','gameplay_r2','gameplay_r3','gameplay_r4','framework_r1'))
groups = {
    'main': ('실행', '명령행에서 플레이 또는 회귀 검증을 시작한다.'),
    'app': ('실행', 'Pygame 창, 장면 전환, 단축키와 입력 수명을 관리한다.'),
    'input_clock': ('입력', 'Windows SDL2 큐의 타임스탬프를 보존한다.'),
    'timeline': ('입력', '입력 순번과 120Hz 고정 틱, 캐치업을 처리한다.'),
    'game': ('규칙', '행동·진행 상태, 발사·착지·효과·전환 수명을 관리한다.'),
    'physics': ('규칙', '평면 코스의 Capsule 스윕과 선분·박스 교차를 계산한다.'),
    'course': ('규칙', '발판·먹이·등불·가시·체크포인트·목표 배치를 선언한다.'),
    'motion': ('모션', 'Track 표본 시간, 진입·복귀 경로와 실제 게임 자세를 선택한다.'),
    'replays': ('모션', '대표 입력 네 가지를 Game에 넣어 셀과 사건 시간을 얻는다.'),
    'materials': ('에셋', 'ZIP 잠금, PNG 헤더·마커·참조와 캐시를 관리한다.'),
    'sprite_renderer': ('표시', '5패스 제공자를 받고 재질 모드와 셰이딩 캐시를 제공한다.'),
    'lighting': ('표시', '카메라 Normal·RM·발광을 Pillow CPU 셰이딩으로 계산한다.'),
    'play_view': ('표시', '코스·플레이어·추적광과 접지 그림자를 그린다.'),
    'motion_viewer': ('표시', '모션 검색과 프레임·재질·광원·마커 조작을 그린다.'),
    'pack_assets': ('제작', '원본 아틀라스에서 128px 5패스 셀 ZIP을 생성한다.'),
    'build_motion_preview': ('제작', '원본·보조·게임 시간·리플레이를 독립 HTML에 묶는다.'),
    'verify_prototype': ('검증', '입력 재생·완주와 전 셀 재질 검증을 실행한다.'),
    'verify_requirements': ('검증', 'v2.1 요구 ID에서 현행 프로필에 적용되는 하위 사례를 검사한다.'),
    'verify_regressions': ('검증', '입력 시각·효과·지지·셰이더의 기존 반례를 재실행한다.'),
    'verify_gameplay_r2': ('검증', '손질·착지·보조 셀과 조명 기준을 확인한다.'),
    'verify_gameplay_r3': ('검증', '반전·모서리·목표·입력 포커스 회귀를 확인한다.'),
    'verify_gameplay_r4': ('검증', '탄성 타이밍·조준·도약 전개의 가독성을 확인한다.'),
    'verify_framework': ('검증', 'Q·Z·섭식 전환·코스 재사용·리플레이를 확인한다.'),
}
if args.candidate:
    groups.update({
        'growth': ('규칙', '성공 발사 누적 5단계와 높이·거리 기반 360도 회전 계획을 계산한다.'),
        'verify_growth': ('검증', '5레벨 90개 궤적, 임계값·취소·중단·리셋과 전 구간 지형 도달성을 확인한다.'),
        'app': ('실행', '장면·입력 수명과 Pico2D 백엔드·Pillow 화면을 조립한다.'),
        'world': ('규칙', '두 Level의 안정 객체 키·진행·체크포인트·양방향 경계를 관리한다.'),
        'camera': ('표시', '월드 좌표를 연속 추적하고 공통 화면 좌표로 변환한다.'),
        'environment': ('에셋', '식물 manifest·PNG·충돌 바인딩을 검사하고 지형을 미리 합성한다.'),
        'gpu_renderer': ('표시','기존 재질·팔레트·윤곽을 유지하며 조명·선형 Bloom을 GPU compute로 계산한다.'),
        'gpu_device': ('출력','D3D11 하드웨어 장치·texture·shader·readback과 CPU 프레임 업로드를 소유한다.'),
        'canvas_driver': ('출력','선택형 gpu_canvas의 공유 장치·viewport·배경 두 영역 캐시·UI·32MiB 메모리와 명시 캡처를 조율한다.'),
        'gpu_canvas': ('출력','RGBA8/FP64 즉시 GPU 합성·자원 revision·프레임 전송/연산 상한을 검사한다.'),
        'gpu_frame': ('표시','GPU viewport·텍스처·영역과 연속 Pillow 도형의 어댑터다. pixel read는 명시 QA 경계다.'),
        'canvas_render': ('표시','물/환경 입자의 기존 선형 양자화·가림·표시 순서를 GPU viewport에 연결한다.'),
        'single_device': ('출력','Pico2D의 SDL D3D11 장치 하나를 차용하고 원래 컨텍스트·viewport 상태를 복구한다.'),
        'surface_native': ('규칙','생물학적 물 FX의 인증된 표면 이동 반복문을 기존 네이티브 bridge로 실행한다.'),
        'physics_native': ('규칙','Chipmunk 부위 query를 묶어 실행하며 기하·필터·접촉 순서는 바꾸지 않는다.'),
        'vfx_linear': ('표시','입자별 CPU 선형 계수를 준비하고 각 합성 단계의 양자화 순서를 유지한다.'),
        'vfx_memory': ('검증','물리 현재/후보·렌더 상주의 공유 peak를 사전 예약한다.'),
        'vfx_random': ('규칙','독립 MT19937 스냅샷과 정확한 다섯 난수 표본을 관리한다.'),
        'verify_contact_events': ('검증','이벤트 지연 생성의 begin/stay/end·조회 생략·소유 스냅샷·reset/close를 검사한다.'),
        'verify_landscape_upload': ('검증','배경 가시 영역·알파256종·잘림·입력 거절·공유 전송 상한을 검사한다.'),
        'verify_visibility': ('검증','CPU 밝기·배경 합성의 전체 바이트 조합·Alpha·경계·버퍼 수명을 검사한다.'),
        'verify_gpu': ('검증','전체 3,159셀의 CPU/GPU RGBA·윤곽·눈 발광과 Bloom 음성 대조를 검사한다.'),
        'pico_backend': ('출력', 'Pico2D SDL에서 RGBA 입력·BGRA software 출력·글꼴·좌표·해제를 관리한다.'),
        'geometry': ('표시', 'Pillow 표시에서 사용하는 사각형·원·crop 좌표를 계산한다.'),
        'replays': ('모션', '기존 입력 네 가지와 초기 상태가 기록된 경계 두 가지를 재생한다.'),
        'verify_all': ('검증', 'CPU 관문을 실행하고 실기 인수와 분리한 acceptance.json을 기록한다.'),
        'verify_world': ('검증', '객체 키·지지 동일성·경계·잘못된 월드 배치를 검사한다.'),
        'verify_world_game': ('검증', '기존·두 Level 완주와 대상 효과·경계 행동·재도전을 검사한다.'),
        'verify_replays': ('검증', '경계 기록 재현과 직접 회전·달리기·제동 트랙을 대조한다.'),
        'verify_backend': ('검증', '실제 SDL renderer 업로드·폰트·좌표·자원 해제를 검사한다.'),
        'verify_native_input': ('검증', 'SDL 입력 경로를 검사하며 물리 입력 실기 인수와 구분한다.'),
        'verify_input': ('검증', '시각·입력 순번·세대·취소·IME 모델을 검사한다.'),
        'verify_materials': ('검증', '번들·5패스·Normal 비교·Bloom과 CPU 픽셀 근거를 검사한다.'),
        'verify_environment': ('검증', '식물 에셋과 두 Level 지형 바인딩을 검사한다.'),
        'verify_timeline': ('검증', '120Hz 틱·긴 지연·남은 누적 시간을 검사한다.'),
        'debug_collision': ('표시','F2로 실제 물리 도형과 검수 포즈의 부위 센서를 읽기만 하여 표시한다.'),
        'wind': ('규칙','새 Space DOWN별 독립 난수로 바람을 변경하고 공중 가속도·화살표를 공유한다.'),
        'core_hurt': ('규칙','실제 weighted 몸통·머리 투영을 Capsule2개로 감싸고1px 여유를 둔다.'),
        'combat_shapes': ('규칙','공유 반격 궤적·6px 반경·이동 Hurt 연속 조회와 당시 F2 기록을 제공한다.'),
        'verify_combat_followup': ('검증','정적/연속 C261 반격의 공통 recover/노출종료 후처리와 F2 표시 전용을 검사한다.'),
        'leaf_variants': ('규칙','A13–A15 잎의 기질 접촉·복귀를 관리한다.'),
        'collision_primitives': ('규칙','박스/캡슐 형식 수명을 유지하고 실제 포함 관계로 중첩 센서를 줄인다.'),
        'rig_collision': ('규칙','C261의 투영 정점으로 센서 박스를 만들고 고정 head 그룹으로 겹침을 줄인다.'),
        'verify_collision_primitives': ('검증','점형 투영의 접촉 수명·객체 재사용과 회전 박스 포함을 검사한다.'),
        'physics_backend': ('규칙','native Capsule/convex CCD와 공유 Pymunk Space·동적 잎·SupportRef·부위 접촉 수명을 소유한다.'),
        'collision_profiles': ('에셋','C011 3,159셀·37부위의 잠긴 RLE와 Capsule 후보·정확 손질 교집합을 읽는다.'),
        'rig2d': ('표시','C211 투영 2D 파츠·뷰·소켓·두 마디 IK와 방위 hysteresis를 제공한다.'),
        'rig_player': ('표시','C211 게임 시간·발 고정점·카메라 상대 yaw를 GPU/CPU 포즈에 연결한다.'),
        'weighted_rig': ('표시','C221/C281/C261의 가중 2D 메시·Normal·소켓·포즈 스트림을 복원한다.'),
        'rig_assets': ('에셋','기존 NPC 경로/이벤트/착지 시간을 새 리그에 연결하며 구 PNG 페이지는 읽지 않는다.'),
        'procedural_rig': ('표시','기존 절차 7종의 명시적 파츠·관절·발 지지와 GPU 버퍼를 제공한다.'),
        'rig_preview': ('표시','모션 검수의 독립된 전 종 포즈·재질·8방향 검수. 게임 효과를 실행하지 않는다.'),
        'gpu_rig': ('출력','같은 D3D11 장치에서 파츠 재질·깊이·공통 윤곽·조명·가림·Bloom을 조립한다.'),
        'emission_occlusion': ('표시','세계 전경 coverage를 개체 로컬 발광 seed 마스크로 변환한다.'),
        'verify_enhance': ('검증','전 종 CPU/GPU 직접 대조·8방향 경계·IK·물리 잠금과 최종 배포 관문을 검사한다.'),
        'collision_assets': ('에셋','PNG 부위 coverage의 구멍 보존 형상 생성·sidecar 해시/기하 검사를 담당한다.'),
        'verify_physics_backend': ('검증','query/legacy 상태 정합·접촉 수명·그룹 재등록·상대 개체 구분을 검사한다.'),
        'verify_collision_assets': ('검증','구멍·얇은 기관·형상 예산·중복/자기교차 입력을 검사한다.'),
        'verify_collision_quality': ('검증','대표 105포즈·499부위의 실제 알파 대비 생성 형상을 검사한다.'),
        'pond': ('규칙', '연못 시험 코스와 물고기의 경고·공격·복귀, 회피·반격 판정을 관리한다.'),
        'depth': ('표시','객체 depth·안정 ID 정렬과 표시 Alpha 마스크를 처리한다.'),
        'stage_art': ('에셋','환경과 먼 배경·발판 조명 캐시를 준비한다.'),
        'fungi': ('규칙','기질 부착 인스턴스의 접촉·굽힘·복귀 상태를 고정 틱에서 관리한다.'),
        'fungus_art': ('에셋','버섯 5패스와 양방향 접촉 표본을 읽고 부착점에 고정된 표시 프레임을 준비한다.'),
        'stage_view': ('표시','StageArt·공통 광원·패럴랙스·HUD를 합성한다.'),
        'stage_world': ('규칙','habitat 3Level·대상·포털·광원 연속 정책을 소유한다.'),
        'story_stage': ('표시','Story 시각과 StoryView의 도입·버섯·가림·밝기 합성을 소유한다.'),
        'story_audio': ('출력','storyboard 환경음과 SDL_mixer 수명을 소유한다.'),
        'stage_menu': ('표시','M 메뉴·아트 미리보기·구간 선택을 표시한다.'),
        'verify_audit_fixes': ('검증','공중 E·클립 재생·공격창·자세 연결·준비된 draw·광원 경계를 검사한다.'),
        'verify_motion_html': ('검증','현재 입력 기록과 저장된 두 HTML의 trace·사건을 대조한다.'),
        'verify_native_suite': ('검증','SDL dummy 필수 검사를 별도 프로세스로 실행한다.'),
        'pond_view': ('표시', '시험 연잎·수면과 C261 물고기 Sprite를 그리며 입 마커를 공격 위치에 맞춘다.'),
        'fish_assets': ('에셋', 'C261 gambusia-r04의 8패스 PNG에서 장면에 필요한 Sprite와 입 마커를 읽는다.'),
        'asset_behaviors': ('규칙', '종별 behavior_tree.json의 조건을 평가해 행동 의도를 선택한다.'),
        'habitat_npcs': ('규칙', '10종 NPC의 감지·선회·발사·접촉·착지와 물가 복귀를 갱신한다.'),
        'habitat_fish': ('규칙', 'C261의 표적 감지·몸 기준점 선회·입수와 공격을 갱신한다.'),
        'npc_motion': ('모션', '기본·motion-r03 Sprite를 고르고 이동 거리·접촉 표본을 제공한다.'),
        'motion_extras': ('모션', 'HalfTurn의 550ms 반원과 추가 Sprite·피벗·접촉 지점을 읽는다.'),
        'npc_turn_pose': ('모션', '선회 중 두 다리 그룹의 지지각과 발을 드는 시간을 계산한다.'),
        'npc_procedural': ('모션', '7종 2D NPC의 선회·다리 교대·그물·구기·낙하 자세를 그린다.'),
        'verify_pond': ('검증', '물고기 두 공격의 피격·도약 회피·키 반격·일시정지·재시작을 검사한다.'),
        'verify_pond_view': ('검증', '입 마커·수면 합성과 렌더 중 게임·원본 프레임 보존을 검사한다.'),
        'verify_fish_assets': ('검증', 'C261 프레임·패스·서명·입 마커와 메모리 예산을 검사한다.'),
        'verify_controls': ('검증', 'WASD와 상황별 E의 실제 App 입력 경로를 검사한다.'),
    })
modules = []
module_symbols = {}
definitions = (ast.FunctionDef, ast.AsyncFunctionDef)
for file in sorted(GAME.glob('*.py')):
    text = file.read_text(encoding='utf8')
    group, role = groups.get(file.stem, ('기타', '프로젝트 Python 모듈'))
    tree = ast.parse(text.lstrip('\ufeff'))
    functions = [dict(name=n.name,line=n.lineno) for n in tree.body if isinstance(n, definitions)]
    classes = []
    for n in tree.body:
        if not isinstance(n, ast.ClassDef):
            continue
        methods = [dict(name=m.name,line=m.lineno) for m in n.body if isinstance(m, definitions)]
        fields = [dict(name=m.target.id,line=m.lineno) for m in n.body
                  if isinstance(m, ast.AnnAssign) and isinstance(m.target, ast.Name)]
        classes.append(dict(name=n.name,line=n.lineno,bases=[ast.unparse(b) for b in n.bases],
                            methods=methods,fields=fields))
    local_imports = []
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module and not n.level:
            local_imports.append((n.module, ', '.join(a.name for a in n.names), n.lineno))
        elif isinstance(n, ast.Import):
            local_imports.extend((a.name, a.name, n.lineno) for a in n.names)
    imports = [dict(file=f'{name.split(".")[0]}.py', names=names, line=line)
               for name,names,line in sorted(local_imports,key=lambda item:item[2])
               if (GAME / f'{name.split(".")[0]}.py').is_file()]
    symbols = {item['name']:item['line'] for item in functions+classes}
    for c in classes:
        symbols.update((f"{c['name']}.{member['name']}",member['line']) for member in c['methods']+c['fields'])
    module_symbols[file.name] = symbols
    modules.append(dict(file=file.name,group=group,role=role,lines=len(text.splitlines()),
                        symbols=' '.join(symbols),classes=classes,functions=functions,imports=imports))


def source(file, symbol):
    path = PROJECT / file
    lines = path.read_text(encoding='utf8').splitlines()
    line = next(i for i, text in enumerate(lines,1) if symbol in text)
    return {'path':href(path),'line':line,'symbol':symbol}


def src(name, symbol):
    return source((GAME / f'{name}.py').relative_to(PROJECT).as_posix(), symbol)


def node(title, role, reads, writes, refs):
    return dict(title=title,role=role,reads=reads,writes=writes,refs=refs)


nodes = {
    'entry':node('실행과 장면', '프로그램을 시작하고 플레이와 모션 검수의 입력 대상을 정한다.', '키·마우스·포커스, 실행 인수', 'Game / Viewer 선택, 창과 화면 갱신', [src('main',"if __name__=='__main__'"),src('app','def switch('),src('app','GAME_KEYS=')]),
    'clock':node('입력과 시간', 'SDL2 큐의 입력 시간과 이벤트 순서를 보존해 고정 틱에 전달한다.', 'SDL 타임스탬프, 프레임 경과 시간', '120Hz 논리 틱과 처리할 입력', [src('input_clock','class EventClock'),src('timeline','def advance(')]),
    'rules':node('게임 규칙', '위치·속도와 행동·진행 상태를 갱신하고 bite·hit·launch 같은 효과를 확정한다.', '논리 입력, Course, 접촉 마커', '현재 자세와 게임 사건, 지지면', [src('game','def step('),src('game','def work_tick('),src('game','def launch(')]),
    'motion':node('모션 선택', 'Game이 유지하는 행동·속도·회전에 맞춰 Track의 셀 하나를 고른다.', '현재 상태, 방향, 보행 위상, 제작 시간표', 'clip · view · sample, 보간 없는 픽셀 셀', [src('motion','class Track'),src('motion','class MotionSet'),src('motion','def cell(')]),
    'render':node('화면과 조명', 'PlayView와 Viewer가 같은 재질 렌더러로 128px 셀을 그린다.', '스프라이트 키, 5패스, 카메라 기준 광원', 'Pygame Surface와 최종 화면', [src('play_view','class PlayView'),src('sprite_renderer','class SpriteRenderer'),src('lighting','def shade(')]),
    'course':node('코스와 충돌', '정적 발판의 순수 충돌 계산을 제공한다. 시작과 체크포인트의 지지 자세 및 Capsule 여유를 검사한다.', '발판 박스와 Capsule 위치·속도', '수평 정지점, 바닥·천장 후보, 코스 대상', [src('course','class Course'),src('physics','def capsule_overlaps('),src('physics','def sweep_y(')]),
    'assets':node('에셋 저장소', '기반 ZIP과 보조 ZIP을 열고 SHA256, 서명, 프레임·마커·PNG 헤더를 검사한다.', 'integrated-r5 원본 및 r4 보조 ZIP, source lock', '5패스 셀과 Track, 접지·작업 마커', [src('materials','class Assets'),src('materials','def validate_tracks('),src('motion','def validate_playable(')]),
    'replay':node('검수와 리플레이', '같은 Game의 입력을 120Hz로 재생해 셀 순서와 사건 시간을 수집한다.', '대표 상황과 시각이 붙은 입력, 런타임 모션', '모션 화면의 재질 검수와 HTML의 Sprite 재생', [src('replays','def game_replays('),src('motion_viewer','class Viewer'),src('build_motion_preview','previews=')]),
    'author':node('Blender 제작', '왼쪽·오른쪽 Z의 지지발 목표를 월드 좌표에서 유지하고 5ms마다 본 키를 굽는다.', '원본 리그·카메라·UV·웨이트', '128px 5패스와 앵커, 지오메트리 해시', [source('asset/C/C011_toktogi/3D/framework-r4/build_spin_r4.py','def plan_contacts('),source('asset/C/C011_toktogi/3D/framework-r4/check_saved.py','geometry_hash')]),
}
if args.candidate:
    nodes['rules']['reads'] = '논리 입력, World의 안정 객체 키, 통합 충돌·접촉 마커'
    nodes['rules']['role'] += ' 성공 발사 누적 0/5/12/24/40회로 Lv1–5를 결정하고 일반·탄성·회복 추진력과 공중 회전수를 계산한다.'
    nodes['rules']['refs'].extend([src('growth','def launch_velocity('),src('growth','def flight_plan(')])
    nodes['render'] = node('화면·카메라·출력', 'D3D11 재질·Bloom, CPU SSE2 배경·밝기 합성을 공통 Camera에 결합하고 SDL software/BGRA로 출력한다. Pillow 기준·드라이버 복귀 경로를 보존한다.',
                           '128px 셀·월드 광원·카메라·식물 지형', 'RGBA와 Pico2D 최종 present',
                           [src('play_view','class PlayView'),src('camera','class Camera'),src('pico_backend','class Backend')])
    nodes['course'] = node('월드·충돌', '두 Level을 함께 로드하며 지지 객체와 진행 중 작업을 경계에서 유지한다.',
                           'Course·World·식물 바인딩·Capsule', '지지·효과 대상·level/stage 문맥·체크포인트',
                           [src('world','class World'),src('environment','class Environment'),src('physics','def sweep_y(')])
    nodes['replay']['refs'].append(src('replays','def world_replays('))
    nodes['entry']['role'] = f'기본 {default_profile}. 전체 프로필 {", ".join(profile_choices)}을 조립하고 플레이·[/] 검수·M 메뉴를 전환한다.'
    nodes['rules']['refs'].append(src('pond','class Pond'))
    nodes['rules']['role'] += ' NPC는 센서 스냅샷으로 의도를 선택하고 접촉·취소·복귀를 고정 틱에서 확정한다.'
    nodes['rules']['refs'].extend([src('asset_behaviors','class AssetBehavior'),src('habitat_npcs','class HabitatNpcs'),src('habitat_fish','class HabitatFish')])
    nodes['motion']['role'] += ' NPC는 HalfTurn으로 기본 반원을 550ms에 돌며, 표적 반전 시 현재 진행률부터 되돌아간다. 접촉 방향은 선회 완료 뒤 확정한다.'
    nodes['motion']['refs'].extend([src('motion_extras','class HalfTurn'),src('npc_motion','def walk_distance('),src('habitat_fish','def steer(')])
    nodes['course']['role'] = 'habitat/storyboard는 3Level·10발판, pond_test는 시험 잎 6개, seamless는 두 Level이며 World가 진행·지지를 관리한다.'
    nodes['render']['refs'].extend([src('pond_view','class PondView'),src('gpu_renderer','class GpuSpriteRenderer'),src('gpu_device','class ComputeDevice')])
    nodes['assets']['reads'] = f'C011 3,159셀+collision-r02, A01–A08 environment-r06, A09–A12 fungi-r01, B background-{background}, C211 live-rig-r02, C 10종 weighted-rig-r01, 12개 행동 트리'
    nodes['render']['refs'].append(src('npc_motion','class NpcMotion'))
    nodes['render']['role'] += ' 선택형 gpu_canvas는 배경·리그·물·입자·Bloom을 공유 GPU viewport에 합성한다. auto/gpu/cpu의 기존 경계는 유지한다.'
    nodes['render']['refs'].extend([src('canvas_driver','class CanvasDriver'),src('gpu_canvas','class GpuCanvas'),
                                   src('gpu_frame','class GpuViewport'),src('app','def capture_frame(')])
    nodes['rules']['refs'].append(src('physics_backend','def step_world('))
    nodes['assets']['writes'] = '톡토기 5패스·Track·접촉 마커, 식물 지형, 물고기 Sprite·입 마커'
    nodes['assets']['refs'].extend([src('environment','class Environment'),src('fish_assets','class FishAssets')])
    nodes['assets']['refs'].append(src('motion_extras','class MotionExtras'))
    nodes['assets']['refs'].append(src('fungus_art','def load_fungi('))
    nodes['rules']['role'] += ' A09–A12는 Capsule 접촉으로 양측 굽힘과 0.4초 복귀를 선택하고 재시작에서 반응 상태를 정리한다.'
    nodes['rules']['refs'].append(src('fungi','def step_contacts('))
    nodes['render']['refs'].append(src('fungus_art','class FungusArt'))
    nodes['render']['refs'].append(src('npc_procedural','def paint_procedural('))
    nodes['author']['role'] += ' NPC 4종은 기존 리그에 선회·보행·유영·구기 Action을 추가하고 같은 포즈에서 5패스를 출력한다.'
    nodes['author']['refs'].append(source('asset/C/_production/C_motion_r03/build_motion.py','def bake('))
    if (GAME/'physics_backend.py').is_file():
        nodes['course']['role'] += ' native CCD가 루트 위치를 한 번 확정하며 공유 Space가 잎/제약을 진행한다. 같은 SurfacePose로 지지·표시·먹이·NPC를 연결한다.'
        nodes['course']['refs'].extend([src('physics_backend','class PhysicsBackend'),src('physics_backend','class SupportRef')])
        nodes['assets']['writes'] += ' · C011 전 셀 상세 조회(개체당 최대48형상), 11종 리그와 소켓'
        nodes['author']['role'] += ' 원본 모델/재질을 유지하고 C211 77파츠와 가중3종·절차7종의 2D 리그를 제작한다. 적용/검증 상태는 EnhanceToktogiProgress.md를 따른다.'



if args.candidate:
    nodes['rules']['refs'].extend([src('game','def interaction_command('),src('fungal_launch','class FungalLaunch'),src('presentation_fx','class PresentationFX')])
    nodes['render']['refs'].extend([src('interactive_fungus_art','class InteractiveFungusArt'),src('scene_atmosphere','def profile_at('),src('static_fungi','def bake(')])
    nodes['course']['refs'].append(src('core_hurt','class CoreHurt'))
    nodes['rules']['role'] += ' NPC-r3: 위협·포획해제·회복의 실행 전환과 의미/리그 별칭을 연결한다. NPC 회귀와 CPU/GPU 표현은 통과했으며 60fps·독립 배포는 미인수다.'
    nodes['render']['refs'].extend([src('loading_screen','class LoadingScreen'),src('scene_feedback','class ArrivalScore'),src('depth_fog','def '),src('water_surface','def paint(')])
    nodes['render']['role'] += ' scene-fixes-r1: 로딩 오류 전파, source-over 안내, 도착 점수 갱신, 암흑 0.35초 전환, 수역 윤슬과 64열 잎 캐시. 60fps 및 정식 배포는 보류.'
    nodes['rules']['role'] += ' 공통 E 선택과 A17/A18 잔량·취소·독립 발사체를 관리한다.'
    nodes['render']['role'] += ' A 표시·B14–22 정적 배치·지역 배경·선택 VFX를 합성한다.'

framework = []
objects = ''
for title, entries in re.findall(r'^### ([^\n]+)\n(.*?)(?=^### |\Z)', read_section(*sources['framework']), re.M | re.S):
    header, rows = next(tables(entries))
    if header == ['파일', '심볼', '동작']:
        items = []
        for file, symbol, detail in rows:
            symbols = module_symbols[file]
            line = f' <small>L{symbols[symbol]}</small>' if symbol else ''
            name = escape(symbol or file)
            items.append(f'<li><a href="#files/{escape(file)}"><code>{name}</code></a>{line}<p>{escape(detail)}</p></li>')
        framework.append(f'<article class="panel"><h3>{escape(title)}</h3><ol class="call-flow">{"".join(items)}</ol></article>')
    elif header == ['파일', '객체', '연결되는 객체', '관계'] and not objects:
        items = []
        for file, symbol, related, detail in rows:
            if args.candidate and symbol == 'Game':
                related, detail = 'World · Course · MotionSet · HabitatNpcs · HabitatFish', '안정 지지·대상 키와 NPC 접촉·효과를 고정 틱에서 갱신합니다.'
            if symbol not in module_symbols[file]:
                raise ValueError(f'Unknown object {symbol} in {file}')
            items.append(
                f'<tr><th scope="row"><a href="#files/{escape(file)}"><code>{escape(symbol)}</code></a></th>'
                f'<td><code>{escape(related)}</code></td><td>{escape(detail)}</td></tr>'
            )
        objects = ''.join(items)
    else:
        raise ValueError(f'Unexpected framework table: {title}')
if not (framework and objects):
    raise ValueError('Framework requires call order and object relationships')

play_controls, viewer_controls = tables(read_section(*sources['controls']))
state_path,state_anchor = sources['states']
state_document = read_section(state_path,state_anchor)
if not args.candidate:
    header, rows = play_controls
    play_controls = (header, [(key.replace('[A]', '[←]').replace('[D]', '[→]').replace('[W]', '[↑]').replace('[S]', '[↓]'),
                             '대상 활성화·수집.' if key == '[E]' else detail) for key, detail in rows]
                     + [('[F] / [G]', '먹이 앞 유지 섭식 / 유지 손질. 해제 시 현재 자세부터 복귀한다.')])
    header, rows = viewer_controls
    viewer_controls = (header, [(key, 'Pico2D 검수의 구현 항목. Pygame 원본에서는 제공하지 않는다.'
                                if 'Normal 비교' in key else detail) for key, detail in rows])
(_, state_rows), (_, progress) = tables(state_document)
states = {name: (title, description, []) for name, title, _, description in state_rows}
diagram = re.search(r'^~~~mermaid\nstateDiagram-v2\n(.*?)^~~~', state_document, re.M | re.S)
if not diagram:
    raise ValueError('Missing current Mermaid state diagram')
initial = None
for statement in diagram[1].strip().splitlines():
    match = re.fullmatch(r'\s*(\[\*\]|\w+) --> (\w+)(?:: (.+))?', statement)
    if not match:
        raise ValueError(f'Invalid state transition: {statement}')
    origin, destination, condition = match.groups()
    if destination not in states:
        raise ValueError(f'Unknown destination state: {destination}')
    if origin == '[*]' and initial is None and condition is None:
        initial = destination
    elif origin in states and condition:
        states[origin][2].append(f'{condition} → {destination}')
    else:
        raise ValueError(f'Invalid state transition: {statement}')
if not initial or any(not state[2] for state in states.values()):
    raise ValueError('State diagram requires one initial state and outgoing transitions for every state')
state_buttons = ''.join(
    f'<button class="state-card" type="button" data-state="{escape(name)}" aria-pressed="{str(name == initial).lower()}">'
    f'<b>{escape(name)}</b><small>{escape(label)}</small></button>' for name, _, label, _ in state_rows
)
state_summary = ''.join(
    f'<tr><th scope="row">{escape(name)}</th><td>{" · ".join(map(keys_html, entry[2]))}</td></tr>'
    for name, entry in states.items()
)
state_notes = re.search(r'^> (.+)$', state_document, re.M)
if not state_notes:
    raise ValueError('Missing current state notes')
initial_title, initial_description, initial_edges = states[initial]

frames = {}
videos = []
replays = [
    ('replay_feed_attack','섭식 복귀 → 공격','F 유지 · F UP · X', '재현용으로 시작 발판에 가시 껍질을 배치한 시나리오다.'),
    ('replay_walk_z','보행 → Z → 보행','→ 유지 · Z · → 해제','보행 위상별 제동 후 한 바퀴 돌고 걷기를 이어 간다.'),
    ('replay_q_reverse','Q 재반전','Q · → · ←','현재 회전 중간 포즈를 기준으로 방향을 다시 평가한다.'),
    ('replay_jump_land','도약 → 공중제비 → 착지','Space DOWN · Space UP','기본 코스 시작 발판 x=165에서 다음 발판에 착지한다.'),
    ('game_ground_spin_left','지상 Z · 왼쪽 시작','Z','왼쪽 중립 자세에서 시작해 같은 방향으로 돌아온다.'),
    ('game_ground_spin_right','지상 Z · 오른쪽 시작','Z','오른쪽 중립 자세에서 시작해 같은 방향으로 돌아온다.'),
    ('game_turn_left_right_left','Q · 왼쪽에서 오른쪽','Q','중립 반전 480ms. 서로 다른 지지 자세를 100ms씩 표시한다.'),
    ('game_turn_right_left_right','Q · 오른쪽에서 왼쪽','Q','중립 반전 480ms. 서로 다른 지지 자세를 100ms씩 표시한다.'),
]
if args.candidate:
    sys.path.insert(0, str(GAME))
    from fish_assets import HABITAT_ACTIONS, fish_tracks
    fish_manifest=json.loads((PROJECT/'asset/C/C261_gambusia_holbrooki/2D/gambusia-r04/manifest.json').read_bytes())
    fish_cells=sum(len(fish_manifest['clips'][f'male/{action}/{phase}']['views'][view]['samples'])
                   for action,phase,view in fish_tracks(HABITAT_ACTIONS))
    fish_actions=len({action for action,_,_ in fish_tracks(HABITAT_ACTIONS)})
    replays = [(key, title, keys.replace('F 유지 · F UP · X', 'E 유지 · E UP · X').replace('→', 'D').replace('←', 'A'), detail)
               for key, title, keys, detail in replays]
    replays += [
        ('replay_world_walk_cross','개구리밥 → 연꽃잎 · 보행','→ DOWN · → UP','연결 발판 x=995에서 초기화한 경계 시험이며 전체 완주 기록과 구분한다.'),
        ('replay_world_air_cross','개구리밥 → 연꽃잎 · 공중','→ 유지 · Space DOWN/UP','같은 연결 발판에서 도약한다. World revision·초기 지지·대상 키를 모션 HTML에 기록한다.'),
    ]
tiles = []
for key,title,keys,detail in (replays if not args.candidate else []):
    report = motions['motions'][key]
    sequence = next(iter(report['tracks'].values()))
    sequence_out = []
    for atlas,x,y,ms in sequence:
        if atlas not in frames:
            frames[atlas] = Image.open(BytesIO(base64.b64decode(motions['atlases'][atlas].split(',')[1]))).convert('RGBA')
        image = frames[atlas].crop((x,y,x+128,y+128))
        sequence_out.append([len(tiles), ms])
        tiles.append(image)
    videos.append(dict(id=key,title=title,keys=keys,detail=detail,frames=sequence_out,events=report.get('events',[])))
columns=12
atlas = None
if not args.candidate:
    atlas = Image.new('RGBA',(128*columns,128*((len(tiles)+columns-1)//columns)))
    for i,tile in enumerate(tiles):
        atlas.paste(tile,(128*(i%columns),128*(i//columns)))
hero_track=motions['motions']['idle']['tracks']['right']
name,x,y,_=hero_track[0]
hero_src=Image.open(BytesIO(base64.b64decode(motions['atlases'][name].split(',')[1])))
hero=png_uri(hero_src.crop((x,y,x+128,y+128)))

values = {
    'atlas': png_uri(atlas) if atlas else None, 'columns':columns, 'videos':videos, 'nodes':nodes, 'modules':modules,
    'states': states, 'initialState': initial, 'moduleBase': href(GAME) + '/',
    'profile': 'pico2d-candidate' if args.candidate else 'legacy',
    'sources': {section:href(*ref) for section,ref in sources.items()},
}
template=(HERE/'atlas.template.html').read_text(encoding='utf8')
template = (template.replace('../prototype/', href(GAME)+'/')
            .replace('asset/C/C01_toktogi', 'asset/C/C011_toktogi')
            .replace('markdown/architecture/toktogi_state_machine.md', href(*sources['states']))
            .replace('markdown/architecture/2Dshader.md', href(*sources['materials']))
            .replace('상태 머신 입력표', 'Control 조작·입력표'))
if args.candidate:
    template = re.sub(r'<!-- legacy player -->.*?<!-- /legacy player -->', '', template, flags=re.S)
    template = (template.replace('toktogi/prototype/Start-Toktogi.cmd', 'toktogi/prototype_pico2d/Start-Toktogi.cmd')
                .replace('Course · Capsule', 'World · Course · Capsule')
                .replace('PlayView · Renderer', 'Camera · Pico2D')
                .replace('Pygame 2.6.1', 'Pico2D 1.5.1 · PySDL2 0.9.17')
                .replace('초기화, 입력과 시뮬레이션, 플레이 렌더링, F2 검수의 호출 순서입니다.',
                         '기존 framework-r4 계약을 기준으로 후보의 변경된 호출과 추가 World·Camera·Backend 연결을 표시합니다.')
                .replace(f'{href(GAME)}/PATCH_NOTES.md', href(GAME/'README.md'))
                .replace('r4 변경 기록', '후보 설치·검증 안내'))
spec_map = read_section(*sources['specs'])
spec_cards = []
for heading, entries in re.findall(r'^### ([^\n]+)\n(.*?)(?=^### |\Z)', spec_map, re.M | re.S):
    rows = []
    for entry in entries.splitlines():
        if not entry.strip():
            continue
        match = re.fullmatch(r'- (.*?)\[([^\]]+)\]\(([^)]+)\)(.*)', entry)
        if not match:
            raise ValueError(f'Invalid specification map entry: {entry}')
        before, label, target, after = match.groups()
        link = escape(href(*resolve_link(target)), quote=True)
        rows.append(f'<li>{escape(before)}<a href="{link}">{escape(label)}</a>{escape(after)}</li>')
    if not rows:
        raise ValueError(f'Empty specification section: {heading}')
    spec_cards.append(f'<article class="panel"><h3>{escape(heading)}</h3><ul class="compact">{"".join(rows)}</ul></article>')
if not spec_cards:
    raise ValueError('Empty specification map')

asset_cards = []
asset_inventory = []
for category, label in [('A','상호작용'), ('B','배경'), ('C','캐릭터'), ('E','효과')]:
    rows = []
    for directory in sorted((PROJECT/'asset'/category).glob('*')):
        if not directory.is_dir() or not re.fullmatch(rf'{category}[0-9A-F]+_.+', directory.name):
            continue
        index = directory/'ASSET_INDEX.md'
        detail = sorted((directory/'document').glob('*.md'))
        link = index if index.is_file() else next((p for p in detail if not p.stem.endswith(('_model','_movement'))), detail[0] if detail else None)
        if link is None:
            raise ValueError(f'Asset has no index or specification: {directory}')
        outputs = []
        if any((directory/'3D').rglob('*.blend')):
            outputs.append('Blend')
        if any((directory/'2D').rglob('*.png')):
            outputs.append('PNG')
        status = ' · '.join(outputs) if outputs else '명세'
        for manifest in sorted((directory/'2D').glob('*/manifest.json')):
            metadata=json.loads(manifest.read_bytes())
            if metadata.get('schema')=='toktogi_fungi/1':
                status += ' · '+metadata['revision']+' · Pico2D Habitat 접촉 반응'
            elif metadata.get('schema')=='toktogi.weighted-rig2d/1':
                status += ' · '+metadata['revision']

        if args.candidate and category == 'C' and not outputs and (directory/'behavior_tree.json').is_file():
            status = '명세 · 게임 2D 동작'
        name = escape(directory.name)
        rows.append(f'<tr><th scope="row"><a href="{escape(href(link))}">{name}</a></th><td>{status}</td></tr>')
        asset_inventory.append(dict(folder=directory.relative_to(PROJECT).as_posix(), source=href(link), files=status))
    asset_cards.append(f'<article class="panel"><h3>{category} · {label} {len(rows)}개</h3><table class="thin"><thead><tr><th scope="col">에셋 폴더</th><th scope="col">보관 자료</th></tr></thead><tbody>{"".join(rows)}</tbody></table></article>')
values['assets'] = asset_inventory
if args.candidate:
    combat_source=DOCUMENT/'markdown/game-design/013_toktogi_combat_design_spec.md'
    selection_paths=[GAME/'enhance.source.json',*GAME.glob('toktogi*.source.json'),GAME/'presentation_manifest.json',GAME/'vfx_manifest.json',PROJECT/'asset/A/_pipeline_fungi_r02/runtime_source.json']
    selection_paths.extend((PROJECT/'asset/B/_production').glob('*/backgrounds_*.source.json'))
    selection_paths.extend((PROJECT/'asset/B/_production').glob('*/fungi_*.source.json'))
    selection_paths.extend((PROJECT/'asset/B/_production').glob('*/production_manifest.json'))
    selected=json.loads((GAME/'enhance.source.json').read_bytes())
    selection_paths.extend((GAME/row['path']).resolve()/'manifest.json' for row in selected['rigs'].values())
    selection_hashes={p.relative_to(PROJECT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(selection_paths)) if p.is_file()}
    values['currentSnapshot']={'assetSelection_sha256':selection_hashes,'sourceFiles':len(modules),'source_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in GAME.glob('*.py')},'combatSource':href(combat_source),'combatSpec_sha256':hashlib.sha256(combat_source.read_bytes()).hexdigest(),'behaviorPreviewReused':bool(args.reuse_behavior),'newVfxCandidate':'작업본 설치·기능 검증 / 성능·정식 배포 미인수'}


runtime_profiles = ''
profile_states = ''
profile_evidence = ''
if args.candidate:
    profile_info={
        'storyboard':'Story / StoryView / StoryAudio · 암전·반딧불이·눈뜨기·버섯 · M으로 일반 스테이지 복귀',
        'habitat':'World / StageArt / StageView · 3,120×560·10발판·3Level · A/B/C261 · 세계 조명',
        'predator_test':'PredatorView · C221과 C281의 모션·접촉 마커 검수',
        'pond_test':'Pond / PondView · 시험 잎 6개 · C261 Sprite·입 마커',
        'seamless':'World / Camera / PlayView · 두 Level · A01 개구리밥·A08 연꽃잎 environment-r06',
        'legacy':'기존 단일 코스 Pico2D 비교 · PlayView'}
    assert set(profile_info)==set(profile_choices),'Profile table differs from CLI'
    runtime_profiles=f'<details class="panel"><summary>실행 프로필 · 기본 {default_profile}</summary><div class="tablewrap">'+html_table(
        ['프로필','구성·연결'],[(name+(' · 기본' if name==default_profile else ''),profile_info[name]) for name in profile_choices])+(
        f'</div><p><a href="{href(GAME/"README.md")}">실행 안내</a></p><p>C261 연못 검수는 6동작·72셀을 사용한다. 서식지는 {fish_actions}동작의 좌우 중간 표본 각 12개와 상승·잠수·회피·삼킴의 준비·복귀를 합해 {fish_cells}셀을 읽으며, motion-r03의 선회 34셀을 추가한다.</p></details>')
    profile_states = '<article class="panel"><h3>물고기 공격 상태 · HabitatFish / Pond</h3>' + html_table(
        ['단계','전환·판정'], [
            ['idle · 선회','서식지는 대기·먹이 탐색·유영을 선택한다. 방향이 다르면 550ms 선회를 마친 뒤 공격 또는 회피로 진입한다.'],
            ['warn · 0.65초','서식지는 표층 상승·입끝 노출·뻐끔거림을 잇고, 표적 높이에 따라 snap·breach·잠수를 고른다.'],
            ['attack · 0.64초','입 근접 피격 또는 E/X 반격을 한 번 처리하고 recover 진입.'],
            ['recover · 0.45/0.60초','회피·삼킴은 0.45초, 잠수·재입수는 0.60초다. Pause에서 시간을 고정하고 재시작 시 초기화한다.']]) + (
        f'<p><a href="{href(GAME/"habitat_fish.py")}">HabitatFish 구현</a> · <a href="{href(GAME/"pond.py")}">연못 시험 Pond</a> · <a href="{href(PROJECT/"document/markdown/report/2026-11-28_C_Motion_R03.md")}">모션 r03 적용 기록</a></p></article>')
    evidence_groups = [
        ('게임플레이·입력', [
            ('combat_followup_results.json', 'C261 공통 반격 후처리', '정적/연속·recover/노출종료·F2 표시 전용 · 부분 회귀'),
            ('viewport_collision_r4_results.json', '뷰포트·콜리전 r4', '몸통+1px·연속 조회·Space 바람 · 해당 소스의 focused 결과'),
            ('acceptance.json', 'CPU 통합 검증', '전체 회귀 · A07 접촉·좌우 섭식·공유 잔량·재시작 · food_resources, habitat'),
            ('audit_fixes_results.json', '보완 사항 검증', '공중 E·공격 범위·카메라 경계'),
            ('controls_results.json', 'WASD와 상황별 E', '플레이 조작'),
            ('pond_results.json', '연못 전투', '물고기 피격·회피·반격'),
        ]),
        ('렌더링·성능', [
            ('current_performance_results_paced.json', 'SDL dummy 성능', 'SDL dummy·60Hz 대기·600표본'),
            ('hardware_performance_results_paced.json', 'Windows 하드웨어 성능', '숨김 출력 · 60Hz 대기 · 600표본'),
            ('course_performance_results.json', '전 코스·재생 Bloom', 'NPC·물고기 활성 · 세 구간 완주 · p95 16.7ms/최대 33.4ms 배포 필수'),
            ('gpu_results.json', 'GPU 재질 대조', '팔레트·윤곽·눈 하이라이트·Bloom'),
            ('frame35_working_quality.json', 'GPU Canvas 화면 대조', '선택형 backend · 논리11사례·SDL 1×/2×/3× · 후속 검증 도구 변경은 대조 기록 참조'),
            ('frame35_working_limits.json', '배경 업로드 한도', '알파256종·strided 영역·잘림·입력 거절·32MiB 전송 상한'),
            ('frame35_working_performance.json', 'GPU Canvas 최신 600×2', 'Windows SDL 출력·정상 Organic/Pollen 각600 · 제외0 · 기본 모드와 구분'),
            ('frame35_working_audit.json', '원시 표본·해시 대조', '1200 인덱스·Playing·탁도·백분위 재계산·소스151/에셋1154 정합'),
            ('camera_depth_results.json', '카메라 깊이', '깊이·패럴랙스·준비된 draw'),
            ('pond_view_results.json', '연못 렌더링', '물고기 표시·입 마커·수면 합성'),
        ]),
        ('SDL 실행 경로', [
            ('output_driver_results.json', 'Windows 출력·대체 경로', 'software/BGRA·명시 Direct3D·생성 실패 복귀·RGB/Alpha'),
            ('native_results.json', 'SDL 백엔드 자동 검사', '네이티브 입력·표시 경로'),
            ('native_app_results.json', 'App 네이티브 경로', '실행 프로필과 미리보기'),
        ]),
    ]
    cards = []
    current_source = {path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in GAME.glob('*.py')}
    for title, results in evidence_groups:
        links = []
        for name, label, scope in results:
            result = GAME/name
            if not result.is_file():
                continue
            saved = json.loads(result.read_bytes())
            if saved.get('source_sha256') and saved['source_sha256'] != current_source:
                scope += ' · 코드 갱신 전 기록, 재검증 필요'
            if name=='frame35_working_performance.json':
                for choice,fixture in saved.get('fixtures',{}).items():
                    metrics=fixture.get('metrics',{})
                    scope += f" · {choice}: p95 {metrics.get('p95_ms',float('inf')):.2f}ms / 최대 {metrics.get('max_ms',float('inf')):.2f}ms"
                scope += ' · 60fps 시간 예산 충족' if saved.get('all_budgets_met') else ' · 60fps 시간 예산 미달'
            if 'performance_results' in name:
                phases = json.loads(result.read_bytes()).get('phases', {})
                if phases:
                    passed = sum(phase.get('budget_met') is True if 'budget_met' in phase else
                                 phase.get('p95_ms',float('inf'))<=16.7 and phase.get('max_ms',float('inf'))<=33.4
                                 for phase in phases.values())
                    scope += f' · 기록된 시간 예산 충족 {passed}/{len(phases)}개 장면'
                if name=='course_performance_results.json' and not json.loads(result.read_bytes()).get('passed'):
                    scope += ' · 전 코스 60fps 시간 예산 미달'
            links.append(f'<li><a href="{href(result)}">{escape(label)}</a><small>{escape(scope)}</small></li>')
        if links:
            cards.append(f'<article class="panel evidence-card"><h3>{escape(title)}</h3>'
                         f'<ul class="evidence-resources">{"".join(links)}</ul></article>')
    profile_evidence = '<div class="framework-grid">' + ''.join(cards) + '</div>' if cards else ''
    profile_evidence='<article class="panel"><h3>현재 게시 상태</h3><p>Python '+str(len(modules))+'개 · C221/C261 몸통+1px · Space DOWN별 바람 · C261 공통 반격 후처리. 새 VFX14종·연계3건은 작업본에 설치됐습니다. 기본 환경·선택 효과를 구분하며 성능·정식 배포는 미인수입니다. A17/A18 센서·E 우선순위와 독립 발사체, B 정적 배치는 현행 소스를 따릅니다.</p><p><a href="#states/~combat">전투 도식</a> · <a href="'+href(DOCUMENT/'markdown/report/2026-11-30_CombatFollowup.md')+'">현재 전투 보완</a> · <a href="'+href(DOCUMENT/'markdown/EffectList.md')+'">효과 설계</a></p></article>'+profile_evidence
    profile_evidence='<article class="panel"><h3>새 Hurt 코스 · 기본 GPU 합성 r2</h3><p>실제 F/E/Q/Space 입력으로 새 Hurt 코스 완주 · 기본auto는 지원 시 공유 D3D11 Canvas · 명시 driver/비지원 복귀 · mutable bounds snapshot 캐시. 전체CPU·픽셀 정합은 통과했으며 코스 60fps·정식 배포는 미인수입니다.</p><p><a href="'+href(DOCUMENT/'markdown/report/2026-11-30_CoursePerfR2.md')+'">현재 결과와 제약</a> · <a href="'+href(DOCUMENT/'report/course-perf-r2/summary.json')+'">동일 소스 검증 요약</a></p></article>'+profile_evidence
    profile_evidence='<article class="panel"><h3>격리 검토 후보 · 감지 기반 전투 갱신</h3><p>당시 격리 검증 기록. r7 통합 상태는 최신 결과 참조. 감지/전투 입력 기반 등록 · 실제 조회/F2 전 snapshot 복원 · 6,868틱/후보 전체CPU 통과. NPC CPU 감소와 전체 프레임 성능은 별개이며 코스60fps·기존 대비 개선은 미입증입니다.</p><p><a href="'+href(DOCUMENT/'markdown/report/2026-11-30_CoursePerfR3.md')+'">검토 결과/제약</a> · <a href="'+href(DOCUMENT/'report/course-perf-r3/summary.json')+'">격리 후보 근거</a></p></article>'+profile_evidence
    profile_evidence='<article class="panel"><h3>격리 보완 후보 r4 · 관찰 API와 리그 출력</h3><p>당시 격리 검증 기록. r7 통합 상태는 최신 결과 참조. 불변 F2·raw 관찰 장벽·접촉/입력 경계 · 승인된 공격 갱신 · snapshot 복사와 리그 atlas6회 복사 축소. BT 단독 전체 프레임 이득은 미입증으로 기본 eager이며 기능·성능 상태를 구분합니다.</p><p><a href="'+href(DOCUMENT/'markdown/report/2026-11-30_CoursePerfR4.md')+'">보완 결과</a> · <a href="'+href(DOCUMENT/'report/course-perf-r4/summary.json')+'">최종 후보 근거</a></p></article>'+profile_evidence
    profile_evidence='<article class="panel"><h3>격리 보완 후보 r5 · 리그·가림·초기 지연</h3><p>당시 P188 미적용. 현재 통합 상태는 r7 결과 참조. face 법선/각도 캐시 · 지연 Hurt snapshot · A8 전송75% 축소 · FX 중첩 복제/환경 reset 검사 축소. 기능과 60fps·정식 배포 인수를 구분합니다.</p><p><a href="'+href(DOCUMENT/'markdown/report/2026-11-30_CoursePerfR5.md')+'">보완 결과</a> · <a href="'+href(DOCUMENT/'report/course-perf-r5/summary.json')+'">최종 원시 근거</a></p></article>'+profile_evidence
    profile_evidence='<article class="panel"><h3>격리 보완 후보 r6 · 계측·NPC/FX·용량</h3><p>당시 P188 미적용. 현재 통합 상태는 r7 결과 참조. Bloom 원시600 · 실제 SDL copy/upload · 소유 입력 검증과 FX 내부 복제 후보. 코스60fps 미달·Bloom 통과. 문서·LFS·에셋 뷰어는 갱신했습니다.</p><p><a href="'+href(DOCUMENT/'markdown/report/2026-11-30_CoursePerfR6.md')+'">r6 결과</a> · <a href="'+href(DOCUMENT/'markdown/ImplementationStatus.md')+'">구현/활성/인수 상태</a></p></article>'+profile_evidence
    profile_evidence='<article class="panel"><h3>현재 r8 작업본 · 버섯 안내·장면 VFX</h3><p>191소스 · F1과 독립인 버섯 근접 안내 · CLI V01–V11 선택 · C221 원거리 조회 생략 · Bloom-off ColorOnly · 전경 GPU 캐시 · ctypes 순환 해제. 전체CPU/픽셀/입력 정합 통과, 세 코스60fps 미달·Bloom 통과. 정식배포·runtime커밋은 보류합니다.</p><p><a href="'+href(DOCUMENT/'markdown/report/2026-12-01_OptimizationR7.md')+'">r7 결과</a> · <a href="'+href(DOCUMENT/'report/optimization-r7/summary.json')+'">근거와 후보 SHA</a></p></article>'+profile_evidence
    motion_report = PROJECT/'asset/C/_production/C_motion_r03/runtime_checks.json'
    motion_checks = json.loads(motion_report.read_bytes())
    motion_cells = sum(row['five_pass_frames'] for row in motion_checks.values()
                       if isinstance(row,dict) and 'five_pass_frames' in row)
    profile_evidence += ('<article class="panel evidence-card"><h3>C 모션 r03 검증</h3>'
                         f'<p>4종 추가 {motion_cells}셀 · 11종 NPC 선회 · 10/15/20/30/60fps 표본. '
                         '기본 사선 시점의 게임 진행각 180°와 물리 yaw 114.68°를 구분한다.</p>'
                         f'<p><a href="{href(motion_report)}">표본·픽셀·실행 검증 기록</a> · '
                         f'<a href="{href(PROJECT/"document/markdown/report/2026-11-28_C_Motion_R03.md")}">적용 기록</a></p></article>')
material_table = next(tables(read_section(*sources['materials'])))
if args.candidate:
    material_table = (material_table[0], [
        ['조명','톡토기 5패스의 GPU 셰이딩 · CPU 기준 보존','고정·마우스·이동 광원과 강도','구현'],
        ['Normal','카메라 공간 확산·반사','원본/평탄 비교 및 Normal 보기','구현'],
        ['Emissive','표면 발광 합산','발광 토글·강도','구현'],
        ['Bloom','직접광 발광의 GPU 선형 Bloom','GPU 발광 전용 합성 · 초기 꺼짐','플레이/모션 검수 구현']])
body={
    'STYLE':(HERE/'atlas.css').read_text(encoding='utf8').replace(
        'PRETENDARD_WOFF', base64.b64encode((HERE/'PretendardVariable.woff').read_bytes()).decode('ascii')),
    'FONT_LICENSE':(HERE/'Pretendard-LICENSE.txt').read_text(encoding='utf8'),
    'DATA':json.dumps(values,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c'),
    'HERO':hero,
    'MOTIONS':str(len(motions['motions'])), 'CLIPS':str(len(base['clips'])),
    'SEQUENCES':str(len(base['sequence_previews'])),'PROFILES':str(len(supplemental['profiles'])),
    'CELLS':f'{original_cells+supplement_cells:,}', 'ORIGINAL':f'{original_cells:,}', 'SUPPLEMENTAL':str(supplement_cells),
    'MODULES':str(len(modules)),'REGRESSION':str(regression),
    'REQUIREMENTS':str(len(checks['requirement_trace'])),
    'FRAMEWORK':''.join(framework),
    **{f'SOURCE_{section.upper()}':escape(href(*ref), quote=True) for section, ref in sources.items()},
    'OBJECTS':objects,
    'PLAY_CONTROLS':html_table(*play_controls, render=keys_html),
    'VIEWER_CONTROLS':html_table(*viewer_controls, render=keys_html),
    'STATES':state_buttons,
    'STATE_NAME':escape(f'{initial} · {initial_title}'),
    'STATE_DETAIL':keys_html(initial_description),
    'STATE_EDGES':''.join(f'<li>{keys_html(edge)}</li>' for edge in initial_edges),
    'STATE_SUMMARY':state_summary,
    'ACTION_COUNT':str(len(states)),
    'PROGRESS_COUNT':str(len(progress)),
    'PROGRESS_STATES':''.join(f'<div><b>{escape(name)}</b><p>{keys_html(description)}</p></div>' for name, description in progress),
    'STATE_NOTES':keys_html(state_notes[1]),
    'MATERIAL_STATUS':html_table(*next(tables(read_section(*sources['materials']))),
                                 render=lambda value: re.sub(r'`([^`]+)`', r'<kbd>\1</kbd>', escape(value))),
    'GAME_TIMELINES':str(sum(key.startswith('game_') for key in motions['motions'])),
    'REPLAYS':str(sum(key.startswith('replay_') for key in motions['motions'])),
    'LAUNCHES':str(checks['input_replay']['launches']),
    'ELASTIC_LAUNCHES':str(checks['input_replay']['elastic_launches']),
    'SPEC_CARDS':''.join(spec_cards),
    'ASSET_CARDS':''.join(asset_cards), 'ASSET_COUNT':str(len(asset_inventory)),
    'PROFILE_CARDS':runtime_profiles, 'PROFILE_STATES':profile_states, 'PROFILE_EVIDENCE':profile_evidence,
    'COMPARISON_EVIDENCE':escape(href(GAME/'verification.json')),
    'EVIDENCE_PROFILE': 'Pico2D · 저장된 결과' if args.candidate else 'Pygame framework-r4 · 보관 결과',
    'EVIDENCE_REPLAY': 'Pico2D의 legacy 비교 프로필에서 기록했습니다.' if args.candidate
                       else 'Pygame framework-r4의 기본 코스 검증 기록입니다.',
    'EVIDENCE_SCOPE': '실제 키·IME·DPI·오디오 및 물리 모니터 인수는 별도입니다.' if args.candidate
                      else '실기기 입력 지연과 물리 모니터 표시는 별도 검증 항목입니다.',
    'BUILD_LABEL':('PICO2D · ' if args.candidate else 'PYGAME FRAMEWORK-R4 · ') + datetime.now(timezone(timedelta(hours=9))).strftime('%Y.%m.%d'),
    'PROFILE_NOTE':('Pico2D의 실행 프로필·WASD·상황별 E를 반영합니다. 상태 전이와 표시 셀은 현행 Control·상태 머신 명세 기준입니다.' if args.candidate else 'Pygame 원본의 방향키·E/F/G를 표시합니다. Pico2D 실행 구조는 별도 구조도에서 확인할 수 있습니다.'),
    'WALK_KEYS':keys_html('[A] [D]' if args.candidate else '[←] [→]'),
    'RUNTIME_PATH':escape(GAME.relative_to(PROJECT).as_posix()+'/'),
    'FILE_OPTIONS':''.join(f'<option value="{m["file"]}">{m["file"]}</option>' for m in modules),
    'DURATION':str(checks['input_replay']['seconds']),
    'NATIVE':f"{sum(v['sampled_poses_2p5ms'] for v in spin.values()):,}",
    'OPTIONS':''.join(f'<option value="{escape(t[0])}">{escape(t[1])}</option>' for t in replays),
}
body['BEHAVIOR_TITLE'] = '행동 구조' if args.candidate else '모션 구조'
body['MOTION_HEADING'] = '' if args.candidate else ('<div class="section-head"><h2 id="motion-title">모션 구조</h2>'
                                                     '<span class="eyebrow">Track · 128px · NEAREST</span></div>')
body['COMBAT_SECTION']=(HERE/'combat_section.html').read_text(encoding='utf8') if args.candidate else '<p>현행 Pico2D 전투는 최신 구조도의 상태 머신·전투 탭을 참조하세요.</p>'
body['BEHAVIOR_SECTION'] = ''
if args.candidate:
    from behavior_section import section
    body['BEHAVIOR_SECTION'] = section(PROJECT, href, motions, sources['motion'][0], png_uri, reuse=args.reuse_behavior)
    body['STYLE'] += '\n' + (HERE/'behavior_section.css').read_text(encoding='utf8')
peer=DOCUMENT/('Architecture_Legacy.html' if args.candidate else 'Architecture.html')
body['PEER_LINK']=''
if peer.resolve()==DEST:
    raise ValueError(f'Output would overwrite the comparison profile: {peer}')
if peer.is_file():
    if extract_json(peer,'atlas-data')['profile']!=('legacy' if args.candidate else 'pico2d-candidate'):
        raise ValueError(f'Wrong architecture profile for comparison link: {peer}')
    label='Pygame 원본 구조' if args.candidate else 'Pico2D 최신 실행 구조'
    body['PEER_LINK']=f'<a href="{peer.name}">{label}</a>'
body['MATERIAL_STATUS'] = html_table(*material_table, render=lambda value: re.sub(r'`([^`]+)`', r'<kbd>\1</kbd>', escape(value)))
document=re.sub(r'@@([A-Z_]+)@@',lambda m:body[m[1]],template)
assert not re.search(r'@@[A-Z_]+@@',document)

class Audit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.sections, self.links = set(), set(), []

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if identifier := attributes.get('id'):
            if identifier in self.ids:
                raise ValueError(f'Duplicate generated ID: {identifier}')
            self.ids.add(identifier)
            if tag == 'section':
                self.sections.add(identifier)
        if tag == 'a' and 'href' in attributes:
            self.links.append(attributes['href'])
        if 'src' in attributes and not attributes['src'].startswith('data:image/'):
            raise ValueError('Generated media must be embedded.')

audit = Audit()
audit.feed(document)
if audit.sections != expected_sections:
    raise ValueError('Generated sections differ from the nine source IDs.')
for target in audit.links:
    path, _, anchor = target.partition('#')
    if path:
        linked = (DOCUMENT/path).resolve()
        if not linked.is_file():
            raise ValueError(f'Broken generated source link: {target}')
        if anchor and linked.suffix == '.md' and f'<a id="{anchor}"></a>' not in linked.read_text(encoding='utf8'):
            raise ValueError(f'Broken generated Markdown anchor: {target}')
    elif '/~' in anchor:
        section_name,detail_name=anchor.split('/~',1)
        if section_name not in audit.sections or section_name+'-'+detail_name not in audit.ids:raise ValueError('Unknown detail route: '+target)
    elif anchor.startswith('files/'):
        if anchor[6:] not in module_symbols:
            raise ValueError(f'Unknown module link: {target}')
    elif anchor not in audit.ids:
        raise ValueError(f'Broken generated section link: {target}')
if args.candidate:
    document=document.replace('</body>','<script data-combat-diagram>\n'+(HERE/'combat_section.js').read_text(encoding='utf8')+'\n</script></body>')
    document=document.replace('F2 검수','/ 모션 검수').replace('게임 F2','게임 / 검수').replace('<kbd>F2</kbd> 검수','<kbd>/</kbd> 검수 · <kbd>F2</kbd> 콜리전').replace('F2 · HTML','/ 검수 · HTML')
    document=document.replace('플레이와 F2가','플레이와 / 검수가').replace('F2는 고정·마우스','/ 검수는 고정·마우스').replace('F2 Normal 비교','/ 검수 Normal 비교')
DEST.write_text(document,encoding='utf8')
print(f'{DEST} | {values["profile"]} | {DEST.stat().st_size:,} bytes | {len(modules)} modules | {len(tiles)} legacy preview cells | {len(audit.links)} checked links')
