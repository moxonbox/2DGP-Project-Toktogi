# r6 코스 성능 검증 기록

당시 격리 후보의 전체 CPU 기능 검사는 통과했으나 공식 60fps 및 런타임 인수는 미달입니다. 현재 실행 코드에 반영하지 않습니다. 구간별 p95는 nearest-rank로 재계산했습니다. 세 코스 3,434개를 제거 없이 검사했습니다.

r6는 Bloom 원시 표본 600개도 별도로 재계산했습니다. Bloom만 통과했고 세 코스는 모두 미달입니다.

| 구간 | p95 ms | 최대 ms | 판정 |
| --- | ---: | ---: | --- |
| shore | 29.9856 | 38.858 | 미달 |
| pond | 36.6077 | 45.9376 | 미달 |
| reeds | 27.6412 | 48.1859 | 미달 |
| animated_bloom | 13.5031 | 17.7168 | 통과 |

기준은 p95 ≤ 16.7ms 및 최대 ≤ 33.4ms입니다. CPU와 코스 사본에서 로컬 절대 경로 10곳만 가렸습니다. 요약에서 두 자료의 해시를 공개 사본에 맞췄고, 사본에 포함되지 않은 자료의 해시는 당시 기록 그대로입니다.

| 자료 | 원본 SHA-256 | 사본 SHA-256 |
| --- | --- | --- |
| [acceptance.json](../../report/course-perf-r6-public/acceptance.json) | 4b10cedf2eff6697a0e1998f8e51c79efb92688d6617d3e92b0f5be36663ef9f | 059707e02b1decc45e35b11e1ef2e03d6042e781dbb3a75571e37a855b3f1e0e |
| [course_final.json](../../report/course-perf-r6-public/course_final.json) | 66cab4004325f2afbe45a3c5e11b6c8df03dbac163ba0ee45234596c35a4d28e | dd5bd878820eadda5050efc54b26464b6f7e7103b5257d16c2b6f70a872da1cb |
| [final_audit.json](../../report/course-perf-r6-public/final_audit.json) | c6aa5f545751f088d269d9e4afb890ad97d965c8e1acf6cc4a8d86a7b61b9f03 | c6aa5f545751f088d269d9e4afb890ad97d965c8e1acf6cc4a8d86a7b61b9f03 |
| [summary.json](../../report/course-perf-r6-public/summary.json) | 5508c3c9a255f11216dbf0b431a4d34522b7c955e2145c09b8746a56c1c9670d | b90633d581084b90f6d2670e79def18444619906233e771099cb981fc039d525 |
