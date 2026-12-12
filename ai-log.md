# AI 활용 기록

## 이번 작업: 단일 Ubuntu VM Terraform 시험

### 맡긴 작업

CloudStack Provider 자료 확인, 자원 조회, 시험 구성/인증 도구 작성, plan 검토, 실제 VM 생성·SSH·삭제, 증빙 기록.

### 실제 검증

Terraform init/fmt/validate, 생성 및 삭제 plan JSON의 자원 수와 대상 ID 검사, 실제 apply, 공개키 SSH OS/표식 검사, 삭제 후 CloudStack 목록·정확한 소유 볼륨·state 대조.

### 오류 사례 1: PowerShell의 상대 경로 옵션 인수 분리

- 최초 plan 명령에서 -var-file=../../... 및 -out=../../... 를 따옴표 없이 전달했다.
- 실제 Python argv에서 '-var-file='와 경로가 별도 인수로 분리되어 Terraform이 Too many command line arguments로 실패했다.
- 해당 옵션 전체를 작은따옴표로 묶어 전달했다.
- 수정 후 plan 성공 및 정확히 1개 생성/변경·삭제 0개 확인.
- 클라우드 자원을 생성하기 전에 발견·수정한 명령 작성 오류다.

### 오류 사례 2: 새 작업 폴더의 실행 권한 범위를 고려하지 않은 검사

- 새 작업 폴더가 기존 세션의 기본 쓰기/실행 범위 밖인데 fmt/validate를 기본 권한으로 시도했다.
- Access is denied로 실패했다. 구성 오류로 간주하지 않고 권한 경계와 명령 실행 위치를 구분했다.
- 사용자가 지정한 폴더와 이번 작업 범위에 맞는 실행 권한으로 다시 검사했다.
- fmt 및 validate 통과를 실제 출력으로 확인했다.

### 사람이 확인할 사항

이 기록은 실제 발생한 사례와 실행 결과를 바탕으로 작성했다.
사용자는 코드를 읽고 자원 범위, 클라우드 인증/SSH 인증의 차이, plan과 apply, destroy/expunge 및 잔여 볼륨 확인 이유를 설명할 수 있어야 한다.

실제 API 키와 Secret Key는 기록하지 않는다.

## 공지 API의 로컬 첫 버전

공지 등록·페이지 조회·상세 조회, PostgreSQL 스키마, 상태·버전 경로, 요청 로그와 Docker Compose 구성을 작성했다. 제목 120자와 본문 5,000자 제한, 최신순 목록, 루프백 포트 18080을 구현 기본값으로 정했다.

`docker compose --env-file .env.notices config --quiet`로 설정을 검증하고 동일 옵션으로 Compose를 빌드·실행했다. `python -m unittest discover -s scripts -p test_notice_api.py -v`로 실제 HTTP 응답, Docker 포트, 재시작 후 데이터 유지, DB 중단·복구를 확인했고 최종 7개 시험이 통과했다.

첫 통합 실행에서 API 재시작 직후 포트 연결이 먼저 열리고 앱의 HTTP 응답이 뒤따르는 구간에 `RemoteDisconnected`가 발생했다. API 로그와 컨테이너 안팎의 직접 요청을 대조해 기동 후에는 정상 응답한다는 것을 확인했다. 준비 상태를 기다리는 시험 코드가 이 일시적인 연결 종료까지 처리하도록 수정했다. 이후 전체 시험을 다시 실행해 통과를 확인했다.

검증 범위는 로컬 단일 API·DB의 동작이다.

## Solid Cloud 공지 API 배포

서비스용 Terraform 구성과 state를 시험용과 분리했다. `fmt`, `validate`, 저장한 생성 계획의 JSON 검토를 거쳐 VM 한 대를 적용했다. 전용 SSH 키의 공개 부분만 VM 초기화 설정에 넣고, 배포 스크립트는 앱과 실행에 필요한 파일만 전송했다. VM에서 별도 DB 암호를 생성했다.

### 실제 오류와 대응

