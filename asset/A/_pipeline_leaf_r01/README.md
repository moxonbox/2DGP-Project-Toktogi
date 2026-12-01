# A13–A15 잎 변형 · leaf-r01

2026-11-29. A13 좀개구리밥/B12, A14 생이가래/B04, A15 갈대 잎/B07. GPT Image 6면, Blender MCP 모델·재질·Shape Key, 회전 12방향·좌우 접촉·복귀를 제작했다. 360°는 0°를 참조한다. 3종 270셀·1,350패스다.

[회전 미리보기](rotation_overview.png) · [서식지 배치](habitat_preview.png) · [출력 검사](output_validation.json) · [게임 검사](runtime_validation.json) · [설치 후 검사](installed_game_validation.json)

서식지 플랫폼 3은 A13/yaw030, 5는 A14/yaw150, 7은 A15/yaw030이다. 기존 보행 지지선·간격·종류와 음식의 기질을 유지한다. 반응은 잎 가장자리와 수중 부위의 시각 변형이다. 고정 콜라이더와 중앙 지지선을 유지하며 물리 부력·섭식·산란·피해를 추가하지 않는다.

출력의 해시·여백·Normal·Alpha와 좌우 접촉/복귀·정지·재시작·12방향 로딩을 검증한다. Blender 파일은 저장 후 재개방해 정순/역순/반복 seek와 정지 복귀를 확인했다. [GPU 재질 표본](gpu_validation.json)은 128px로 Nearest 축소한 36표본의 D3D/CPU 대조다. 큰 잎의 실제 게임 출력은 서식지 사전 조명·Canvas 이미지 경로를 사용한다. 전체 코스 성능·정식 배포 관문은 별도이며 과거 합격 해시를 갱신하지 않는다.

생성 프롬프트·참조 역할·패널 해시는 각 sheet/gpt_image_r01/generation.json에 있다. A15는 생성 격자 오차를 패널 평행 이동·여백 자르기로 교정했다. 생물 mm와 화면용 BU·px는 별개다.

외부 source_B 경로는 최초 제작 provenance다. build_assets.py는 specs.json의 source_blend를 해당 프로젝트의 B 원본 경로로 지정하면 재실행할 수 있다. surface_renderer.py·SPRITE_PNG.py·mesh_parts.py를 같은 폴더에 둔다. 실행은 Blender MCP 전용 사본을 사용한다.

이전 게임 소스·색인·연결 문서는 versions/before_leaf_r01.7z에 보관하며 restore_map.json의 SHA로 별도 폴더 복원 검증 후 교체했다. 원본 B와 다른 발판에서 사용하는 A 원본은 활성 상태이므로 보존한다.

## 최종 확인

- [접촉 비교](contact_overview.png) · [A13 실제 게임](A13_game.png) · [A14 실제 게임](A14_game.png) · [A15 실제 게임](A15_game.png).
- 설치 게임의 실제 낙하 착지 3곳, 좌우 접촉 6회, 접촉선 픽셀, 일시정지·복귀·체크포인트 초기화, 36방향 로더를 통과했다. 음식 정책 회귀도 통과했다.
- [확장 서식지 회귀](stage_regression.json): 기존 이동·회전·작업·A01 동적 착지·일시정지·물고기 경고·스테이지 카드 재사용을 통과했다. NPC 파일은 이 작업에서 수정하지 않았다.
- A15는 렌더된 줄기 절편을 고정 부모 줄기로 이어 젖은 둑에 연결한다. 이 조립은 정적 표시이며 새 충돌체를 추가하지 않는다.
- [수락 범위·소스 해시](acceptance_leaf_r01.json). GUI 실조작, 전체 코스 성능과 정식 배포 관문은 실행하지 않았다. 이 ZIP은 신규 에셋 추가본이며 전체 게임 배포 ZIP은 아니다.
