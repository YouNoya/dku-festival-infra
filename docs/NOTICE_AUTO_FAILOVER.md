# PostgreSQL 무승인 자동 전환 검증

## 12월 13일 공개 자동 전환 · 1024c196e09dfeca

17:55:29.089(KST)에 주 노드의 격리 API·DB·etcd 한 멤버 중단을 요청했다. 17:55:30.142에 502가 나타나고 대기 노드 B가 조회를 이어받았다. 측정기 경과 시간 기준 첫 200은 30.632초, 연속 세 번 200은 31.854초였다. 이벤트가 발행되는 시각에는 확인 작업이 포함되므로 원본의 elapsed_s를 사용했다. VM 전원 중단 실험과 운영 읽기 전용 우회는 별개다.

[원본](../evidence/notice-service-vm/public-review-20261213/failover.json) · [요약](../evidence/notice-service-vm/public-review-20261213/failover-summary.png) · [검산](../evidence/notice-service-vm/public-review-20261213/verification.json)

## 검증 범위

Patroni 4.1.5가 PostgreSQL 17.11 두 노드의 쓰기 리더를 관리한다. etcd 3.5.24 멤버 세 개가 참여하며 한 멤버가 중단돼도 과반수 두 개를 유지한다. HAProxy 3.2.12는 공지 API의 준비 상태를 확인한다. 두 API 모두 자기 DB에 연결하며 libpq의 `PGTARGETSESSIONATTRS=read-write`로 쓰기 가능한 주 DB만 요청을 처리할 수 있게 했다.

격리된 시험 DB 두 대의 초기 역할을 확인한 뒤 공지를 등록하고 복제본에 도착할 때까지 기다린다. 기존 주 DB·연결 API·etcd 멤버 한 개를 중단한다. 시험기는 그 뒤 조회를 반복하며 PostgreSQL 승격·승인 명령을 호출하지 않는다. 같은 주소에서 이전 공지 상세, 목록, 축제 공지 화면이 회복됐는지와 새 공지 등록을 확인한다. 원래 노드를 다시 실행해 대기 DB로 돌아왔는지와 승격 후 공지가 그 노드에 복제됐는지 검증한다.

## PowerShell 재현

로컬에서는 기존 컨테이너와 분리된 이름·포트·볼륨으로 실행한다. 해당 회차에 만든 컨테이너·네트워크·볼륨은 스크립트가 정리한다. 기반 이미지와 빌드 캐시는 다시 실행하는 데 쓸 수 있도록 남는다.

```powershell
docker --context desktop-linux build -t notice-patroni-test:4.1.5-pg17.11 -f deploy/notice-auto.Dockerfile deploy
python -B -X utf8 scripts/verify_notice_auto_failover.py
```

Solid Cloud 시험은 학교 VPN에 연결한 PC에서 아래 명령으로 재현한다. 앞서 구축한 DB 후보 VM 두 대와 별도 이중화 시험의 게이트웨이 VM 한 대가 필요하다. 시험 컨테이너와 데이터는 기존 앱·DB와 분리한다. 루프백 포트만 열고 VM 간에는 제한된 SSH 포워딩을 사용한다. 시험 중단은 새로 띄운 컨테이너에 한정한다.

```powershell
python -B -X utf8 scripts/verify_notice_auto_failover_cloud.py
```

## 로컬 실측

2026-12-08 KST 17:03 시험에서 주 DB 중단 명령을 발행한 뒤 새 노드에서 기존 상세의 첫 HTTP 200까지 **58.094초**, 연속 세 번의 HTTP 200까지 **59.140초**였다. 주 노드는 멈춘 상태에서 목록과 축제 화면을 제공했다. 새 공지를 등록·조회했고, 돌아온 주 노드는 대기 DB로 재합류해 새 공지를 복제했다. 관측에는 반복 조회 간격과 HAProxy 준비 상태 검사 주기가 포함된다. [로컬 원시 기록](../evidence/notice-local/automatic-failover/20261208T080339622635Z/verification.json)

첫 시도에서는 대기 DB 초기화 완료 전에 시험용 데이터베이스의 역할 확인을 시작해 시간 초과가 발생했다. 재시도에서는 두 노드의 PostgreSQL 기본 데이터베이스에서 역할을 먼저 확인한 뒤 시험용 데이터베이스와 공지를 생성했다. [첫 실행 상태](../evidence/notice-local/automatic-failover/20261208T075844246880Z/verification.json)

승격 기준에는 비동기 복제 지연 제한을 설정했다. 검증 공지는 장애 전 복제본에 도착했음을 확인한 데이터다. 임의 장애의 최대 데이터 유실과 장기 가용성은 이 시험으로 판정할 수 없다. [Patroni 복제 모드](https://patroni.readthedocs.io/en/latest/replication_modes.html) · [etcd 과반수](https://etcd.io/docs/v3.6/faq/#what-is-failure-tolerance)

## Solid Cloud 실측

2026-12-08 KST 17:07에 서로 다른 시험 VM 세 대에서 실행했다. 세 etcd 멤버가 시작한 뒤 기존 주 DB와 그 API, 같은 VM의 etcd 멤버를 컨테이너 단위로 중단했다. VM 전원과 기본 서비스에는 변경을 가하지 않았다. 시연용 접속 주소는 세 번째 시험 VM의 루프백 HAProxy이며, 요청은 그 VM에서 전송했다. SSH는 실험 시작과 관측에 사용됐으며 승격 간섭은 없었다.

중단 명령 시점부터 대기 노드의 기존 공지 상세 첫 HTTP 200까지 **55.250초**, 연속 세 번의 HTTP 200까지 **57.313초**였다. 전환 중 관측은 HTTP 502 두 건과 503 52건을 포함한다. 연결 경로와 준비 상태 검사, 시도 간 간격이 측정 시간에 포함된다. Patroni 로그에서 대기 노드가 스스로 리더 잠금을 얻어 승격한 것을 확인했다. 목록과 축제 화면은 같은 주소에서 HTTP 200을 반환했고, 새 공지 등록·조회와 옛 주 DB를 대기 DB로 다시 붙인 뒤의 복제도 확인했다. [실측 기록](../evidence/notice-service-vm/automatic-failover/20261208T080750944776Z/verification.json) · [승격 로그](../evidence/notice-service-vm/automatic-failover/20261208T080750944776Z/promotion.log)

첫 클라우드 실행에서는 비루트 HAProxy가 설정 파일을 읽지 못해 사전 확인에서 중단됐다. 민감정보가 없는 HAProxy 설정에만 읽기 권한을 추가했으며, 수정 후 새 시험을 실행했다. 시험 컨테이너·볼륨·임시 SSH 연결을 정리했다. [첫 실행 상태](../evidence/notice-service-vm/automatic-failover/20261208T080532905569Z/verification.json)

측정 범위는 시험용 PostgreSQL·API·etcd 멤버 중단 한 회차다. 실제 VM 전원 중단, 네트워크 단절, 접속 VM 자체 장애, 외부 기기가 쓰는 고정 주소의 장애 전환은 따로 검증해야 한다.