Terraform 적용 직후 첫 SSH 접속이 `Connection refused`로 실패했다. CloudStack의 VM 상태와 사설 IP의 TCP 22 응답을 대조한 뒤, 일시적인 접속 오류일 때 SSH를 최대 120초 동안 재시도하고 cloud-init 완료를 기다리도록 수정했다. 이후 접속과 배포에 성공했다.

### 원격 검증

2026-12-01 20:49:18 KST에 Compose 기동이 끝났다. VPN·SSH 터널을 통해 등록 201, 목록·상세 조회, live·ready 200, 버전 0.1.0을 확인했다. 등록 응답의 요청 ID를 VM 로그와 대조한 뒤 API를 재시작하고 데이터가 유지되는지 확인했다. VM과 두 컨테이너를 가동 상태로 남겼다. 결과는 `evidence/notice-service-vm/verification.json`에 저장했다.

## Solid Cloud 공지 API 정상 상태 측정

`python scripts/measure_notice_baseline.py`로 요청 ID가 VM 로그에서 확인된 기존 18081 터널을 통해 2026-12-01 21:00:39~21:01:45 KST에 측정했다. 목록 1페이지를 동시 요청 1개와 0.5초 간격으로 40회씩 3회 조회했다. 준비 요청은 통계에서 제외했고, 각 회차 전후의 live·ready와 측정 전후 버전을 확인했다.

측정 요청 120개 모두 HTTP 200으로 끝났고, 120개 모두 VM 요청 로그와 대조했다. 별도 읽기 검사에서 저장된 원시값으로 p50·p95를 다시 계산하고 요청 ID, 상태 코드, 버전, 회차별 상태 확인 결과가 일치하는지 검사했다. 현재 수치는 같은 요청 조건의 장애 비교에 사용하는 짧은 정상 관측 결과다. [측정 증빙](evidence/notice-service-vm/baseline/20261201T120039033Z/measurement.json)

## Solid Cloud 공지 API 단계별 부하 비교

기존 측정 스크립트의 목록 요청·소켓 타임아웃·접속·로그 대조를 재사용했다. `python scripts/measure_notice_load.py`를 두 번 실행해 각각 초당 2 → 5 → 10 → 2회로 30초씩 목록을 조회했다. 과제 VM에 대해 약 5초 간격으로 CPU·가용 메모리·API와 DB의 컨테이너 상태를 수집했다.

목록 요청 1,140개 모두 HTTP 200으로 완료했고 VM 로그와 대조했다. 두 실행에서 초당 10회일 때 PC p95가 상승했고 초당 2회로 낮추자 초기 구간에 가까워졌다. VM CPU와 앱 p95의 변화는 두 실행에 걸쳐 동일한 방향으로 재현되지 않았다. 원시 증빙으로 상태, 요청 수, 요청 ID와 백분위수를 다시 확인했다. 중단 조건은 가짜 응답으로 별도 검증했다. `503` 응답 세 건 및 연속 준비 상태 실패 두 건에서 요청 중단 조건을 확인했다.

[실행 1](evidence/notice-service-vm/load/20261201T121216070000Z/measurement.json) · [실행 2](evidence/notice-service-vm/load/20261201T121452874000Z/measurement.json)

## Solid Cloud PostgreSQL 중단·복구

`python scripts/measure_notice_db_drill.py`로 VM의 DB 컨테이너를 정상 종료하고 약 15초 후 같은 컨테이너를 시작했다. VM에서 무해한 예약 작업을 실행해 SSH 명령 종료 이후의 실행을 확인했고, 실험용 보조 자동 복구는 정상 복구를 확인한 뒤 해제했다.

DB가 멈춘 동안 live 15건은 200, ready 15건과 목록 29건은 503이었다. 실험 중 수집한 요청 115개 전체를 VM 로그와 대조했다. ready와 목록에서 연속 세 번 200을 확인한 뒤, 공지 ID 1의 상세 응답이 이전과 일치하고 컨테이너·볼륨이 유지됐는지 검증했다. [실험 증빙](evidence/submission/masked/notice-service-vm/db-drill/20261202T062820753000Z/measurement.json)

## 저장된 증빙에서 장애 진단 CLI

