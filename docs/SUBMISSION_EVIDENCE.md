# 제출용 증빙 점검과 포장 목록

2026년 12월 4일 KST · 과제 안내서 4~7쪽 기준

기존 증빙 **69개**를 점검했다. JSON·JSONL·텍스트·Markdown 66개는 경로·계정·접근 정보와 식별자를 검사했고, 이미지 3개는 화면 전체를 확인했다. 관련 Markdown 11개를 대조했다. 민감 필드가 있는 원본 10개는 별도 사본으로 교체해 제출하고, 원본은 실습 폴더에 보존한다. 기존 3개 이미지에서 추가 마스킹 대상은 확인되지 않았다.

새 캡처 4개는 기존 실측 파일에서 만든 요약이다. 주요 수치와 범위를 보여주며, 행별 요청과 타임스탬프·실행 기록은 연결된 JSON·JSONL에서 확인한다. 이 점검에서 추가 실험은 수행하지 않았다.

## 주장과 증빙 대조

| 평가 근거 | 확인한 제출용 원시 증빙 | 캡처 | 대조 결과와 검증 범위 |
|---|---|---|---|
| S1 시나리오 | [타이머 회차](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/summary.json) · [승인 회차](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) · [VM 저널·실행 대조](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261204T062902849772Z/verification.json) · [감시 로그](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/watch-events.jsonl) | [실측 요약 캡처](../evidence/submission/captures/s1-recovery.png) | 보조 타이머 1건과 승인 경로 1건은 서로 다른 회차다. 승인 회차의 중복 재개 전후 VM 저널 구간이 같고 추가 시작 0건이다. 감시 7건의 요청 ID가 감시 이벤트 및 VM 앱 로그와 일치한다. 캡처에는 요청 ID 대신 대조 건수를 표시했다. |
| S2 부하 개선 | [변경 전 1](../evidence/notice-service-vm/s2-growth/before/20261202T105626828000Z/measurement.json) · [변경 전 2](../evidence/notice-service-vm/s2-growth/before/20261202T105802415000Z/measurement.json) · [변경 후 1](../evidence/notice-service-vm/s2-growth/after/20261202T110243790000Z/measurement.json) · [변경 후 2](../evidence/notice-service-vm/s2-growth/after/20261202T110421797000Z/measurement.json) | 기존 S2 그래프 | 목표 20 RPS 구간 네 행의 PC·VM p95, 발송·성공 건수와 DB 세션 수를 대조했다. 그래프는 요청률별 경향을 보여준다. 실제 요청률·HTTP 건수·정확한 값은 JSON과 시나리오 표에서 확인한다. |
| S2 공개 확장 시험 | [회차 검증](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/verification.json) | [마스킹한 전체 표본](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/public-evidence.json) · [모바일 증빙 화면](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/mobile.png) | 40 RPS 구간 600/600 성공과 요청 ID 일치. 전체 1,185건을 격리 VM 원시 파일과 대조했다. VM 루프백에서 측정했다. |
| API VM 장애 전환 | [회차별 요청 결과](../evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json) | [실측 요약 캡처](../evidence/submission/captures/availability.png) | 전체 408/410, A가 꺼진 중 101/101을 B가 처리했고 전환 중 503은 2건이다. 6.112초는 VM 중단 요청부터 두 경로 연속 정상 확인까지다. 게이트웨이·DB 장애는 별도 범위다. |
| 30분 조회 SLI·SLO | [조건](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/plan.json) · [요청별 원본](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/samples.jsonl) · [판정](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/summary.json) | [실측 요약 캡처](../evidence/submission/captures/availability.png) | 목록과 상세 각각 실제 360건을 요청했고 360건이 성공했다. 경로별 목표 99.0%이며, 적용 범위는 정상 운용 30분과 해당 VPN·SSH 경로다. |
| PostgreSQL 백업·격리 복원 | [덤프·복원 검증](../evidence/submission/masked/notice-service-vm/backup-restore/20261202T135847309980Z/verification.json) | [실측 요약 캡처](../evidence/submission/captures/backup-and-recovery.png) | 원본과 복원본 각각 2건, 검증 공지 네 필드 일치, 복원 종료 코드 0을 확인했다. 공지 값과 원시 덤프는 제출 범위에서 제외한다. |
| 로컬 RPO·RTO | [단계별 시간과 데이터 검증](../evidence/notice-local/rpo-rto/20261203T073259991766Z/measurement.json) | [실측 요약 캡처](../evidence/submission/captures/backup-and-recovery.png) | RPO 0.951초, DB 복원 RTO 6.820초, 백업 후 공지 한 건 미복원이다. RTO는 모의 장애부터 복원 DB의 SQL 확인까지이며 운영 서비스 전체 복구 시간은 미측정이다. |
| Terraform 삭제·재생성 | [계획·실행·정리 원본](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json) | [실측 요약 캡처](../evidence/submission/captures/terraform-rebuild.png) | 기본 서비스 설정을 격리한 검증이다. 두 번의 삭제 후 시험 VM·루트 볼륨·state의 관리 자원이 모두 0개였다. 새 VM에서 등록 201·조회 및 상태 200을 확인했다. |
| Terraform 정적 분석 | [두 구성 검사 원본](../evidence/terraform-static-analysis/20261204T102550386337Z/verification.json) · [명령 출력](../evidence/terraform-static-analysis/20261204T102550386337Z/console.txt) | [기존 명령 출력 캡처](../evidence/terraform-static-analysis/20261204T102550386337Z/capture.png) | 두 구성 fmt·validate·TFLint 종료 코드 0, 발견 0건이다. 이전 단일 구성과 양성 대조군의 캡처는 보존했다. 새 캡처는 CloudStack 실동작을 다루지 않는다. |
| AI 활용·보안 및 출처 | [AI 활용 기록](../ai-log.md) · [외부 라이선스와 출처](../THIRD_PARTY.md) · [보안과 변경 통제](REPORT.md#8-보안과-변경-통제) | 정적 검사 캡처는 위 행 참조 | AI 오류 사례와 확인 방법을 문서로 확인했다. 전체 ZIP의 포함·제외 항목은 패키징 후 검사할 수 있다. |

## 교체해 제출할 증빙

같은 컨테이너 ID는 같은 별칭으로 바꿔 전후 동일성 검사가 가능하다. 앱의 요청·제안·실행 ID, HTTP 코드, 타임스탬프와 시간 단위, 비교 결과와 호출 건수는 남겼다. 로컬 접근을 설명하는 루프백 주소는 재현 예시로 유지했다. 아래 원본 경로는 작업 기록용이며 제출 ZIP에는 연결된 사본을 넣는다.

| 작업 폴더의 원본 경로 | 제출 사본 | 가린 항목 |
|---|---|---|
| `evidence/notice-local/langgraph-recovery/20261203T115034828061Z/verification.json` | [마스킹 사본](../evidence/submission/masked/notice-local/langgraph-recovery/20261203T115034828061Z/verification.json) | 운영자 표시 이름 |
| `evidence/notice-service-vm/approved-recovery/20261202T103205849198Z/verification.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/approved-recovery/20261202T103205849198Z/verification.json) | 컨테이너 식별자 |
| `evidence/notice-service-vm/backup-restore/20261202T135847309980Z/verification.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/backup-restore/20261202T135847309980Z/verification.json) | 로컬 백업 경로 · 복원 컨테이너 이름 · 복원 볼륨 이름 |
| `evidence/notice-service-vm/db-drill/20261202T062820753000Z/measurement.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/db-drill/20261202T062820753000Z/measurement.json) | 컨테이너 식별자 |
| `evidence/notice-service-vm/db-drill/20261202T075704649000Z/measurement.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/db-drill/20261202T075704649000Z/measurement.json) | 컨테이너 식별자 |
| `evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/local-live-cli.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261203T123246147521Z/local-live-cli.json) | 운영자 표시 이름 |
| `evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/verification.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261203T123246147521Z/verification.json) | 컨테이너 식별자 |
| `evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/verification.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261204T062902849772Z/verification.json) | 컨테이너 식별자 |
| `evidence/notice-service-vm/s1-outage/20261202T114001254789Z/verification.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/s1-outage/20261202T114001254789Z/verification.json) | 컨테이너 식별자 |
| `evidence/notice-service-vm/s1-outage/20261202T115232781285Z/verification.json` | [마스킹 사본](../evidence/submission/masked/notice-service-vm/s1-outage/20261202T115232781285Z/verification.json) | 컨테이너 식별자 |

