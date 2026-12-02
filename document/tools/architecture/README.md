# Published snapshot scope

The [Pico2D architecture snapshot](../../Architecture.html) shows design views and historical observations. Links to unpublished working-copy artifacts are disabled. The three Node tests exercise the published HTML. Full regeneration requires the authoring tree and is not supported by the public checkout alone. Earlier published HTML files are retained.

# 톡토기 구조도 생성

## 2026-11-30 현행 HTML 갱신

- 현행 조작은 `/` 모션 검수, `F1` 정보, `F2` 콜리전이다. 아래 과거 제작 절의 F2 검수 표기는 저장 당시 설명이다.
- 상태 머신의 `전투` 상세 탭(`#states/~combat`)은 현행 전투 명세와 공통 C261 반격 후처리를 표현한다. 시간 슬라이더는 명세 탐색용이며 게임을 실행하지 않는다.
- 게임·GPU 검증 슬롯이 다른 작업에 있으면 `--reuse-behavior document/Architecture.html`로 기존 모션 영상·관측 기록을 재사용할 수 있다. 조건·소스 관계는 현재 문서에서 읽고, 재사용 영상은 과거 표본으로 표시한다. 최신 렌더·재생 검증으로 승계하지 않는다.

```powershell
toktogi/prototype_pico2d/.venv/Scripts/python.exe -B document/tools/architecture/build_atlas.py --candidate --reuse-behavior document/Architecture.html
node document/tools/architecture/verify_interactions.cjs document/Architecture.html
node document/tools/architecture/verify_behavior.cjs document/Architecture.html
node document/tools/architecture/verify_combat_diagram.cjs document/Architecture.html
```

위 Node 검사는 합성 DOM 검사다. 실제 브라우저 배치·게임·GPU·성능 인수를 대신하지 않는다. 새 렌더가 필요하면 전용 슬롯에서 `--reuse-behavior` 없이 생성하고 기존 렌더 검증기를 실행한다.

프로젝트 루트에서 Python 3.11 이상으로 실행한다. Pico2D 후보는 기존 게임 가상환경의 Pillow·PyTrees와 모션 로더를 사용한다. 생성기는 게임 창·SDL·Blender를 시작하지 않는다. 기존 출력과 Pico2D 후보를 별도 파일로 만든다.

```powershell
python -m pip install Pillow==13.0.0
python document/tools/architecture/build_atlas.py
```

기본 입력은 `toktogi/prototype/`의 코드·두 ZIP·`verification.json`과 기존 모션 HTML이다. 비교용 기본 출력은 `document/Architecture_Legacy.html`이다. 생성 중 9개 원본 ID, Control의 두 표, 상태 머신 앵커·Mermaid 전이, 심볼·소스 위치, 출력 링크·중복 ID·삽입 미디어를 검사한다. 오류가 있으면 결과 파일을 쓰기 전에 실패한다.

## Pico2D 후보

후보 코드·두 ZIP·잠금·환경 에셋을 먼저 프로젝트에 게시한다. 아래 명령은 후보의 검증 결과와 모션 HTML을 만든 뒤 구조도를 생성한다. 의존성 설치는 명시적으로 실행하며 생성기가 자동 설치하지 않는다.

```powershell
python -m venv toktogi/prototype_pico2d/.venv
toktogi/prototype_pico2d/.venv/Scripts/python.exe -m pip install -r toktogi/prototype_pico2d/requirements.txt
toktogi/prototype_pico2d/.venv/Scripts/python.exe toktogi/prototype_pico2d/main.py --verify
toktogi/prototype_pico2d/.venv/Scripts/python.exe toktogi/prototype_pico2d/build_motion_preview.py asset/C/C011_toktogi/2D/integrated-r5 toktogi/prototype_pico2d/ToktogiMotionPreview.html
toktogi/prototype_pico2d/.venv/Scripts/python.exe document/tools/architecture/build_atlas.py --candidate
```

`--candidate`는 실행·Python 파일·모션·검증 원본을 `toktogi/prototype_pico2d/`로 바꾸며 `document/Architecture.html`을 출력한다. 선택 출력 경로는 첫 위치 인수로 지정한다. `verification.json`, `ToktogiMotionPreview.html`, `build_motion_preview.py`가 없으면 누락 경로를 출력하고 중단한다. 과거 결과를 후보 결과로 대체하지 않는다.

