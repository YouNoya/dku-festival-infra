# Solid Cloud 공지 API 배포와 접속

2026-12-01 20:49:18 KST에 공지 API v0.1.0과 PostgreSQL을 배포했다. [원격 검증 결과](../evidence/notice-service-vm/verification.json)를 확인할 수 있다.

## 접속과 확인

VPN 연결 후 프로젝트 루트에서 아래 명령으로 터널을 열 수 있다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python scripts/deploy_notice_vm.py tunnel
```

명령을 실행한 창은 유지한 채 <http://127.0.0.1:18081/docs>를 연다. 포트 18081이 이미 사용 중이면 `--port 18082`로 바꾸고 브라우저 주소에도 같은 포트를 사용한다.

### 직접 SSH 연결과 로그 조회 준비

학교 VPN에 연결한 상태로, 아래 명령을 PowerShell에서 실행한다. 서비스 VM에는 Terraform이 만든 사설 IP를 사용한다. 로컬 포트 18081은 PC에서 실행하는 공지 API의 기본 포트 18080과 구분한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
$tfDir = Join-Path (Get-Location).Path 'terraform\notice-service'
$vmIp = terraform "-chdir=$tfDir" output -raw private_ip
$vmId = terraform "-chdir=$tfDir" output -raw vm_id
$sshKey = Join-Path (Get-Location).Path '.local\notice-service_ed25519'
$knownHosts = Join-Path (Get-Location).Path '.local\notice-service.known_hosts'
$sshOpts = @('-i', $sshKey, '-o', 'IdentitiesOnly=yes', '-o', "UserKnownHostsFile=$knownHosts", '-o', "HostKeyAlias=notice-$vmId", '-o', 'StrictHostKeyChecking=yes')
ssh @sshOpts -o ExitOnForwardFailure=yes -N -L '127.0.0.1:18081:127.0.0.1:18080' "ubuntu@$vmIp"
```

이 창을 열어 둔 채 <http://127.0.0.1:18081/docs>를 연다. 종료는 해당 창에서 Ctrl+C를 누르면 된다. 이 키와 호스트 기록은 현재 PC의 `.local/`에 있다. 배포 스크립트는 첫 SSH 접속에서 처음 받은 호스트 키를 이 전용 파일에 저장한다.

터널을 연 상태에서 다른 PowerShell 창으로 API를 확인한다.

```powershell
$base = 'http://127.0.0.1:18081'
$body = @{ title = '원격 공지'; body = 'SSH 터널 접속 확인' } | ConvertTo-Json
$r = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$base/notices" -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
$r.StatusCode
$notice = $r.Content | ConvertFrom-Json
Invoke-RestMethod "$base/notices"
Invoke-RestMethod "$base/notices/$($notice.id)"
Invoke-RestMethod "$base/health/live"
Invoke-RestMethod "$base/health/ready"
Invoke-RestMethod "$base/version"
$r.Headers['X-Request-ID']
```

로그를 보려면 별도 PowerShell을 열어 직접 SSH 예시의 `$sshOpts` 설정까지 실행한 뒤 아래 명령을 사용한다. 응답 헤더 값을 로그의 `request_id`와 대조한다.

```powershell
ssh @sshOpts "ubuntu@$vmIp" 'cd /home/ubuntu/infra-notices && sudo docker compose --env-file .env.notices logs --tail 50 api'
```

## 정상 상태 측정

