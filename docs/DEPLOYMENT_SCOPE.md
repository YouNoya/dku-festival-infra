# 현재 배포 구성과 Terraform 재현 범위

2026-12-11 22:22 KST 읽기 전용 점검. CloudStack 자원 목록을 Terraform 로컬 state의 관리 자원 및 출력과 대조했다. 이어 SSH로 VM의 서비스 상태를 확인하고, 공개 Vercel 주소에서 HTTPS GET을 실행했다. 과거 생성·삭제·복구 실험은 해당 원본을 별도로 대조했다. [이번 점검 원본](../evidence/deployment-scope/20261211T132211772634Z/read-only-inventory.json)

## 현재 배포

```mermaid
flowchart LR
  visitor["관람객"] --> vercel["Vercel · 공개 주소"]
  vercel -->|"평시 조회"| origin["기본 VM · FastAPI"]
  origin --> db[("기본 PostgreSQL · 관리자 쓰기")]
  vercel -->|"직접 조회 실패"| replica_api["별도 HA VM · 읽기 전용 API"]
  replica_api --> replica[("운영 조회 복제본")]
  db -. "사설 SSH 터널 · 비동기 WAL" .-> replica
  vercel -->|"대기 조회 경로도 실패"| blob[("비공개 Blob · 공개 게시 저장본")]
  operator["관리자"] -->|"Vercel 관리자 세션"| vercel
  vercel -->|"인증된 등록"| origin
```

| 현재 환경 | 실행 중인 구성 | 이번 읽기 전용 관측 |
| --- | --- | --- |
| 기본 서비스 VM 1대 | `infra-notices-vm`의 FastAPI·PostgreSQL, 평시 HTTPS 중계와 게시 동기화, 운영 WAL 중계 | API v0.2.0. API·DB 컨테이너가 `healthy`, 내부 `live`·`ready` 각각 200. HTTPS 중계·게시 타이머·WAL 소켓이 `active`. |
| API 장애 전환 시험 VM 3대 | `infra-notices-fo-api-a`, `infra-notices-fo-api-b`, `infra-notices-fo-gateway`. 게이트웨이에 HAProxy·시험 DB·평가 실행기, API 두 대에는 별도 FastAPI | API A·B 각각 `live`·`ready` 200. 게이트웨이에서 목록 4건을 조회해 A → B → A → B, 모두 200 확인. 평가 실행기는 `active`. 이번 점검에서는 시험을 시작하지 않았다. |
| DB 전환 시험 VM 2대 | `infra-notices-ha-primary`와 `infra-notices-ha-standby`. 기존 시험 DB 쌍을 유지한다. 이름이 `ha-standby`인 VM에는 기본 서비스의 운영 조회 복제본도 별도 컨테이너·볼륨으로 실행된다. | 시험 DB는 현재 `ha-primary` 쪽이 복구 모드이고 `ha-standby` 쪽이 쓰기 주 DB다. 운영 조회 복제본은 이 시험 DB와 별개이며, 복구 모드·WAL `streaming`·대기 API `live`·`ready` 200을 확인했다. |
| 공개 Vercel 주소 | 축제 화면, S1·S2 시연 페이지, 공지 프록시와 관리자 세션. 평시 직접 조회, 장애 때 대기 DB, 마지막에 비공개 Blob 게시본을 사용한다. | 축제 화면·목록·대표 상세·S1·S2 페이지 모두 200. 목록 6건과 대표 상세 출처는 `solid-cloud-live`. 비로그인 세션은 `signedIn=false`였다. 관리자 등록과 장애 전환은 이전 실측을 참조한다. |

CloudStack의 실행 중인 여섯 VM은 모두 Terraform 출력의 VM과 식별자가 일치했다. 각각 1 vCPU·2 GiB RAM·20 GiB ROOT 볼륨이며, 여섯 VM이 같은 기존 Shared Network를 사용한다. 이번 조회에 별도 CloudStack 데이터 디스크는 없었고, 주 스토리지 할당은 120/120 GiB였다. PostgreSQL의 명명 볼륨은 게스트의 Docker 저장소에 있다. [자원 대조 원본](../evidence/deployment-scope/20261211T132211772634Z/read-only-inventory.json) · [운영 조회 복제 실측](../evidence/notice-service-vm/operational-db-read-failover/20261211T125233987140Z/verification.json)

