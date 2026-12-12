# 단국대학교 축제 공지 인프라 설계와 장애 대응

인프라 설계 및 구축 기말과제 · 최종 보고서 · 2026년 12월 12일 KST

## 1. 서비스와 설계 목표

축제 관람객은 공연 장소 변경, 입장 대기줄, 셔틀 안내를 같은 주소에서 조회한다. 공지 담당자는 로그인 후 공지를 등록한다. 운영자는 HTTP 상태와 요청 로그, PostgreSQL 상태를 근거로 DB 재기동을 승인한다. 공개 시연은 Solid Cloud의 격리 환경을 사용하며, 공지 데이터는 실습용이다. [서비스·시연 이용 안내](RUNBOOK.md#평가자용-온라인-체험) · [API 구현](../notice-api/app.py)

### 사용자와 규모 가정

공지를 접하는 **관람객 100명 규모의 소규모 시연**을 가정했다. 등록자는 공지 담당자이며, 부하 시험의 대표 요청은 관람객이 보내는 첫 페이지 목록 조회 한 건이다. 평시에 10명이 5초 동안 한 번씩, 발표 직후 100명이 5초 동안 한 번씩 조회한다고 두면 각각 **2 RPS**와 **20 RPS**가 된다. 이 수치는 실제 이용 통계가 없는 상황에서 평시 대비 10배 요청을 재현하기 위한 가정이다. 축제 전체 방문객 수, 등록·상세 조회 비율과 장시간 수요는 미측정이다. [S2 부하 조건](../scenarios/S2-growth.md#측정-조건)

| 우선순위 | 요구사항 | 수치 목표와 판단 기준 |
|---|---|---|
| 1. 가용성 | 정상 운용 중 목록·상세 조회가 안정적으로 성공한다. | VPN·SSH를 거치는 사용자 경로에서 30분 동안 각 경로의 성공률 99.0% 이상을 목표로 한다. 성공은 HTTP 200과 응답 데이터 검증을 모두 통과한 경우다. [측정 계획](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/plan.json) |
| 1. 가용성 | API VM 한 대가 중단돼도 같은 주소에서 조회를 이어간다. | 시험 환경에서 전체 조회 성공률 95% 이상, VM 중단 요청부터 목록·상세 각각 연속 세 번 정상 응답까지 10초 이내를 목표로 한다. [장애 전환 조건](NOTICE_FAILOVER.md#검증-조건과-실측) |
| 1. 가용성 | 운영 DB 장애 때 같은 공개 주소에서 조회를 이어간다. | DB 중단을 확인한 동안 목록·상세를 각각 두 번 조회해 HTTP 200과 원본 데이터 일치를 검증한다. [운영 조회 전환](#기본-postgresql-중단-중-공개-조회) |
| 1. 가용성 | PostgreSQL 중단 때 운영자 승인으로 복구하고 기존 데이터를 확인한다. | 동일 제안을 재개하더라도 승인 경로의 DB 시작 호출을 한 건으로 유지한다. `live` 200, `ready`·목록의 연속 200과 기존 공지 일치를 확인한다. [S1 목표와 조건](../scenarios/S1-outage.md#상황과-대응-목표) |
| 2. 성능·확장 | 공지 발표 직후 증가한 목록 요청을 처리하고 병목을 줄인다. | 약 20 RPS에서 HTTP 성공률과 DB 신규 세션, PC 응답시간 p95, VM 앱 처리시간 p95를 전후 비교한다. [S2 목표와 조건](../scenarios/S2-growth.md#상황과-목표) |

가용성을 우선해 공개 조회에는 읽기 전용 대기 DB와 마지막 게시본을 준비했다. 이 구성에는 복제 지연과 보조 경로 유지 비용이 따른다. 성능 개선은 기존 VM에서 연결을 재사용하는 방식으로 시작했다. 같은 VM을 유지하면서 DB 연결 생성 부담을 줄였고, 쓰기 연속성과 대규모 장시간 부하는 별도 검증 과제로 남겼다.

## 2. 전체 아키텍처

공개 화면과 읽기 API는 Vercel에 있다. 평시 공지는 Solid Cloud 기본 VM의 FastAPI·PostgreSQL에서 읽는다. 별도 HA 시험 VM에 운영 조회용 읽기 전용 복제본을 두었고, Vercel Blob에는 마지막으로 게시한 공개 공지를 보관한다. 운영자 PC에서는 학교 VPN과 SSH를 통해 상태 확인과 승인 복구를 수행한다. API 이중화 시험과 DB 승격 시험은 기본 데이터와 분리했고, 로컬에서는 Docker·임시 SQLite로 통합 시험과 기록 재생을 수행했다. [현재 배포와 Terraform 범위](DEPLOYMENT_SCOPE.md) · [재현 안내](RUNBOOK.md)

```mermaid
flowchart TB
    visitor["관람객"] --> web["Vercel · 축제 공지와 조회"]
    owner["공지 담당자"] --> admin["Vercel · 관리자 인증과 등록"]
    operator["운영자 PC · VPN과 SSH"] --> api
    subgraph base["Solid Cloud 기본 서비스 VM"]
        api["FastAPI"]
        db[("기본 PostgreSQL")]
        api --> db
    end
    subgraph ha["접속·DB 전환 시험 VM 두 대"]
        reader["운영 읽기 전용 API"] --> replica[("운영 조회 복제본")]
        isolated["별도 시험 API와 시험 DB 쌍"]
    end
    web -->|"평시 HTTPS 중계"| api
    admin -->|"인증된 등록만"| api
    db -. "비동기 WAL 복제" .-> replica
    web -->|"원본 실패 시"| reader
    web -->|"대기 경로도 실패 시"| blob[("Vercel Blob · 마지막 공개 게시본")]
    evaluator["평가자"] --> demo["Vercel · 시연 진행과 결과"]
    subgraph fo["API 이중화 시험 VM 세 대"]
        runner["게이트웨이 · HAProxy와 시험 실행기"]
        api_a["API A VM"] --> db_test[("공용 시험 PostgreSQL")]
        api_b["API B VM"] --> db_test
        runner --> api_a
        runner --> api_b
    end
    demo --> runner
    runner -. "별도 회차의 시험 제어" .-> isolated
    local["로컬 PC"] --> tests["Docker 통합 시험·격리 복원·임시 SQLite 재생"]
```

![그림 1. 공개 서비스의 등록과 조회 경로](assets/architecture-01.png)

**그림 1. 공개 서비스의 등록과 조회 경로** · [크게 보기](assets/architecture-01.png) · [draw.io 원본](DKU-Festival-Architecture.xml)

등록은 관리자 인증을 거쳐 기본 DB로 전달된다. 조회는 기본 API, 대기 API, 마지막 공개 게시본 순으로 시도한다.

### 사용자 요청 처리

공개 관람객은 Vercel HTTPS 주소로 접속한다. Vercel은 기본 Solid Cloud API를 먼저 조회하고, 연결 실패나 5xx 시 대기 DB를 읽는 별도 API를 확인한다. 앞선 경로에서 응답을 얻지 못하면 마지막 공개 게시본을 사용한다. 실험이 공개 주소를 격리 시험 API로 연결하는 동안에는 해당 API의 실패 응답을 전달한다. 아래 흐름도는 API VM 전환과 정상 30분 SLO 검증에 쓴 별도 경로다. 학교 VPN과 SSH는 그 시험 및 운영 관리 경로에 사용했다. [공개 조회 라우팅 코드](../review-site/api/notices.js) · [시험 요청과 DB 경로](NOTICE_FAILOVER.md)

```mermaid
sequenceDiagram
    participant C as 사용자 PC
    participant G as 시험 게이트웨이의 HAProxy
    participant A as 준비 상태가 정상인 API VM
    participant D as 공용 시험 PostgreSQL
    C->>G: VPN·SSH 터널로 목록 또는 상세 조회
    G->>A: 사설 SSH 포워딩으로 HTTP 전달
    A->>D: 전용 역방향 포워딩으로 공지 조회
    D-->>A: 조회 데이터
    A-->>G: HTTP 응답과 요청 ID
    G-->>C: HTTP 응답과 처리 백엔드 표식
```

`/health/live`는 앱이 HTTP에 응답하는지를 보고, `/health/ready`는 앱이 DB 공지 테이블을 읽을 수 있는지를 확인한다. API는 요청 ID를 응답 헤더와 앱 로그에 함께 남긴다. 이를 통해 PC가 받은 응답과 VM이 처리한 로그를 연결하고, PC의 왕복·전송 시간을 포함한 관측과 VM 내부 처리시간을 구분했다. HAProxy는 `ready`의 200을 1초 간격으로 확인하며 연속 실패 두 번에 해당 API를 제외하고 연속 성공 두 번에 재합류시킨다. [상태 경로와 요청 로그](../notice-api/app.py) · [HAProxy 헬스체크 구현](../scripts/notice_failover.py)

### 설계 대안과 장애 범위

| 대안 | 선택 이유와 한계 | 자원 부담 |
|---|---|---|
| 한 VM에 API와 DB 배치 | 동일 컨테이너와 데이터를 유지한 S1·S2 비교에 적합하다. VM 전체 중단 시 API와 DB가 함께 영향을 받는다. | Small VM 1대 |
| API VM 두 대와 시험 게이트웨이·DB | API VM 한 대를 실제로 끄고 동일 주소에서 다른 API가 조회를 이어받는지 확인할 수 있다. 게이트웨이와 DB는 여전히 같은 VM에 있다. | 별도 Small VM 3대 |
| 운영 조회에 대기 DB·게시본 연결 | 기본 경로가 끊겨도 같은 공개 주소에서 읽을 수 있다. 쓰기는 기본 DB에 의존하며 비동기 복제 지연과 게시본 최신도에 제약이 있다. | 운영 복제본에 기존 시험 VM 재사용 |
| 두 VM의 DB 승격 시험 | 별도 데이터로 DB 자동 승격과 API·DB 동시 장애 전환을 검증했다. 공개 Vercel 자체 장애와 운영 쓰기 전환은 미검증이다. | 별도 Small VM 2대 |

기존 Shared Network에 표시된 서비스 목록에는 관리형 로드 밸런서가 없었다. 로드 밸런서가 표시된 다른 오퍼링은 있었으나 계정에서 두 백엔드의 헬스체크와 장애 전환을 실제로 검증한 범위는 HAProxy 시험 환경이다. 검증된 공유 네트워크와 SSH 포워딩을 사용한 이유는 서비스 환경과 분리하면서 VM 단위 장애를 시험할 수 있었기 때문이다. 이 API VM 시험에서는 게이트웨이·시험 PostgreSQL·VPN을 가동 상태로 유지했다. 공개 접속 중계와 DB 장애는 7장의 별도 실험에서 다뤘다. [오퍼링 확인과 시험 구성을 선택한 근거](NOTICE_FAILOVER.md#계정과-구성-선택)

평시 성능은 DB 연결 풀로 개선했다. Vercel Blob은 원본 접근이 어려울 때 마지막 공개 공지를 제공한다. 별도 시험에서는 첫 목록을 2초간 저장하고, 등록 직후 캐시를 비웠다. 적중률과 DB 조회 감소는 부록 B에서 비교한다.

## 3. Terraform 배포와 재현성

Terraform 루트 4개는 초기 시험, 기본 서비스, API 이중화 시험, 접속·DB 전환 시험이다. CloudStack Provider 0.5.0으로 기존 Shared Network·Ubuntu 24.04 이미지·Small 사양을 선택해 VM을 생성하고 cloud-init에 SSH 공개키를 전달한다. 이후 SSH 배포 스크립트가 게스트의 Compose·HAProxy·systemd를 구성한다. 12월 11일 읽기 전용 점검에서 실행 VM **6대**가 Terraform 출력의 기본 1대·API 시험 3대·접속 및 DB 시험 2대와 일치했다. [배포 목록과 대조 근거](DEPLOYMENT_SCOPE.md)

공유 네트워크·이미지·사양과 학교 VPN은 제공된 환경을 사용한다. Vercel 프로젝트·Blob·HTTPS 중계 등록과 운영 조회 복제본은 별도 CLI·스크립트 절차를 사용한다. 기본 서비스 DB 데이터와 승인 기록은 별도 백업·복원 대상이다. 빈 계정에서 공개 서비스 전체를 재생성한 실측은 없으며, 이번 Terraform 구성에서 클라우드 관리형 LB나 방화벽을 새로 만든 기록은 없다. [외부 의존성과 게스트 구성](DEPLOYMENT_SCOPE.md#terraform-적용-뒤-필요한-배포-작업)

```mermaid
flowchart TB
    input["기존 네트워크·이미지·사양과 공개키 준비"]
    checks["Terraform init · fmt 검사 · validate · TFLint"]
    plan{"plan의 대상과 생성·변경·삭제 수 확인"}
    vm["대상 구성과 별도 state에서 apply"]
    hold["대상과 입력 재확인"]
    guest["cloud-init · SSH · 게스트 배포"]
    verify["버전 · 상태 · 공지 조회 확인"]
    public["Vercel · Blob · HTTPS 중계는 별도 설정과 확인"]
    input --> checks --> plan
    plan -->|"계획 일치"| vm --> guest --> verify
    plan -->|"예상 밖 변경"| hold
    verify --> public
```

| 환경 | 재현 흐름과 증빙 |
|---|---|
| 초기 시험 | 계획에서 VM 1대만 확정해 생성하고, 공개키 SSH와 초기화 표식을 확인했다. 별도 삭제 계획을 적용한 뒤 VM·볼륨·Terraform 상태 자원이 0개임을 대조했다. [원본 검증](../evidence/smoke-vm/VERIFICATION.md) |
| 기본 서비스 | `notice_cloud.py prepare`로 입력을 준비하고 `init`, `fmt -check`, `validate`, `plan`을 실행한다. 저장된 계획의 생성·변경·삭제를 대조한 뒤 `apply`와 `deploy_notice_vm.py deploy`, `verify`를 수행한다. [PowerShell 재현](NOTICE_VM.md#배포-재현) · [기본 VM 원격 검증](../evidence/notice-service-vm/verification.json) |
| API 이중화 시험 | `notice_failover_cloud.py`의 `prepare`, `init`, `plan`, `apply`와 `notice_failover.py deploy`를 사용한다. 별도 state와 시험 데이터를 사용하며 계획에서 시험 VM 3대 생성, 변경·삭제 0건을 확인했다. [PowerShell 재현](NOTICE_FAILOVER.md#검증-범위와-재현) · [계획 확인](../evidence/notice-service-vm/api-vm-failover/preflight.json) |
| 접속·DB 전환 시험 | `notice-ha`가 VM 2대를 생성하고 게스트 스크립트가 앱과 DB 복제 구성을 배포한다. 3대 API 시험 구성과 2대 접속·DB 시험 구성의 전체 삭제·재생성은 미검증이다. [배포와 실측](NOTICE_HA_PAIR.md) · [Terraform 재현 범위](DEPLOYMENT_SCOPE.md#terraform이-직접-재현하는-범위) |

2026-12-04 19:25 KST에 당시 기본 서비스와 API 이중화 Terraform 소스를 검사했다. Terraform **v1.16.2**, TFLint **0.66.0**, 내장 Terraform Language 0.17.0의 `recommended` 규칙을 사용했다. 두 구성의 `fmt -check -recursive`, `validate -json`, TFLint가 모두 종료 코드 0이었다. 각 구성의 발견·조치·보류는 0건이며 `validate` 오류·경고도 0건이었다. 검사는 소스 사본에서 backend를 끄고 수행했다. 규칙의 범위는 Terraform 언어이며 CloudStack 네트워크·방화벽·접근 제어의 실제 동작은 별도 범위다. 12월 2일 기본 서비스 검사와 양성 대조군은 당시 소스의 별도 기록으로 보존했다. [당시 원시 결과](../evidence/terraform-static-analysis/20261204T102550386337Z/verification.json) · [결과 캡처](../evidence/terraform-static-analysis/20261204T102550386337Z/capture.png) · [PowerShell 재현](RUNBOOK.md#두-terraform-구성-정적-분석) · [이전 검사](../evidence/terraform-static-analysis/20261202T144827661182Z/verification.json)

서비스용 Terraform에서 기본 VM 이름을 기본값으로 유지하고, 검증에서는 다른 이름과 state를 사용했다. 같은 소스로 최초 생성 → 삭제 계획 적용 → 재생성 → 최종 정리를 검증했다. 계획은 순서대로 생성·변경·삭제 **1/0/0, 0/0/1, 1/0/0, 0/0/1건**이었다. 두 번의 삭제 직후 시험 VM·루트 볼륨·state 관리 자원은 각각 **0개**였다. 재생성 후 VM과 루트 볼륨의 식별자가 모두 달라졌으며, 공지 API v0.2.0에서 등록 201과 상태·버전·목록·상세 200을 다시 확인했다. 기본 서비스와 이중화 시험 환경의 조회는 읽기 전용으로 확인했다. [재현 명령](RUNBOOK.md#서비스용-terraform-삭제-후-재생성) · [재생성 원시 증빙](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json)

재생성 검증에서는 별도 시험 데이터로 기능을 확인했다. 기본 서비스 DB의 복원 범위는 7장의 별도 백업·복원 결과를 따른다. 이중화의 `nodes` 출력은 이름·구조·민감 설정을 그대로 유지해 `outputs.tf`로 옮겼다. `terraform.tfvars.example`에 다섯 변수의 예시 값을 분리했다. [이중화 출력](../terraform/notice-failover/outputs.tf) · [예시 입력](../terraform/notice-failover/terraform.tfvars.example) [기본 VM 정리 시 데이터 영향](NOTICE_VM.md#서비스-중지와-terraform-정리)

12월 11일 비공개 GitHub 저장소의 CI에서 **Terraform 구성 4개**가 포맷 검사, 읽기 전용 초기화, 구성 검증, TFLint를 통과했다. 첫 실행의 CloudStack Provider Linux 체크섬 누락은 같은 버전의 Linux 체크섬을 잠금 파일에 추가해 해결했다. CI 작업은 소스 검사로 구성했으며 VPN을 통한 배포는 기존 PowerShell·SSH 절차로 수행한다. [CI 워크플로](../.github/workflows/terraform-ci.yml) · [실행 및 Gitleaks 검증](../evidence/submission/captures/20261211/ci-verification.json)

![그림 2. Terraform 배포 범위와 Solid Cloud VM 6대의 역할](assets/architecture-02.png)

**그림 2. Terraform 배포 범위와 Solid Cloud VM 6대의 역할** · [크게 보기](assets/architecture-02.png) · [draw.io 원본](DKU-Festival-Architecture.xml)

기본 서비스 1대, API 전환 시험 3대, DB 전환 시험 2대가 같은 네트워크를 쓴다. 운영 조회 복제본은 시험 VM 한 대에 별도 볼륨으로 배치했다.

## 4. 감시와 승인 기반 복구 설계

감시 CLI는 `live`, `ready`, 목록을 별도로 관측한다. 새 감시 규칙은 두 DB 의존 경로 각각에서 연속 503 세 건이 5초 안에 완료됐는지 확인한다. 각 경로의 마지막 실패와 `live` 200은 4초 이내에 관측돼야 한다. SSH 확인에서 PostgreSQL 종료를 확인한 경우 새 제안을 저장한다. SSH 조회 동안 회복 신호나 다른 오류가 들어오면 당시 근거로 시작을 제안하지 않는다. 관측과 승인에 쓰는 근거는 요청 ID·상태 코드·완료 시각이며, 요청 로그와 연결할 때 공지 내용은 기록하지 않는다. [감시 규칙과 로컬 재현](STATUS.md#엇갈린-503과-복구-제안-누락-로컬-검증) · [진단 코드](../scripts/diagnose_notice.py) · [감시 코드](../scripts/watch_notice.py)

```mermaid
flowchart TB
    monitor["HTTP 상태 수집 · 요청 ID 로그 대조"]
    suspect{"live 200 · DB 의존 경로 연속 503"}
    inspect{"SSH가 PostgreSQL 종료를 확인"}
    proposal["SQLite에 같은 장애의 제안 한 건 저장"]
    pause["LangGraph 승인 대기 체크포인트 저장"]
    decide{"운영자 판단을 승인 저장소에서 조회"}
    guard{"열린 승인 제안과 현재 DB 상태 확인"}
    start["제안 ID별 실행 확보 · 지정 Compose DB 한 번 시작"]
    recover["상태·목록의 연속 정상과 기존 공지 확인"]
    audit["실행 결과 기록 · 회복 관측으로 제안 종료"]
    hold["보류 또는 종료 사유 기록"]
    monitor --> suspect
    suspect -->|"충족"| inspect
    suspect -->|"조건 부족"| monitor
    inspect -->|"종료 확인"| proposal --> pause --> decide
    inspect -->|"이미 회복·확인 실패"| hold
    decide -->|"대기"| pause
    decide -->|"거절·이미 회복"| hold
    decide -->|"승인 후 재개"| guard
    guard -->|"실행 가능"| start --> recover --> audit
    guard -->|"이미 실행됨·조건 변경"| hold
```

LangGraph의 체크포인트는 **어느 제안에서 대기 중인지**를 복원한다. 승인 기록과 DB 시작 권한은 기존 승인·실행 SQLite에서 확인한다. 실행기를 호출하기 전 기존 제안 상태를 읽고, SQLite 트랜잭션이 제안 ID별 실행을 한 번만 확보한다. VM에서도 같은 컨테이너와 종료 시각을 확인한 다음 지정된 Compose 서비스의 시작을 호출한다. 결과가 미확인인 경우 기존 실행을 기록으로 유지하고, 같은 제안의 재요청은 기존 실행을 조회한다. 프로세스 재시작이나 중복 재개 때도 같은 명령을 다시 발행하지 않도록 워크플로 체크포인트와 실행 이력을 분리했다. [승인 저장소](../scripts/notice_approvals.py) · [LangGraph 체크포인트](../scripts/notice_recovery_graph.py) · [복구 실행과 DB 확인](../scripts/execute_notice_recovery.py)


![그림 3. 평가자용 S1 승인 복구와 S2 부하 비교](assets/architecture-03.png)

**그림 3. 평가자용 S1 승인 복구와 S2 부하 비교** · [크게 보기](assets/architecture-03.png) · [draw.io 원본](DKU-Festival-Architecture.xml)

공개 S1은 평가자가 복구를 승인한다. 공개 S2는 동일한 시험 DB에서 연결 풀을 끄고 켰을 때의 차이를 측정한다. 5·6장의 기본 VM 실험과 구분한다.

## 5. S1 — PostgreSQL 중단과 운영자 승인 복구

### 상황 설정과 대응 목표

축제 공지 API는 살아 있지만 PostgreSQL이 중단돼 관람객이 공지를 조회할 수 없는 상황을 가정했다. 기본 서비스 VM에서 API와 DB 볼륨을 유지하고 Compose의 PostgreSQL 컨테이너만 중단했다. 목표는 장애 근거로 복구 제안 한 건을 만들고, 운영자 승인 뒤 새 LangGraph 프로세스에서 같은 제안을 재개해 DB를 한 번 시작하는 것이다. `ready`와 목록이 각각 연속 세 번 HTTP 200을 반환하고 기존 공지 상세가 일치하면 회복으로 판정했다. 두 기본 VM 회차는 API v0.2.0과 DB 연결 풀 최대 4개로 수행했다. [S1 시나리오와 재현 절차](../scenarios/S1-outage.md)

### 분 단위 타임라인

시각은 2026년 KST다. 분 단위로 정리하고, 동일 분 안에서 감지·승인·복구의 순서를 볼 수 있도록 초 단위 기록을 덧붙였다.

| 회차·시간 | 확인한 신호와 조치 |
|---|---|
| 12월 3일 21:32 · 기본 VM | 보조 타이머를 활성화한 뒤 21:32:59.665에 PostgreSQL 종료를 확인했다. |
| 12월 3일 21:33 · 제안 누락 | PC에서 21:33:01.562에 첫 503을 관측했다. 감시는 제안을 만들지 못했다. VM 저널의 21:33:59.735 기록에서 보조 타이머의 DB 시작 호출을 확인했다. |
| 12월 3일 21:34 · 타이머 복구 | PC에서 21:34:03.263에 `ready`와 목록이 각각 연속 세 번 200을 반환했다. [타임라인 원본](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/summary.json) · [VM 요청 대조](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/vm-correlation.json) |
| 12월 4일 15:29 · 감지와 제안 | VM에서 15:29:16.625에 보조 타이머 활성을 확인하고, 15:29:16.990에 PostgreSQL 종료를 확인했다. PC 감시기는 15:29:18.819에 첫 503을 보고 15:29:23.598에 장애를 의심했다. SSH 확인을 거쳐 15:29:24.302에 제안 한 건을 저장했다. |
| 12월 4일 15:29 · 승인과 재개 | 새 프로세스에서 같은 승인 대기 지점을 읽었다. 15:29:27.595에 명시적으로 승인하고 15:29:27.619에 LangGraph 재개를 요청했다. VM에서 15:29:35.020에 시작 명령이 발행됐고 15:29:35.534에 성공 반환했다. |
| 12월 4일 15:29 · 회복 확인 | 15:29:47.083에 PC 독립 관측에서 두 조회 경로가 각각 연속 세 번 200을 반환했다. 같은 제안으로 다시 재개해 기존 실행 ID를 받았고, 같은 VM 저널 구간에서 추가 시작 호출이 없음을 대조했다. [타임라인 원본](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) · [감시 이벤트](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/watch-events.jsonl) · [실행과 VM 저널 대조](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261204T062902849772Z/verification.json) |

### 조치 내용과 설계 변경

- 두 의존 경로가 공통 시간 창에 들어와야 했던 규칙을 바꿨다. 경로별 연속 실패와 최신성을 평가하고, SSH에서 PostgreSQL 종료를 확인한 경우에 제안한다. 조회 도중 정상 응답이나 다른 오류가 들어오면 제안을 보류한다. 감시 요청 ID와 완료 시각, SSH 관측을 함께 기록한다.
- 승인 대기는 LangGraph 체크포인트에 저장한다. 재개 시 승인과 장애 상태를 SQLite에서 재확인하며, 실행기는 제안 ID별 권한을 한 번만 확보하고 시작 직전 같은 DB가 종료 상태인지 확인한다. 승인 경로가 실패하면 VM 측 보조 타이머가 서비스의 복구를 맡는다.
- **Terraform 변경 0건.** 기존 VM과 DB 볼륨을 유지했다. 장애 주입과 복구는 기존 Compose의 `db` 서비스에서 수행했다. [판정 변경의 로컬 재생](../evidence/notice-local/watch-staggered/20261204T062124052662Z/comparison.json)

### 대응 전후 수치 비교

| 지표 | 12월 3일 · 제안 누락과 보조 타이머 | 12월 4일 · LangGraph 승인 복구 |
|---|---|---|
| DB 중단 중 HTTP 관측 | `live` 200 유지, `ready`와 목록 각각 503 29건 | 감시 `live` 85건 모두 200, `ready`와 목록 각각 503 13건 |
| 승인 경로 DB 시작 / 타이머 시작 | 0회 / 1회 | **1회 / 0회** |
| 승인 경로 중복 재개 | 승인 제안이 없어 측정하지 못함 | 기존 실행 ID 반환, **추가 시작 0회** |
| 독립 PC의 첫 503 → 두 경로 각각 연속 200 세 번 | **61.701초** | **28.063초** |
| 최종 상태 | API·DB `healthy`, 기존 공지 조회 성공 | API·DB `healthy`, 기존 공지 상세 일치, 볼륨 유지 |

12월 4일 감시기에서 첫 503부터 장애 판단까지 **4.779초**, 제안 저장까지 **5.483초**였다. 판정에 사용한 요청 ID 7개를 VM 앱 로그와 대조했다. 사전 회귀 시험 64개를 통과했다. 위 두 회차에는 각각 타이머 대기와 사람의 승인 시간이 포함되므로, 기록된 시간은 그 회차의 결과로 해석한다. [12월 4일 실측](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) · [회귀 시험 기록](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/local-test-results.txt)

### 평가자 공개 격리 회차

12월 10일 20:36 KST 공개 시연에서는 브라우저가 목록 503과 승인 대기, 재기동 뒤 200을 확인했다. 아래 시각은 같은 회차의 공개 접수와 격리 실행기 기록을 KST로 표시한 값이다. 승인 시각은 Vercel 접수 기록, DB 시작과 회복은 격리 실행기의 기록이다. 이 회차에서는 **첫 503부터 회복 검증까지 15.540초**, **DB 시작 1회**, **중복 재개 추가 시작 0회**를 확인했다. 기본 VM의 28.063초와는 별도 회차다. [공개 브라우저 검증 원본](../evidence/notice-service-vm/latest-s1-timeline/20261210T113553117757Z/verification.json) · [대조 JSON](../evidence/submission/captures/20261211/cross-check.json)

| KST | 관측 및 조치 |
|---|---|
| 20:36:12.645 | 첫 목록 HTTP 503 관측 |
| 20:36:17.749 | 복구 제안 생성 |
| 20:36:19.665 | 운영자 승인 접수 |
| 20:36:21.216 | PostgreSQL 시작 기록 |
| 20:36:28.185 | 준비 상태·목록·기존 공지 상세 200 검증 |

![공개 승인 회차와 기본 VM의 타이머·승인 복구 실측 비교](../evidence/submission/captures/20261211/s1-approval.png)

### 포스트모템

서비스 조회가 503으로 바뀐 직접 원인은 PostgreSQL 중단이었다. 별도로, 12월 3일의 대응 지연은 감시가 제안을 만들지 못해 타이머까지 대기하는 경로에서 생겼다. 당시 감시기 자체의 요청별 원본이 없어 두 경로가 같은 5초 창에 들어가지 않았다는 설명은 가능성으로 남긴다. 당시 실측 간격을 반영한 로컬 입력으로 누락 조건을 재현했고, 경로별 평가와 최신 상태 재확인으로 보완했다. 이후에는 감시기 표본과 SSH 완료 시각을 저장하고, 상태 조회 실패·조회 중 회복·중복 제안의 회귀 시험으로 재발을 확인한다. 이 승인 경로는 기존 볼륨을 유지한 PostgreSQL 재기동을 수행한다. 운영 공개 조회의 자동 우회와 Patroni 격리 승격은 7장에서 각각 기록했다. [판정 전후 실험](../evidence/notice-local/watch-staggered/20261204T062124052662Z/comparison.json)

## 6. S2 — 공지 목록 요청량 10배 증가

### 상황 설정과 대응 목표

축제 공지 발표 직후 목록 요청이 평시 2건/초에서 약 20건/초로 증가한다고 가정했다. 같은 VM과 공지 데이터로 연결 풀 적용 전후를 측정해, 조회 성공을 유지하면서 VM 앱 처리시간 p95와 PostgreSQL 신규 세션이 줄어드는지 확인했다. 실제 발송률·HTTP 상태·PC 응답시간·VM 자원 사용량도 함께 기록했다. [시험 조건과 부하 생성](../scenarios/S2-growth.md#측정-조건)

### 분 단위 타임라인

2026년 12월 2일 기본 서비스 VM 실험의 KST 시각이다.

| 시간 | 확인한 신호와 조치 |
|---|---|
| 19:56~19:59 | v0.1.0에서 기준 부하를 두 번 측정했다. 20건/초 목표 구간에서 DB 신규 세션 313~316건을 확인했다. |
| 20:02 | 20:02:19에 같은 VM의 API 컨테이너를 v0.2.0으로 교체했다. 프로세스당 최소 1개·최대 4개의 DB 연결을 재사용하도록 했고 DB 컨테이너와 볼륨이 같은지 확인했다. |
| 20:02~20:05 | 20:02:43부터 개선 버전에서 같은 부하를 두 번 측정했다. |
| 20:06 | 기존 공지 조회, 신규 시험 공지 등록·조회, 준비 상태와 정상 감시를 확인했다. |

[전체 타임라인](../scenarios/S2-growth.md#타임라인) · [배포 실측](../evidence/notice-service-vm/s2-growth/deployment.json) · [기능 재검증](../evidence/notice-service-vm/s2-growth/functional-verification.json)

### 조치 내용과 설계 변경

요청마다 만들던 PostgreSQL 연결을 Psycopg 연결 풀로 재사용했다. 전후 각 두 회차에서 같은 `GET /notices?page=1&page_size=20` 경로로 **2 → 5 → 10 → 20 → 2 RPS**를 구간당 15초씩 보냈다. 같은 PC의 VPN·SSH 경로와 209바이트 응답, 3초 타임아웃, 동시 요청 8건 상한을 유지했다. 구간에서 5xx와 타임아웃이 합계 3건이 되거나 준비 상태가 연속 두 번 실패하면 증량을 중단했다.

**Terraform 변경 0건.** API 컨테이너만 바꿨다. 추가 할당은 VM 0대와 디스크 0 GiB였고, 학생 계정의 실제 청구액은 확인하지 못했다. [측정 조건과 비용](../scenarios/S2-growth.md#변경-내용과-비용)

### 대응 전후 수치 비교

아래는 목표 20 RPS 구간의 값이다. DB 신규 세션에는 헬스체크와 지표 수집용 연결도 포함된다.

| 구성·회차 | 실제 RPS | HTTP 200 / 발송 | PC p95 (ms) | VM 앱 p95 (ms) | DB 신규 세션 |
|---|---:|---:|---:|---:|---:|
| [변경 전 1](../evidence/notice-service-vm/s2-growth/before/20261202T105626828000Z/measurement.json) | 19.997 | 300/300 | 154.599 | 51.843 | 316 |
| [변경 전 2](../evidence/notice-service-vm/s2-growth/before/20261202T105802415000Z/measurement.json) | 19.796 | 297/297 | 294.557 | 61.504 | 313 |
| [변경 후 1](../evidence/notice-service-vm/s2-growth/after/20261202T110243790000Z/measurement.json) | 19.988 | 300/300 | 221.087 | 8.616 | 11 |
| [변경 후 2](../evidence/notice-service-vm/s2-growth/after/20261202T110421797000Z/measurement.json) | 19.980 | 300/300 | 135.477 | 7.395 | 9 |

기준 2회차에서 동시 요청 상한으로 예정 요청 3건을 발송하지 못했다. 네 회차에서 실제 발송한 **2,337건은 모두 HTTP 200**이었다. 성장 구간의 성공 100건당 신규 DB 세션은 **105.36개에서 3.33개**로 약 **96.8% 감소**했고 개선한 두 회차의 VM 앱 p95는 모두 **9ms 미만**이었다.

12월 12일 축제 공지 6건으로 가상 인원과 요청량을 함께 늘린 결과와 비용은 부록 A에 정리했다.

![목표 20 RPS의 연결 풀 전후와 별도 40 RPS 구간 실측 요약](../evidence/submission/captures/20261211/s2-growth.png)

별도 공개 격리 회차인 12월 11일에는 VM 내부에서 **2 → 5 → 10 → 20 → 40 → 2 RPS**를 15초씩 시험했다. 최고 구간은 실제 **40 RPS**, **600/600 HTTP 200**, VM 앱 p95 **4.712ms**, VM 루프백 응답 p95 **6.977ms**였다. 전체 1,185건의 요청 ID와 상태 코드를 VM 로그와 대조했다. 이 회차는 연결 풀 적용 상태에서 시연 페이지가 시작한 추가 실험이며, 실제 부하는 격리 VM의 루프백 생성기가 보냈다. 외부 인터넷 사용자 경로의 처리량은 이 값으로 판단할 수 없다. [공개 회차 검증](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/verification.json) · [요청별 증빙](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/public-evidence.json)

### 포스트모템

기준 버전은 DB 작업마다 연결을 만들었다. 새 세션이 목록 요청 수에 가까웠고, 연결 재사용 뒤 세션 수와 VM 앱 처리시간이 함께 줄었다. PC p95의 전후 범위는 겹쳤다. VPN·SSH를 포함한 사용자 경로의 지연에는 여러 단계가 포함되므로 이후에는 VM 앱 시간과 사용자 경로 시간을 각각 계속 측정한다. 부하 회귀를 확인할 때는 같은 요청률에서 p95와 성공률, DB 신규 세션·풀 대기·CPU를 함께 보고, API를 복제하는 경우 프로세스 수와 풀 크기를 함께 제한한다. 이번 측정은 짧은 목록 조회를 다뤘으며 장시간 처리량, 포화 지점, 청구액 절감은 미측정이다. [S2 부하 실험 기록](../scenarios/S2-growth.md)

## 7. 가용성, 백업과 복원 검증

![그림 4. API VM 장애 전환과 격리 PostgreSQL 자동 승격](assets/architecture-04.png)

**그림 4. API VM 장애 전환과 격리 PostgreSQL 자동 승격** · [크게 보기](assets/architecture-04.png) · [draw.io 원본](DKU-Festival-Architecture.xml)

A는 API VM 한 대를 끈 실험이다. B의 57.313초는 12월 8일 게이트웨이 내부에서 측정한 값이다. 12월 11일 공개 주소에서 측정한 30.059초는 별도 회차다.

### API VM 장애 전환

시험 게이트웨이의 같은 주소에서 목록과 상세를 각각 0.5초마다 조회했다. API A VM을 한 번 중단했다가 다시 시작하고, 요청 경로와 응답 속 백엔드 식별자를 기록했다. 목적은 실제 VM 중단 중에도 API B가 조회를 계속 처리하며, 되살아난 API A가 다시 합류하는지 확인하는 것이었다. [측정 조건과 전체 원시 결과](../evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json)

| 구간 | 성공 / 발송 | 관측 |
|---|---:|---|
| 정상 | 80/80 | 두 API가 같은 게이트웨이 주소에서 처리 |
| 중단 전환 | 16/18 | HTTP 503 2건 |
| API A가 꺼진 구간 | 101/101 | API B가 모든 조회 처리 |
| 재시작 및 합류 대기 | 173/173 | 시험 주소에서 조회 유지 |
| 합류 후 | 38/38 | 각 API가 19건씩 처리 |
| 전체 | 408/410 (99.512%) | 시험 목표 95% 충족 |

VM 중단 요청부터 두 조회 경로가 각각 연속 세 번 200을 반환하기까지 **6.112초**로 목표 10초 이내였다. VM이 꺼졌다고 확인한 시점을 기준으로 하면 **1.345초**였다. 각각의 시작점을 구분해야 동일 시험을 다시 비교할 수 있다. 검증한 범위는 게이트웨이·PostgreSQL과 시험 접속 경로가 가동 중일 때의 API 단일 VM 장애다. [전환 단계와 원시 표본](../evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json)

### 정상 운용 30분 조회 SLI·SLO

목록과 기존 시험 공지 상세를 2026년 12월 3일 18:02:07~18:32:07 KST 동안 같은 사용자 접속 주소로 조회했다. 경로당 5초 간격, 최대 동시 요청 2건, 요청당 타임아웃 3초다. SLI는 경로별 유효한 HTTP 200 건수 ÷ 실제 요청 시도 수 × 100으로 계산했다. 실제 실행에서는 예정한 360건을 경로마다 모두 발송했다. 목록은 응답 형식을, 상세는 형식과 시험 공지 ID를 검증했다. 5xx·타임아웃·연결 실패·본문 형식 검증 실패는 실패로 집계하며, 측정기가 발송하지 못한 표본은 별도 집계하고 완전한 30분 판정을 보류한다. [판정 계획](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/plan.json) · [요청별 원시 표본](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/samples.jsonl)

| 경로 | 예정 / 발송 | 성공 | 실패 / 허용 실패 | 실측 SLI | SLO |
|---|---:|---:|---:|---:|---|
| 목록 | 360/360 | 360 | 0/3 | 100% | 99.0% 충족 |
| 상세 | 360/360 | 360 | 0/3 | 100% | 99.0% 충족 |
| 합산 참고 | 720/720 | 720 | 0 | 100% | 경로별 판정 적용 |

360건 중 4건이 실패하면 성공률은 약 98.89%가 되므로 경로별 허용 실패는 최대 3건이다. 이 결과는 장애를 추가하지 않고 관측한 30분과 학교 VPN·SSH를 거친 경로에 적용된다. 월간 가용성은 미측정이다. 장애 시 조회 결과는 아래의 별도 시험에 해당한다. [목표 달성 판정 원본](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/summary.json)

### 공개 접속 경로 우회

평소 공개 Vercel 주소는 HTTPS 중계로 기본 Solid Cloud API를 조회한다. 12월 11일 첫 시험에서는 원본 경로가 실패할 때 Vercel Blob의 마지막 게시본으로 우회했다. 후속 실험에서 실제 대기 PostgreSQL 조회를 앞에 추가했다. 격리 시연은 자체 시험 API의 HTTP 결과를 사용한다.

2026년 12월 11일 21:36 KST에 기본 VM의 외부 연결 서비스만 잠시 정지했다. VM 내부 live와 ready는 각각 HTTP 200이었다. 공개 목록·상세는 정지 전 직접 조회, 정지 중 저장본 조회, 해제 후 직접 조회에서 모두 HTTP 200을 반환했다. 저장본 목록 6건과 대표 상세의 필드가 원본과 일치했다. 정지 중 목록 3.187초, 상세 2.453초는 각 한 건의 PC 응답시간이다. 신규 공지 반영과 쓰기는 기본 경로에 의존하며, 이 시험의 장애 범위는 외부 연결 서비스의 일시 정지다. [공개 접속 원시 기록](../evidence/notice-service-vm/public-read-fallback/20261211T123610922981Z/verification.json)

### 기본 PostgreSQL 중단 중 공개 조회

12월 11일 21:52 KST, 기본 DB 컨테이너를 중단한 동안 **기본 API는 live 200, ready 503**이었다. 같은 공개 주소에서 목록·상세를 두 번씩 조회한 결과 **4/4건 HTTP 200**이었으며, 응답 출처 표식으로 실제 운영 조회용 대기 PostgreSQL을 확인했다. 목록 6건과 대표 상세의 필드가 기준 응답과 일치했다. 이 네 건의 PC 응답시간은 3.922~4.407초였다. 기본 DB 재기동 뒤 공개 조회가 원본으로 돌아왔고 WAL 스트리밍을 재개했다. [운영 성공 회차 원본](../evidence/notice-service-vm/operational-db-read-failover/20261211T125233987140Z/verification.json)

첫 회차도 대기 조회는 성공했으나 원본 복구 뒤 systemd 소켓 재활성화 제한으로 WAL 재접속이 실패했다. 프록시가 기본 DB 주소가 준비될 때까지 대기·재시도하도록 수정한 뒤 성공 회차에서 복제를 확인했다. 대기 DB는 읽기 전용 복구 모드를 유지했다. 운영자의 추가 조작 없이 **공개 조회 경로**가 전환되며, 관리자 등록은 기본 DB를 사용한다. 비동기 복제 지연으로 최신 변경이 늦게 보일 수 있다. 최대 데이터 유실, 운영 쓰기 전환, 장시간 장애 중의 조회 성공률은 미측정이다. [수정 전 회차 원본](../evidence/notice-service-vm/operational-db-read-failover/20261211T125005850713Z/verification.json) · [읽기 복제본 운영 절차](RUNBOOK.md#기본-서비스의-읽기-전용-postgresql-복제-확인)

![기본 PostgreSQL 중단 중 대기 DB 조회 4건과 복제 재개 실측](../evidence/submission/captures/20261211/operational-db-read.png)

별도 **격리 Patroni 승격** 회차에서는 같은 공개 주소에서 시험 주 DB A가 중단된 뒤 시험 대기 DB B가 자동 승격됐다. 시험 컨테이너 중단 요청부터 첫 정상은 **28.827초**, 연속 세 번 정상은 **30.059초**였다. 운영 공개 조회 우회와 격리 DB 승격의 수치는 각각 해당 회차에 적용된다. [격리 승격 원본](../evidence/notice-service-vm/public-db-failover/20261211T124145873094Z/summary.json)

### 백업 파일 복원과 RPO·RTO

| 시험 | 조건과 실측 | 원시 증빙 |
|---|---|---|
| 실제 과제 DB 백업·복원 | 가동 중인 PostgreSQL 17.11에서 `pg_dump` 사용자 지정 형식으로 백업했다. 새 볼륨을 사용하는 빈 로컬 PostgreSQL에 복원했다. 원본 스냅샷과 복원본 모두 공지 2건이며, 검증 공지의 ID·제목·본문·등록 시각이 일치했다. 원본 서비스는 실행 상태를 유지했다. | [백업·복원 검증](../evidence/submission/masked/notice-service-vm/backup-restore/20261202T135847309980Z/verification.json) |
| 로컬 모의 장애 RPO | 더미 공지 A 커밋 → 백업 → 더미 공지 B 커밋 → 모의 장애 선언 순서로 진행했다. 백업 기준 시점 추정부터 장애 선언까지 **0.951초**였다. 스냅샷 시점에 따른 범위는 **0.882~1.021초**였다. 복원본에서 A는 조회됐고, 백업 후 추가한 B 한 건은 복원되지 않았다. | [로컬 타임라인과 데이터 대조](../evidence/notice-local/rpo-rto/20261203T073259991766Z/measurement.json) |
| 로컬 모의 장애 RTO | 모의 장애 선언부터 빈 DB 준비·백업 전달·복원·검증 공지의 SQL 조회까지 **6.820초**였다. 단계별로 대상 준비 5.044초, 백업 파일 전달 0.443초, 복원 0.315초, SQL 검증 1.018초다. | [단계별 원시 시간](../evidence/notice-local/rpo-rto/20261203T073259991766Z/measurement.json) |

RPO와 RTO는 짧은 간격으로 두 공지를 등록한 격리된 로컬 실험 한 회의 값이다. 운영 시 복구 가능 시점은 백업 주기와 장애 시점에 따라 달라지며, 운영 RTO에는 원격 자원 확보와 앱 재연결·조회 확인이 추가된다. 백업 파일에는 공지 데이터가 담길 수 있어 제출 증빙에는 건수와 일치 여부를 남겼다. [백업 운영 및 재현 명령](../README.md)

### 접속 노드와 주 DB가 함께 중단되는 확장 시험

별도의 VM 두 대에 공지 API와 PostgreSQL을 각각 배치하고, 시연 PC에서 두 독립 SSH 터널을 같은 루프백 주소로 제공했다. 주 VM이 실제로 중단된 뒤 대기 DB를 승격했고, 중단 요청부터 기존 공지 상세가 같은 주소에서 연속 세 번 HTTP 200을 반환하기까지 13.032초였다. 중단 상태에서 목록·관람객 화면도 HTTP 200을 반환했다. 기존 VM은 새 볼륨의 복제본으로 재합류했다. 이 결과는 시연 PC와 학교 VPN을 전제로 한다. 클라우드 공용 로드 밸런서 전환이나 학교 VPN 자체 장애는 별도 검증 범위다. [실측과 재현](NOTICE_HA_PAIR.md)

## 8. 보안과 변경 통제

| 통제 | 구현과 확인 범위 |
|---|---|
| 접근 경로 | 기본 API는 VM의 루프백을 통해 접속하고 DB 포트를 VM 외부에 공개하지 않는다. 시험용 HAProxy·API·DB도 필요한 루프백과 전용 SSH 포워딩을 사용한다. 학교 VPN과 공개키 SSH로 검증했으며, 시험 게이트웨이의 전용 키는 지정 포워딩만 허용한다. [기본 배포](NOTICE_VM.md) · [시험 네트워크](NOTICE_FAILOVER.md) |
| 승인과 실행 범위 | 감시가 저장한 제안에는 상태 코드, DB 상태, 요청 ID를 남긴다. 운영자 승인은 별도 SQLite에 기록한다. 복구 실행은 승인된 열린 제안의 지정 PostgreSQL 서비스로 제한한다. 대상과 실제 컨테이너를 조회하고 동일 제안의 중복 호출을 차단한다. [승인 구현](../scripts/notice_approvals.py) · [복구 실행 구현](../scripts/execute_notice_recovery.py) |
| 비밀값과 제출 증빙 | DB 실행용 비밀값은 VM에서 별도로 생성하며 Terraform 변수나 state로 전달하지 않는다. API 로그는 요청의 메타데이터만 저장한다. 실제 접근 정보, 비밀 파일, 상태 파일, 공지 내용이 포함될 수 있는 원시 백업은 ZIP 작성 시 제외한다. [인증정보와 제출 제외](../README.md#인증정보와-제출-제외) |
| 관람객과 관리자 권한 | 공개 이용자는 목록·상세를 조회한다. 관리자 등록 API는 단일 관리자 세션을 확인하며, 세션 없는 요청에는 HTTP 401을 반환한다. 승인 CLI의 운영자 표시 이름은 감사용이다. 다중 운영자 계정과 역할 기반 권한은 별도 범위다. [관리 세션](../review-site/api/festival-session.js) · [등록 서버 검증](../review-site/api/festival-admin.js) |

### 외부 소프트웨어와 라이선스

[THIRD_PARTY.md](../THIRD_PARTY.md)에 소프트웨어 **42개 항목**과 관리형 서비스 **3개**를 정리했다. 추가 확인한 항목은 Patroni·etcd·HAProxy, Vercel Blob SDK, Node.js·npm·Vercel CLI, GitHub Actions와 Gitleaks를 포함한다. 소스 고정 버전, 실행에서 조회한 버전, 이미지 태그를 구분했다. 기본 API의 Python 3.13.18·Pydantic 2.14.4와 시험 게이트웨이의 HAProxy 2.8.30 패키지를 조회했다. Vercel의 Node.js는 프로젝트 설정 26.x까지 확인했으며 실제 함수 패치와 일부 이미지 다이제스트는 미확인이다. [버전 조회 기록](../evidence/submission/captures/20261211/runtime-versions.json)

제출물에는 라이선스 목록·잠금 파일·의존성 선언을 포함한다. 기존 소스 중심 범위에서는 외부 실행 파일, 이미지, 설치된 패키지를 동봉하지 않는지 최종 ZIP에서 확인한다. 외부 파일을 함께 배포할 때의 LICENSE·NOTICE와 소스 제공 조건은 구성요소별 목록에 기록했다. [라이선스와 ZIP 고지](../THIRD_PARTY.md#최종-zip-고지와-배포-범위-변경-시-조치)

## 9. AI 활용과 검증

AI는 Terraform 및 스크립트 초안, 실험 설계, 테스트 사례와 문서 정리에 활용했다. 자원 생성은 계획에서 대상과 변경 수를 확인한 뒤 실행했다. 장애 판정은 로컬 증빙 재생과 실제 VM 실험으로 각각 확인했다. 실습의 런타임 복구 판단은 HTTP·DB 상태 규칙과 운영자 승인으로 수행한다. [작업 원칙](../AGENTS.md) · [활용 및 검증 이력](../ai-log.md)

| 실제 오류 | 확인과 조치 |
|---|---|
| Terraform 계획에서 PowerShell이 경로 옵션을 분리해 `Too many command line arguments`가 발생했다. | 인수 전달을 확인하고 옵션과 경로를 하나의 인수로 인용했다. 다시 만든 계획에서 VM 1대 생성과 다른 자원의 변경·삭제 0건을 확인한 뒤 적용했다. [오류 기록](../ai-log.md) · [시험 VM 증거](../evidence/smoke-vm/VERIFICATION.md) |
| LangGraph 체크포인트에 사용한 SQLite 연결의 기본 스레드 제한 때문에 별도 프로세스 실험이 중단됐다. | 체크포인트 연결에 `check_same_thread=False`를 적용했다. 같은 제안의 승인 대기·재개, 중복 재개, 명령 결과 미확인 상태를 격리된 저장소와 모의 실행기로 다시 확인했다. [오류 기록](../ai-log.md) · [로컬 시험 결과](../evidence/notice-local/langgraph-recovery/20261203T115034828061Z/test-results.txt) |

## 10. 비용·상용화 검토와 회고

### 현재 교육 환경의 무료 사용 범위

| 항목 | 현재 사용과 비용 확인 범위 |
|---|---|
| Solid Cloud | 학교가 배정한 교육용 쿼터에서 Small VM **6대**를 사용했다. 총 6 vCPU·12 GiB 메모리·120 GiB 루트 디스크를 할당받았다. 학생 계정의 별도 청구 내역이나 학교 부담 비용은 미확인이다. [자원 조사](DEPLOYMENT_SCOPE.md#현재-배포) · [학교 제공 안내](https://cms.dankook.ac.kr/web/swcup/solid-cloud-2.0) |
| Vercel 웹·함수·Blob | 12월 11일에 연결된 Vercel 계정에서 `vercel billing overview`로 **Hobby·현재 납부액 $0.00**을 확인했다. Hobby의 기능별 사용 한도가 적용된다. [Hobby 조건](https://vercel.com/docs/plans/hobby) |
| localhost.run | 주소가 바뀔 수 있는 무료 임시 HTTPS 중계를 사용한다. 유료 고정 주소는 예산 옵션이다. [중계 실행 코드](../scripts/notice_festival_relay.py) · [무료 이용 조건](https://localhost.run/docs/free-tier) |
| GitHub Actions | 비공개 저장소에서 기본 Ubuntu 러너로 Terraform CI를 실행했다. 포함량 이내면 추가 요금이 없으며 실제 사용량과 청구는 미확인이다. [CI 결과](../evidence/submission/captures/20261211/ci-verification.json) · [GitHub 과금 기준](https://docs.github.com/en/billing/concepts/product-billing/github-actions) |

실제 월간 활성 사용자 수와 모든 서비스의 청구 합계가 확인되지 않아 현 운영의 월 사용자당 실비는 산정하지 않았다. 운영 조회 대기를 준비할 때 기존 시험 VM을 재사용했다. S2 연결 풀 적용에는 VM과 디스크 추가 할당이 없었다.

### 유료 클라우드 이전 시 예상 월 비용

AWS Lightsail 서울의 공인 IPv4 포함 Linux Small-2GB 번들을 **월 $12/대**, Vercel Pro 기본료를 배포 좌석 한 개 기준 **월 $20**으로 잡았다. 30일 운용, 월간 활성 사용자 **100명**, 포함 사용량 내 이용을 가정했다. 세금·초과 사용량·추가 디스크·백업·도메인·인건비는 예산에서 제외했다. 현재 공개 요금을 대입한 이전 예시다. [비용 산정 근거](COST_ESTIMATE.md) · [AWS Lightsail 요금](https://aws.amazon.com/lightsail/pricing/) · [Vercel Pro 요금](https://vercel.com/docs/plans/pro-plan#pro-plan-pricing)

| 이전 범위 | VM | 월 추정 합계 | 사용자 1명당 월 추정 |
|---|---:|---:|---:|
| 기본 공지 서비스 | 1 | $32 | $0.32 |
| 공개 읽기 대기 포함 최소 운영 | 2 | $44 | $0.44 |
| 시험 환경까지 포함 | 6 | $92 | $0.92 |

월 합계는 **VM 수 × $12 + Vercel 기본료 $20**, 사용자당 월 비용은 **월 합계 ÷ 100명**이다. 이 예시에서 조회 대기를 갖추면 기본 구성보다 **월 $12, 사용자당 $0.12**가 증가한다. Hobby 사용 조건과 제공량을 계속 충족하는 비상업적 이전 예시는 월 **$12·$24·$72**, 사용자당 **$0.12·$0.24·$0.72**다. 고정 터널 주소가 필요해 유료 옵션을 선택하면 월 $9 상당의 연간 구독료를 추가하는 가정이다. [요금과 제외 항목](COST_ESTIMATE.md#공개-요금-기반-월간-예산) · [중계 고정 주소 요금](https://localhost.run/docs/custom-domains)

### 적용 범위와 회고

관람객 조회는 기본 DB 장애 중에도 유지되는지 확인했다. 운영자는 감시의 근거를 보고 승인하며, 같은 제안을 다시 열어도 DB 시작 호출을 한 번으로 제한한다. S1 제안 누락을 분석하는 데에는 감시기 자체의 요청별 기록이 필요했고, S2에서는 사용자 경로와 앱 내부의 응답시간을 따로 봐야 개선 범위를 판단할 수 있었다.

축제 규모를 확대할 때는 운영·실험 VM의 유지 비용을 먼저 구분하고, 실제 이용량으로 비용을 다시 계산한다. 부하가 늘면 API 프로세스 수와 DB 풀 크기, 게이트웨이 용량을 함께 조정한다. 관리자 등록의 DB 장애 대응, 공개 진입점 자체의 장애, 장기간 SLO는 각각 별도 검증이 필요한 범위다.

## 11. 평가 항목별 근거와 제출 확인

과제 공지문과 수강생용 안내서의 평가 기준을 적용했다. 아래 표는 점수를 자체 산정하지 않고 평가자가 확인할 근거와 검증 범위를 연결한다.

| 평가 항목 | 제출 근거 | 검증 범위 |
|---|---|---|
| 기획 8점 | 축제 관람객·공지 담당자, 가용성 1순위·성능과 확장 2순위, 수치 목표 | 사용자 100명과 2·20 RPS의 수요는 실험 가정 |
| 설계 20점 | 공개 조회 및 운영 구성도, 요청·배포·승인 흐름, HAProxy·DB 복제·게시본·접근 통제 | 공개 읽기 우회 확인. 운영 쓰기와 Vercel 자체 장애 별도 |
| 구축·재현성 12점 | Terraform으로 만든 운영·시험 VM, 기본 구성 삭제·재생성·API 재검증, 변수 예시와 잠금 파일. [재생성 원본](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json) | 기본 구성에 삭제·재생성 실측 적용. 외부 설정은 별도 배포 |
| 검증·수치 15점 | S2 부하, API VM 전환, 30분 SLO, 백업과 로컬 RPO·RTO, 공개 DB 우회 | 측정 시점·부하·접속 경로별 판정. 월간 SLO와 최대 처리량 미측정 |
| 보안·DevSecOps 10점 | 접근 분리, 고정 복구 대상, TFLint·GitHub Actions CI, 마스킹, 라이선스 목록. [CI 결과](../evidence/submission/captures/20261211/ci-verification.json) · [라이선스 고지](../THIRD_PARTY.md) | CI는 네 구성의 소스 검사. 최종 ZIP의 포함·제외는 패키징 시 확인 |
| AI 활용 8점 | 실제 오류 사례와 확인 절차, 수정 후 재검증. [AI 활용 기록](../ai-log.md) | 실시간 복구는 측정 규칙과 승인으로 실행 |
| 창의·상용화 7점 | 승인 재개·중복 방지, 무료 사용 범위와 유료 이전 월·사용자당 비용 | 실제 활성 사용자 수와 전체 청구 합계는 미확인 |
| 시나리오 대응 20점 | S1 타이머와 승인 복구, S2 10배 연결 풀 전후 및 40 RPS 추가 실험, 타임라인과 포스트모템. [원본·캡처 대조](../evidence/submission/captures/20261211/cross-check.json) | S1과 S2의 원시 증빙·제출용 요약 연결 |

필수 제출물은 내용이 동일한 Markdown과 PDF, 코드 전체, 마스킹한 증빙 캡처다. ZIP에는 외부 구성요소 목록을 포함하고 실제 인증정보·Terraform state와 실제 입력 파일·원시 DB 백업·외부 바이너리와 이미지를 제외한다. 시연 영상과 PDF 본문 10~30쪽은 권장 사항이다. 소스 검사 CI는 확인했으며, 평가자 시연 주소와 실행 절차는 README와 운영 안내에 있다. 제출 전에는 PDF 렌더링과 최종 ZIP을 별도로 검사한다. [제출용 증빙 목록](SUBMISSION_EVIDENCE.md) · [제출 제외 기준](../README.md#인증정보와-제출-제외) · [시연 재현](RUNBOOK.md#평가자용-온라인-체험)

## 부록 A. 축제 공지 6건으로 다시 측정한 S2

### 가상 관람객과 요청량을 각각 10배로 늘렸을 때

12월 12일 15:42:32~15:45:40 KST, Solid Cloud 시험 VM 안에서 축제 공지 6건(5,911바이트)을 조회했다. 가상 관람객 한 명이 5초마다 한 번씩 조회하도록 시차를 뒀다. 10명에서 100명으로 늘리면 초당 2회에서 20회가 된다. 실제 방문자 수는 수집하지 않았다. 목표는 두 조건에서 각각 19 RPS 이상, HTTP 200 비율 99% 이상을 유지하면서 앱 p95와 성공당 신규 세션을 함께 줄이는 것이다.

| DB 연결 | 가상 인원 | 실제 RPS | HTTP 200 | 내부 p95 | 앱 p95 | 신규 세션 | VM CPU 최고 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 매번 연결 | 10 | 2.000 | 30/30 | 32.890 | 28.643 | 44 | 37.7% |
| 매번 연결 | 100 | 19.999 | 300/300 | 37.252 | 32.383 | 313 | 41.0% |
| 재사용 | 10 | 2.000 | 30/30 | 9.882 | 7.885 | 9 | 33.8% |
| 재사용 | 100 | 20.000 | 300/300 | 8.083 | 5.625 | 8 | 25.1% |
| 재사용 | 200 | 40.000 | 600/600 | 7.132 | 4.865 | 8 | 31.7% |

내부 p95와 앱 p95의 단위는 ms다. 구간당 15초, 동시 목록 요청 최대 8건으로 측정했다.

20 RPS 목표에서 앱 p95는 **32.383 → 5.625 ms**로 82.63% 줄었다. 성공 100건당 신규 세션은 **104.33 → 2.67개**로 97.44% 줄었다. 전체 1,770건 모두 성공했고 요청 ID와 서버 로그가 일치했다. 세션에는 상태 확인용 연결도 들어간다. 같은 API 버전과 시험 DB에서 풀 크기만 0에서 4로 바꿨다. 40 RPS는 적용 후 추가 시험이다. 고정 순서 한 회차라 캐시 예열과 VM의 다른 작업 영향을 분리할 수 없다.

### 축제 기간과 상시 운영의 비용 차이

단국대학교 재학생에게 제공된 Solid Cloud 교육용 할당량 안에서 **학생 개인 부담은 0원**이다. 학교가 부담하는 금액은 확인하지 못했다. 이번 비교에서 Terraform 변경과 VM·디스크 추가 할당은 없었다. 연결 풀은 DB 연결 작업을 줄였지만 같은 공지를 보내는 HTTP 요청 수와 본문 크기는 그대로다.

| 30일 중 하루 2시간의 목록 조회 | 월 요청 수 | 응답 본문 합계 | 유료 이전 시 월 예산 |
|---|---:|---:|---:|
| 매일 2 RPS | 432,000건 | 2.55 GB | $44 |
| 축제 3일만 20 RPS, 나머지 2 RPS | 820,800건 | 4.85 GB | $44 |
| 매일 20 RPS | 4,320,000건 | 25.54 GB | $64 |

가정한 월 요청 수는 7,200초 × (평시 일수 × 2 + 혼잡 일수 × 20)이다. 10절의 읽기 대기 포함 VM 2대와 Vercel Pro 기본료 합계 $44에 [Flat Rate CDN](https://vercel.com/docs/pricing/flat-rate-cdn)을 적용했다. 목록 한 건을 CDN 요청 한 건으로 보고, 월 100만 건을 넘는 수요가 이어지면 다음 주기 1,000만 건 구간에 월 $20를 더한다. 다른 트래픽과 별도 과금은 제외했다. VM 내부 시험에는 이 CDN을 거치지 않았다.

[VM 측정 원본](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/measurement.json) · [공개 표본](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/evidence.json) · [재계산](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/verification.json) · [결과 화면](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/results-1400.png) · [재현 절차](../scenarios/S2-growth.md) · [공개 시험](https://dku-festival-review-2026.vercel.app/demo/growth.html)

## 부록 B. 같은 공지 목록을 반복 조회할 때의 캐시 효과

12월 12일 17:05:46~17:12:54 KST에 Solid Cloud 격리 VM에서 축제 공지 6건을 조회했다. 연결 풀은 최대 4개로 고정하고, 캐시를 끈 경우와 2초간 보관한 경우를 각각 60초씩 세 번 비교했다. 구간마다 API만 새로 띄우고 같은 DB를 사용했다. 준비 요청은 제외했다.

### 초당 20건을 보냈을 때 PostgreSQL이 실행한 목록 쿼리

| 구간 | 시작 KST | 캐시 | RPS | 성공/시도 | 적중 | SQL | 앱 p95 | 내부 p95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 17:05:59 | 끔 | 20.000 | 1,200/1,200 | 0 | 1,200 | 4.851 | 6.842 |
| 2 | 17:07:09 | 2초 | 20.000 | 1,200/1,200 | 1,170 | 30 | 3.607 | 5.901 |
| 3 | 17:08:19 | 2초 | 20.000 | 1,200/1,200 | 1,170 | 30 | 3.415 | 5.990 |
| 4 | 17:09:30 | 끔 | 20.000 | 1,200/1,200 | 0 | 1,200 | 5.048 | 7.120 |
| 5 | 17:10:40 | 끔 | 20.000 | 1,200/1,200 | 0 | 1,200 | 8.442 | 10.675 |
| 6 | 17:11:50 | 2초 | 20.000 | 1,200/1,200 | 1,170 | 30 | 3.716 | 5.981 |

두 조건에서 각각 3,600건을 모두 처리했다. 캐시를 켜자 목록 SQL은 3,600회에서 90회로 97.50% 줄었다. 적중은 3,510건(97.50%)이었다. 요청 ID 7,200개를 API 로그와 대조했고, PostgreSQL의 pg_stat_statements 집계가 각 구간의 캐시 미적중 또는 우회 횟수와 일치했다.

단위는 ms다. 조건별 전체 표본의 앱 p95는 6.094 → 3.581, VM 내부 응답 p95는 8.140 → 5.967였다. 내부 요청은 Vercel과 VPN을 거치지 않았다. 동시 요청 상한은 8건, 타임아웃은 3초다.

### 긴급 공지는 언제 반영되는가

첫 목록 20건만 API 프로세스 메모리에 저장한다. 등록을 커밋한 뒤 캐시를 비웠다. 긴급 공지 등록 201 응답 직후 첫 목록 조회(3.134 ms)에서 새 공지를 확인했다. 다음 조회는 캐시를 사용했고 상세도 일치했다. 이 수치는 한 번의 관측으로, 최대 반영 시간을 보장하지 않는다.

다른 프로세스에서 등록하거나 DB가 중단되면 만료 전까지 이전 목록이 보일 수 있다. 상세 조회와 준비 상태 확인은 항상 DB를 읽는다. 공개 서비스와 S1은 캐시를 끈 기존 설정을 유지한다.

### 비용에 미치는 영향

VM과 디스크를 추가하지 않았다. 응답 크기는 5,911바이트로 같았고 조건별 전송 본문은 21.28 MB였다. DB 조회 작업은 줄었지만 부록 A의 CDN 요청량과 월 예산 가정은 그대로다. 실제 청구액 절감이나 증설을 피할 수 있는 기간은 측정하지 않았다.

[VM 원본](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/measurement.json) · [검산 결과](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/verification.json) · [비교 화면](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/comparison.png) · [측정 코드](../scripts/measure_s2_cache.py) · [재현 절차](../scenarios/S2-growth.md)


## 부록 C. 공개 시험에서 다시 확인한 장애 대응과 성장 대응

12월 12일 KST에 Solid Cloud의 격리 시험 이미지를 갱신하고, 공개 사이트의 시험 API를 통해 각 시나리오를 한 번씩 실행했다. 기본 서비스의 DB는 계속 가동했다.

### S1  |  승인 경로에 따라 실험을 구분했다

공개 시험은 시작한 브라우저에 85초의 승인 기회를 준다. 이번에는 운영자가 새 제안 한 건에 한해 대리 승인을 허용했다. 같은 HTTP 세션에서 DB 종료, 경로별 로그 대조와 보조 타이머 대기를 확인한 뒤 승인 요청을 한 번 보냈다.

| 시각 | 실제 관측 | 대응과 결과 |
| --- | --- | --- |
| 22:59:36.331 | 첫 503 관측 | 앱 200, 준비 상태와 목록 각각 503 세 번 |
| 22:59:41.371 | 복구 제안 생성 | 22:59:43.453에 승인 접수 |
| 22:59:44.370 | DB 시작 기록 | LangGraph 재개 후 시작 1회, 추가 호출 0회 |
| 22:59:48.883 | 회복 검증 완료 | 상태·목록·기존 상세 모두 200, 시험 자원 정리 |

시험 VM 시계에서 첫 503부터 최종 회복 확인까지 12.552초, 시작 기록부터는 4.513초였다. 관리자 휴대폰의 Slack 승인 시험은 별도 회차다. 당시 감지부터 회복까지 57.288초에 사람의 승인 대기가 포함되어 있다. 두 시간의 차이를 성능 개선량으로 계산하지 않았다.

### 왜 DB가 준비된 뒤에도 조회가 늦어질까?

연결 풀이 재접속 간격을 늘리면 DB가 준비된 뒤에도 다음 시도까지 기다릴 수 있다. 로컬에서 한 DB에 두 API를 연결하고 재시도 주기의 제한을 300초에서 5초로 줄였다. 아래 시간은 DB 시작 요청부터 측정했다.

| 중단 유지 | 직접 SQL 확인 | 기존 목록 첫 200 | 변경 후 첫 200 | 연결 오류 로그 |
| --- | --- | --- | --- | --- |
| 36초 | 1.532초 | 4.985초 | 1.782초 | 10 → 14건 |
| 54초 | 1.594초 | 19.453초 | 4.063초 | 12 → 20건 |

각 조건은 한 번씩 측정했다. 회복은 빨라졌고 연결 시도 부담은 늘었다. 5초는 복구 시간 보장이 아니다. 변경 설정은 공개 시험용 API에 적용했다. 기본 VM에는 감시기와 Slack 수신기 변경만 반영했다.

### S2  |  23:00:30~23:03:36, 요청 1,770건 모두 성공

가상 관람객 100명이 각각 5초마다 목록을 조회하는 구간에서 같은 DB와 공지 6건을 사용했다. 모든 요청 ID를 로그와 대조했다. 측정기는 시험 VM 안에 있으며 외부 접속 지연은 포함하지 않는다.

| 연결 풀 | 실제 요청률 | HTTP 200 | 앱 p95 | 신규 세션 |
| --- | --- | --- | --- | --- |
| 사용 안 함 | 20 RPS | 300 / 300 | 23.813 ms | 313건 |
| 최대 4개 | 20 RPS | 300 / 300 | 4.813 ms | 8건 |

앱 p95가 79.79%, 성공당 신규 세션이 97.44% 줄어 두 개선 목표를 달성했다. 변경 후에만 추가로 측정한 39.997 RPS에서도 600건이 모두 성공했다. 부록 A의 이전 회차와 부록 B의 캐시 실험은 별도다.

[S1 기록](../evidence/notice-service-vm/integration-20261212/4d92c52c1d8e1466/observed.json) · [Slack 승인](../evidence/notice-service-vm/guardian-slack-approval/notice-approve-22c56cebc44e/README.md) · [재접속 비교](../scenarios/S1-outage.md) · [S2 원본](../evidence/notice-service-vm/integration-20261212/ad30887d7572c379/measurement.json) · [S2 검산](../evidence/notice-service-vm/integration-20261212/ad30887d7572c379/verification.json) · [배포 점검](../evidence/notice-service-vm/pool-reconnect/deployment-check.json)