학교 VPN을 연결하고 프로젝트 루트에서 아래 명령을 실행한다. 스크립트는 18081의 `/version` 응답 요청 ID가 이 VM의 로그와 일치하면 기존 터널을 사용한다. 확인할 수 없으면 18083에 임시 터널을 열고 측정이 끝날 때 닫는다. 18083이 이미 사용 중이면 `--port 18084`로 다른 빈 포트를 지정한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python scripts/measure_notice_baseline.py
```

`GET /notices?page=1&page_size=20`을 회차당 40회씩 3회 보낸다. 동시 요청은 1개, 요청 시작 간격은 최소 0.5초다. 각 회차에서 먼저 목록 요청 3회를 준비용으로 보내고 집계에서 제외한다. 각 요청은 새 HTTP 연결을 열고 소켓 작업마다 3초 타임아웃을 적용한다. 각 회차 전후의 `live`와 `ready`, 전체 측정 전후의 버전을 별도로 기록한다.

성공률은 본문 읽기까지 완료된 HTTP 200 요청 수를 전체 측정 요청 수로 나눈 값이다. p50과 p95는 성공한 요청 시간을 오름차순으로 정렬해 백분위에 해당하는 순위의 값을 사용한다. 40개가 모두 성공하면 각각 20번째와 38번째 값이다. VM 측 백분위수는 그중 로그 대조가 성공한 표본에서 구한다.

PC의 `client_ms`는 HTTP 연결 시작부터 응답 본문 읽기가 끝날 때까지 잰 값으로 VPN·SSH 경로를 포함한다. VM의 `duration_ms`는 앱에서 요청을 받고 응답을 처리하는 동안의 기록이다. 두 값에는 서로 다른 구간이 포함되므로 단순 차이로 네트워크 지연을 확정할 수 없다.

각 실행 결과는 `evidence/notice-service-vm/baseline/<UTC 실행 ID>/measurement.json`에 새로 저장된다. 응답 본문은 저장하지 않고 상태 코드, 응답 바이트 수, 처리시간, 요청 ID와 그에 대응하는 VM 로그를 기록한다. [첫 측정 결과](../evidence/notice-service-vm/baseline/20261201T120039033Z/measurement.json)와 [회차별 요약](STATUS.md#원격-api-정상-상태-측정)을 참고한다.

## 단계별 부하 비교

학교 VPN에 연결한 뒤 PowerShell에서 다음 명령을 실행한다. 기존 18081 터널이 이 VM에 연결된 것을 요청 ID로 확인하면 재사용한다. 그 외에는 임시 터널 18084를 열고 종료 시 닫는다. 18084가 이미 사용 중이면 `--port 18085`를 지정한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python scripts/measure_notice_load.py
```

`GET /notices?page=1&page_size=20`을 30초씩 초당 2 → 5 → 10 → 2회로 시도한다. 목록 요청은 최대 5개까지 동시에 실행한다. 연결 방식과 타임아웃은 정상 상태 측정과 동일하게 요청당 새 연결, 소켓 작업당 3초다. 정해진 시작 시각을 놓치거나 동시 요청 상한에 도달하면 해당 요청을 건너뛰고 그 횟수를 별도 집계한다. 실제 요청률은 측정 구간에 보낸 목록 요청 수를 구간 길이로 나눈 값이다. 상태 확인 요청은 이 집계에서 제외한다.

한 구간에서 5xx와 타임아웃이 합계 3건에 이르거나 중간 준비 상태 확인이 연속 두 번 실패하면 구간을 멈추고 더 높은 부하를 건너뛴다. 낮은 부하로 돌아갈 때는 상태 확인이 성공해야 목록 요청을 보낸다.

구간 전후로 live·ready를 확인하고, 구간 중에는 약 5초마다 ready와 VM 지표를 수집한다. VM CPU는 각 샘플링 구간의 `/proc/stat` 카운터 차이, 메모리는 `MemAvailable`로 확인한다. 컨테이너 CPU·메모리는 Docker stats, 실행·건강 상태는 Docker ps에서 확인한다. CPU 평균은 수집된 짧은 샘플의 평균이다. PC와 앱의 p50·p95는 정상 상태 측정과 동일한 방법을 사용한다. 앱 처리시간은 요청 ID로 로그와 일치한 성공 건에서 구한다.

