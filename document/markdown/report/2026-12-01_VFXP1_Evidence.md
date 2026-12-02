# VFX P1 집중 검사와 성능 미달

r7 P189 이후 당시 P1의 측정 기록입니다. 현재 실행 코드 반영, 정식 배포 또는 성능 인수를 뜻하지 않습니다.

- 격리 전체 CPU: 소스 190개, 입력 계약 1,685개, 344.908초, 기능 검사 통과. 설치 작업본의 1,686개 계약에는 과거 GPU 진단 파일 1개가 추가되었습니다. 격리 검사 결과를 설치 작업본 전체로 승계하지 않습니다.
- A17 포자와 A18 물튐의 18틱 뒤 가시 픽셀, CPU/GPU RGBA, 그리기 전후 원장과 패킷 상태를 집중 검사했습니다.
- C261 제어 포즈의 재입수 1회와 탁도 시도 4회, native/scalar 63구간 일치, 물량 불변을 확인했습니다. 실제 플레이 완주와는 다릅니다.
- 코스 입력 180건, 6,868틱과 최종 상태 비교는 당시 후보 범위입니다. 5,234개 성능 표본을 제거 없이 사용했습니다.

| 장면 | 표본 | p95 ms | 최대 ms | 판정 |
| --- | ---: | ---: | ---: | --- |
| Organic | 600 | 31.1296 | 38.6794 | 미달 |
| Pollen | 600 | 37.7422 | 55.2500 | 미달 |
| shore | 1100 | 34.0727 | 51.0962 | 미달 |
| pond | 1305 | 37.7459 | 47.8183 | 미달 |
| reeds | 1029 | 31.2726 | 53.8726 | 미달 |
| Bloom | 600 | 13.8974 | 50.9823 | 미달 |

목표는 p95 ≤ 16.7ms 및 최대 ≤ 33.4ms입니다. p95는 nearest-rank로 독립 재계산했습니다. 재계산 일치와 성능 통과는 별개입니다. 호스트 독점이나 병목의 단일 원인을 단정하지 않습니다.

## 근거와 사본 범위

원본 보고서는 보존했습니다. 공개 사본에서 머신 절대 경로만 대체 문구로 바꾸고 성능 표본, 판정, 소스·에셋 해시는 유지했습니다. 감사 자료의 원본 SHA는 사본의 SHA가 아닙니다. 호스트 로그와 설치 영수증은 포함하지 않습니다.

| 검증 근거 | 원본 SHA-256 | 공개 사본 SHA-256 | 절대 경로 치환 수 |
| --- | --- | --- | ---: |
| [full_cpu_final](../../report/vfx-p1-public/full_cpu_final.json) | 26ed7edc08a73aaf17f1374033a0ddf39416d88049123bb3d5dde3072cc05796 | 8e4d0f086484464ffebc088d115287f80d7e51f708cf12ad98ed8b69fb4376c8 | 4 |
| [two_loads_final](../../report/vfx-p1-public/two_loads_final.json) | f5ded1321bc0a69cc507c50111a594059b535599326b90b4f00389ba48091a8c | 2544c1c0f9a57e8ec45278a5a6716e9586ab2e8a620ddd9204eb554e086886dd | 6 |
| [course_final_r1](../../report/vfx-p1-public/course_final_r1.json) | 5bead2fd6f868d130df40e6b8de58b48f7f2dc6a45c2fd8ddb9cba3185185037 | c753d2054c952d22b3017df65758311b9f175c19099521f2bb2a66da46d2c001 | 6 |
| [performance_audit](../../report/vfx-p1-public/performance_audit.json) | 5f38b49022c408536da701cdd6b36e5bf58e542a9bfab1a925f2f7b8e0bfafb2 | 5f38b49022c408536da701cdd6b36e5bf58e542a9bfab1a925f2f7b8e0bfafb2 | 0 |
| [focused_gpu_final_r1](../../report/vfx-p1-public/focused_gpu_final_r1.json) | de6753c6727bc9f33906bff379a1bf306e935c62baff3353ae90815519d94ba2 | de6753c6727bc9f33906bff379a1bf306e935c62baff3353ae90815519d94ba2 | 0 |
| [real_reentry_final](../../report/vfx-p1-public/real_reentry_final.json) | 21fc7219e2c9d6a6144be94c6b4f469e3e4aaaf0d9c89f75443f2bb4ce95da87 | 21fc7219e2c9d6a6144be94c6b4f469e3e4aaaf0d9c89f75443f2bb4ce95da87 | 0 |
