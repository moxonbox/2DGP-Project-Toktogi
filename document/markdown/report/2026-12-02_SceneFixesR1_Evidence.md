# 장면 수정 r1 집중 검사와 남은 회귀

2026-12-02 당시 scene-fixes-r1 기록을 보존합니다. 이 커밋은 문서와 검증 사본만 추가합니다. 설치 기록의 파일별 해시는 당시 후보 기준이며 현재 작업 트리나 저장소의 런타임이 통과했다는 뜻이 아닙니다.

- 집중 검사 8항목: 작업자 TimeoutError 전달, 점수 갱신, 암흑 연속성, C211 위협·일반 공격, 알파 보존, 잎 크롭 재생성, 수역 밖 윤슬 제외, 구문.
- 설치 후보의 실제 D3D11 스모크 기록: 16틱, C211 위협 회피 분기, F2 표시와 재시작. 이는 전체 NPC 회귀나 연속 코스 완주와 별개입니다.
- 위치 순회·재시작·리그 전환의 59관측 및 오류 0건. 잎 크롭은 32px 이동에서 9회 호출과 실제 재생성 2회로 기록됐습니다. 소요 시간이나 프레임 개선은 이 검사에서 측정하지 않았습니다.
- 구조도 생성 링크 285개 확인. 전체 아틀라스 미리보기 재조합은 이전 C211 카탈로그 차이로 실패했습니다. 이전 runtime ZIP에는 새 모듈 5개가 없어 현재 정식 배포본으로 볼 수 없습니다.
- 전체 CPU 회귀, 전 코스, 60fps 및 정식 배포는 인수하지 않았습니다. 이 기록은 r9의 GPU 검사나 r10의 SDL 캡처 근거를 대체하지 않습니다.

공개 사본에서는 final_probes의 로컬 절대 경로 값 1개만 가렸습니다. 원본 데이터와 런타임은 그대로 보존했습니다. 표의 원본 SHA와 공개 사본 SHA를 구분합니다.

| 근거 | 원본 SHA-256 | 공개 사본 SHA-256 |
| --- | --- | --- |
| [focused](../../report/scene-fixes-r1-public/focused.json) | 2d1b2062a5e0d7f6bb7fcbdffdf456e5fc0f6e348fef6e6b41f2e230b9db8ea2 | 2d1b2062a5e0d7f6bb7fcbdffdf456e5fc0f6e348fef6e6b41f2e230b9db8ea2 |
| [installed_smoke](../../report/scene-fixes-r1-public/installed_smoke.json) | c1082b13a70865e84c8c18c1ace8d4f290f83201162888c9a4f3618d24077071 | c1082b13a70865e84c8c18c1ace8d4f290f83201162888c9a4f3618d24077071 |
| [memory_rig](../../report/scene-fixes-r1-public/memory_rig.json) | ac91ef1721cef72308bfb8b557092ce34fddb1a0807f375e0a9b9286a526de64 | ac91ef1721cef72308bfb8b557092ce34fddb1a0807f375e0a9b9286a526de64 |
| [installed](../../report/scene-fixes-r1-public/installed.json) | f5cd0c827447b4c2316e4ed0d30653da1fd710084f1644a7e042877a196c361c | f5cd0c827447b4c2316e4ed0d30653da1fd710084f1644a7e042877a196c361c |
| [final_probes](../../report/scene-fixes-r1-public/final_probes.json) | 468ce5b0048d225b4894b790b51b14adf6ea8cd2c3870e2b8ac226d20362b959 | fecc9b45a89a96bdf63eacf6cb8d922bb63ad158451d9142e5961cc6d3667c1c |

당시 작업 보고서 원본 SHA-256: aa82558f451d5e874c4ceab42ed91a78a026c1486fbb2005552e45da5b54b641