정상·부하·DB 중단 증빙을 읽는 `scripts/diagnose_notice.py`를 추가했다. 요청 완료와 DB 이벤트를 판단 시각까지 확인하고, 실측 상태 코드·최근 세 관측·요청 ID·대응 로그·DB 상태·운영자에게 보여줄 복구 제안을 JSON으로 반환한다. PC와 VM 사이의 기록 시각 차이를 고려해 DB 장애 판단은 VM 로그 시계에서 진행한다.

VM 시각과 맞출 수 없는 마지막 요청이 있을 때 직전 세 성공으로 회복을 판정하던 사례를 테스트로 재현했다. 마지막 요청을 시각 대조 불가로 표시하고 해당 경로의 회복 판정을 보류하도록 수정했다. 저장 기록을 읽어 실제 CLI를 실행하는 테스트 10개를 통과했다. 정상·부하·종료 증거 없음·이미 시작 요청됨·복구 후에는 시작 제안이 비어 있었고, DB 중단 확인과 연속 503이 함께 나타나는 시점에는 시작을 제안했다.

## 공지 API 실시간 장애 감시

`scripts/watch_notice.py`를 구현하고 저장 증빙 진단 함수를 재사용했다. 과제 VM에서 감시만 먼저 실행해 정상 응답을 확인한 뒤, 별도 프로세스의 기존 DB 중단 실험을 한 번 실행했다. 감시 기록에 정상, 연속 503 감지, PostgreSQL 종료와 요청 ID 대조, 복구 제안 1회, 재기동 상태 관측, 연속 200 회복이 남았다.

VM 로그의 DB 종료 확인과 PC의 최초 종료 확정 출력 사이를 SSH로 읽은 VM 시각의 범위로 비교해 약 3.46초를 얻었다. 종료 뒤 API·DB의 healthy 상태와 기존 공지 ID 1의 조회를 다시 확인했다. 저장 증빙 회귀 테스트 10개를 통과했다. [감시 증빙](evidence/notice-service-vm/live-watch/20261202T075701120402Z/verification.json)

## 복구 제안 승인과 거절

실시간 감시의 제안·회복 이벤트를 SQLite에 연결했고, 운영자 조회·승인·거절 CLI를 추가했다. 판단 이력을 별도 테이블에 저장해 제안이 회복으로 닫힌 뒤에도 승인·거절 기록을 조회할 수 있다.

초기 구현에서 이미 종료된 장애의 판단을 새 출력 시각으로 재발행하면 제안을 다시 열 수 있는 사례를 발견했다. 원래 진단 관측 시각을 기준으로 변경하고 회귀 테스트를 추가했다. 정상·장애·회복 증빙을 임시 DB에 재생해 중복 방지, 재실행 후 기록 유지, 승인과 회복의 동시 요청, 저장소 분리를 확인했다. 감시 재시작 경로는 저장된 HTTP 결과를 공급해 검증했다. 승인·거절 테스트 14개와 저장 증빙 진단 테스트 10개를 통과했다.

## 승인된 PostgreSQL 복구 실행

승인된 열린 제안 ID를 SQLite 트랜잭션에서 한 번만 실행에 연결하고, VM에서 DB 컨테이너와 종료 상태를 다시 확인한 뒤 Compose 시작을 실행하는 CLI를 만들었다. 명령 성공과 서비스 회복을 각각 저장하고 SSH 응답이 불확실한 경우는 `unknown`으로 기록한다.

임시 SQLite의 실행 테스트에서 과거 건강 표식이 남은 종료 컨테이너를 회복으로 간주하는 사례를 재현했다. 회복 판정에 컨테이너가 실제로 `running`인지 확인하는 조건을 추가했고 테스트 10개가 통과했다.

Solid Cloud VM에서 보조 타이머를 예약하고 별도의 검증 프로그램으로 DB를 한 번 중단했다. 새 제안에 `과제 검증`의 승인을 기록하고 복구 CLI를 실행했다. VM 저널에서 승인 실행의 호출과 성공 반환을 확인했고 보조 타이머는 대기 중에 해제했다. 같은 ID를 다시 실행했을 때 기존 실행이 반환됐고, 세 회 연속 HTTP 200과 기존 공지의 동일성을 확인했다. [실행 증빙](evidence/submission/masked/notice-service-vm/approved-recovery/20261202T103205849198Z/verification.json)

