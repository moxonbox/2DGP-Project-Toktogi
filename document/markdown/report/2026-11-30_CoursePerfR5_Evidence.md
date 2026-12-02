# r5 코스 성능 검증 기록

당시 격리 후보의 전체 CPU 기능 검사는 통과했으나 공식 60fps 및 런타임 인수는 미달입니다. 현재 실행 코드에 반영하지 않습니다. 구간별 p95는 nearest-rank로 재계산했습니다. 세 코스 3,434개를 제거 없이 검사했습니다.

r5는 당시 리그 캐시와 가림 최적화의 검증 기록입니다. Bloom은 이 자료에서 요약만 보존하며 최대 46.2908ms로 미달입니다.

| 구간 | p95 ms | 최대 ms | 판정 |
| --- | ---: | ---: | --- |
| shore | 29.7868 | 37.6967 | 미달 |
| pond | 34.1985 | 75.3886 | 미달 |
| reeds | 26.8312 | 42.1893 | 미달 |
| animated_bloom | 14.1199 | 46.2908 | 미달 |

기준은 p95 ≤ 16.7ms 및 최대 ≤ 33.4ms입니다. CPU와 코스 사본에서 로컬 절대 경로 10곳만 가렸습니다. 요약에서 두 자료의 해시를 공개 사본에 맞췄고, 사본에 포함되지 않은 자료의 해시는 당시 기록 그대로입니다.

| 자료 | 원본 SHA-256 | 사본 SHA-256 |
| --- | --- | --- |
| [acceptance.json](../../report/course-perf-r5-public/acceptance.json) | a0bc08531a5e15b3c235066707431f568e0b25a8f79008b5302e9b5f019a64e6 | 9f9969b355cc2b2871c6a314a7df2ad045473d7776c0037217f61ead2bc465a6 |
| [course.json](../../report/course-perf-r5-public/course.json) | a3ce2adc520d15389e1561546b4fa6ade7ff85fd59d4650905a40c421da21db6 | d96c77cf0d6a6a14b6f9011d924b45b8bb7ea84e598504c463de39a38fd122b1 |
| [final_audit.json](../../report/course-perf-r5-public/final_audit.json) | ec67b4b14f5c12f2e668d84a138c1294bbf95a8c4ec6a72e58cb67498b8272c4 | ec67b4b14f5c12f2e668d84a138c1294bbf95a8c4ec6a72e58cb67498b8272c4 |
| [summary.json](../../report/course-perf-r5-public/summary.json) | 550b52b1c53e1a258be3589aad33e613761b08dba69b2a9309ecb8f758324eba | a7a82e4825ff45f38b56ebfcc7dd14d1a6fae14a668a6feb1a6ff45602bc8586 |
