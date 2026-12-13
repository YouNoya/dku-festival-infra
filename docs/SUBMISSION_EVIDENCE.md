# 제출용 증빙 점검과 포장 목록

## 12월 13일 대표 공개 시험 · 한국 표준시

| 시험 | 확인한 결과 | 기록과 요약 |
|---|---|---|
| S1 · 05072dad2e438d40 | Slack 승인 후 같은 격리 DB를 한 번 시작했다. 추가 호출 0건, 첫 503부터 연속 정상 확인까지 **31.246초** | [실행](../evidence/notice-service-vm/public-review-20261213/s1.json) · [요약](../evidence/notice-service-vm/public-review-20261213/s1-summary.png) |
| S2 · 2b0b31258aa2bf1e | 20 RPS에서 앱 p95 **31.145 → 11.589 ms**, 신규 세션 **313 → 8건**. 전체 1,770건 대조 | [정책](../evidence/notice-service-vm/public-review-20261213/s2.json) · [표본](../evidence/notice-service-vm/public-review-20261213/proof.json) · [요약](../evidence/notice-service-vm/public-review-20261213/s2-summary.png) |
| 자동 전환 · 1024c196e09dfeca | 중단 요청부터 B의 첫 200까지 **30.632초**, 3회 연속 정상까지 **31.854초** | [이벤트](../evidence/notice-service-vm/public-review-20261213/failover.json) · [요약](../evidence/notice-service-vm/public-review-20261213/failover-summary.png) |

[검산 결과](../evidence/notice-service-vm/public-review-20261213/verification.json)와 위 세 그림은 저장된 공개 응답을 바탕으로 만들었다. 그림은 원본에서 재구성한 요약이다. 아래에 남긴 과거 실험은 날짜와 회차별로 구분한다. 당시 잔여 횟수는 현재 이용 가능 횟수를 뜻하지 않는다.