## 원본 그대로 제출할 수 있는 증빙

아래 59개는 점검한 기존 파일 중 위의 교체 대상에 해당하지 않는다. 앞선 회차와 양성 대조군도 포함돼 있으므로 채점 근거로 인용할 때 회차를 구분한다. 여기에 위 표의 마스킹 사본 10개와 다음 요약 캡처 4개를 더한다.

- [s1-recovery](../evidence/submission/captures/s1-recovery.png) · [availability](../evidence/submission/captures/availability.png) · [backup-and-recovery](../evidence/submission/captures/backup-and-recovery.png) · [terraform-rebuild](../evidence/submission/captures/terraform-rebuild.png)

- `evidence/midterm-audit/20261202T143052489476Z/` · [verification.json](../evidence/midterm-audit/20261202T143052489476Z/verification.json)
- `evidence/notice-local/langgraph-recovery/20261203T115034828061Z/` · [test-results.txt](../evidence/notice-local/langgraph-recovery/20261203T115034828061Z/test-results.txt)
- `evidence/notice-local/rpo-rto/20261203T073259991766Z/` · [measurement.json](../evidence/notice-local/rpo-rto/20261203T073259991766Z/measurement.json)
- `evidence/notice-local/watch-staggered/20261204T062124052662Z/` · [comparison.json](../evidence/notice-local/watch-staggered/20261204T062124052662Z/comparison.json) · [replay-events.jsonl](../evidence/notice-local/watch-staggered/20261204T062124052662Z/replay-events.jsonl) · [test-results.txt](../evidence/notice-local/watch-staggered/20261204T062124052662Z/test-results.txt)
- `evidence/notice-service-vm/api-vm-failover/20261203T080345691512Z/` · [measurement.json](../evidence/notice-service-vm/api-vm-failover/20261203T080345691512Z/measurement.json)
- `evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/` · [measurement.json](../evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json)
- `evidence/notice-service-vm/api-vm-failover/` · [preflight.json](../evidence/notice-service-vm/api-vm-failover/preflight.json)
- `evidence/notice-service-vm/approved-recovery/20261202T103205849198Z/` · [watch-events.jsonl](../evidence/notice-service-vm/approved-recovery/20261202T103205849198Z/watch-events.jsonl)
- `evidence/notice-service-vm/baseline/20261201T120039033Z/` · [measurement.json](../evidence/notice-service-vm/baseline/20261201T120039033Z/measurement.json)
- `evidence/notice-service-vm/baseline/20261201T120430785Z/` · [measurement.json](../evidence/notice-service-vm/baseline/20261201T120430785Z/measurement.json)
- `evidence/notice-service-vm/live-watch/20261202T075610361012Z/` · [events.jsonl](../evidence/notice-service-vm/live-watch/20261202T075610361012Z/events.jsonl)
- `evidence/notice-service-vm/live-watch/20261202T075701120402Z/` · [events.jsonl](../evidence/notice-service-vm/live-watch/20261202T075701120402Z/events.jsonl) · [verification.json](../evidence/notice-service-vm/live-watch/20261202T075701120402Z/verification.json)
- `evidence/notice-service-vm/live-watch/20261202T081533870769Z/` · [events.jsonl](../evidence/notice-service-vm/live-watch/20261202T081533870769Z/events.jsonl)
- `evidence/notice-service-vm/load/20261201T121216070000Z/` · [measurement.json](../evidence/notice-service-vm/load/20261201T121216070000Z/measurement.json)
- `evidence/notice-service-vm/load/20261201T121452874000Z/` · [measurement.json](../evidence/notice-service-vm/load/20261201T121452874000Z/measurement.json)
- `evidence/notice-service-vm/load/20261202T054910254000Z/` · [measurement.json](../evidence/notice-service-vm/load/20261202T054910254000Z/measurement.json)
- `evidence/notice-service-vm/read-availability/20261203T090202354533Z/` · [plan.json](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/plan.json) · [samples.jsonl](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/samples.jsonl) · [summary.json](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/summary.json)
- `evidence/notice-service-vm/s1-diagnosis-local/20261202T115315173070Z/` · [local-verification.json](../evidence/notice-service-vm/s1-diagnosis-local/20261202T115315173070Z/local-verification.json)
- `evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/` · [summary.json](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/summary.json) · [vm-correlation.json](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/vm-correlation.json) · [watch-events.jsonl](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/watch-events.jsonl)
- `evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/` · [local-test-results.txt](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/local-test-results.txt) · [summary.json](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) · [watch-events.jsonl](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/watch-events.jsonl)
- `evidence/notice-service-vm/s1-outage/20261202T114001254789Z/` · [diagnosis-replay.json](../evidence/notice-service-vm/s1-outage/20261202T114001254789Z/diagnosis-replay.json) · [post-fallback.json](../evidence/notice-service-vm/s1-outage/20261202T114001254789Z/post-fallback.json) · [watch-events.jsonl](../evidence/notice-service-vm/s1-outage/20261202T114001254789Z/watch-events.jsonl)
- `evidence/notice-service-vm/s1-outage/20261202T115232781285Z/` · [summary.json](../evidence/notice-service-vm/s1-outage/20261202T115232781285Z/summary.json) · [watch-events.jsonl](../evidence/notice-service-vm/s1-outage/20261202T115232781285Z/watch-events.jsonl)
- `evidence/notice-service-vm/s2-growth/after/20261202T110243790000Z/` · [measurement.json](../evidence/notice-service-vm/s2-growth/after/20261202T110243790000Z/measurement.json)
- `evidence/notice-service-vm/s2-growth/after/20261202T110421797000Z/` · [measurement.json](../evidence/notice-service-vm/s2-growth/after/20261202T110421797000Z/measurement.json)
- `evidence/notice-service-vm/s2-growth/before/20261202T105626828000Z/` · [measurement.json](../evidence/notice-service-vm/s2-growth/before/20261202T105626828000Z/measurement.json)
- `evidence/notice-service-vm/s2-growth/before/20261202T105802415000Z/` · [measurement.json](../evidence/notice-service-vm/s2-growth/before/20261202T105802415000Z/measurement.json)
- `evidence/notice-service-vm/s2-growth/` · comparison.png · [deployment.json](../evidence/notice-service-vm/s2-growth/deployment.json) · [functional-verification.json](../evidence/notice-service-vm/s2-growth/functional-verification.json) · [watch-smoke.jsonl](../evidence/notice-service-vm/s2-growth/watch-smoke.jsonl)
- `evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/` · [verification.json](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json)
- `evidence/notice-service-vm/` · [verification.json](../evidence/notice-service-vm/verification.json)
- `evidence/smoke-vm/` · [VERIFICATION.md](../evidence/smoke-vm/VERIFICATION.md) · [cleanup-verification.json](../evidence/smoke-vm/cleanup-verification.json) · [creation.json](../evidence/smoke-vm/creation.json) · [credential-check.json](../evidence/smoke-vm/credential-check.json) · [destroy-plan-review.json](../evidence/smoke-vm/destroy-plan-review.json) · [plan-review.json](../evidence/smoke-vm/plan-review.json) · [ssh-verification.json](../evidence/smoke-vm/ssh-verification.json)
- `evidence/terraform-static-analysis/20261202T144827661182Z/` · capture.png · [positive-control.json](../evidence/terraform-static-analysis/20261202T144827661182Z/positive-control.json) · [terraform-validate.json](../evidence/terraform-static-analysis/20261202T144827661182Z/terraform-validate.json) · [tflint.json](../evidence/terraform-static-analysis/20261202T144827661182Z/tflint.json) · [verification.json](../evidence/terraform-static-analysis/20261202T144827661182Z/verification.json)
- `evidence/terraform-static-analysis/20261204T102550386337Z/` · [capture.png](../evidence/terraform-static-analysis/20261204T102550386337Z/capture.png) · [console.txt](../evidence/terraform-static-analysis/20261204T102550386337Z/console.txt) · [verification.json](../evidence/terraform-static-analysis/20261204T102550386337Z/verification.json)

## 제외 항목과 남은 확인

- `.local/`, `.terraform/`, 실제 `tfvars`·`tfstate`·`tfplan`과 백업·잠금 사본, `.env`, API 인증정보와 SSH 키, 원시 DB 덤프, 외부 실행 파일·wheel·가상환경·이미지 아카이브, 위 표의 교체 대상 원본은 제외한다. 예시 변수 파일과 Provider 버전을 고정하는 `.terraform.lock.hcl`은 제출 소스에 포함한다. [README의 제외 기준](../README.md#인증정보와-제출-제외) · [라이선스 목록](../THIRD_PARTY.md)
- 요청된 실험의 주요 주장 중 원시 근거가 누락된 항목은 발견되지 않았다. S1, 장애 전환·조회 SLO, 백업·복원, Terraform 재생성의 새 이미지는 저장된 실측 요약이며 실험 당시 화면 캡처는 확보되지 않았다.
- 최종 PDF에는 필요한 그림과 캡처가 잘리지 않는지 확인하고, Markdown과 내용이 맞는지 대조한다. ZIP은 이 목록과 실제 압축 내용, 재현 명령에서 쓰는 증빙과 링크를 다시 대조하고 제출물 전체 시크릿 검사를 수행한다.
