# Anti-Gravity 중단 작업 마무리 · 2026-12-02

- 대상은 Herdr Desktop `2DGP Toktogi / Code`의 `t19`이다. CLI 할당량 소진으로 중단됐다.
- VFX·SFX 채팅의 완료 작업은 재생성하거나 덮어쓰지 않았다. 물리 스피커 청취는 별도다.
- 중단 당시 사용자 범위에 따라 60fps 최적화·성능 5관문을 제외하고 기능 작업을 마무리했다.
- [현재 실행](../../../toktogi/prototype_pico2d/Start-Toktogi.cmd)은 로컬 작업본이다. 실행 파일의 기존 npc-r3 표기는 유지한다.

## 보완과 검증

- 선행 Code 수정의 mock 시간 접근, NPC 위협·행동 트리, 물/잎 정밀도와 예산 검사를 현재 입력으로 재검증했다.
- `pico_backend.py`: 비정수 full-window 출력도 기존 물리 픽셀 Nearest 경로를 사용한다. 네이티브 텍스트 전 viewport·scale을 복원한다.
- Windows 드라이버 12사례에서 CPU 기준 RGB·Alpha 오차 0을 확인했다. 기존 최대 RGB 2 차이를 허용하지 않았다.
- 실제 화면 1·2·3배는 물리 픽셀 SDL 창 단위로 검사했다. 기본 150% DPI 비정수 출력은 별도 독립 Nearest 기준과 대조했다.
- 현재 DLL·GPU authoredStyle로 NPR 1,536표본을 실제 재실행했다. RGB 오차 0이며, 과거 fixture를 해시만 바꾸어 승인하지 않았다.
- 전체 CPU 회귀를 포함한 기능 13관문 모두 통과했다. 시작·종료 소스 및 등록 에셋 해시가 동일하다.
- [13관문 결과](../../report/antigravity-resume-r1/final_gates.json), [정식 배포 판정](../../report/antigravity-resume-r1/release_status.json), [NPR 근거](../../report/antigravity-resume-r1/npr_current.json).
- [전투 확장안](../CombatBehaviorTree.txt)의 끊긴 C281 수중 복귀 설명과 상대 경로를 정리했다. 확장안 전체 구현 완료로 표시하지 않는다.

- 공개 후보에서는 [분리된 SDL 출력 검사](../../report/antigravity-resume-r1/public_fractional_output_check.json) 6사례를 별도로 실행했다. D3D11 비정수 배율의 최대 RGB 오차가 243에서 0으로 줄었으며, 전체 게임 인수 검사는 아니다.

## 보존과 남은 범위

- 변경 전 로컬 백업는 6파일 독립 추출·SHA-256 일치를 확인했다.
- 선행 27파일 백업은 `../../versions/Before_PerfFixR1.7z`와 `../../report/perf-fix-r1/before.verified.json`을 유지한다.
- 최신 에셋·모션·재질·팔레트·게이지·바람·PPTX와 로컬 보관 원본은 유지한다. Drive 전송은 보류한다.
- 성능 5관문, 실물 입력/IME·청취, 누락된 역사 모션 미리보기와 C211 전체 카탈로그 정합은 이번 완료 범위 밖이다.
- p95≤16.7ms·최대≤33.4ms와 정식 배포는 미인수다. 정식 ZIP 생성은 보류한다. 이 공개 커밋은 로컬 검증 환경 전체를 복제하지 않는다.