## S2 요청량 10배 증가

기존 측정 경로를 재사용하고 PostgreSQL 신규 세션과 응답 크기 수집을 추가했다. 기준 20 RPS 구간에서 목록 요청마다 새 연결을 여는 코드와 313–316개의 신규 DB 세션이 관측되어 연결 풀 최대 4개를 적용했다. API만 교체했으며 DB 컨테이너 ID·시작 시각·볼륨을 대조했다.

개선 전후 두 회차씩 발행한 목록 요청 2,337건이 모두 성공했다. 성장 구간 VM 앱 p95는 51.84–61.50ms에서 7.40–8.62ms로 줄었다. PC p95는 회차 간 범위가 겹치므로 최종 사용자 지연 개선 여부는 미확인으로 기록했다. 기준 2회차에는 동시 요청 제한으로 예정 3건이 미발행되었다. 원격 등록·조회, 상태 확인과 정상 감시를 확인했고 로컬 API·진단·감시/승인·복구 테스트를 실행했다. S1 시연은 공지 API의 과거 원격 복구 근거를 사용하며 이번 S2에서 원격 장애를 다시 주입하지 않았다. [S2 실측과 재현](scenarios/S2-growth.md)

## S1 현재 배포 버전 재검증

기존 승인 복구 재현에 `--s1`을 추가했다. v0.2.0·풀 크기 4와 정상 HTTP를 선행 검사하고, 독립 요청 표본과 저널 타임스탬프를 저장하도록 했다. 잘못된 버전, 풀 크기 또는 준비 상태에서 사전 확인이 실패하는 것을 확인했고, 복구 테스트 10개를 다시 실행했다.

원격 실행에서 제안 이벤트가 대기 시간 안에 도착하지 않았다. 감시 원본과 SSH 시각으로 재생하니, 5초 범위 안에 있던 첫 목록 503이 근거 조회 뒤 범위를 벗어났다. 이 원인과 승인 경로 미검증을 기록하고, DB는 재중단하지 않았다. VM의 보조 타이머가 DB를 시작한 근거와 세 차례 정상 HTTP, 기존 공지 조회, 컨테이너·볼륨 보존을 별도 파일에 남겼다. [S1 재검증 보고서](scenarios/S1-outage.md)

## S1 진단 규칙 보완과 승인 경로 실측

실패한 원격 S1의 표본과 시각을 기존 코드에 넣어 `http_issue`와 제안 없음이 재현되는 것을 확인했다. 조회 시작 때 조건을 충족한 실패 표본을 해당 조회 한 번 동안 보존하고, 조회 종료 시 최신 표본에서 회복·오류가 관측됐는지 검사하도록 변경했다. 저장 원본 재생에서 기존 누락이 보완됐고 7개 새 감시 테스트와 34개 기존 테스트가 통과했다. [로컬 재생 및 테스트](<evidence/notice-service-vm/s1-diagnosis-local/20261202T115315173070Z/local-verification.json>)

v0.2.0·풀 4가 실행 중인 VM에서 PostgreSQL을 한 번 중단했다. 새 제안 승인 후 시작이 한 건이었으며, 보조 타이머가 실행되기 전에 서비스가 회복됐다. 재요청은 기존 실행 ID를 반환했고 기존 공지와 최종 서비스를 확인했다. 실측에는 경로별 HTTP 완료 시각과 VM 저널 시각이 들어 있다. [실험 기록](evidence/submission/masked/notice-service-vm/s1-outage/20261202T115232781285Z/verification.json)

## LangGraph 승인 대기·재개 로컬 검증