## Terraform이 직접 재현하는 범위

네 구성에서 선언하는 CloudStack 리소스 종류는 `cloudstack_instance`다. CloudStack Provider는 `0.5.0`에 고정한다. 기존 존·Ubuntu 템플릿·Small 오퍼링·Shared Network의 식별자와 SSH 공개키 경로를 입력받아 인스턴스 생성과 cloud-init의 호스트 이름·공개키 주입을 재현한다. ROOT 볼륨은 CloudStack이 VM 생성에 따라 할당한다. 각 구성은 변수, 출력, 예시 입력을 별도 파일로 제공한다.

| Terraform 구성 | 관리 자원 수 · 현재 상태 | 실측이 입증한 재현 범위 |
| --- | ---: | --- |
| [smoke-vm](../terraform/smoke-vm/main.tf) | 0 | Ubuntu 시험 VM 1대 생성, SSH·초기화 확인, 삭제 후 시험 VM·ROOT 볼륨·state 모두 0 확인. [시험 원본](../evidence/smoke-vm/VERIFICATION.md) |
| [notice-service](../terraform/notice-service/main.tf) | 1 · Running | 별도 이름과 state로 **생성 → 삭제 → 재생성 → 최종 정리**를 실제 수행했다. 재생성된 VM과 ROOT 볼륨의 식별자는 이전과 달랐다. 두 VM에 배포 스크립트를 각각 실행해 등록 201과 `live`·`ready`·버전·목록·상세 200을 확인했다. [재생성 원본](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json) |
| [notice-failover](../terraform/notice-failover/main.tf) | 3 · 전부 Running | 시험 VM 3대의 Terraform 생성 및 게스트 배포를 확인했다. API VM 한 대 중단·재합류를 검증했다. 해당 구성 전체의 `destroy → apply` 왕복 증빙은 이번 대조에서 확인되지 않았다. [생성·사전 확인](../evidence/notice-service-vm/api-vm-failover/preflight.json) · [API 전환 원본](../evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json) |
| [notice-ha](../terraform/notice-ha/main.tf) | 2 · 전부 Running | 시험 VM 2대 생성과 복제·장애 전환을 확인했다. 해당 구성 전체의 `destroy → apply` 왕복 증빙은 이번 대조에서 확인되지 않았다. [배포 확인](../evidence/notice-service-vm/ha-pair/20261208T074455585592Z/deployment-checks.json) · [HA 쌍 실측](../evidence/notice-service-vm/ha-pair/20261208T074455585592Z/verification.json) |

기본 서비스 삭제·재생성에서 계획은 생성/변경/삭제 `1/0/0 → 0/0/1 → 1/0/0 → 0/0/1`이었다. 처음 삭제와 최종 삭제 뒤 모두 시험 state 관리 수는 0이었다. 12월 11일 GitHub Actions 기록은 네 구성의 `fmt`, 읽기 전용 `init`, `validate`, TFLint를 확인한다. 포맷과 검증 통과는 CloudStack 리소스 재생성 실측과 별개다. [기본 서비스 재생성](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json) · [CI 증빙](../evidence/submission/captures/20261211/ci-verification.json)

## Terraform 적용 뒤 필요한 배포 작업

