# API VM 장애 전환 실험

## 계정과 구성 선택

Solid Cloud의 과제 계정에서 VM 7대, vCPU 7개, 메모리 14 GiB, 볼륨 7개, 주 스토리지 100 GiB가 남아 있음을 확인했다. 기존 Shared Network가 공개한 서비스는 DHCP, DNS, UserData였다. Lb 서비스는 해당 네트워크에 표시되지 않았다. Lb 서비스가 있는 격리형 오퍼링은 목록에서 확인했지만, 학생 계정의 실제 게이트웨이·헬스체크 동작은 이 실험에서 사용하거나 검증하지 않았다. 헬스체크 정책 목록 조회는 API 오류 431을 반환했다. 기존 VPN을 다시 연결한 뒤 과제 서비스 VM의 SSH와 정상 컨테이너 상태를 확인했다. [계정 조회와 Terraform 계획 요약](../evidence/notice-service-vm/api-vm-failover/preflight.json) · [CloudStack 로드 밸런싱 문서](https://docs.cloudstack.apache.org/en/latest/adminguide/networking_and_traffic.html)

Small 시험 VM을 3대 만들었다. API A와 B를 서로 다른 VM에 두고, 세 번째 VM에 HAProxy와 이번 실험의 PostgreSQL을 배치했다. 총 3 vCPU, 6 GiB RAM, 60 GiB 루트 디스크를 추가로 사용한다. 실제 청구액은 미확인이다. Terraform 구성과 state, DB 볼륨은 기존 공지 서비스에서 분리했다. 계획과 적용은 모두 시험 VM 3대 생성, 변경·삭제 0건이었다.

```text
운영자 PC의 조회 → 학교 VPN → 게이트웨이 SSH → HAProxy
                                                ├─ SSH → API A VM
                                                └─ SSH → API B VM
                 각 API의 DB 연결 → 전용 SSH 역방향 포워딩 → 게이트웨이의 시험 PostgreSQL
```

게이트웨이는 API A·B별 SSH 포워딩을 유지한다. API HTTP 포트, PostgreSQL과 HAProxy 포트는 해당 VM의 루프백에서만 열려 있는 것을 확인했다. 게이트웨이의 터널 전용 키는 두 API VM의 지정 포워딩에만 쓸 수 있다. HAProxy는 `/health/ready`에서 HTTP 200을 검사한다. 검사 간격은 1초이며 연속 실패 2회로 백엔드를 제외하고 연속 성공 2회로 복귀시킨다. 성공 응답에 `X-Notice-Backend`로 요청을 처리한 API를 표시한다. 외부 공인 IP를 추가하지 않았다. [HAProxy 헬스체크 문서](https://www.haproxy.com/documentation/haproxy-configuration-tutorials/reliability/health-checks/)

## 검증 조건과 실측

목록·검증 공지 상세를 각각 0.5초 간격으로 조회했다. 목표는 합계 약 4 RPS, 전체 실험 성공률 95% 이상, VM 중단 요청부터 두 조회가 각각 연속 세 번 HTTP 200을 반환하는 시점까지 10초 이내다. 실험 중 신규 공지 쓰기와 DB 페일오버는 측정하지 않았다. 표의 구간은 PC의 요청 발송 시각을 기준으로 구분한다.

| 구간 | 전체 요청 | HTTP 200 | 실패 | API A의 200 | API B의 200 |
|---|---:|---:|---:|---:|---:|
| 정상 | 80 | 80 | 0 | 40 | 40 |
| 중단 전환 | 18 | 16 | 2 | 3 | 13 |
| VM이 꺼진 동안 | 101 | 101 | 0 | 0 | 101 |
| 재시작 요청 후 | 173 | 173 | 0 | 2 | 171 |
| 두 API 재합류 후 | 38 | 38 | 0 | 19 | 19 |
| 합계 | 410 | 408 | 2 | 64 | 344 |

2026-12-03 KST 타임라인이다.

| 시각 | 관측 |
|---|---|
| 17:05:26.769 | CloudStack에 시험용 API A 중단 요청 |
| 17:05:29.343 | 마지막 HTTP 503 완료 |
| 17:05:31.536 | CloudStack에서 API A가 `Stopped`, API B와 게이트웨이는 `Running` |
| 17:05:32.728 | API B에서 상세 조회 연속 세 번째 200 |
| 17:05:32.881 | API B에서 목록 조회 연속 세 번째 200 |
| 17:05:57.197 | API A가 계속 `Stopped`였음을 재확인한 뒤 재시작 요청 |
| 17:06:40.964 | 같은 게이트웨이에서 API A와 B가 모두 정상 응답 |

중단 요청부터 두 경로 연속 정상 확인까지 **6.112초**, `Stopped` 확인부터는 **1.345초**였다. API A가 꺼져 있던 구간의 **101건 모두 API B에서 HTTP 200**으로 응답했다. 실험 전체는 **408/410건(99.512%)**이며 503 두 건은 중단 전환 구간에서 관측됐다. API A가 재시작되었을 때 부팅 ID가 달라졌고, 재합류 후 양쪽이 각각 19건을 처리했다. 실험 후 세 시험 VM 모두 `Running`이었다. 기존 서비스 VM의 API·DB도 `healthy`였다. [원시 요청과 CloudStack 상태](../evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json)

## 검증 범위와 재현

이번 결과는 **독립 게이트웨이·DB가 정상인 상태에서 API VM 하나가 중단되는 경우**를 검증한다. 게이트웨이에 HAProxy와 PostgreSQL이 함께 있으므로 그 VM의 장애는 두 API의 접속과 데이터 조회에 영향을 준다. 학교 VPN도 이번 관측 경로에 필요하다. 이 두 장애와 PostgreSQL 복제·승격은 별도 검증 항목이다.

학교 VPN에 연결한 PowerShell의 작업 폴더에서 실행한다.

```powershell
# 새 시험 환경 최초 구축
python -B -X utf8 scripts/notice_failover_cloud.py prepare
python -B -X utf8 scripts/notice_failover_cloud.py init
terraform -chdir=terraform/notice-failover fmt -check -recursive
terraform -chdir=terraform/notice-failover validate
python -B -X utf8 scripts/notice_failover_cloud.py plan
python -B -X utf8 scripts/notice_failover_cloud.py apply
python -B -X utf8 scripts/notice_failover.py deploy

# 기존 시험 환경에서 직접 보기
python -B -X utf8 scripts/notice_failover.py tunnel

# 위 접속용 터널을 닫은 뒤 별도로 VM 중단·복구 실험
python -B -X utf8 scripts/measure_notice_vm_failover.py
```

접속용 터널에서는 `http://127.0.0.1:18094/docs`를 사용할 수 있다. 측정 명령은 새 시험 공지를 만들고 시험용 API A만 한 번 중단한다. 새 환경 구축 명령은 같은 이름의 VM이 이미 있으면 중지하도록 했다. 계획·실제 입력과 state, 자격 증명은 제출에서 제외한다.

초기 배포의 병렬 SSH 등록에서는 VM 두 대의 호스트 키가 기존 검증 파일에 기록되지 않았다. 최초 확인을 순차화한 뒤 같은 VM들을 배포했다. 측정기의 첫 실행은 타임라인 초기화 누락으로 VM 중단 전에 종료됐고, 남은 전용 SSH 터널을 닫고 수정했다. 성공 측정은 시험 VM이 실제로 중단된 한 회차다.
