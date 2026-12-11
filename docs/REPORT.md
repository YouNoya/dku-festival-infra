# 학내 공지 서비스 인프라 설계와 승인 기반 장애 복구

인프라 설계 및 구축 기말과제 · Markdown 초안

## 1. 서비스와 설계 목표

학과·동아리의 소규모 공지 서비스에서는 담당자가 공지를 등록하고 구성원이 목록과 상세 내용을 조회한다. 공지 시험 서비스는 등록·목록·상세 조회만 구현하고, 인프라의 배포와 관측, 장애 대응을 검증했다. 서비스를 관리하는 운영자는 별도 CLI에서 응답 상태, 요청 로그와 DB 상태를 확인하고, 근거가 충분할 때 PostgreSQL 시작을 승인한다. 모든 실험 데이터는 실습용 공지다. [서비스 기능과 실행 방법](../README.md#로컬-공지-api-v020) · [API 구현](../notice-api/app.py)

### 사용자와 규모 가정

구성원 **100명 규모의 학내 조직 한 곳**을 가정했다. 등록자는 공지 담당자이며, 부하 시험의 대표 요청은 구성원이 보내는 첫 페이지 목록 조회 한 건이다. 평시에 20명이 10초 동안 한 번씩, 발표 직후 100명이 5초 동안 한 번씩 조회한다고 두면 각각 **2 RPS**와 **20 RPS**가 된다. 이 수치는 실제 이용 통계가 없는 상황에서 평시 대비 10배 요청을 재현하기 위한 가정이다. 등록·상세 조회의 비율, 장시간 요청량과 여러 조직의 합산 트래픽은 별도 측정 항목이다. [S2 부하 조건](../scenarios/S2-growth.md#측정-조건)

| 우선순위 | 요구사항 | 수치 목표와 판단 기준 |
|---|---|---|
| 1. 가용성 | 정상 운용 중 목록·상세 조회가 안정적으로 성공한다. | VPN·SSH를 거치는 사용자 경로에서 30분 동안 각 경로의 성공률 99.0% 이상을 목표로 한다. 성공은 HTTP 200과 응답 데이터 검증을 모두 통과한 경우다. [측정 계획](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/plan.json) |
| 1. 가용성 | API VM 한 대가 중단돼도 같은 주소에서 조회를 이어간다. | 시험 환경에서 전체 조회 성공률 95% 이상, VM 중단 요청부터 목록·상세 각각 연속 세 번 정상 응답까지 10초 이내를 목표로 한다. [장애 전환 조건](NOTICE_FAILOVER.md#검증-조건과-실측) |
| 1. 가용성 | PostgreSQL 중단 때 운영자 승인으로 복구하고 기존 데이터를 확인한다. | 동일 제안을 재개하더라도 승인 경로의 DB 시작 호출을 한 건으로 유지한다. `live` 200, `ready`·목록의 연속 200과 기존 공지 일치를 확인한다. [S1 목표와 조건](../scenarios/S1-outage.md#상황과-대응-목표) |
| 2. 성능·확장 | 공지 발표 직후 증가한 목록 요청을 처리하고 병목을 줄인다. | 약 20 RPS에서 HTTP 성공률과 DB 신규 세션, PC 응답시간 p95, VM 앱 처리시간 p95를 전후 비교한다. [S2 목표와 조건](../scenarios/S2-growth.md#상황과-목표) |

API 가용성은 별도 시험 환경에서 API를 복제해 검증했고, 기본 서비스의 성장 대응은 같은 VM에서 연결을 재사용하는 방식으로 시작했다. 이 선택은 추가 서버 없이 DB 연결 생성 부담을 줄이는 데 유리하다. API 복제 검증에는 VM이 더 필요하며, 게이트웨이와 DB의 이중화까지 확대하면 운영해야 할 자원과 장애 전환 절차가 늘어난다.

## 2. 전체 아키텍처

HTTP 요청은 FastAPI가 처리하고 PostgreSQL에 공지를 저장한다. 기본 서비스에서 API와 DB는 한 VM의 Compose 서비스이며, 운영 감시·승인 CLI는 운영자 PC에서 실행한다. 이중화 시험 환경은 별도 Terraform state와 시험 DB를 사용한다. 로컬에서는 Docker 통합 시험과 백업 복원, 임시 SQLite 및 저장 증빙을 이용한 감시·승인·LangGraph 검증을 수행했다. [기본 VM](NOTICE_VM.md) · [이중화 시험 환경](NOTICE_FAILOVER.md) · [로컬 검증 범위](STATUS.md#로컬-검증-결과)

```mermaid
flowchart TB
    client["과제 사용자 PC · 학교 VPN"]
    operator["운영자 PC · 감시·승인·LangGraph"]
    localrunner["로컬 검증 실행기"]

    subgraph base["기본 서비스 VM · S1·S2"]
        ssh_base["SSH 포워딩"]
        api_base["FastAPI"]
        db_base[("PostgreSQL · 명명 볼륨")]
        ssh_base --> api_base --> db_base
    end

    subgraph failover["별도 시험 환경 · API VM 장애 전환·조회 SLO"]
        subgraph gateway["게이트웨이 VM"]
            haproxy["HAProxy"]
            db_lab[("시험 PostgreSQL")]
        end
        api_a["API A VM"]
        api_b["API B VM"]
        haproxy -->|"SSH 포워딩"| api_a
        haproxy -->|"SSH 포워딩"| api_b
        api_a -->|"DB 역방향 포워딩"| db_lab
        api_b -->|"DB 역방향 포워딩"| db_lab
    end

    subgraph local["로컬 시험 환경"]
        compose["Docker API·DB 통합 시험 · 격리 복원"]
        sqlite[("임시 SQLite · 저장 로그 재생")]
    end

    client -->|"기본 서비스 조회"| ssh_base
    client -->|"시험 게이트웨이 SSH · 동일 조회 주소"| haproxy
    operator -->|"상태 조회·승인된 복구"| ssh_base
    localrunner --> compose
    localrunner --> sqlite
```

### 사용자 요청 처리

기본 서비스에서는 VPN이 사설망 접속 경로를 제공하고 SSH 포워딩이 PC와 VM의 루프백 사이에서 요청을 전달한다. DB는 Compose 내부 통신으로 접근한다. 이중화 시험 환경에서는 게이트웨이의 HAProxy가 같은 접속 주소에서 준비 상태가 정상인 API로 요청을 분산한다. 두 API는 동일한 시험 PostgreSQL을 읽으므로 어느 API가 조회를 처리하더라도 같은 공지 데이터를 사용한다. [접속과 구성의 역할](NOTICE_VM.md#구성의-역할) · [시험 요청과 DB 경로](NOTICE_FAILOVER.md)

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
| 게이트웨이·DB를 각각 이중화 | API 밖의 단일 장애점을 줄일 수 있다. 안정적인 진입점 전환, DB 복제·승격, 데이터 일관성과 복구 절차가 추가된다. | 자원과 운영 부담 추가. 구현과 실측은 후속 범위 |

기존 Shared Network에 표시된 서비스 목록에는 관리형 로드 밸런서가 없었다. 로드 밸런서가 표시된 다른 오퍼링은 있었으나 계정에서 두 백엔드의 헬스체크와 장애 전환을 실제로 검증한 범위는 HAProxy 시험 환경이다. 검증된 공유 네트워크와 SSH 포워딩을 사용한 이유는 서비스 환경과 분리하면서 VM 단위 장애를 시험할 수 있었기 때문이다. 시험 중 게이트웨이·PostgreSQL·VPN 경로 자체의 장애 전환은 측정하지 않았다. [오퍼링 확인과 시험 구성을 선택한 근거](NOTICE_FAILOVER.md#계정과-구성-선택)

기본 서비스의 성능 개선은 DB 연결 재사용으로 검증했다. 별도 조회 캐시는 구현하지 않았다. 같은 공지를 오래 캐싱하려면 새 공지 게시 직후 이전 목록이 남는 시간과 캐시 무효화 절차를 함께 검증해야 한다. 캐시를 추가할 경우 목록의 최대 허용 지연부터 정하고, 적중률·DB 요청 감소·등록 후 최신 목록의 가시성을 함께 비교한다.

## 3. Terraform 배포와 재현성

세 Terraform 루트는 초기 생성·정리 시험, 기본 공지 서비스, API 장애 전환 시험 환경으로 나뉜다. CloudStack Provider는 0.5.0을 사용한다. Terraform은 기존 Shared Network·Ubuntu 24.04 이미지·Small 사양의 식별자를 입력받아 VM을 만들고 cloud-init에 SSH 공개키를 전달한다. 배포 스크립트는 이후 SSH로 앱·구성·스키마를 전달하고 Compose 서비스를 시작한다. 시험 게이트웨이의 HAProxy와 전용 포워딩 설정은 배포 스크립트가 게스트 VM 내부에 구성한다. 플랫폼의 관리형 로드 밸런서를 콘솔에서 생성한 자원은 없다. [기본 Terraform](../terraform/notice-service/main.tf) · [시험 Terraform](../terraform/notice-failover/main.tf) · [시험 게스트 구성](../scripts/notice_failover.py)

```mermaid
flowchart TB
    input["기존 네트워크·이미지·사양과 공개키 확인"]
    checks["Terraform init · fmt 검사 · validate"]
    plan{"생성 계획의 대상과 변경·삭제 수 확인"}
    base_apply["기본 서비스 VM 한 대 apply"]
    lab_apply["별도 state에 시험 VM 세 대 apply"]
    boot["cloud-init 초기화 · SSH 확인"]
    guest["배포 스크립트로 Compose와 시험 게이트웨이 구성"]
    verify["버전·상태·공지 조회 확인"]
    hold["대상과 계획을 재확인"]
    input --> checks --> plan
    plan -->|"기본 서비스"| base_apply --> boot
    plan -->|"별도 시험 환경"| lab_apply --> boot
    plan -->|"예상 범위 벗어남"| hold
    boot --> guest --> verify
```

| 환경 | 재현 흐름과 증빙 |
|---|---|
| 초기 시험 | 계획에서 VM 1대만 확정해 생성하고, 공개키 SSH와 초기화 표식을 확인했다. 별도 삭제 계획을 적용한 뒤 VM·볼륨·Terraform 상태 자원이 0개임을 대조했다. [원본 검증](../evidence/smoke-vm/VERIFICATION.md) |
| 기본 서비스 | `notice_cloud.py prepare`로 입력을 준비하고 `init`, `fmt -check`, `validate`, `plan`을 실행한다. 저장된 계획의 생성·변경·삭제를 대조한 뒤 `apply`와 `deploy_notice_vm.py deploy`, `verify`를 수행한다. [PowerShell 재현](NOTICE_VM.md#배포-재현) · [기본 VM 원격 검증](../evidence/notice-service-vm/verification.json) |
| 이중화 시험 | `notice_failover_cloud.py`의 `prepare`, `init`, `plan`, `apply`와 `notice_failover.py deploy`를 사용한다. 별도 state와 시험 데이터를 사용하며 계획에서 시험 VM 3대 생성, 변경·삭제 0건을 확인했다. [PowerShell 재현](NOTICE_FAILOVER.md#검증-범위와-재현) · [계획 확인](../evidence/notice-service-vm/api-vm-failover/preflight.json) |

2026-12-04 19:25 KST에 기본 서비스와 API 이중화의 현재 Terraform 소스를 검사했다. Terraform **v1.16.2**, TFLint **0.66.0**, 내장 Terraform Language 0.17.0의 `recommended` 규칙을 사용했다. 두 구성의 `fmt -check -recursive`, `validate -json`, TFLint가 모두 종료 코드 0이었다. 각 구성의 발견·조치·보류는 0건이며 `validate` 오류·경고도 0건이었다. 검사는 소스 사본에서 backend를 끄고 수행했다. 규칙의 범위는 Terraform 언어이며 CloudStack 네트워크·방화벽·접근 제어의 실제 동작은 별도 범위다. 12월 2일 기본 서비스 검사와 양성 대조군은 당시 소스의 별도 기록으로 보존했다. [현재 원시 결과](../evidence/terraform-static-analysis/20261204T102550386337Z/verification.json) · [결과 캡처](../evidence/terraform-static-analysis/20261204T102550386337Z/capture.png) · [PowerShell 재현](../README.md#두-terraform-구성-정적-분석) · [이전 검사](../evidence/terraform-static-analysis/20261202T144827661182Z/verification.json)

서비스용 Terraform에서 기본 VM 이름을 기본값으로 유지하고, 검증에서는 다른 이름과 state를 사용했다. 같은 소스로 최초 생성 → 삭제 계획 적용 → 재생성 → 최종 정리를 검증했다. 계획은 순서대로 생성·변경·삭제 **1/0/0, 0/0/1, 1/0/0, 0/0/1건**이었다. 두 번의 삭제 직후 시험 VM·루트 볼륨·state 관리 자원은 각각 **0개**였다. 재생성 후 VM과 루트 볼륨의 식별자가 모두 달라졌으며, 공지 API v0.2.0에서 등록 201과 상태·버전·목록·상세 200을 다시 확인했다. 기본 서비스와 이중화 시험 환경의 조회는 읽기 전용으로 확인했다. [재현 명령](../README.md#서비스용-terraform-삭제-후-재생성) · [재생성 원시 증빙](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json)

재생성 검증에서는 별도 시험 데이터로 기능을 확인했다. 기본 서비스 DB의 복원 범위는 7장의 별도 백업·복원 결과를 따른다. 이중화의 `nodes` 출력은 이름·구조·민감 설정을 그대로 유지해 `outputs.tf`로 옮겼다. `terraform.tfvars.example`에 다섯 변수의 예시 값을 분리했다. [이중화 출력](../terraform/notice-failover/outputs.tf) · [예시 입력](../terraform/notice-failover/terraform.tfvars.example) [기본 VM 정리 시 데이터 영향](NOTICE_VM.md#서비스-중지와-terraform-정리)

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


## 5. S1 — PostgreSQL 중단과 운영자 승인 복구

**상황과 목표.** 기본 서비스 VM에서 API와 볼륨을 유지한 채 Compose의 PostgreSQL 컨테이너만 중단했다. 앱이 응답하면서 DB 의존 요청이 실패하는 상황에서 복구 근거를 보존하고, 운영자가 승인한 제안을 새 LangGraph 프로세스에서 이어받아 동일 DB를 한 번 시작하는 것이 목표였다. 실험 전 SSH와 독립적인 VM 보조 복구 타이머를 예약했다. 두 회차 모두 API v0.2.0과 PostgreSQL 최대 풀 크기 4로 수행했다. [시나리오 전체 절차](../scenarios/S1-outage.md)

**타임라인과 조치.** 표의 시각은 KST다. 각 경과는 같은 관측 지점에서 잰 두 시각으로 계산했다.

| 회차 | VM 타임라인 | PC 타임라인 | 실제 조치와 근거 |
|---|---|---|---|
| 12월 3일 · 제안 누락 | 21:32:59.665 DB 중단 → 21:33:59.735 타이머 시작 요청 | 21:33:01.562 첫 503 → 21:34:03.263 두 조회 경로 연속 정상 | 승인 제안 없이 보조 타이머가 한 번 시작했다. 독립 관측의 `live`는 200, `ready`와 목록은 각각 503을 29번 반환했다. [원본 요약](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/summary.json) · [VM 요청 대조](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/vm-correlation.json) |
| 12월 4일 · LangGraph 승인 복구 | 15:29:16.625 타이머 예약 확인 → 15:29:16.990 DB 중단 → 15:29:35.020 승인 경로 시작 요청 → 15:29:35.534 명령 반환 | 15:29:18.819 감시 첫 503 → 15:29:23.598 장애 판단 → 15:29:24.302 제안 → 15:29:27.595 운영자 승인 → 15:29:27.619 새 프로세스에서 재개 → 15:29:47.083 독립 측정의 두 경로 연속 정상 | 승인 대기 체크포인트를 별도 프로세스에서 같은 제안 ID로 읽었다. 실제 시작은 승인 경로 1건, 타이머 0건이었다. 같은 제안으로 다시 재개해 동일 실행 ID가 반환됐고 VM 저널에 추가 시작 호출은 없었다. [원본 요약](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) · [감시 이벤트](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/watch-events.jsonl) · [실행과 VM 저널 대조](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261204T062902849772Z/verification.json) |

**전·중·복구 후 수치.** 최신 회차의 감시에서 `live` 요청 85건은 모두 200이었고, `ready`와 목록은 각각 503이 13건이었다. 판정에 사용한 7건의 요청 ID를 감시 기록과 VM 앱 로그에서 대조했다. 감시 첫 503부터 장애 판단은 **4.779초**, 제안 저장은 **5.483초**였다. VM에서 DB 중단 확인부터 승인 시작 호출은 **18.030초**였다. PC 독립 측정의 첫 503부터 `ready`와 목록이 각각 연속 세 번 200이 되기까지 **28.063초**였다. 이전 타이머 회차의 같은 PC 관측 기준은 **61.701초**였으며 두 회차의 복구 경로와 대기 조건이 달랐다. 사전 로컬 회귀 시험 64개가 통과했고, 마지막에 기존 공지 조회와 API·DB의 건강 상태를 확인했다. 실험 중 추가 SSH 조회 한 건의 타임아웃은 후속 조회에서 해소됐다. [최신 관측값과 시간차](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) · [사전 회귀 시험](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/local-test-results.txt) · [이전 회차의 시간차](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/summary.json)

**포스트모템.** 기존 판정은 두 경로의 연속 실패 전체가 같은 5초에 들어와야 했다. 503 응답이 느려지면 관측 완료 시각이 경로별로 어긋날 수 있다. 누락 회차에서는 독립 요청과 VM 로그로 장애를 확인했으나 당시 감시기 자체의 표본이 없어 누락 원인을 단정하기 어렵다. 실측 간격을 바탕으로 구성한 로컬 입력에서 기존 규칙은 복구 제안을 만들지 않았고, 경로별 실패와 최신성을 평가하는 새 규칙은 DB 종료 증거가 있을 때 한 건을 생성했다. 최신 실험에서는 변경 전 판정으로도 실제 최초 의심 조건을 충족했다. 규칙 변경의 전후 비교 근거는 로컬 재현이고, 새 감시 규칙과 LangGraph를 연결한 전체 경로의 근거는 최신 실측이다. 감시 요청별 기록으로 제안의 근거를 원본에서 다시 확인할 수 있다. 위 복구 시간 차이에는 승인 시각과 보조 타이머 조건도 영향을 준다. 같은 DB의 재기동과 볼륨 유지가 이 실험의 범위다. Terraform 변경은 없었다. [판정 전후 로컬 결과](../evidence/notice-local/watch-staggered/20261204T062124052662Z/comparison.json) · [재현 절차](../scenarios/S1-outage.md)

## 6. S2 — 공지 목록 요청량 10배 증가

**상황과 목표.** 공지 발표 직후 목록 조회가 평시 2 RPS의 10배인 20 RPS까지 증가한다고 가정했다. 기준 버전 v0.1.0은 DB 조회마다 연결을 만들었다. VM의 앱 처리시간과 PostgreSQL 신규 세션을 함께 측정해 연결 생성 비용을 줄이는 한 가지 변경을 검증했다. [시험 조건과 부하 생성](../scenarios/S2-growth.md#측정-조건)

**타임라인과 조치.** 12월 2일 KST 19:56:26~19:59:38에 v0.1.0 기준 구성을 두 번 측정했다. 20:02:19에 같은 VM에 프로세스당 최소 1개·최대 4개 연결을 재사용하는 v0.2.0을 배포했다. DB와 볼륨을 유지한 채 20:02:43~20:05:57에 개선 구성을 두 번 측정했다. 각 회차는 `GET /notices?page=1&page_size=20`에 2 → 5 → 10 → 20 → 2 RPS를 15초씩 보냈다. PC의 VPN·SSH 경로, 새 TCP 연결 사용, 3초 타임아웃, 동시 요청 8건 상한을 동일하게 적용했고 성공 응답의 크기는 209바이트였다. 5xx와 타임아웃 누적 3건 또는 연속 readiness 실패 2건을 중단 기준으로 사용했다. Terraform 변경이나 VM 추가는 없었다. [변경과 측정 타임라인](../scenarios/S2-growth.md) · [배포 원본](../evidence/notice-service-vm/s2-growth/deployment.json)

**전후 수치.** 아래 p95는 각 회차의 20 RPS 목표 구간에서 계산했다. DB 세션 수는 해당 구간에 관측한 `pg_stat_database.sessions`의 증가량이다.

| 구성·회차 | 실제 RPS | HTTP 200 / 발송 | PC p95 (ms) | VM 앱 p95 (ms) | DB 신규 세션 | 원시 증빙 |
|---|---:|---:|---:|---:|---:|---|
| 변경 전 1 | 20.00 | 300/300 | 154.60 | 51.84 | 316 | [측정 원본](../evidence/notice-service-vm/s2-growth/before/20261202T105626828000Z/measurement.json) |
| 변경 전 2 | 19.80 | 297/297 | 294.56 | 61.50 | 313 | [측정 원본](../evidence/notice-service-vm/s2-growth/before/20261202T105802415000Z/measurement.json) |
| 변경 후 1 | 19.99 | 300/300 | 221.09 | 8.62 | 11 | [측정 원본](../evidence/notice-service-vm/s2-growth/after/20261202T110243790000Z/measurement.json) |
| 변경 후 2 | 19.98 | 300/300 | 135.48 | 7.39 | 9 | [측정 원본](../evidence/notice-service-vm/s2-growth/after/20261202T110421797000Z/measurement.json) |

기준 2회차에서는 동시 요청 상한 때문에 예정한 3건을 발송하지 못했다. 네 회차 전체에서 실제 발송한 2,337건이 모두 HTTP 200이었다. 성장 구간에서 HTTP 200 응답 100건당 DB 신규 세션은 **105.36개 → 3.33개**로 줄었다. DB 통계에는 측정과 헬스체크용 연결도 포함된다. VM 앱 p95는 개선한 두 회차 모두 9ms 미만에 들어왔다. 이 전후 비교의 최고 목표는 20 RPS였으며 포화 지점과 지속 처리량은 측정 범위 밖이다. [전체 부하 및 자원 측정](../scenarios/S2-growth.md)

**포스트모템.** 연결 재사용이 DB의 세션 생성과 VM 내부 처리시간을 줄인 근거를 얻었다. PC p95 범위는 전후에 겹쳤다. PC 관측에는 VPN·SSH와 응답 전송이 포함되므로 서버 처리시간과의 차이 전체를 네트워크 지연으로 해석할 수 없다. 부하 후 등록·조회와 상태 확인을 다시 검사했다. 요청량이 더 커지면 앱 프로세스 수에 비례해 가능한 DB 연결 수가 늘어난다. 풀을 무조건 늘리기 전에 풀 대기, DB의 동시 연결과 CPU, 두 관측 지점의 p95를 함께 측정해야 한다. [등록·조회·상태 재검증](../evidence/notice-service-vm/s2-growth/functional-verification.json)

**추가 공개 측정.** 12월 11일 공개 S2에서는 격리 VM 내부에서 2 → 5 → 10 → 20 → 40 → 2 RPS를 15초씩 측정했다. 최고 구간에서 실제 40 RPS, 600/600 HTTP 200, VM 앱 p95 4.712ms, VM 루프백 응답 p95 6.977ms를 확인했다. 전체 1,185건의 요청과 VM 로그를 대조했다. 연결 풀 적용 상태의 단일 공개 회차이며 기본 VM의 전후 비교와 접속 경로가 다르다. [공개 확장 회차 검증](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/verification.json) · [요청별 증빙](../evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/public-evidence.json)

## 7. 가용성, 백업과 복원 검증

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

360건 중 4건이 실패하면 성공률은 약 98.89%가 되므로 경로별 허용 실패는 최대 3건이다. 이 결과는 장애를 추가하지 않고 관측한 30분과 학교 VPN·SSH를 거친 경로에 적용된다. 장기간 가용성과 게이트웨이·DB 장애 중 조회 성공률은 미측정이다. [목표 달성 판정 원본](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/summary.json)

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
| 남은 제약 | 실습 서비스에 사용자별 로그인과 등록 권한 분리가 구현돼 있지 않다. 승인 CLI의 운영자 표시 이름은 기록용이다. 다수 운영자가 접근하는 서비스로 전환하려면 신원과 역할을 검증하는 승인 절차, 계정별 권한, 감사 기록 보호를 함께 설계해야 한다. |

## 9. AI 활용과 검증

AI는 Terraform 및 스크립트 초안, 실험 설계, 테스트 사례와 문서 정리에 활용했다. 자원 생성은 계획에서 대상과 변경 수를 확인한 뒤 실행했다. 장애 판정은 로컬 증빙 재생과 실제 VM 실험으로 각각 확인했다. 실습의 런타임 복구 판단은 HTTP·DB 상태 규칙과 운영자 승인으로 수행한다. [작업 원칙](../AGENTS.md) · [활용 및 검증 이력](../ai-log.md)

| 실제 오류 | 확인과 조치 |
|---|---|
| Terraform 계획에서 PowerShell이 경로 옵션을 분리해 `Too many command line arguments`가 발생했다. | 인수 전달을 확인하고 옵션과 경로를 하나의 인수로 인용했다. 다시 만든 계획에서 VM 1대 생성과 다른 자원의 변경·삭제 0건을 확인한 뒤 적용했다. [오류 기록](../ai-log.md) · [시험 VM 증거](../evidence/smoke-vm/VERIFICATION.md) |
| LangGraph 체크포인트에 사용한 SQLite 연결의 기본 스레드 제한 때문에 별도 프로세스 실험이 중단됐다. | 체크포인트 연결에 `check_same_thread=False`를 적용했다. 같은 제안의 승인 대기·재개, 중복 재개, 명령 결과 미확인 상태를 격리된 저장소와 모의 실행기로 다시 확인했다. [오류 기록](../ai-log.md) · [로컬 시험 결과](../evidence/notice-local/langgraph-recovery/20261203T115034828061Z/test-results.txt) |

## 10. 비용·상용화 검토와 회고

| 구성 | 할당 자원 | 30일 연속 실행을 가정한 VM 시간 |
|---|---|---:|
| 기본 서비스 | Small VM 1대, 1 vCPU, 메모리 2 GiB, 루트 디스크 20 GiB | 720 VM·시간 |
| 별도 장애 전환 시험 | Small VM 3대, 합계 3 vCPU, 메모리 6 GiB, 루트 디스크 60 GiB | 2,160 VM·시간 |
| 기존 두 환경 동시 운용 | 합계 VM 4대, 4 vCPU, 메모리 8 GiB, 루트 디스크 80 GiB | 2,880 VM·시간 |
| 접속·DB 전환 추가 시험 | Small VM 2대, 합계 2 vCPU, 메모리 4 GiB, 루트 디스크 40 GiB | 1,440 VM·시간 |
| 세 환경 동시 운용 | 합계 VM 6대, 6 vCPU, 메모리 12 GiB, 루트 디스크 120 GiB | 4,320 VM·시간 |

할당 자원은 구축 기록을 따랐다. 30일 상시 운영은 계산 가정이며, 시험 VM들의 실제 월 사용시간과 학생 계정의 과금 단가·청구액은 미확인이다. S2의 연결 풀은 할당 VM과 디스크를 늘리지 않았다. API 이중화 시험의 자원 증가는 위 표와 같다. [기본 VM 구성](NOTICE_VM.md#배포-재현) · [시험 환경 자원](NOTICE_FAILOVER.md#계정과-구성-선택) · [S2 비용 가정과 대학 안내 자료](../scenarios/S2-growth.md#변경-내용과-비용)

유료 전환 시 월 비용은 **VM별 사용시간 × 시간 단가의 합계 + 별도 디스크 용량 × 월 단가 + 유료 전송량 × 단가 + 백업 보관료 + 별도 서비스 요금**으로 산정한다. VM 단가에 포함된 디스크는 중복 산정하지 않는다. 월 사용자당 비용은 월 비용 ÷ 월간 활성 사용자 수다. 100명이 모두 그달에 접속한다는 가정에서는 월 비용의 100분의 1이며 실제 사용자당 비용은 아직 산정할 수 없다.

학내 소규모 조직에서의 차별점은 응답 로그와 DB 상태를 근거로 장애를 설명하고, 승인 대기 중 프로세스가 종료돼도 같은 제안으로 복구를 이어갈 수 있다는 점이다. 조직 수나 트래픽이 늘면 API 프로세스 수와 DB 풀 크기, 게이트웨이 처리량을 함께 계획해야 한다. 운영 전환 시 사용자 인증·권한, 사용자 접속 구간 TLS, 정기 백업과 복원 훈련, 게이트웨이와 DB의 복제·승격, 장기 SLO 측정이 필요하다. 각 항목은 별도의 비용 및 실패 조건을 가진다.

이번 프로젝트에서는 DB 재기동, API VM 장애 전환, 백업 파일 복원을 분리해 각각 입증했다. S1의 제안 누락에서 감시기 자체의 표본 저장이 중요하다는 점을 확인했고, S2에서는 앱 내부와 사용자 경로에서 관측한 개선 폭이 달라 두 지점의 측정을 유지했다.

## 11. 평가 항목과 제출 전 남은 작업

과제 기준은 「기말과제 공지문」 1쪽과 「기말과제 안내서(수강생용)」 3~7쪽을 사용했다. 아래는 채점표에 대응하는 근거와 현재 초안의 한계다.

| 평가 항목 | 확인된 근거 | 추가 확인·보완 |
|---|---|---|
| 기획 8점 | 학내 공지 사용자, 100명 규모 가정, 가용성·성능 우선순위와 수치 목표 | 이용자 및 요청 규모는 가정으로 유지 |
| 설계 20점 | 세 환경의 구성도, HAProxy 분산과 헬스체크, 연결 풀, VPN·SSH, 로그·상태 경로 | 게이트웨이·DB의 단일 장애점, 조회 캐시와 장기 지표 수집은 미구현 |
| 구축·재현성 12점 | Terraform 생성·배포, 기본 구성 `fmt`·`validate`, 서비스 구성 `destroy → apply`와 기능 재검증. [원시 증빙](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json) | 재생성 실측 범위는 기본 서비스 구성 |
| 검증·수치 15점 | S2 부하, API VM 장애 전환, 정상 30분 SLI·SLO, 백업 복원과 로컬 RPO·RTO | 장기간 SLO와 운영 전체의 복구시간은 미측정 |
| 보안·DevSecOps 10점 | 접근 경로 분리, 지정 복구 명령, 두 구성 TFLint 검사와 마스킹한 캡처, 외부 구성요소 라이선스·출처 확인. [원시 증빙](../evidence/terraform-static-analysis/20261204T102550386337Z/verification.json) · [라이선스 목록](../THIRD_PARTY.md) | 최종 ZIP에서 외부 바이너리·이미지 제외 확인. 정책 검사 또는 CI 자동화는 별도 배점이 있는 권장 항목 |
| AI 활용 8점 | `ai-log.md`의 활용 범위, 실제 오류 2건 이상, 실행과 재검증 근거 | 패키징 시 재현 근거 포함 확인 |
| 창의·상용화 7점 | 승인 후 재개·중복 방지, 배치별 자원량, 월·사용자당 비용 식 | 학생 계정 단가와 청구액 미확인 |
| 시나리오 대응 20점 | S1 실제 타이머·승인 복구와 S2 10배 전후 비교, 원본 측정·로그 | 제출용 타임라인과 캡처 검토 |

**필수.** Terraform 자원과 검사·재현 근거, S1 또는 S4를 포함한 두 시나리오, 실제 AI 오류와 검증 이력, 사용한 오픈소스의 이름·버전·라이선스·출처를 정리한 `THIRD_PARTY.md`가 필요하다. 최종 ZIP에 같은 내용의 Markdown·PDF, 소스 전체와 민감 정보를 가린 증빙 캡처를 담는다. [THIRD_PARTY.md](../THIRD_PARTY.md)에 사용 버전·공식 출처·고지 조건을 정리했다. 보고서 PDF와 최종 제출 ZIP은 아직 작성 전이다. 제출 후보의 마스킹과 원시 수치는 [제출용 증빙 점검 목록](SUBMISSION_EVIDENCE.md)에서 확인한다. 제출 마감은 LMS에서 확인한다. [현재 상태와 남은 작업](STATUS.md#한계와-다음-단계) · [제출 제외 기준](../README.md#인증정보와-제출-제외)

**권장.** Policy as Code 또는 CI 파이프라인, 시연 영상, 본문 기준 10~30쪽의 PDF 편집을 검토한다. 저장소의 실험은 Python·Docker Compose·Terraform으로 재현할 수 있으며 Kubernetes 도입은 선택 사항이다.

**제출 직전 우선순위.** Markdown과 같은 내용으로 PDF를 만든다. [제출용 증빙 목록](SUBMISSION_EVIDENCE.md)을 기준으로 최종 ZIP의 증빙·라이선스 포함 여부와 제외 항목을 검증한다.