| 구성요소 | 준비·재현 경로 | 별도로 필요한 것 또는 확인 범위 |
| --- | --- | --- |
| 공유 네트워크·기본 이미지·사양 | CloudStack 계정에서 기존 항목을 선택해 변수로 입력한다. | 현재 코드에 네트워크·템플릿·오퍼링·공인 주소·클라우드 방화벽·관리형 LB의 생성 선언은 없다. 공유 네트워크와 학교 VPN은 필요한 외부 환경이다. |
| 기본 FastAPI·PostgreSQL | [기본 배포 스크립트](../scripts/deploy_notice_vm.py), [Compose](../compose.yaml). SSH로 앱·설정을 배포하고 VM에서 DB 비밀번호를 구성한다. | 새 VM은 새 Docker 볼륨에서 시작한다. 기존 데이터는 별도 백업·복원 절차가 필요하다. [기본 VM 재현 절차](NOTICE_VM.md#배포-재현) · [백업·복원 근거](../evidence/submission/masked/notice-service-vm/backup-restore/20261202T135847309980Z/verification.json) |
| 시험 HAProxy·API·DB·평가 실행기 | [API 시험 배포](../scripts/notice_failover.py), [HA 쌍 배포](../scripts/notice_ha_lab.py), [평가 실행기](../scripts/host_notice_s1.py). SSH·Compose·systemd로 게스트를 설정한다. Patroni·etcd 실험은 별도 회차 스크립트가 구성한다. | VM 생성 뒤 배포를 추가 실행해야 한다. 일반 API VM 전환과 DB 자동 승격은 서로 다른 시험이다. [Patroni 검증·재현](NOTICE_AUTO_FAILOVER.md) |
| 운영 공개 조회용 복제본 | [운영 복제 스크립트](../scripts/install_public_db_standby.py)의 `prepare`로 별도 복제 볼륨·전용 읽기 권한·사설 WAL 경로를 준비한다. Vercel의 별도 인증 설정과 배포 뒤 `expose`로 공개 조회 경로를 등록한다. | 기존 HA VM과 해당 VM의 배포된 API 이미지를 사용한다. 기본 VM의 WAL·비동기 복제본 상태는 `confirm`으로 확인한다. 쓰기 복구·새 운영 데이터 전체 복원은 별도 범위다. [운영 안내](RUNBOOK.md#기본-서비스의-읽기-전용-postgresql-복제-확인) |
| 공개 주소·게시 저장소·HTTPS 중계 | [허용 목록 기반 Vercel 빌드](../scripts/build_review_site.py)와 [Vercel CLI 절차](RUNBOOK.md#평가자용-온라인-체험), [게시 동기화 설치](../scripts/install_notice_review_sync.py), [HTTPS 중계 설치](../scripts/install_festival_live.py)를 사용한다. Blob 접근과 등록 경로는 [조회 코드](../review-site/api/notices.js)·[저장 코드](../review-site/lib/notice-storage.js)에 있다. | Vercel 프로젝트, 비공개 Blob 연결, 민감 환경변수, 관리자 세션 설정이 필요하다. 현 Terraform에는 이 외부 자원의 선언이 없다. 빈 Vercel 계정에서 프로젝트·Blob 연결·공개 주소까지 재구축한 실측은 이번에 확인되지 않았다. |
| 기존 데이터·운영 기록·인증 | SQL 백업·복원, 승인·실행 SQLite, LangGraph 체크포인트, 별도 SSH·릴레이 인증 절차를 사용한다. | VM 생성 코드만으로 기존 공지·판단 이력·등록된 중계 연결·실행 회차·운영 비밀값을 복구할 수 없다. 제출 파일은 해당 값과 state를 제외한다. [백업·복원 운영](RUNBOOK.md) · [S1 실제 복구](../scenarios/S1-outage.md) |

과제 안내서는 콘솔에서 직접 만든 자원을 Terraform 배포로 인정하지 않으며 Provider가 지원하지 않는 자원은 이름·사유를 적는 예외를 둔다. 제출 설명에는 **Terraform이 생성·삭제하는 Solid Cloud VM, CloudStack의 기존 입력, VM 내부 배포, 별도 Vercel 외부 서비스**의 경계를 명시한다. 이번 점검은 외부 서비스의 Terraform Provider 지원 여부나 채점 예외 인정을 판정하지 않았다.

이 검증의 범위는 현재 자원·서비스 상태 대조와 과거 실측 확인이다. 전체 6대와 공개 사이트를 삭제해 한 번에 다시 구축하거나, 새 부하·장애 실험을 실행하지 않았다.
