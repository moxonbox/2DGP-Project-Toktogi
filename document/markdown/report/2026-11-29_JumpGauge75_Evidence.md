# Space 75% 시작 게이지 검증 기록 · 2026-11-29

[결과·입력 SHA-256](../../../toktogi/prototype_pico2d/jump_gauge75_results.json) · [당시 Windows GPU 화면](../../../toktogi/prototype_pico2d/jump_gauge75_preview.png).

- Space를 300ms 유지하면서 게이지가 75%에서 시작하고 처음에는 증가한다. 이후 35–100%를 왕복한다.
- 독립 기대값 3,201개, 10·15·30·60Hz 해제 28사례와 120Hz 최대점 표본을 검사했다. 첫 최대점은 활성화 약 308ms 후다.
- GPU 합성 표본에서 75% 활성화와 같은 Space 해제의 75% 추진 1회를 확인했다.
- 당시 집중검사만 보존한다. 게임 코드, 현행 조작 문서, 전체 회귀·성능·정식 배포 인수는 이 변경에 포함하지 않는다.