- AI로 승인 대기와 재개 흐름을 작성했다. 승인의 근거와 실행 권한은 기존 SQLite의 승인·복구 코드에서 검증하도록 유지했다.
- 초기 구현은 SQLite 체크포인트 연결에 기본 스레드 제한을 사용했다. 별도 프로세스 시험에서 LangGraph 작업 스레드가 연결을 사용하면서 중단됐다. 공식 SQLite 예시의 연결 옵션과 대조하고 체크포인트 연결에 `check_same_thread=False`를 적용한 뒤 같은 시험을 재실행했다.
- 코드 리뷰에서 실행을 확보한 뒤 제안이 닫히면 모의 시작까지 진행되는 경합을 발견했다. 승인 저장과 실행 확보 사이의 검사만으로는 그 순서를 막을 수 없어, 모의 시작 기록 직전에 같은 트랜잭션에서 제안 상태를 다시 확인하도록 바꿨다. 경합을 강제로 재현한 시험에서 모의 시작 호출이 0건이었다.
- 종료, 중복 재개, 두 프로세스 동시 재개를 별도 프로세스로 검증했다. 실행 호출과 결과 기록 사이에 프로세스를 종료하는 시험은 종료 코드와 모의 호출 로그를 대조했다. [로컬 실행 증빙](evidence/submission/masked/notice-local/langgraph-recovery/20261203T115034828061Z/verification.json) · [최종 테스트 결과](evidence/notice-local/langgraph-recovery/20261203T115034828061Z/test-results.txt)

## Solid Cloud S1 LangGraph 연결과 검증 시도

- LangGraph의 실제 실행 진입점을 기존 승인 및 복구 실행기와 연결했다. 리뷰에서 최초 실행 ID만 비교하면 다른 ID의 중복 호출을 놓칠 수 있음을 발견해 VM 저널의 같은 구간에 포함된 전체 시작 관련 표식을 비교하도록 바꿨다.
- 실제 S1에서 PostgreSQL은 한 번 중단됐고 감시가 제안하지 못해 보조 타이머가 복구했다. 이미 만료돼 언로드된 타이머를 정리하는 명령이 최초 예외를 가렸다. 만료 상태를 정상 정리로 처리하고 실패 단계를 남기도록 보완했다.
- 별도 임시 SQLite와 모의 연결을 사용한 CLI 시험은 승인 대기와 재개, 모의 시작 한 건을 확인했다. 실제 S1과 로컬 증거를 구분했다. [실측 요약](evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/summary.json) · [로컬 CLI](evidence/submission/masked/notice-service-vm/s1-langgraph/20261203T123246147521Z/local-live-cli.json)

## 2026-12-11 운영 대기 PostgreSQL 복제 재연결

첫 구현은 DB 정지 중 프록시가 즉시 종료를 반복해 systemd 소켓의 재활성화 제한에 걸렸다. 공개 읽기 전환은 성공했지만 WAL 연결이 다시 올라오지 않았다. 원본 컨테이너 주소가 생길 때까지 기다리도록 수정했고 재시험에서 직접 조회 복귀와 WAL 스트리밍을 모두 확인했다. [실패](evidence/notice-service-vm/operational-db-read-failover/20261211T125005850713Z/verification.json) · [재시험](evidence/notice-service-vm/operational-db-read-failover/20261211T125233987140Z/verification.json)

## 2026-12-04 감시 규칙 보완 후 S1 재시험

12월 3일에는 독립 관측에서 장애가 보였지만 감시기가 제안을 만들지 못했다. 당시 감시기 자체의 요청 기록이 없어 정확한 원인은 확정하지 못했다. AI에 두 경로의 응답 시각이 어긋나는 경우를 재현하도록 했다. 감시기가 경로별 연속 실패와 최근 응답을 확인하고 SSH 조회 중 회복한 경우 제안을 보류하도록 바꿨다. 이후에는 감시 요청도 기록했다.

12월 4일 실제 VM에서는 프로세스를 다시 열어 같은 제안과 승인 대기 지점을 확인했다. 승인 경로의 DB 시작은 1건, 타이머 시작과 중복 재개에 따른 추가 호출은 각각 0건이었다. PC 독립 관측에서 첫 503부터 준비 상태와 목록이 각각 연속 세 번 200을 반환할 때까지 28.063초가 걸렸다. [전후 판단 근거](scenarios/S1-outage.md) · [재시험 요약](evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json)

## 2026-12-12 축제 화면과 S2 검증

