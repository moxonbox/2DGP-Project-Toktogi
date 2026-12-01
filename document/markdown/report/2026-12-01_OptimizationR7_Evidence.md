# r7 성능 미달과 보관 상태 · 2026-12-01

[검증 요약](../../report/optimization-r7/summary.json) · [CPU 결과](../../report/optimization-r7/acceptance.json) · [코스 결과](../../report/optimization-r7/final_course.json) · [개인 정보 제외 전송 요약](../../report/optimization-r7/storage_transfer_status_public_summary.json).

| 구간 | r7 p95 / 최대(ms) | 기준 16.7 / 33.4ms |
| --- | ---: | --- |
| shore | 28.1261 / 47.7498 | 미달 |
| pond | 35.2476 / 43.2917 | 미달 |
| reeds | 29.5909 / 34.6746 | 미달 |
| animated Bloom | 14.0032 / 15.7519 | 통과 |

- 이 작업본의 전체 CPU 검사는 통과했다. GPU ColorOnly, 전경 캐시, 버퍼 수명 집중검사의 결과는 별도 조건이다. 세 코스 미달로 공식 배포 및 r7 실행 코드 반영을 보류한다. 수면·산란 및 E P1은 제외했다.
- Drive는 일부 전송 상태다. 체크포인트 메타데이터 SHA-256 확인과 전체 보관본 검증은 별개다. 대용량 원본 이동 0바이트, 원본 아카이브 삭제 0건이다. 정리한 중복 임시 파일의 용량을 원본 절감으로 계산하지 않는다.
- 이 검증 커밋은 실행 코드·공식 ZIP 및 Drive 업로드를 수행하지 않는다. 계정, 폴더 식별자, 원격 작업 내역을 포함한 원본 전송 영수증은 커밋하지 않는다.