후보 화면은 실제 CLI의 다섯 프로필과 기본 storyboard, StoryView/StageView/PondView 상속, M 메뉴·Depth·광원을 표시한다. WASD·상황별 E와 물고기 공격 상태를 후보 소스에 맞춰 표시한다. Pygame 원본 화면은 방향키·E/F/G를 사용한다. A/B/C/E 에셋 폴더의 색인·명세와 Blend·PNG 존재를 매번 읽으며 파일 존재와 게임 연결·검수 완료를 구별한다.

후보 화면은 World·Camera·Environment·Pico2D Backend·추가 검증 모듈과 경계 리플레이 두 항목을 표시한다. 기본 코스 회귀 수치는 후보의 legacy 비교 프로필이다. 두 Level 완주·경계·대상 상태 근거는 후보 `acceptance.json`의 `world_game`·`replays`에 있으며 파일이 게시된 경우 링크한다. 저장된 Blender 자세 측정은 기존 제작 근거로 유지한다. CPU 검사와 구조도 생성은 실제 키·IME·DPI·물리 모니터 인수 합격을 뜻하지 않는다.

## 원본 계약과 보존 범위

[통합 게임 기획 명세](../../markdown/game-design/001_toktogi_game_design_spec.md#atlas-sources)의 9개 ID(`architecture`, `framework`, `files`, `controls`, `states`, `motion`, `materials`, `specs`, `evidence`)를 유지한다. Markdown 절은 2단계 제목 앞의 `<a id="절-ID"></a>`로 참조한다.

호출·객체 관계는 framework-r4 표를 읽고 후보 변경 책임을 별도로 반영한다. 조작은 [Control](../../markdown/Control.md#atlas-controls)의 플레이/F2 두 표, 상태 상세는 [상태 머신](../../markdown/game-design/toktogi_state_machine.md#atlas-states)의 표와 Mermaid 전이를 사용한다. 모션 수·셀·사건 시간은 선택한 모션 HTML, 재질 상태는 셰이더 명세, 모듈·import·정의 줄 번호는 선택한 런타임 소스에서 읽는다.

레이아웃은 같은 폴더의 `atlas.template.html`과 `atlas.css`를 사용한다. 출력 HTML의 미디어는 자체 포함이며 소스 링크는 `document/`에 배치했을 때 연결된다. 다른 폴더 출력은 검토용 사본이다. 생성 HTML을 직접 수정하지 않는다.

`python document/tools/architecture/verify_atlas.py --candidate`는 후보의 소스 링크와 128px 셀·시간을 대조한다. 아래 Node 검사는 DOM 대역으로 페이지 탐색·객체 선택·검색·상태를 확인한다. 트리 스크롤과 폭 조절은 브라우저에서 별도로 확인한다.

```powershell
node document/tools/architecture/verify_interactions.cjs document/Architecture.html
```

2026-11-19: 현행 구조 원본은 framework의 `atlas-pico-framework`다. 실제 main.py의 choices/default와 프로필 표를 대조한다. 현행 두 출력은 아래처럼 생성한다. 생성기는 자동 검사를 실행하지 않으므로 CPU·SDL dummy·HTML 관문을 먼저 완료한다.

```powershell
toktogi/prototype_pico2d/.venv/Scripts/python.exe document/tools/architecture/build_atlas.py --candidate
toktogi/prototype_pico2d/.venv/Scripts/python.exe document/tools/architecture/build_atlas.py document/Architecture.html --candidate
```


### 구조도와 검증 페이지

공통 스타일은 `atlas.css`에서 관리합니다. 문서 카드와 작업 패널, 작은 조작부에 각각 공통 모서리 반경을 적용합니다. 페이지 제목·카드 제목·본문·보조 정보에는 같은 글자 계층을 적용합니다. 모바일은 카드 내부와 카드 사이 여백을 줄입니다.

전체 구조에서 노드를 선택하면 역할을 표시합니다. 입출력과 구현 소스는 노드 상세에서 펼칩니다. 도식의 색상과 각 화살표 설명은 도식 아래 안내에 있습니다. 상태 머신의 전체 전이표와 예외도 필요한 때 펼칠 수 있습니다.

검증 페이지의 요약에는 저장된 회귀 검사 수치와 확인 범위를 표시합니다. 실행·성능 탭에는 CPU 통합, SDL, 렌더링과 계측 결과가 있습니다. 제작·명세 탭에서 Blender 측정과 설계 원문을 확인합니다.

### 행동 구조 탐색기

프레임워크, Python 파일, 단축키, 재질 페이지에는 제목 아래에 상세 탭이 있습니다. 방향키·Home·End로 탭을 바꿀 수 있습니다. 상세 탭 주소와 브라우저 뒤로·앞으로 이동을 지원합니다. 모듈 직접 링크는 해당 파일의 관계 탭을 엽니다.

행동 Preview의 큰 화면에서는 두 열을 각각 스크롤합니다. 카드 바깥의 가로 구분선으로 두 열의 높이를 조절합니다. 전체 화면에서는 구분선이 아래쪽에 붙어 있습니다. 위·아래 방향키와 Home·End로 높이를 바꿀 수 있으며 두 번 클릭하면 자동 높이로 돌아갑니다.

행동 트리와 모션 표시 영역은 각각 16:9입니다. 탐색 버튼과 재생 버튼은 두 표시 영역 위의 같은 높이에 배치합니다. 트리에서 표시 영역보다 긴 내용은 내부에서 스크롤할 수 있습니다.

`prototype.html`의 고정 헤더, 본문 최대 폭 1,400px, 본문 좌우 여백 36px, Pretendard 16px 본문과 27–40px 섹션 제목을 적용했습니다. 큰 화면에서는 검은 분류 탭 아래에 해당 페이지를 표시하고, 작은 화면에서는 같은 분류를 페이지 선택 상자에 표시합니다. 요약 카드 높이는 첫 화면에 전체 구조 도식이 보이도록 조정했습니다. 에디터 작업면은 요약 카드와 같은 세이지색 `--sage`를 사용합니다.

후보 구조도는 각 C 에셋의 `behavior_tree.json`과 서식지 검증 기록을 읽습니다. 행동 노드나 모션을 선택하면 두 열의 선택 상태가 연동됩니다. 조건 시험은 왼쪽부터 처음 충족한 행동을 선택합니다. Selector 아래에 각 Sequence의 Guard·Action이 표시됩니다. 미리보기 아래에는 선택 출처와 시험 의도가 표시됩니다. 같은 모션을 다시 고르면 재생 위치를 유지합니다.

범례 아래 노드 검색에 초점을 두면 분기 목록이 열립니다. 위·아래 방향키로 결과를 탐색하고 Enter로 선택하거나 Esc로 닫습니다. 트리 노드나 검색 결과를 선택하면 연결 모션이 반복 재생됩니다. 좁은 화면에서는 미리보기로 전환해 재생합니다.

구분선을 드래그하거나 포커스 후 좌우 방향키로 폭을 조절합니다. Home·End는 범위 끝으로 이동하며 두 번 클릭하면 기본 비율로 돌아갑니다. 좁은 화면에서는 상단 버튼으로 트리와 미리보기를 전환합니다. Selector와 선택 분기 번호는 가로 스크롤 영역 밖에 표시합니다.

그래프에서 좌우 방향키와 Home·End는 포커스를 옮기며 Enter나 Space로 행동을 선택합니다. ‘선택 위치’는 현재 미리보기의 행동으로 포커스를 돌립니다. 모바일에서는 미리보기를 닫으면 현재 프레임에서 일시정지합니다.

기록을 연 뒤 수동 모션이나 시험 결과로 옮겨도 같은 기록의 의도와 실행을 다시 열 수 있습니다. 센서를 편집하거나 에셋을 바꾸면 기록 선택이 해제됩니다. 기록의 초 단위 값은 게임 장면에서 관측한 시각입니다. 미리보기는 선택 행동에 연결된 클립의 재생 위치를 사용합니다.

톡토기는 원본 타임라인을 한 방향씩 사용합니다. C221·C281·C261은 제작 Sprite, 다른 NPC 행동은 게임 렌더러의 고정 위치 샘플을 사용합니다. 프레임 이미지는 HTML에 포함합니다. 전체 방향·재질 검수는 각 에셋의 원본 프리뷰에서 확인할 수 있습니다.


전체 구조 지표에서 모션과 Python 모듈로 이동할 수 있습니다. 에셋은 폴더명·분류·파일 종류로, 명세서는 제목·문서 분류로 검색합니다. 재질·조명 조작은 게임 F2에서 실행합니다. `PretendardVariable.woff`와 `Pretendard-LICENSE.txt`는 두 출력 HTML에 함께 내장됩니다.

### 행동 Preview 후속 검증
- C211 idle_scan은 manifest의 24셀·2초 전체를 사용한다. verify_atlas.py --candidate는 이 24셀의 픽셀·순서·재생 시간을 대조한다.
- `node document/tools/architecture/verify_behavior.cjs document/Architecture.html`은 실제 배포 type=module 스크립트를 실행한다. 검색·IME 중 Enter·반복 재생·같은 모션 위치·조건/실행/수동·가로/세로 구분선·전체 화면·모바일 전환 6묶음을 검사한다.
- 합성 DOM 관문이다. 실제 브라우저 렌더링·터치·모바일 시각 인수를 뜻하지 않는다. 기존 verify_interactions.cjs 9묶음과 함께 실행한다.



### 2026-11-28 C 모션 r03

후보의 행동 미리보기는 현행 NpcMotion과 FishAssets에서 읽는다. C211 추가 8동작, C221 보행 주기, C281 유영·물가 복귀, NPC 11종의 양방향 선회를 포함한다. 선회는 17표본·550ms이고 게임 진행각 180°를 사선 호환 시점 사이에 매핑한다. 물리 yaw는 약 114.68°다. C261 일반 동작은 제작 시간표를 표시하며 준비/복귀는 게임에 연결된 4동작에 포함한다.

장면 검증으로 실행 기록을 먼저 갱신한다.

```powershell
toktogi/prototype_pico2d/.venv/Scripts/python.exe -B toktogi/prototype_pico2d/verify_npc_scene.py --trace document/tools/architecture/habitat_behavior_trace.json
toktogi/prototype_pico2d/.venv/Scripts/python.exe -B document/tools/architecture/build_atlas.py --candidate
toktogi/prototype_pico2d/.venv/Scripts/python.exe -B document/tools/architecture/verify_atlas.py --candidate
node document/tools/architecture/verify_interactions.cjs document/Architecture.html
node document/tools/architecture/verify_behavior.cjs document/Architecture.html
```

작업 사본에서는 생성기의 `--project <프로젝트>`와 검증기의 `--project <프로젝트> --input <검토 HTML>`을 사용한다. 링크는 게시 위치인 `document/`를 기준으로 검증한다. 출력의 저장 검증 기록은 소스 해시가 현행 코드와 다르면 재검증 필요로 표시한다. 원본 링크·모듈 줄 번호·Sprite 픽셀·재생 시간은 생성 시점에 대조한다.

### 서식지 통합 · 2026-11-28
후보의 현행 인수 원본은 acceptance.json이다. verification.json은 기존 비교 프로필의 카운터를 읽는 별도 입력이며 전체 인수 링크를 대체하지 않는다. 명세서 지도에서 HabitatIntegration·AssetEdible·AssetPlacement·HabitatStage를 읽는다. A/B 십진수 폴더와 미제작 신규 객체 상태를 매번 다시 수집한다.


### frame35 선택형 GPU 화면 경로
- `canvas_driver`·`gpu_canvas`·`gpu_frame`·공유 장치/네이티브 보조 모듈을 역할·소스 관계에 포함한다. 기본 렌더 모드는 바꾸지 않는다.
- 최신 600×2는 검증 페이지의 별도 기록이다. p95/최대 미달을 표시하며 이전 CPU/성능 PASS를 새 소스로 재서명하지 않는다. [설계/근거](../../markdown/GPUCanvas.md)를 참조한다.

### C011 점프 미리보기 · 2026-11-30

- 행동 그래프의 `jump`는 게임 입력 리플레이의 발사·공중제비·하강·착지·회복을 표시한다. 120Hz 위치 기록으로 도약 궤적을 재현하고, 대기 자세의 발끝에 접지 기준선을 맞춘다.
- 좌우 게임 공중제비는 각 42포즈·330ms다. 공중 회전과 도약 전환 미리보기는 한 번 재생하고 마지막 프레임에서 멈춘다.