- **축제 화면** · AI로 가상의 무대 이미지를 만들고 목록 검색·분류와 상세 화면을 정리했다. [화면 검증](evidence/festival-ui/20261212/verification.json)에서 너비 1366·390·320px의 목록과 상세 응답이 모두 200이었다. [이미지 대조](evidence/festival-ui/20261212/asset-provenance.json)에서 생성 원본을 같은 규격으로 변환한 결과가 서비스 소스에 포함된 WebP와 일치했다.
- **연결 풀** · AI에 같은 공지 6건으로 풀 크기 0과 4를 비교하도록 했다. 첫 시도에서 주소 상수 참조가 빠져 발송 전에 멈췄다. 해당 시도는 제외하고 준비·전환 검사를 추가했다. 그래프의 신규 세션 수 표시도 수정해 [같은 회차](evidence/notice-service-vm/s2-festival/61e2e48181259bc1/verification.json)와 대조했다. 전체 요청 1,770건이 로그와 일치했다. 그중 20 RPS 구간의 앱 p95는 32.383 → 5.625 ms, DB 신규 세션은 313 → 8건이었다.
- **목록 캐시** · 로컬 예비 시험에서 기존 이미지에 축제 정적 파일이 빠졌고, 재시작 뒤 임시 포트가 달라져 검증이 끊겼다. 정적 파일을 읽기 전용으로 연결하고 시험 동안 포트를 고정한 뒤 API 통합 7개와 캐시 단위 5개가 통과했다. [격리 VM 실측](evidence/notice-service-vm/s2-cache/20261212T080545773588Z/verification.json)에서 조건별 3,600건 모두 성공했고 목록 SQL은 3,600 → 90회로 줄었다. 응답 바이트 수는 같았다. 이 결과로 월 요금 절감액을 추산하지 않았다.

## 2026-12-12 제출 사본과 업데이트 절차 검토

| AI에 맡긴 일 | 발견한 문제 | 조치와 확인 |
|---|---|---|
| 제출 사본에서 진단 CLI 재현 | 테스트가 제출에서 제외할 원본 DB 중단 기록을 참조해 10개 중 8개가 실패했다. | [진단 테스트](scripts/test_notice_diagnosis.py)가 [마스킹 사본](evidence/submission/masked/notice-service-vm/db-drill/20261202T062820753000Z/measurement.json)을 읽도록 수정했다. 최소 사본과 프로젝트에서 각각 10개 모두 통과했다. |
| API 업데이트 파일 점검 | 전송한 대표 이미지가 VM 복사·백업 목록에서 빠졌다. 실패를 주입하자 이전 이미지 ID만으로는 롤백도 되지 않았다. | [스크립트](deploy/update-notice-api.sh)에 파일 대조와 이전 이미지 임시 태그를 추가했다. 로컬 Docker에서 대표 이미지 404 → 200, 기존 파일 유무별 롤백, 동일 DB 유지와 상태 경로 200을 확인했다. [시험 기록](evidence/notice-local/api-update/20261212T091743Z/verification.json) |
| CI 증빙과 문서 대조 | 세 문서가 끝에 불필요한 문자가 붙은 원본 JSON을 가리켰다. | 원본을 보존하고 JSON 내용이 같은 [제출 사본](evidence/submission/captures/20261211/ci-verification.json)으로 연결했다. 네 구성의 성공은 12월 11일 기록이다. |

이번 문서 점검에서는 아래 명령으로 로컬 테스트 13개가 통과했고 S2 두 회차의 원시 기록을 다시 계산한 결과가 각각 저장된 검산 JSON과 일치했다. 새 부하나 장애를 일으키지 않았다.

```powershell
python -B -X utf8 -m unittest discover -s scripts -p test_notice_diagnosis.py
python -B -X utf8 -m unittest discover -s scripts -p test_notice_release.py
python -B -X utf8 scripts/verify_s2_festival.py evidence/notice-service-vm/s2-festival/61e2e48181259bc1
python -B -X utf8 scripts/verify_s2_cache.py evidence/notice-service-vm/s2-cache/20261212T080545773588Z
```