각 실행은 `evidence/notice-service-vm/load/<UTC 실행 ID>/measurement.json`에 원시 요청 결과, VM 로그·자원 표본, 구간별 집계를 저장한다. [구간별 실측 결과](STATUS.md#원격-api-단계별-부하-비교)를 참고한다.

## PostgreSQL 중단·복구 실험

과제 VM의 PostgreSQL이 잠시 중단되는 실험이다. 학교 VPN에 연결하고 PowerShell에서 실행한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python scripts/measure_notice_db_drill.py
```

스크립트는 확인된 18081 터널을 재사용하거나 임시 18085 터널을 열고, 종료 시 자신이 연 터널을 닫는다. 임시 포트는 `--port`로 지정할 수 있다. 목록의 첫 페이지에서 기존 배포 검증 공지를 찾아 복구 후 상세 응답과 대조한다. API·DB 건강 상태와 DB 볼륨을 확인하고, VM에 무해한 일회성 타이머를 예약해 SSH를 종료한 뒤에도 실행됨을 확인한다.

VM의 일회성 시스템 서비스에서 `docker compose --env-file .env.notices stop -t 10 db`를 실행한다. DB 컨테이너가 종료 코드 0으로 멈춘 것을 확인하면 15초 후 같은 VM에서 `docker compose --env-file .env.notices start db`를 실행한다. 예상과 다른 종료 상태에서는 바로 시작을 시도한다. 주 복구와 별도로, 중단 요청 전에 같은 컨테이너 ID에 대한 `docker start`를 38초 뒤로 예약한다. 복구와 정상 응답까지 확인한 뒤 이 예약을 해제한다. 필요하면 VM의 `/home/ubuntu/infra-notices`에서 `sudo docker compose --env-file .env.notices start db`로 직접 복구한다.

PC는 목록을 0.5초마다, live·ready를 각각 1초마다 확인한다. 각 구간은 VM의 명령 이벤트와 앱 로그에서 요청을 받은 시각을 기준으로 나눈다. VM 복구 시간은 DB 시작 요청부터 처음 성공한 요청의 앱 로그 처리 종료까지 잰다. 체감 장애 시간은 PC에서 처음 실패 응답을 받은 시점부터 처음 성공 응답을 받은 시점까지 잰다. 표본 간격이 회복 시점의 정밀도를 제한한다.

매 실행은 `evidence/notice-service-vm/db-drill/<UTC 실행 ID>/measurement.json`에 VM 이벤트, 요청 상태, 요청 ID와 앱 로그, 컨테이너·볼륨 확인 결과를 저장한다. [첫 실험 증빙](../evidence/submission/masked/notice-service-vm/db-drill/20261202T062820753000Z/measurement.json)

## 배포 재현

프로젝트 루트에서 기존 Solid Cloud 인증 설정과 VPN을 사용한다. 키 발급이 새로 필요할 때는 `scripts/Set-CloudCredentials.ps1`로 로컬에 입력한다. VM에는 공개키, Compose 구성, 앱 소스, 스키마와 배포 스크립트만 전달한다. DB 비밀번호는 VM에서 최초 실행 시 생성하고 접근 권한이 600인 파일에 저장한다.

```powershell
python scripts/notice_cloud.py prepare
terraform -chdir=terraform/notice-service init
terraform -chdir=terraform/notice-service fmt -check
terraform -chdir=terraform/notice-service validate
python scripts/notice_cloud.py plan -input=false '-var-file=../../.local/notice-service.tfvars.json' '-out=../../.local/notice-service.create.tfplan'
```

새 배포에서는 `cloudstack_instance.service` 한 대 생성, 변경 0개, 삭제 0개인지 확인한 뒤 저장된 계획을 적용한다. 이미 VM이 가동 중이면 현 상태와 계획을 먼저 확인한다.

```powershell
python scripts/notice_cloud.py apply -input=false ../../.local/notice-service.create.tfplan
python scripts/deploy_notice_vm.py deploy
python scripts/deploy_notice_vm.py verify
```

`verify`는 자체 임시 SSH 터널을 열고 닫는다. 접속용 터널을 이미 열어 두었다면 검증에 `--port 18082`처럼 다른 빈 로컬 포트를 지정한다. 검증은 테스트 공지를 등록하고 API 컨테이너를 한 번 재시작한다.

## 서비스 중지와 Terraform 정리

서비스만 중지하려면 직접 SSH 예시에서 `$sshOpts`까지 설정하고 아래 명령을 실행한다. 명명 볼륨은 VM 디스크에 남는다. 다시 실행하려면 마지막의 `down`을 `up -d --wait`로 바꾼다.

```powershell
ssh @sshOpts "ubuntu@$vmIp" 'cd /home/ubuntu/infra-notices && sudo docker compose --env-file .env.notices down'
```

VM까지 폐기하면 VM 내부 DB 볼륨도 잃는다. 필요한 데이터는 먼저 별도로 백업한다. 삭제를 선택한 경우 서비스 디렉터리의 state와 아래의 삭제 계획에서 이 VM만 대상으로 들어갔는지 확인한 뒤 적용한다.

```powershell
python scripts/notice_cloud.py plan -destroy -input=false '-var-file=../../.local/notice-service.tfvars.json' '-out=../../.local/notice-service.destroy.tfplan'
python scripts/notice_cloud.py apply -input=false ../../.local/notice-service.destroy.tfplan
terraform -chdir=terraform/notice-service state list
```

## 구성의 역할

Terraform은 Solid Cloud VM과 초기 SSH 설정을 만든다. Docker Compose는 VM에서 공지 API와 PostgreSQL, DB 데이터 볼륨을 구성한다. VPN은 학교의 사설망으로 가는 경로를 제공하고, SSH 터널은 PC의 루프백과 VM의 루프백 사이에서 API 요청을 전달한다.

VM·DB 각각 한 대에 의존하는 구성이며, 서비스 로그·버전은 SSH 경로에서 확인할 수 있다. 운영 상태는 감시 CLI로 확인한다. [PostgreSQL 백업 및 격리 복원](../README.md#postgresql-백업-및-격리-복원)에서 데이터 복원 검증 절차를 확인할 수 있다.
