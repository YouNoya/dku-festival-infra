# 단국대학교 축제 공지 인프라

축제 관람객이 공연 장소 변경과 셔틀 안내를 빠르게 확인하는 공지 서비스입니다. **가용성**을 우선으로 두고, 장애 감지·운영자 승인·복구를 연결했습니다. 요청이 몰리는 상황에서는 PostgreSQL 연결 풀의 효과를 실측했습니다. 공지는 기말과제 시연용 데이터입니다.

[축제 공지 보기](https://dku-festival-review-2026.vercel.app/festival) · [S1 승인 복구](https://dku-festival-review-2026.vercel.app/demo/approval.html) · [S2 부하 시험](https://dku-festival-review-2026.vercel.app/demo/growth.html) · [자동 장애 전환](https://dku-festival-review-2026.vercel.app/demo/live.html)

## 아키텍처

```mermaid
flowchart TB
  subgraph live["평시 공지 조회"]
    visitor["관람객"] --> festival["Vercel · 축제 공지 화면"]
    festival -->|HTTPS 중계| api["Solid Cloud 기본 VM · FastAPI"]
    api --> db[("PostgreSQL · Compose 볼륨")]
  end
  subgraph lab["평가용 격리 시험"]
    evaluator["평가자"] --> control["Vercel · 시험 시작과 결과"]
    control --> worker["Solid Cloud · 시험 실행기"]
    worker --> s1["S1 · DB 중단과 LangGraph 승인 복구"]
    worker --> s2["S2 · 공지 API 부하 측정"]
    worker --> ha["자동 전환 · HAProxy와 Patroni"]
  end
```

Terraform으로 Solid Cloud VM을 구성하고 Docker Compose로 API와 DB를 실행합니다. 공개 S1·S2는 회차별로 별도 API와 DB를 띄웁니다. 자동 전환 시연 중에는 공개 조회 경로가 잠시 시험용 HA 구성을 거치고, 시연 종료 후 기본 서비스로 돌아옵니다. [기본 서비스 구성](docs/NOTICE_VM.md) · [API 이중화](docs/NOTICE_FAILOVER.md) · [DB 자동 승격](docs/NOTICE_AUTO_FAILOVER.md)

## 실측 결과

| 검증 | 관측 결과 | 근거 |
| --- | --- | --- |
| S1 · 승인 복구 | 첫 `503`부터 연속 정상 응답과 기존 공지 조회 확인까지 **15.540초**. DB 시작 **1회**, 중복 재개로 인한 추가 호출 **0회** | [공개 회차 기록](docs/STATUS.md#vercel-최신-공개-s1-타임라인) · [S1 시나리오](scenarios/S1-outage.md) |
| S2 · 40건/초 조회 | 격리 VM에서 15초간 **600/600건** HTTP 200. VM 앱 p95 **4.712ms**. 전체 **1,185건**을 서버 로그와 대조 | [회차별 요청 증빙](evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/public-evidence.json) |
| API VM 장애 전환 | 중단 요청부터 두 조회 경로의 연속 정상 확인까지 **6.112초**. 전환 중 `503` **2건**, A가 꺼진 구간은 B가 **101/101건** 처리 | [API 장애 전환 기록](docs/NOTICE_FAILOVER.md) |
| 조회 가용성 | 30분 동안 목록·상세 각각 **360/360건** 성공. 각 경로의 **99.0%** 목표 충족 | [가용성 측정 요약](evidence/notice-service-vm/read-availability/20261203T090202354533Z/summary.json) |
| DB 백업·복원 | 격리 로컬 실험에서 관측 RPO **약 0.951초**, DB 복원 RTO **6.820초**. 백업 이후의 공지 한 건은 복원되지 않음 | [복원 원시 기록](evidence/notice-local/rpo-rto/20261203T073259991766Z/measurement.json) |

### S2 연결 풀 적용 전후

![초당 20건 목표. 연결 풀 적용 전후 VM 앱 p95 51.843–61.504ms에서 7.395–8.616ms, DB 신규 세션 313–316건에서 9–11건](docs/assets/s2-connection-pool.png)

위 그래프는 **목표 20건/초에서 전후 각 2회** 측정한 결과입니다. 40건/초는 연결 풀 적용 상태에서 격리 VM 내부로 보낸 별도 실험입니다. 장시간 처리량과 Vercel을 포함한 외부 접속 경로의 처리량은 별도 측정이 필요합니다. [S2 측정 조건과 전후 수치](scenarios/S2-growth.md)

## 실행과 재현

| 할 일 | 문서 |
| --- | --- |
| 로컬에서 축제 공지와 API 실행 | [Docker Compose 시작·종료](docs/RUNBOOK.md#로컬-공지-api-v020) |
| Solid Cloud 배포와 SSH 접속 | [기본 VM 운영](docs/NOTICE_VM.md) · [Terraform 삭제 후 재생성](docs/RUNBOOK.md#서비스용-terraform-삭제-후-재생성) |
| 평가자 화면에서 시험 시작 | [S1 승인 복구](docs/RUNBOOK.md#vercel-s1-장애-감지와-승인-복구) · [S2 부하 시험](docs/RUNBOOK.md#vercel-s2-요청량-증가) |
| 코드 검사 | [Terraform CI 워크플로](.github/workflows/terraform-ci.yml) · [실행 결과](evidence/github-actions/20261211-terraform-ci/verification.json) |
| 설계·제출 자료 확인 | [보고서](docs/REPORT.md) · [증빙 목록](docs/SUBMISSION_EVIDENCE.md) · [상태 문서](docs/STATUS.md) |

전체 실행·검증 명령은 [운영 및 재현 안내](docs/RUNBOOK.md)에 있습니다. 공개 시연 주소는 VPN 없이 열 수 있으며, Solid Cloud VM에 직접 접속하려면 학교 VPN이 필요합니다.

## 인증정보와 제출 제외

실제 인증정보, `.local/`, `.terraform/`, `.env`, 실제 `tfvars`·`tfstate`·`tfplan`, SSH 개인키와 원시 DB 백업은 제출과 Git에서 제외합니다. [제출용 증빙 기준](docs/SUBMISSION_EVIDENCE.md) · [외부 라이선스](THIRD_PARTY.md) · [AI 활용 기록](ai-log.md)