[12월 13일 CI 7회차](../evidence/github-actions/20261213-terraform-ci/verification.json)는 당시 커밋의 네 Terraform 구성 검사다. 최신 실행은 [CI 실행 목록](https://github.com/YouNoya/dku-festival-infra/actions/workflows/terraform-ci.yml)에서 커밋과 결과를 대조한다. 아래 수량은 당시 점검 대상만 센 값이다.

## 이전 제출 준비 기록

2026년 12월 4일 KST · 과제 안내서 4~7쪽 기준

기존 증빙 **69개**를 점검했다. JSON·JSONL·텍스트·Markdown 66개는 경로·계정·접근 정보와 식별자를 검사했고, 이미지 3개는 화면 전체를 확인했다. 관련 Markdown 11개를 대조했다. 민감 필드가 있는 원본 10개는 별도 사본으로 교체해 제출하고, 원본은 실습 폴더에 보존한다. 기존 3개 이미지에서 추가 마스킹 대상은 확인되지 않았다.

새 캡처 4개는 기존 실측 파일에서 만든 요약이다. 주요 수치와 범위를 보여주며, 행별 요청과 타임스탬프·실행 기록은 연결된 JSON·JSONL에서 확인한다. 이 점검에서 추가 실험은 수행하지 않았다.

## 12월 11일 증빙 보완

이미지 3장은 저장된 원본 12개에서 다시 만든 제출용 요약이다. 회차별 수치·상태 코드와 이미지 해시는 [대조 JSON](../evidence/submission/captures/20261211/cross-check.json)에 있다. 운영 읽기 대기 전환과 격리 Patroni 승격은 별도 회차다. 비용 산정은 [월 비용과 사용자당 비용](COST_ESTIMATE.md)에, 외부 구성요소 고지는 [라이선스 목록](../THIRD_PARTY.md)에 둔다. 기본 API와 시험 게이트웨이의 설치 버전 및 Vercel 프로젝트 런타임 설정은 [버전 조회 기록](../evidence/submission/captures/20261211/runtime-versions.json)에서 확인할 수 있다.

기존 Terraform CI 원본 끝에 JSON 문법에 포함되지 않는 줄바꿈 표시 문자가 있었다. 원본은 보존했고 끝의 표시만 제외해 내용이 같은 [JSON 제출 사본](../evidence/submission/captures/20261211/ci-verification.json)을 만들었다.

## 주장과 증빙 대조

| 평가 근거 | 확인한 제출용 원시 증빙 | 캡처 | 대조 결과와 검증 범위 |
|---|---|---|---|
| S1 시나리오 | [타이머 회차](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/summary.json) · [승인 회차](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) · [VM 저널·실행 대조](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261204T062902849772Z/verification.json) · [감시 로그](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/watch-events.jsonl) · [최신 공개 승인 회차](../evidence/notice-service-vm/latest-s1-timeline/20261210T113553117757Z/verification.json) | [공개·기본 VM 비교 요약](../evidence/submission/captures/20261211/s1-approval.png) · [기존 실측 요약 캡처](../evidence/submission/captures/s1-recovery.png) | 보조 타이머 1건과 승인 경로 1건은 서로 다른 회차다. 승인 회차의 중복 재개 전후 VM 저널 구간이 같고 추가 시작 0건이다. 감시 7건의 요청 ID가 감시 이벤트 및 VM 앱 로그와 일치한다. 캡처에는 요청 ID 대신 대조 건수를 표시했다. |
| S2 축제 6건 전후 비교 | [VM 원본](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/measurement.json) · [공개 집계](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/public-result.json) · [공개 표본](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/evidence.json) · [검산](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/verification.json) | [PC](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/results-1400.png) · [모바일](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/results-390.png) | 같은 격리 DB, 10명 → 100명, 풀 0 → 4. 1,770건 대조. 40 RPS는 적용 후만 측정. |
| S2 부하 개선 | [변경 전 1](../evidence/notice-service-vm/s2-growth/before/20261202T105626828000Z/measurement.json) · [변경 전 2](../evidence/notice-service-vm/s2-growth/before/20261202T105802415000Z/measurement.json) · [변경 후 1](../evidence/notice-service-vm/s2-growth/after/20261202T110243790000Z/measurement.json) · [변경 후 2](../evidence/notice-service-vm/s2-growth/after/20261202T110421797000Z/measurement.json) | [20·40 RPS 실측 요약](../evidence/submission/captures/20261211/s2-growth.png) · [기존 S2 그래프](../evidence/notice-service-vm/s2-growth/comparison.png) | 목표 20 RPS 구간 네 행의 PC·VM p95, 발송·성공 건수와 DB 세션 수를 대조했다. 그래프는 요청률별 경향을 보여준다. 실제 요청률·HTTP 건수·정확한 값은 JSON과 시나리오 표에서 확인한다. |
| S2 공개 확장 시험 | [회차 검증](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/verification.json) | [마스킹한 전체 표본](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/public-evidence.json) · [모바일 증빙 화면](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/mobile.png) | 40 RPS 구간 600/600 성공과 요청 ID 일치. 전체 1,185건을 격리 VM 원시 파일과 대조했다. VM 루프백에서 측정했다. |
| API VM 장애 전환 | [회차별 요청 결과](../evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json) | [실측 요약 캡처](../evidence/submission/captures/availability.png) | 전체 408/410, A가 꺼진 중 101/101을 B가 처리했고 전환 중 503은 2건이다. 6.112초는 VM 중단 요청부터 두 경로 연속 정상 확인까지다. 게이트웨이·DB 장애는 별도 범위다. |
| 공개 접속 경로 우회 | [공개 주소의 전·중·후 조회 실측](../evidence/notice-service-vm/public-read-fallback/20261211T123610922981Z/verification.json) | — | 외부 연결 서비스 정지 중에도 같은 주소의 목록·상세가 저장본으로 HTTP 200을 반환했다. 목록 6건과 대표 상세를 원본과 대조했고 직접 조회 복귀를 확인했다. |
| 운영 대기 PostgreSQL 읽기 전환 | [운영 회차](../evidence/notice-service-vm/operational-db-read-failover/20261211T125233987140Z/verification.json) · [격리 공개 승격 회차](../evidence/notice-service-vm/public-db-failover/20261211T124145873094Z/summary.json) | [운영 읽기 전환 요약](../evidence/submission/captures/20261211/operational-db-read.png) | 운영 기본 DB 중단 중 대기 DB가 공개 조회 4/4건에 200으로 응답했다. 원본 복귀와 WAL 복제 재개를 확인했다. 격리 회차는 Patroni 승격을 별도로 검증했다. |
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
- `evidence/notice-service-vm/s2-growth/` · [comparison.png](../evidence/notice-service-vm/s2-growth/comparison.png) · [deployment.json](../evidence/notice-service-vm/s2-growth/deployment.json) · [functional-verification.json](../evidence/notice-service-vm/s2-growth/functional-verification.json) · [watch-smoke.jsonl](../evidence/notice-service-vm/s2-growth/watch-smoke.jsonl)
- `evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/` · [verification.json](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json)
- `evidence/notice-service-vm/` · [verification.json](../evidence/notice-service-vm/verification.json)
- `evidence/smoke-vm/` · [VERIFICATION.md](../evidence/smoke-vm/VERIFICATION.md) · [cleanup-verification.json](../evidence/smoke-vm/cleanup-verification.json) · [creation.json](../evidence/smoke-vm/creation.json) · [credential-check.json](../evidence/smoke-vm/credential-check.json) · [destroy-plan-review.json](../evidence/smoke-vm/destroy-plan-review.json) · [plan-review.json](../evidence/smoke-vm/plan-review.json) · [ssh-verification.json](../evidence/smoke-vm/ssh-verification.json)
- `evidence/terraform-static-analysis/20261202T144827661182Z/` · [capture.png](../evidence/terraform-static-analysis/20261202T144827661182Z/capture.png) · [positive-control.json](../evidence/terraform-static-analysis/20261202T144827661182Z/positive-control.json) · [terraform-validate.json](../evidence/terraform-static-analysis/20261202T144827661182Z/terraform-validate.json) · [tflint.json](../evidence/terraform-static-analysis/20261202T144827661182Z/tflint.json) · [verification.json](../evidence/terraform-static-analysis/20261202T144827661182Z/verification.json)
- `evidence/terraform-static-analysis/20261204T102550386337Z/` · [capture.png](../evidence/terraform-static-analysis/20261204T102550386337Z/capture.png) · [console.txt](../evidence/terraform-static-analysis/20261204T102550386337Z/console.txt) · [verification.json](../evidence/terraform-static-analysis/20261204T102550386337Z/verification.json)

## 제외 항목과 남은 확인

- `.local/`, `.terraform/`, 실제 `tfvars`·`tfstate`·`tfplan`과 백업·잠금 사본, `.env`, API 인증정보와 SSH 키, 원시 DB 덤프, 외부 실행 파일·wheel·가상환경·이미지 아카이브, 위 표의 교체 대상 원본은 제외한다. 예시 변수 파일과 Provider 버전을 고정하는 `.terraform.lock.hcl`은 제출 소스에 포함한다. [README의 제외 기준](../README.md#인증정보와-제출-제외) · [라이선스 목록](../THIRD_PARTY.md)
- 요청된 실험의 주요 주장 중 원시 근거가 누락된 항목은 발견되지 않았다. S1, 장애 전환·조회 SLO, 백업·복원, Terraform 재생성의 새 이미지는 저장된 실측 요약이며 실험 당시 화면 캡처는 확보되지 않았다.
- 최종 PDF에는 필요한 그림과 캡처가 잘리지 않는지 확인하고, Markdown과 내용이 맞는지 대조한다. ZIP은 이 목록과 실제 압축 내용, 재현 명령에서 쓰는 증빙과 링크를 다시 대조하고 제출물 전체 시크릿 검사를 수행한다.

## 12월 12일 S2 캐시 비교

[VM 원본](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/measurement.json) · [검산 결과](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/verification.json) · [비교 화면](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/comparison.png) · [측정 코드](../scripts/measure_s2_cache.py) · [재현 절차](../scenarios/S2-growth.md)

두 조건에서 각각 3,600건을 모두 처리했다. 캐시를 켜자 목록 SQL은 3,600회에서 90회로 97.50% 줄었다. 적중은 3,510건(97.50%)이었다. 요청 ID 7,200개를 API 로그와 대조했고, PostgreSQL의 pg_stat_statements 집계가 각 구간의 캐시 미적중 또는 우회 횟수와 일치했다. 비교 화면은 실측 원본에서 만든 요약이다. 캐시 실험은 기존 공개 연결 풀 시험과 구분한다.

## 12월 12일 공개 통합 시험 · 22:59~23:03 KST

- [공개 S1](../evidence/notice-service-vm/integration-20261212/4d92c52c1d8e1466/observed.json)에서 새 제안 1건만 대리 승인하도록 허용받아 같은 HTTP 세션으로 처리했다. 격리 DB 종료와 별도 타이머 대기를 확인했다. 첫 503부터 검증까지 12.552초, DB 시작 기록부터는 4.513초다. DB 시작 1회, 중복 재개 추가 시작 0회, 상태·목록·상세 200이다. Slack 휴대폰 승인 기록과 구분한다.
- [공개 S2](../evidence/notice-service-vm/integration-20261212/ad30887d7572c379/verification.json)는 [VM 측정](../evidence/notice-service-vm/integration-20261212/ad30887d7572c379/measurement.json)과 [공개 표본](../evidence/notice-service-vm/integration-20261212/ad30887d7572c379/evidence.json) 1,770건 모두 성공·로그 일치. 20 RPS에서 앱 p95 23.813 → 4.813ms, 신규 세션 313 → 8건. 두 시험의 격리 자원 정리를 VM에서 재확인했다. 종료 직후 잔여 횟수는 S1 4회, S2 3회다.

[운영자 Slack 승인 실험](../evidence/notice-service-vm/guardian-slack-approval/notice-approve-22c56cebc44e/README.md) · [승인 카드 오류 처리와 배포 확인](../evidence/notice-service-vm/slack-approval/20261212T133735Z-retry/verification.json) · [로컬 복귀 비교](../scenarios/S1-outage.md#연결-풀-재접속-지연-조사--로컬-비교)
