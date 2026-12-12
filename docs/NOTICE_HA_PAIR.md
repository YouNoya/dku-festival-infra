# 공지 접속과 PostgreSQL 동시 장애 전환 시험

## 격리 구성

두 새 Solid Cloud Ubuntu Small VM에 공지 API와 PostgreSQL을 한 쌍씩 배치했다. 주 DB의 WAL을 루프백에만 여는 전용 SSH 포워딩으로 대기 DB에 복제한다. 각 API는 자기 VM의 DB에 연결하고 libpq의 `PGTARGETSESSIONATTRS=read-write`를 적용한다. 승격 전 대기 DB는 복제 상태를 확인할 수 있지만 해당 API는 준비 상태를 통과하지 않는다.

시연 PC의 `127.0.0.1:18101` 읽기 전용 주소가 학교 VPN을 통해 두 VM에 각각 SSH 터널을 연결한다. 각 요청에서 정상 준비 상태를 확인한다. 접속 경로 한쪽이 끊기면 살아 있는 쪽을 고른다. 관람객이 보는 목록, 상세, 페이지 자산을 제공하며, 실험용 등록은 해당 VM에 연결된 별도 SSH 터널을 통해 기존 API로 수행한다. DB나 API 포트를 VM 외부에 직접 공개하지 않는다. 이 시험에서 확보한 고정 주소의 범위는 해당 시연 PC다. 클라우드 공용 로드 밸런서, 학교 VPN 자체의 이중화, 여러 물리 호스트·존 분리는 미검증이다.

기존 기본 서비스 및 API VM 장애 전환 시험과 별도 Terraform state를 사용한다. 두 VM에 2 vCPU, 4 GiB RAM, 루트 디스크 40 GiB를 추가 사용한다. 실제 계정 조회에서 두 VM을 만든 뒤 주 스토리지 가용량은 0 GiB였다. 학생용 Shared Network에는 LB 서비스가 표시되지 않았다. 계정에 표시된 격리형 LB 오퍼링의 실제 한 주소 전환과 라우터 이중화는 검증하지 않았다.

## PowerShell 재현

새 환경에서 실행하는 절차다. 이미 생성한 환경의 두 번째 `provision` 실행은 같은 이름의 VM을 확인하고 종료한다. 구축 명령은 기존 기본 VM과 이전 시험 VM의 상태를 확인하며, 시험의 대상은 새 HA 상태에 등록된 두 VM으로 제한한다.

```powershell
terraform -chdir=terraform/notice-ha init -input=false
terraform -chdir=terraform/notice-ha fmt -check -recursive
terraform -chdir=terraform/notice-ha validate
python -B -X utf8 scripts/provision_notice_ha.py
python -B -X utf8 scripts/notice_ha_lab.py deploy
python -B -X utf8 scripts/notice_ha_lab.py verify --approve-test-promotion
```

검증 명령은 새 시험 공지를 주 DB에 기록하고 대기 DB에 도착했는지 확인한다. 시험 주 VM을 한 번 중단해 CloudStack에서 종료 상태를 확인한 후, 명시적으로 허용한 시험에서만 대기 DB를 승격한다. 이후 같은 주소로 기존 공지와 목록 및 관람객 화면을 조회하고, 새 공지 등록과 조회를 검증한다. 옛 VM이 돌아오면 옛 DB는 중단된 채로 두고 새 볼륨을 사용해 복제본으로 재합류시킨다. 이 절차는 최초 역할이 정해진 한 회차의 검증에 사용한다. 승격 후 주 DB 역할은 `standby`라는 최초 VM 이름에 남는다.

보기만 할 때는 아래 명령을 실행하고 Ctrl+C로 시연용 터널 두 개를 닫는다. VPN 접속이 필요하다.

```powershell
python -B -X utf8 scripts/notice_ha_lab.py tunnel
```

[축제 공지 시연 주소](http://127.0.0.1:18101/festival)

## 실제 결과

2026-12-08 KST 16:45 시험에서 주 VM 중단 요청부터 기존 공지 상세가 연속 세 번 HTTP 200을 반환하기까지 **13.032초**였다. 주 VM이 `Stopped`로 확인된 뒤 승격 전에는 동일 주소에서 503을 받았다. 승격 후 주 VM이 계속 꺼진 동안 같은 주소에서 상세·목록·관람객 화면이 HTTP 200을 반환했고 새로 등록한 공지도 조회했다. 중단 전 대기 DB에 도착했음을 확인한 검증용 공지는 그대로 읽혔다. 재합류 시 기존 VM을 새 볼륨의 복제본으로 붙였고 승격 후 등록한 공지가 그 복제본에도 도착했다. 이 실험은 사전에 복제가 확인된 공지로 수행했으며 비동기 복제의 최대 유실량은 측정하지 않았다. 부팅 시 옛 볼륨이 자동으로 주 DB로 올라오지 않도록 시험 DB에는 Docker 자동 재시작을 설정하지 않았다. 자동 장애 감지·승격은 이번 구성에 포함되지 않는다. 승격은 명시적으로 허용한 검증 명령에서만 실행했다. [실측 원본](../evidence/notice-service-vm/ha-pair/20261208T074455585592Z/verification.json)

Terraform은 기존 자원의 변경·삭제 없이 시험 VM 두 대를 만들었다. `fmt -check -recursive`, `validate`와 TFLint 0.66.0 권장 규칙을 통과했다. 고정 주소 전환, 미준비 대기 서버 차단, 없는 공지와 읽기 경로 쓰기 거절을 로컬 회귀 시험 3개로 검증했다. [할당량 및 검증 요약](../evidence/notice-service-vm/ha-pair/20261208T074455585592Z/deployment-checks.json)
