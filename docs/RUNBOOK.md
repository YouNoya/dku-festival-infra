# 운영 및 재현 안내

[프로젝트 개요](../README.md)

## 확정한 프로젝트 방향

제한된 웹서비스 환경에서 로그·지표·배포 이력을 바탕으로 원인 후보를 조사하고, 승인된 운영 절차를 실행·검증하는 에이전트.

## 현재 완료

단일 Ubuntu VM의 Terraform 생성 → 공개키 SSH 접속 → Terraform 삭제 → 잔여 자원 확인 시험을 실제 Solid Cloud에서 완료했다.

- 사양: 1 vCPU / 메모리 2GiB / ROOT 디스크 20GiB.
- 이미지: Ubuntu 24.04.
- 기존 Shared Network 사용.
- Terraform Provider: cloudstack/cloudstack 0.5.0, lock 파일 포함.
- 생성/삭제 plan은 각각 이 시험 VM 한 대만 포함하는지 검사했다.
- 시험 정리 직후 확인: VM 0개 / 볼륨 0개 / 시험용 Terraform 관리 자원 0개.

## 평가자용 온라인 체험

[평가자용 공개 체험](https://dku-festival-review-2026.vercel.app/)은 VPN 없이 이용한다. [축제 공지](https://dku-festival-review-2026.vercel.app/festival?observe=1)를 다른 탭에 열고 S1·S2·자동 전환 중 하나만 실행한다. **시험 중에는 모든 방문자의 조회가 해당 격리 API로 연결된다.** 운영 DB와 등록 경로는 유지한다. 세 시험의 한도는 각각 10회이며 화면에 표시된 잔여 횟수가 실제 이용 가능 횟수다. 종료 후에는 평시 조회 경로로 복귀한다. 시험 없이 확인하려면 [영상](https://youtu.be/rbYHlRBRXxk)이나 [저장된 결과](SUBMISSION_EVIDENCE.md)를 연다.

프로젝트 루트의 PowerShell에서 평가용 파일만 모아 빌드하고 로컬에서 확인한다.

```powershell
$reviewBundle = python -B scripts/build_review_site.py
node scripts/preview_review_site.cjs $reviewBundle 18766
```

[로컬 체험](http://127.0.0.1:18766/)에서는 검증용 예시로 공지 목록·상세를 열고 S1 실측 기록을 재생한다. Ctrl+C로 미리 보기를 닫는다. 아래 명령은 같은 PowerShell에서 생성본만 Vercel에 배포한다.

```powershell
vercel.cmd login
vercel.cmd link --cwd $reviewBundle --project dku-festival-review-2026 --scope infra-assignment --yes
vercel.cmd deploy --cwd $reviewBundle --scope infra-assignment --prod --yes
```

계정 상태에 따라 브라우저에서 로그인과 승인을 완료한다. 외부 접속 검증에서는 로그인하지 않은 브라우저로 공개 주소를 열어 체험 메뉴와 공지 API의 조회·쓰기 차단을 확인한다. 전체 저장소 대신 빌더가 복사한 파일만 배포한다.

## Vercel S1 장애 감지와 승인 복구

[최신 공개 S1 타임라인](https://dku-festival-review-2026.vercel.app/demo/index.html)은 공개 S1을 시작한 뒤 새로고침 없이 새 회차를 받아온다. **최신 회차 재생**은 현재까지 관측된 단계를 순서대로 재생한다. [12월 4일 실측 보관본](https://dku-festival-review-2026.vercel.app/demo/archive.html)은 그 회차의 원본을 보존한다.

[공개 S1](https://dku-festival-review-2026.vercel.app/demo/approval.html)에서 시험을 시작한다. 제안 후 85초 이내에 시작한 브라우저에서 복구를 승인하거나, 등록된 운영자가 Slack에서 승인·거절한다. 먼저 저장한 결정만 유효하다. 승인한 경우 LangGraph가 재개되고 같은 격리 DB의 시작 횟수와 상세 회복을 검증한다. 회복하지 못하면 독립 보조 타이머가 작동한다.

격리 게이트웨이 VM의 회차별 Compose 프로젝트, 새 DB 볼륨, 별도 SQLite를 사용한다. DB 중단 전에 VM의 보조 타이머가 대기 중인지 확인한다. 시험 중 방문자는 실제 격리 DB 종료에 따른 503을 볼 수 있다. 회차는 실제 중단 요청 전 준비가 끝났을 때 차감하며 한 번에 시험을 한 건만 실행한다. 운영자는 VPN 연결 후 프로젝트 루트 PowerShell에서 `python -B -X utf8 scripts/host_notice_s1.py refill approval`로 공개 S1의 남은 횟수를 10회로 설정한다. S2와 자동 전환도 각각 같은 명령의 마지막 인자를 `growth`, `failover`로 바꾸면 해당 시험만 10회로 설정된다. 다른 시험 횟수와 이전 제안의 결정은 유지된다. Slack의 이전 승인 카드가 남아 있어도 대기 중이고 기한이 유효한 해당 회차의 제안에만 결정 권한이 있다.

[공개 브라우저의 실제 시작·승인·회복 증빙](../evidence/notice-service-vm/hosted-approval/20261210T105058057488Z/browser.json)

## Vercel S2 요청량 증가

[공개 S2 시연](https://dku-festival-review-2026.vercel.app/demo/growth.html)에서 **S2 부하 시험 시작**을 한 번 누른다. 축제 공지 6건을 대상으로 풀 크기 0에서 2 → 5 → 10 → 20 → 2 RPS, 평시 복귀 후 정책과 데이터 일치 검증을 통과하면 크기 4에서 2 → 5 → 10 → 20 → 40 → 2 RPS를 실행한다. 15초씩 부하 발송 165초, 준비·전환·정리 포함 약 4분이다. 5초마다 한 번씩 순서를 나눠 요청하는 가상 사용자 10명과 100명을 비교한다. 동시 목록 요청 상한 8개, 타임아웃 3초, 구간별 5xx·타임아웃 누적 3건 또는 연속 준비 실패 2건에서 증량을 중지한다. 100명 구간의 앱 p95와 신규 세션, 요청 성공률을 확인한다. [12월 12일 검산](../scenarios/S2-growth.md#재현-및-검산)

20 RPS에서 실제 19 RPS 이상, 285건 이상 발송, 성공률 99% 이상, 전체 성공 로그 일치, 앱 p95 확보, 성공당 세션 0.8개 이상, 중단 사유 없음이 적용 조건이다. S2 중계에 연결할 수 없으면 평시 경로로 임시 우회한다. 측정 요청은 시험 VM 루프백에서 보낸다. API 앱 p95는 요청 ID로 대조한 서버 로그 기준이다. 기존 공식 S2의 PC 측 VPN·SSH 구간 응답시간과는 조건이 다르다. 운영자는 VPN에서 `python -B -X utf8 scripts/host_notice_s1.py refill growth`로 공개 회차를 보충한다. [공개 브라우저 검증](../evidence/notice-service-vm/hosted-growth/20261210T110425932827Z/browser.json) · [서버 원시 측정](../evidence/notice-service-vm/hosted-growth/20261210T110425932827Z/measurement.json)

S2가 끝나면 **이번 회차 증빙 보기**를 열어 회차와 최고 요청률 구간의 원시 집계를 확인한다. **대표 요청 ID 대조**에는 시험 VM 내 측정기가 받은 HTTP 응답과 같은 VM의 앱 로그가 나란히 표시된다. **마스킹된 전체 표본 JSON 내려받기**는 해당 회차에서 수집한 구간별 요청 상태·시각·처리시간과 대응 로그를 보존한다. 공개 증빙은 VPN 없이 열 수 있고, 요청은 격리 VM 루프백에서 관측했다. 기존 회차는 공개 증빙이 없는 것으로 표시된다. [모바일 검증 결과](../evidence/notice-service-vm/s2-public-evidence/20261211T065024364076Z/verification.json)

완료 결과는 S1에서 장애 때와 복구 후의 HTTP 응답을 나란히, S2에서 실제 요청률과 같은 회차의 연결 풀 적용 전후를 막대로 표시한다. [S1 화면](../evidence/notice-service-vm/review-results-ui/20261210T112515948182Z/approval.png) · [S2 화면](../evidence/notice-service-vm/review-results-ui/20261210T112515948182Z/growth.png)

## Vercel에서 버튼으로 실시간 장애 전환 시연

[실시간 시연 화면](https://dku-festival-review-2026.vercel.app/demo/live.html)에서 **시험 시작하기**를 누르면 실제 시험이 시작된다. 공개 주소에서 준비 기간 중 최대 10회를 순차적으로 시작할 수 있다. 시험 준비가 끝나면 **시험 공지 직접 열기**로 같은 공지 상세를 연다. 강사와 교수는 학교 VPN 없이 실제 공지 화면의 조회 실패와 자동 회복을 확인한다.

시연 담당자는 학교 VPN에 연결하고 프로젝트 루트 PowerShell에서 시험을 준비한다.

```powershell
python -B -X utf8 scripts/host_notice_s1.py arm --minutes 90
```

단기 실행과 장기 평가 실행을 구분한다. 이미 가동 중이면 종료 시각을 바꾸지 않고 선택한 시험의 잔여 횟수만 10회로 채운다. 한 번에 한 시험만 가능하다.

채점자의 접속 시간이 정해져 있지 않을 때는 날짜와 시간대를 명시해 격리 VM의 장기 대기 서비스를 시작한다. 평가자는 같은 Vercel 화면에서 VPN 없이 최대 10회씩 시험를 시작할 수 있다. 프로그램은 종료 시각이 지나면 새 실행을 받지 않는다. 장기 실행기가 이미 가동 중이면 아래 시작 명령을 다시 실행하지 않는다.

```powershell
python -B -X utf8 scripts/host_notice_s1.py assessment --until '2026-12-31T23:59:59+09:00'
```

장기 대기에서는 버튼 요청이 접수될 때만 Vercel이 인증된 신호를 전달한다. 실행기는 기존 격리 시험 환경에서 대기하며 활성 연결을 30분마다 확인한다. 같은 평가 기간에 연결이 다시 등록돼도 남은 횟수를 유지한다. 평가 기간 중 격리 VM과 외부 전송 경로가 가동돼야 한다.

시험 중 `/festival`의 목록·상세 요청은 Vercel에서 읽기 전용 HTTPS 연결을 거쳐 Solid Cloud 시험 HAProxy와 FastAPI에 전달된다. 시험 DB는 공개 공지의 ID와 내용을 복사해 준비한다. 기존 Patroni 실험으로 주 노드를 통제된 방식으로 중단하면 실제 조회 실패가 같은 공지 화면에 나타난다. 관측용 상세는 자동으로 재조회하며, 회복 뒤에도 같은 ID를 사용한다. 시험이 끝나면 같은 주소는 기본 Solid Cloud 공지 API를 다시 조회한다.

시험용 HTTPS 연결에는 공식 SSH 호스트키로 검증한 localhost.run을 사용한다. Vercel이 시험 API의 실제 HTTP 200을 확인한 뒤에만 장애를 시작한다. 내장 시험 프록시는 조회 요청과 시험별 인증만 받는다. 준비 단계에서 끝난 시도는 실행 횟수를 차감하지 않는다. [외부 연결과 호스트키](https://localhost.run/docs/security)

특정 시연자에게 별도로 실행 권한을 줄 때는 `python -B -X utf8 scripts/host_notice_s1.py link --minutes 60`으로 일회용 링크를 발급할 수 있다. 실행기를 다시 설치해야 할 때는 `$reviewBundle = python -B -X utf8 scripts/build_review_site.py`를 실행한 뒤 `python -B -X utf8 scripts/host_notice_s1.py install $reviewBundle`을 실행한다. 실행기 인증값과 시험 SSH 개인키는 제출물에서 제외한다.

## 기본 서비스의 읽기 전용 PostgreSQL 복제 확인

기본 DB는 별도 Solid Cloud VM의 `notice-public-replica`에 비동기 WAL을 전송한다. 두 DB의 내부 연결은 루프백 SSH 포워딩을 사용한다. 대기 조회 API의 DB 계정은 공개 공지 뷰의 SELECT 권한만 가진다. 기본 DB 연결이 회복되면 다음 요청부터 원본을 다시 조회한다.

```powershell
python -B -X utf8 scripts/install_public_db_standby.py confirm
```

위 명령은 VPN과 기존 SSH 설정으로 복구 모드, WAL 스트리밍과 대기 API 상태를 확인한다. 초기 배치는 `prepare`로 복제 컨테이너를 추가한 뒤, 별도 릴레이 토큰을 Vercel의 민감 환경변수 `REVIEW_STANDBY_TOKEN`으로 입력해 배포하고 `expose`로 등록한다. 원본과 오래 단절돼 필요한 WAL이 사라지면 복제 상태를 점검하고 필요시 새 볼륨으로 다시 동기화한다. [운영 검증](../evidence/notice-service-vm/operational-db-read-failover/20261211T125233987140Z/verification.json)

## PC 운영자 화면에서 시험 공지 직접 조회

학교 VPN에 연결한 뒤 프로젝트 루트 PowerShell에서 운영자 화면을 실행한다.

```powershell
python -B -X utf8 scripts/notice_s1_live.py
```

1. [운영자 화면](http://127.0.0.1:18767/)에서 **실시간 장애 전환 시작**을 누른다. 시험 공지와 관측 타임라인이 같은 화면에 나타난다.
2. 브라우저의 시험 공지가 정상 조회되는 상태부터 오류, 대기 노드의 응답, 조회 회복까지 보여준다. 공지 화면은 해당 시험 API의 실제 응답을 사용한다.
3. [평가자용 실시간 관측](https://dku-festival-review-2026.vercel.app/demo/live.html)은 VPN 없이 열 수 있다. 운영자가 시작하면 Solid Cloud 시험 주소에서 관측한 응답과 시각이 표시되고, 끝나면 최근 완료 기록이 남는다.
4. 시험 종료를 확인한 뒤 운영자 서버를 실행한 PowerShell에서 Ctrl+C를 누른다.

시험은 기존 시험 VM 세 대의 임시 컨테이너와 가상 공지를 사용한다. 접속이 끊겼을 때를 대비해 VM 측 복구 타이머를 준비한 뒤 주 노드의 시험 컨테이너를 중단한다. PostgreSQL 자동 승격과 HAProxy의 경로 전환을 검증한다. 로컬 운영자 화면에서 시험을 시작하면 공개 축제 공지는 기본 Solid Cloud API를 계속 조회한다. [LangGraph 승인 복구 실측 재생](https://dku-festival-review-2026.vercel.app/demo/index.html)은 별도 실험이다.

## Solid Cloud 공지의 공개 화면 자동 반영

학교 VPN에 연결하고 기본 서비스 SSH 터널을 연다.

```powershell
python -B -X utf8 scripts/deploy_notice_vm.py tunnel
```

[Solid Cloud API 문서](http://127.0.0.1:18081/docs)의 `POST /notices`에서 제목 맨 앞에 `[공개]`를 붙여 등록한다. 긴급 공지는 `[공개] [긴급] 축제 셔틀 안내`처럼 등록한다. `[공개]` 표시는 평가용 화면에서 제거된다. 표시가 있는 가상 실습 공지만 외부에 보이므로 공개해도 되는 제목과 본문만 작성한다.

기본 VM의 `notice-festival-live.service`는 Vercel의 목록·상세 요청을 현재 공지 API로 전달한다. 새로 조회하면 현재 공개 공지가 표시된다. 읽기 전용 HTTPS 연결은 SSH 호스트키를 고정한 localhost.run을 사용한다. [연결 및 호스트키 공식 문서](https://localhost.run/docs/security)

`notice-review-sync.timer`는 공개 표시가 붙은 실제 공지의 변경분을 Vercel Blob에 보관한다. 평시 목록·상세는 기본 API를 직접 조회한다. 직접 연결 오류 또는 기본 API의 5xx가 발생하면 같은 주소에서 대기 DB의 공개 조회 API를 사용한다. 대기 경로도 사용할 수 없으면 저장된 공개 공지와 저장 시각을 표시한다. 원본의 404는 그대로 반환하며, 저장본에도 없는 공지 상세는 503으로 응답한다. 다음 요청에서 직접 연결이 정상 응답하면 원본 조회로 복귀한다. 평가용 격리 시험이 활성 상태인 동안에는 해당 시험 API의 응답을 사용한다.

조회 출처는 응답의 `X-Notice-Source`로 확인한다. `solid-cloud-live`는 직접 조회, `solid-cloud-db-standby`는 대기 DB 조회, `solid-cloud-publication-fallback`은 저장본 조회다. `X-Notice-Published-At`은 공지 사본을 마지막으로 저장한 시각이다. 저장 이후의 신규 공지와 관리자 등록은 원본 연결에 의존한다. 외부 연결 서비스 재설치는 Vercel 배포 후 `python -B -X utf8 scripts/install_festival_live.py`로 수행한다. [실측 기록](../evidence/notice-service-vm/public-read-fallback/20261211T123610922981Z/verification.json)

초기 구축 절차는 `scripts/build_review_site.py`로 만든 묶음을 기존 Vercel 프로젝트에 연결하고, 프로젝트의 production 환경에 비공개 Blob 저장소를 연결한 뒤 `scripts/install_notice_review_sync.py`에 묶음 경로를 넘기는 것이다. 운영 중인 타이머나 인증값이 확인되면 초기 설치 명령은 중단된다. 검증은 `scripts/verify_notice_review_sync.py`로 수행했으며, 이 명령은 공개되는 가상 공지 한 건을 등록한다.

[공개 축제 공지](https://dku-festival-review-2026.vercel.app/festival)

## PostgreSQL 무승인 자동 전환 시험

격리된 로컬 환경과 Solid Cloud 시험 VM 세 대에서 운영자 승인 없이 PostgreSQL이 승격되고 같은 주소에서 공지가 조회되는지 검증했다. [실측과 PowerShell 재현](NOTICE_AUTO_FAILOVER.md)

## Solid Cloud 공지 서비스 동시 장애 전환 시험

학교 VPN에 연결하고 `python -B -X utf8 scripts/notice_ha_lab.py tunnel`을 실행한 뒤 [고정 시연 주소](http://127.0.0.1:18101/festival)에서 조회한다. 두 SSH 경로를 사용한다. [구성과 실측, 시험 재현 명령](NOTICE_HA_PAIR.md)

## 단국대학교 축제 공지

관람객 화면은 같은 FastAPI 서비스의 `/festival`에서 열린다. 흰색·하늘색 화면에서 최신 공지 목록과 상세를 조회하고, `[긴급]`으로 등록한 공지는 눈에 띄게 표시한다. 화면에는 기말과제 시연임을 표시하며, 아래 시연용 내용은 가상의 축제 공지다.

Docker Desktop을 실행하고 프로젝트 루트의 PowerShell에서 아래 명령을 실행한다. 실행마다 다른 Compose 프로젝트와 DB 볼륨을 사용한다.

```powershell
$festivalRun = [guid]::NewGuid().ToString('N').Substring(0, 10)
$festivalProject = "festival-demo-$festivalRun"
$festivalEnv = Join-Path ([IO.Path]::GetTempPath()) "$festivalProject.env"
$festivalPassword = [guid]::NewGuid().ToString('N')
"NOTICES_DB_PASSWORD=$festivalPassword`nNOTICES_PORT=18098" | Set-Content -LiteralPath $festivalEnv -Encoding ascii
Remove-Variable festivalPassword

$festivalCompose = @('--context', 'desktop-linux', 'compose', '-p', $festivalProject,
    '--env-file', $festivalEnv, '-f', 'compose.yaml')
docker @festivalCompose up -d --build --wait
if ($LASTEXITCODE -ne 0) { throw '축제 시험 환경을 시작하지 못했습니다.' }
$festivalBinding = (docker @festivalCompose port api 8000).Trim()
if ($LASTEXITCODE -ne 0 -or $festivalBinding -notmatch '^127\.0\.0\.1:[0-9]+$') {
    throw '격리 시험 API의 루프백 주소를 확인하지 못했습니다.'
}
$festivalBase = "http://$festivalBinding"
```

기본 접속 주소는 [로컬 축제 공지](http://127.0.0.1:18098/festival)다. 먼저 열면 빈 목록을 확인할 수 있다. 같은 PowerShell 창에서 아래 명령을 한 번 실행해 시험 공지 6건을 **격리 시험 API**에 등록하고 페이지를 새로고침한다.

```powershell
$festivalNotices = Get-Content -LiteralPath 'scripts/festival-notices.json' -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($festivalNotice in $festivalNotices) {
    $festivalBody = [Text.Encoding]::UTF8.GetBytes(($festivalNotice | ConvertTo-Json -Compress))
    Invoke-RestMethod -Method Post -Uri "$festivalBase/notices" -ContentType 'application/json; charset=utf-8' -Body $festivalBody | Out-Null
}
Start-Process "$festivalBase/festival"
```

1. **관람객 화면**에서 우천 공연 장소 변경 공지를 열어 제목·본문·등록 시각을 확인하고 **목록으로** 돌아간다.
2. **운영자 화면**에서는 [S1 실측 재생 절차](#공지-서비스-장애-대응-시연)를 따라, 공지 조회가 실패했을 때의 실제 감지 근거와 승인 복구 흐름을 확인한다.

시연을 마치면 같은 PowerShell 창에서 이번에 만든 시험 프로젝트와 테스트 볼륨을 정리한다.

```powershell
docker @festivalCompose down --volumes --rmi local
if ($LASTEXITCODE -eq 0) { Remove-Item -LiteralPath $festivalEnv }
```

브라우저에서 로딩·빈 목록·없는 ID·상세·목록 복귀를 확인했다. 격리 DB 중단 중 목록·준비 상태 503을 관측했고, DB 재시작 후 다시 시도로 목록 조회가 회복됐다. 1440·390·320px에서 가로 넘침이 없었고, 기존 공지 API 통합 시험 7개가 통과했다. 원격 배포용 파일 구성과 로컬 모의 롤백을 검증했다. 이번 검증은 로컬 Compose 환경에서 수행했다.

## Vercel 운영자 공지 작성

강사와 일반 방문자에게는 [공개 축제 공지](https://dku-festival-review-2026.vercel.app/festival)를 전달한다. 공개 페이지에서 목록과 상세를 조회할 수 있다. 관리자는 [관리자 로그인](https://dku-festival-review-2026.vercel.app/festival/admin)에서 개인 비밀번호로 로그인한다. 로그인한 브라우저의 공개 페이지에는 **공지 등록** 버튼이 표시된다. 기존 초대 링크는 폐기했다.

관리자 PC의 프로젝트 루트 PowerShell에서 아래 명령으로 비밀번호를 클립보드에 복사한다. Windows 사용자 암호화로 보관된 비밀번호는 같은 Windows 계정에서 복사할 수 있다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/Set-FestivalOwner.ps1 -Action Copy
```

관리자 세션은 최대 8시간 유지되며 작성 화면에서 로그아웃할 수 있다. 서버에서 세션과 요청 출처를 확인한 뒤 기존 Solid Cloud 공지 API로 등록한다. 격리 장애 전환 시험 중에는 등록이 보류된다. 등록 결과가 불확실하면 목록을 먼저 확인한다. 같은 제출을 재시도하면 기존 SQLite 이력을 사용해 중복 등록을 차단한다.

Vercel 프로덕션 환경에는 비밀번호의 해시와 세션 검증용 비밀값이 설정된다. 관리자 PC의 암호화 파일은 .local/에서 관리한다. [Vercel 비밀 환경 변수](https://vercel.com/docs/environment-variables/sensitive-environment-variables) · [브라우저 쿠키 보안 속성](https://developer.mozilla.org/en-US/docs/Web/Security/Practical_implementation_guides/Cookies)

[관리자 전용 접근 실측](../evidence/notice-service-vm/festival-admin/20261210T074915436814Z/owner-access.json)

## 공지 서비스 장애 대응 시연

최신 S1 실측의 장애 감지, 복구 제안, 운영자 승인, DB 시작, 조회 회복을 보여주는 읽기 전용 페이지다. 브라우저는 `demo/`에 있는 마스킹된 기록을 단계별로 표시한다. VPN 연결과 백엔드 실행은 이 시연의 전제 조건에 포함되지 않는다.

프로젝트 루트의 PowerShell에서 실행한다.

```powershell
python -m http.server 18765 --bind 127.0.0.1 --directory demo
```

[로컬 시연 페이지](http://127.0.0.1:18765/)를 연 뒤 **S1 실험 재생**을 누른다. 각 단계의 버튼을 직접 선택하거나 키보드에서 Tab, Enter, 방향키를 사용해 근거를 확인할 수 있다. **조회 회복** 단계에서는 준비 상태·목록의 200과 기존 검증 공지 조회 결과를 확인한다. **실측 증빙 보기**는 제출용 요약 캡처를 새 탭으로 연다. 시연을 마치면 서버를 실행한 PowerShell에서 Ctrl+C로 종료한다.

[최신 S1 실측 요약](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) · [마스킹한 VM 저널 대조](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261204T062902849772Z/verification.json) · [제출용 증빙 목록](SUBMISSION_EVIDENCE.md)

## Solid Cloud 공지 API

2026-12-01 20:49 KST에 서비스용 Ubuntu 24.04 Small VM에 공지 API와 PostgreSQL을 배포했다. 서비스 VM과 루트 디스크는 가동 중이며, 서비스 Terraform 구성과 state는 이전 시험과 분리했다. 첫 배포는 v0.1.0이며, S2 실험 후에는 연결 풀을 사용하는 v0.2.0이 실행 중이다.

학교 VPN을 연결한 뒤 PowerShell에서 실행한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python scripts/deploy_notice_vm.py tunnel
```

터널을 연 상태에서 <http://127.0.0.1:18081/docs>에 접속한다. 터널은 Ctrl+C로 닫는다. 등록·조회·상태·버전 확인과 로그 조회, 서비스 중지, VM 정리 절차는 [Solid Cloud 배포와 접속](NOTICE_VM.md)에 있다. [원격 검증 결과](../evidence/notice-service-vm/verification.json)는 앞선 로컬 통합 시험과 별도로 저장했다.

## 서비스용 Terraform 삭제 후 재생성

서비스 Terraform 소스를 실행별 작업 폴더에 복사하고 같은 버전의 Provider로 초기화했다. 시험용 이름, state, 저장 계획과 SSH 호스트 키 파일을 분리했다. 운영용 설정의 기본 VM 이름은 `infra-notices-vm`이다. 같은 구성으로 최초 배포 → 삭제 → 새 VM 재생성·재배포 → 최종 정리를 Solid Cloud에서 실제 검증했다. [검증 원본](../evidence/notice-service-vm/terraform-rebuild/20261204T100516244416Z/verification.json)

학교 VPN 연결 후 프로젝트 루트의 PowerShell에서 실행한다.

```powershell
python -B -X utf8 scripts/verify_notice_rebuild.py
```

이 명령은 Small VM 한 대 자리를 사용하고, 각 실행에서 고유한 시험 이름을 만든다. 기본 로컬 포트는 `18096`이며 사용 중이면 `--port`에 다른 빈 포트를 지정한다. 저장 계획에서 시험 VM 한 대만 생성 또는 삭제하는 것을 확인한 뒤 적용한다. 시험 공지는 시험 DB에만 등록한다. 기본 서비스와 이중화 시험 환경은 조회로 상태를 확인한다. 실제 state와 입력, 계획은 `.local/notice-rebuild/` 아래에 두며 제출 대상에서 제외한다.

## 읽을 문서

- [제출용 증빙 점검과 포장 목록](SUBMISSION_EVIDENCE.md) · 실험별 근거, 캡처 및 교체 대상 원본.
- [외부 소프트웨어와 라이선스](../THIRD_PARTY.md) · 사용 버전·공식 출처와 제출 시 고지 조건.
- docs/STATUS.md: 현재 상태와 다음 작업.
- docs/NOTICE_VM.md: Solid Cloud 배포, VPN·SSH 접속, 로그 조회와 정리 절차.
- [정상 상태 측정 명령과 방법](NOTICE_VM.md#정상-상태-측정): VPN·SSH 터널을 통한 요청 성공률과 응답시간 재현 절차.
- [단계별 부하 비교 명령과 방법](NOTICE_VM.md#단계별-부하-비교): 목록 요청률을 달리하며 응답과 VM 자원 지표를 수집하는 절차.
- [PostgreSQL 중단·복구 재현 절차](NOTICE_VM.md#postgresql-중단복구-실험): VM 자체 복구와 상태 요청 대조.
- terraform/smoke-vm/README.md: 시험 범위 및 재현 흐름.
- evidence/smoke-vm/VERIFICATION.md: 검증 결과와 JSON 증거 목록.
- ai-log.md: AI 활용, 실제 오류 및 확인 방법.

## S2 요청량 10배 증가

공지 목록을 초당 2 → 5 → 10 → 20 → 2회로 보내는 실험을 연결 풀 적용 전후에 각각 두 번 수행했다. 조건, 전후 수치, 비용 가정, 원시 증빙과 전체 재현 절차는 [S2 시나리오](../scenarios/S2-growth.md)에 있다. 현재 서버는 v0.2.0, 최대 풀 크기 4로 동작한다. 같은 조건의 적용 후 측정만 재실행하려면 학교 VPN 연결 후 아래 명령을 사용한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -X utf8 scripts/measure_notice_growth.py after
```

### S2 영상 촬영용 한글 콘솔

학교 VPN에 연결한 뒤 PowerShell에서 개선 후 구성의 부하 시험을 한 회 실행한다.

```powershell
python -B -X utf8 scripts/measure_notice_growth.py after --runs 1 --demo
```

구간 시작에 목표 요청률을, 측정 종료 후에 실제 요청률·성공 건수·서버와 촬영 PC의 p95·새 DB 연결 수를 표시한다. 서버 p95는 VM 앱 로그에서 집계하고, PC 측 값에는 VPN·SSH 경로가 포함된다. 원시 JSON은 기존 증빙 경로에 같은 형식으로 저장한다.

## API VM 장애 전환

격리된 시험 VM 세 대에 API A·B와 HAProxy·PostgreSQL을 구성했다. 기존 서비스와 Terraform state를 분리했다. API A를 끈 동안 동일한 게이트웨이에서 보낸 목록·상세 조회 101건은 모두 API B가 HTTP 200으로 처리했다. 중단 전환 중 503 두 건이 있었고, 중단 요청에서 두 경로의 연속 정상 확인까지 6.112초였다. 세 시험 VM은 재합류 상태로 유지했다. [구성과 PowerShell 재현](NOTICE_FAILOVER.md) · [실측 원본](../evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json)

## 공지 조회 가용성 SLI·SLO

기존 이중화 시험 환경의 같은 접속 주소에서 공지 목록·상세를 30분간 조회했다. 각 경로의 목표는 360건 중 99.0% 이상 성공이다. 학교 VPN 연결 후 PowerShell의 작업 폴더에서 아래 명령을 실행한다. 확인된 기존 18094 터널을 재사용하며, 필요하면 새 임시 터널을 열어 종료 시 정리한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -B -X utf8 scripts/measure_notice_availability.py
```

[측정 기준과 결과](STATUS.md#공지-조회-가용성-slislo) · [실측 요약](../evidence/notice-service-vm/read-availability/20261203T090202354533Z/summary.json)

## 저장된 실험 증빙 진단

DB 중단 실험은 [제출용 마스킹 사본](../evidence/submission/masked/notice-service-vm/db-drill/20261202T062820753000Z/measurement.json)을 사용한다. 원본 DB 중단 기록, VPN, Docker 없이 실행할 수 있다.

프로젝트 폴더에서 Python CLI를 실행한다. `--at`은 시간대가 포함된 판단 시각이며, 생략하면 해당 기록의 마지막 관측 시점을 사용한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
$runs = 'evidence/notice-service-vm'
$drill = 'evidence/submission/masked/notice-service-vm/db-drill/20261202T062820753000Z/measurement.json'

python -X utf8 scripts/diagnose_notice.py "$runs/baseline/20261201T120039033Z/measurement.json"
python -X utf8 scripts/diagnose_notice.py "$runs/load/20261202T054910254000Z/measurement.json" --at '2026-12-02T14:50:46.300+09:00'
python -X utf8 scripts/diagnose_notice.py $drill --at '2026-12-02T15:28:45+09:00'
python -X utf8 scripts/diagnose_notice.py $drill --at '2026-12-02T15:28:53+09:00'
python -X utf8 scripts/diagnose_notice.py $drill

python -m unittest discover -s scripts -p test_notice_diagnosis.py -v
```

JSON의 `observed`는 최근 응답과 요청 ID, 일치하는 VM 로그를 보여준다. `recent_probes`는 엔드포인트별 최근 최대 세 건이다. `db`는 관측 시각과 상태 근거를, `proposal`은 운영자에게 보여줄 복구 제안을 담는다. 관측이 없으면 `null` 또는 `unknown`으로 표시한다. [판정 규칙과 검증 결과](STATUS.md#저장된-증빙에서-장애-진단)

## 실시간 공지 API 감시

학교 VPN을 연결하고 PowerShell에서 감시 CLI를 시작한다. 기본 관측 시간은 120초이고 `Ctrl+C`로 종료할 수 있다. 기존 18081 터널의 연결 대상을 검증해 재사용하며, 필요하면 임시 18086 터널을 열고 종료 시 닫는다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -X utf8 scripts/watch_notice.py
```

정상 상태만 짧게 확인하려면 `--duration 5`를 지정한다. DB 장애를 재현하려면 첫 창의 `healthy` 출력을 확인한 뒤, 별도 PowerShell 창에서 아래 실험을 실행한다. 이 명령은 DB를 약 15초간 실제 중단하며, VM 측 복구 타이머를 예약한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -X utf8 scripts/measure_notice_db_drill.py
```

감시 CLI는 화면과 `evidence/notice-service-vm/live-watch/<UTC 실행 ID>/events.jsonl`에 같은 상태 전환을 출력한다. `db_stopped`의 `decision.observed`에서 요청 ID와 대응 로그를, `inspection`에서 컨테이너 상태와 관측 시각을 확인할 수 있다. [실측 결과](STATUS.md#실시간-공지-api-감시)

## 엇갈린 503과 복구 제안 누락 로컬 검증

S1에서 `ready`와 목록의 503 응답 완료 시각이 어긋날 때의 제안 누락을 재현한다. 아래 명령은 저장된 증빙과 임시 SQLite로 실행된다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -B -X utf8 -m unittest discover -s scripts -p test_notice_watch.py -v
```

실시간 감시에서 `--record-probes`를 추가하면 감시 CLI 자신의 요청 ID·완료 시각·상태 코드·전송 오류를 `events.jsonl`의 `http_probe` 이벤트로 남긴다. `diagnosis_evaluated`는 진단이나 차단 근거가 바뀔 때 기록된다. `proposal_deferred`에는 제안을 보류한 이유와 HTTP·SSH 판단 시각이 남는다. `verify_notice_recovery.py --s1 --langgraph`는 다음 실제 실험에서 이 옵션을 자동으로 켠다.

[판정 기준과 검증 결과](STATUS.md#엇갈린-503과-복구-제안-누락-로컬-검증) · [변경 전후 JSON](../evidence/notice-local/watch-staggered/20261204T062124052662Z/comparison.json) · [로컬 JSONL](../evidence/notice-local/watch-staggered/20261204T062124052662Z/replay-events.jsonl)

## 복구 제안 승인·거절

실시간 감시가 DB 종료를 확인하면 `.local/notice-approvals.sqlite3`에 제안을 저장하고 이벤트의 `approval.proposal_id`에 ID를 표시한다. PowerShell에서 아래 명령으로 대기 제안과 근거를 조회한다. ID와 운영자 표시 이름을 실제 값으로 바꿔 승인 또는 거절 중 하나를 실행한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -X utf8 scripts/notice_approvals.py list
python -X utf8 scripts/notice_approvals.py show '<제안 ID>'
python -X utf8 scripts/notice_approvals.py approve '<제안 ID>' --operator '운영자'
python -X utf8 scripts/notice_approvals.py reject '<제안 ID>' --operator '운영자'
python -X utf8 scripts/notice_approvals.py list --all
```

`changed: true`이면 판단이 새로 저장된 것이다. 이미 판단했거나 회복으로 닫힌 제안은 `changed: false`와 현재 상태를 반환한다. `show`에서 최초 감지와 종료 확인 시각, 요청 ID와 대응 로그, 승인·거절 시각을 볼 수 있다. 운영자 이름은 명령에서 입력한 표시값이다.

### 저장 증빙으로 승인 재현

아래 명령은 과거 장애 기록을 임시 SQLite에 재생한다. 16:57:23 KST까지 재생해 DB가 멈춘 시점의 대기 제안을 만든 뒤, 승인을 기록하고 나머지 기록을 재생해 닫힌 제안과 보존된 승인 이력을 확인한다.

```powershell
$fixture = 'evidence/notice-service-vm/live-watch/20261202T075701120402Z/events.jsonl'
$db = Join-Path ([IO.Path]::GetTempPath()) ('notice-approval-' + [guid]::NewGuid().ToString('N') + '.sqlite3')
python -X utf8 scripts/notice_approvals.py --test-db $db replay $fixture --until '2026-12-02T16:57:23+09:00'
$id = (python -X utf8 scripts/notice_approvals.py --test-db $db list | Out-String | ConvertFrom-Json | Select-Object -First 1).id
python -X utf8 scripts/notice_approvals.py --test-db $db show $id
python -X utf8 scripts/notice_approvals.py --test-db $db approve $id --operator '운영자'
python -X utf8 scripts/notice_approvals.py --test-db $db replay $fixture
python -X utf8 scripts/notice_approvals.py --test-db $db show $id

python -m unittest discover -s scripts -p test_notice_approvals.py -v
```

거절을 재현하려면 새 임시 DB에서 같은 순서의 `approve`를 `reject`로 바꾼다. [저장 구조와 검증 결과](STATUS.md#복구-제안-승인과-거절)

## 승인된 PostgreSQL 복구 실행

학교 VPN에 연결한 PowerShell에서 운영용 제안 ID를 조회하고, 명시적으로 승인한 뒤 실행한다. 이 명령은 승인 조건과 VM의 동일 DB 컨테이너 종료 상태를 확인한 경우 PostgreSQL 시작을 실행한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -X utf8 scripts/notice_approvals.py list
$id = '<제안 ID>'
python -X utf8 scripts/notice_approvals.py show $id
python -X utf8 scripts/notice_approvals.py approve $id --operator '운영자'
python -X utf8 scripts/execute_notice_recovery.py execute $id
python -X utf8 scripts/execute_notice_recovery.py status $id --check-db
```

- `command_status: succeeded`는 VM에서 시작 명령의 성공을 반환했다는 뜻이다. `verification_status: verified`는 동일 DB 컨테이너가 실행 중이고 healthy이며 HTTP 세 경로와 기존 검증 공지 조회가 회복됐다는 뜻이다.
- 같은 ID의 재요청은 `existing_execution`과 저장된 실행 ID를 반환한다. `command_status`가 `unknown` 또는 `dispatching`인 이력은 `status --check-db`로 현재 DB 상태와 함께 확인한다.
- 다른 검증 공지나 빈 로컬 포트가 필요하면 `execute` 앞에 `--notice-id` 또는 `--port`를 지정한다. SQLite 실행 기록은 운영용 `.local/notice-approvals.sqlite3`에 함께 저장된다.

### 통제된 승인 실행 실험

아래 명령은 과제 VM의 PostgreSQL을 실제로 중단하고, 별도 VM 보조 타이머를 먼저 준비한다. 감시에서 새 제안이 생성되면 `과제 검증` 이름으로 해당 제안에 한해 승인하고 실행한다. 약 60초 타이머와 승인 실행의 VM 로그를 대조한 뒤 서비스와 기존 공지를 확인한다. 새 증빙은 `evidence/notice-service-vm/approved-recovery/` 아래에 남는다.

```powershell
python -X utf8 scripts/verify_notice_recovery.py
python -m unittest discover -s scripts -p test_notice_recovery.py -v
```

[승인 실행 실측 결과](STATUS.md#승인된-postgresql-복구와-회복-검증)

### S1 현재 배포 버전 재검증

v0.2.0·DB 풀 4에서 첫 실험은 SSH 조회 중 실패 표본 하나가 5초 판정 범위를 벗어나 VM의 보조 타이머로 복구됐다. 진단을 보완한 뒤 두 번째 실험에서는 제안 → 명시적 승인 → DB 시작 → 서비스 회복을 검증했다. 동일 제안 ID의 재실행은 기존 실행 ID를 반환했고 VM 시작 호출은 한 건이었다. [S1 시나리오의 두 실험과 재현](../scenarios/S1-outage.md)

```powershell
python -X utf8 scripts/verify_notice_recovery.py --s1
```

이 명령은 현재 버전과 풀 크기를 확인한 뒤 과제 VM의 DB를 실제로 한 번 중단한다. 결과는 `evidence/notice-service-vm/s1-outage/`에 별도로 남는다. 위의 기존 승인 실행 증빙은 앞선 버전의 실험 결과다.

## LangGraph 로컬 승인 대기와 재개

S1 저장 증빙에서 복구 제안 하나를 재생한다. `init` 프로세스는 승인 대기 체크포인트를 남기고 종료한다. 새 프로세스의 `show`에서 같은 제안 ID와 근거를 확인하고, 기존 승인 CLI에 판단을 기록한 뒤 `resume`으로 진행한다. 이 실험의 DB 시작과 회복은 모의 실행이다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
$venv = Join-Path ([IO.Path]::GetTempPath()) ('notice-lg-venv-' + [guid]::NewGuid().ToString('N'))
python -m venv $venv
$python = Join-Path $venv 'Scripts\python.exe'
& $python -m pip --isolated install --index-url https://pypi.org/simple -r scripts/requirements-langgraph.txt

$lab = Join-Path ([IO.Path]::GetTempPath()) ('notice-lg-lab-' + [guid]::NewGuid().ToString('N'))
$initial = & $python -B -X utf8 scripts/notice_recovery_graph.py --lab $lab init | ConvertFrom-Json
$id = $initial.thread_id
$testDb = Join-Path $lab 'approvals.sqlite3'

& $python -B -X utf8 scripts/notice_recovery_graph.py --lab $lab show $id
& $python -B -X utf8 scripts/notice_approvals.py --test-db $testDb approve $id --operator '로컬 검증'
& $python -B -X utf8 scripts/notice_recovery_graph.py --lab $lab resume $id
& $python -B -X utf8 scripts/notice_recovery_graph.py --lab $lab resume $id
```

마지막 두 출력의 `execution.execution_id`가 같고 `mock_start_calls`가 한 건인지 확인한다. 거절을 재현하려면 새 시험 디렉터리를 만든 뒤 `approve` 대신 `reject`를 실행한다. 호출 직후 강제 종료를 재현하려면 별도로 새 제안을 승인하고 처음 `resume`에 `--simulate-crash-after-start`를 붙인다. 종료 코드 74 이후 일반 `show`와 `resume`에서 `unconfirmed`와 호출 한 건을 확인한다.

```powershell
& $python -B -X utf8 -m unittest discover -s scripts -p test_notice_recovery_graph.py -v
```

[실행 증빙](../evidence/submission/masked/notice-local/langgraph-recovery/20261203T115034828061Z/verification.json) · [테스트 결과](../evidence/notice-local/langgraph-recovery/20261203T115034828061Z/test-results.txt) · [검증 범위](STATUS.md#langgraph-로컬-승인-대기와-재개)

## Solid Cloud S1 LangGraph 연결과 실측

기존 감시가 만든 실제 대기 제안은 LangGraph의 `--live` 모드에서 열 수 있다. 승인 판단은 기존 승인 CLI에서 별도로 기록하고, `resume`은 그 판단을 읽어 기존 복구 실행기를 호출한다. 기본 체크포인트는 `.local/notice-recovery-graph/`에 저장한다. 위 로컬 검증 절의 LangGraph 가상 환경을 사용한다.

```powershell
$proposalId = '<실시간 감시가 만든 대기 제안 ID>'
& $python -B -X utf8 scripts/notice_recovery_graph.py --live begin $proposalId
& $python -B -X utf8 scripts/notice_recovery_graph.py --live show $proposalId
& $python -B -X utf8 scripts/notice_approvals.py approve $proposalId --operator '운영자'
& $python -B -X utf8 scripts/notice_recovery_graph.py --live resume $proposalId
```

아래 실험 명령은 기본 서비스 VM의 PostgreSQL만 한 번 중단하며, 사전 정상 상태와 VM의 독립 복구 타이머를 먼저 확인한다. 2026-12-03 시험에서는 감시 제안이 생기지 않아 보조 타이머가 DB를 복구했다. 이 회차에서 실제 LangGraph 승인·재개는 검증되지 않았다.

```powershell
& $python -B -X utf8 scripts/verify_notice_recovery.py --s1 --langgraph
```

[시나리오 기록](../scenarios/S1-outage.md#langgraph-연결-후-기본-vm-재검증) · [실측 요약](../evidence/notice-service-vm/s1-langgraph/20261203T123246147521Z/summary.json) · [별도 프로세스 로컬 확인](../evidence/submission/masked/notice-service-vm/s1-langgraph/20261203T123246147521Z/local-live-cli.json)

2026-12-04에 보완된 감시로 다시 측정했다. 새 프로세스에서 같은 제안의 승인 대기 지점을 복원했고, 승인 후 LangGraph 재개가 실제 DB를 한 번 시작했다. 중복 재개로 추가 시작은 발생하지 않았다. 기존 공지와 DB 볼륨은 복구 뒤 유지됐다. [재검증 시나리오](../scenarios/S1-outage.md#보완된-감시와-langgraph-실제-s1-재검증) · [최신 실측](../evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json)

## 두 Terraform 구성 정적 분석

2026-12-04 19:25 KST에 `terraform/notice-service/`와 `terraform/notice-failover/`의 현재 소스를 검사했다. Terraform v1.16.2, TFLint 0.66.0, 내장 Terraform Language 0.17.0의 `recommended` 규칙을 사용했다. 이중화의 `nodes` 출력은 동일한 내용을 `outputs.tf`로 옮겼고, `terraform.tfvars.example`에는 예시 값 다섯 개를 넣었다.

| 구성 | fmt 종료 코드 | validate | TFLint 종료 코드 | 발견 / 조치 / 보류 |
|---|---:|---|---:|---:|
| `notice-service` | 0 | 종료 코드 0, 오류·경고 0건 | 0 | 0 / 0 / 0 |
| `notice-failover` | 0 | 종료 코드 0, 오류·경고 0건 | 0 | 0 / 0 / 0 |

Windows PowerShell에서 프로젝트 루트로 이동해 아래 명령을 실행한다. 두 구성에 CloudStack Provider의 로컬 캐시가 있어야 한다. TFLint 실행 파일은 기존 공식 배포본을 체크섬 확인 후 설치한 경로다. 다른 위치를 사용한다면 `$lintExe`를 바꾼다. [TFLint 공식 배포본](https://github.com/terraform-linters/tflint/releases/tag/v0.66.0)

```powershell
$project = (Get-Location).Path
$lintExe = Join-Path $project '.local\tools\tflint\0.66.0\tflint.exe'
$lintConfig = Join-Path $project 'terraform\notice-service\.tflint.hcl'
terraform -version
& $lintExe --version

foreach ($target in @('notice-service', 'notice-failover')) {
    $source = Join-Path $project "terraform\$target"
    $mirror = Join-Path $source '.terraform\providers'
    $scratch = Join-Path ([IO.Path]::GetTempPath()) ('notice-lint-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $scratch | Out-Null
    $tfFiles = Get-ChildItem -LiteralPath $source -File -Filter '*.tf'
    Copy-Item -LiteralPath $tfFiles.FullName -Destination $scratch
    Copy-Item -LiteralPath @(
        (Join-Path $source 'cloud-init.yaml.tftpl'),
        (Join-Path $source 'terraform.tfvars.example'),
        (Join-Path $source '.terraform.lock.hcl'),
        $lintConfig
    ) -Destination $scratch

    Write-Output $target
    terraform "-chdir=$scratch" init -backend=false -input=false -lockfile=readonly -no-color "-plugin-dir=$mirror"
    if ($LASTEXITCODE -ne 0) { throw "$target provider init failed ($LASTEXITCODE)" }
    terraform "-chdir=$scratch" fmt -check -recursive -no-color
    Write-Output "fmt exit=$LASTEXITCODE"
    terraform "-chdir=$scratch" validate -json
    Write-Output "validate exit=$LASTEXITCODE"
    & $lintExe "--chdir=$scratch" --config=.tflint.hcl --format=json --no-color
    Write-Output "tflint exit=$LASTEXITCODE"
}
```

두 소스 사본에서 backend를 끄고 Provider 캐시로 초기화했다. `recommended` 규칙은 버전 제약, 변수 타입, 미사용 선언 등 Terraform 언어를 검사한다. CloudStack의 실제 Zone·템플릿·오퍼링, VPN·네트워크·접근 제어는 별도 검증 범위다. [검사 원본](../evidence/terraform-static-analysis/20261204T102550386337Z/verification.json) · [마스킹한 명령 출력](../evidence/terraform-static-analysis/20261204T102550386337Z/console.txt) · [두 구성 결과 캡처](../evidence/terraform-static-analysis/20261204T102550386337Z/capture.png) · [기본 서비스의 이전 검사](../evidence/terraform-static-analysis/20261202T144827661182Z/verification.json)

## PostgreSQL 백업 및 격리 복원

학교 VPN에 연결하고 Docker Desktop을 실행한 뒤 PowerShell에서 다음 명령을 사용한다. 로컬에 원본과 같은 `postgres:17.11` 이미지가 필요하다. 기존 앱 구성에서 이 이미지를 받은 상태라면 그대로 사용한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -X utf8 scripts/verify_notice_backup.py
```

스크립트는 원본의 읽기 전용 스냅샷에서 비교 기준을 조회하고, 동일한 스냅샷을 사용하는 `pg_dump --format=custom --snapshot=...`로 백업을 한 개 생성한다. 별도의 빈 로컬 PostgreSQL을 호스트 포트 없이 `--network none`으로 실행한다. `pg_restore --list`로 백업 목차를 확인하고 `pg_restore --single-transaction --no-owner --no-acl`로 복원한 뒤, SQL 조회로 공지 수와 검증용 공지를 비교한다. 원본에는 알려진 배포·S2 더미 공지만 있는지 백업 전에 확인한다. [PostgreSQL 백업 문서](https://www.postgresql.org/docs/17/app-pgdump.html) · [PostgreSQL 복원 문서](https://www.postgresql.org/docs/17/app-pgrestore.html)

실제 검증에서 2026-12-02 22:58:54.813 KST 기준 원본 공지 2건이 새 DB에 2건 복원됐고, 공지 ID 1의 ID·제목·본문·등록 시각이 일치했다. 원본 API·DB는 모두 `healthy`였고 서비스 상태와 목록 조회는 HTTP 200이었다. [마스킹한 검증 결과](../evidence/submission/masked/notice-service-vm/backup-restore/20261202T135847309980Z/verification.json)

- 백업 원본은 `.local/notice-backups/<실행 ID>/notices.dump`에 보관한다. 공지 데이터가 들어 있으므로 `.local/`을 Git과 과제 압축 파일에서 제외한다.
- 복원용 컨테이너와 볼륨은 스크립트가 실행마다 새로 만들고 검증 뒤 정리한다. 강제 종료 등으로 남아 있다면 새 로컬 실행의 원본 증빙에 기록된 `isolation.container`와 `isolation.volume`의 실제 이름을 확인한다. `docker inspect`에서 컨테이너의 볼륨이 기록과 일치하고, `docker volume inspect`에서 볼륨의 `notice-restore` 라벨이 컨테이너 이름과 일치할 때만 아래의 대상으로 사용한다.

```powershell
$run = Get-Content -Raw 'evidence/notice-service-vm/backup-restore/<실행 ID>/verification.json' | ConvertFrom-Json
docker container inspect $run.isolation.container --format '{{json .Mounts}}'
docker volume inspect $run.isolation.volume --format '{{json .Labels}}'
# 위 두 출력이 이번 복원 자원과 일치하고 컨테이너가 남아 있는 경우
docker container rm -f $run.isolation.container
# 위 출력으로 이번 복원 볼륨임을 확인했고 볼륨이 남아 있는 경우
docker volume rm $run.isolation.volume
```

## 로컬 PostgreSQL RPO·RTO 측정

Docker Desktop의 로컬 Linux 엔진과 기존 `postgres:17.11` 이미지로 실행한다. 작업 폴더의 PowerShell에서 다음 명령을 사용한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
python -B -X utf8 scripts/measure_notice_rpo_rto.py
```

실험은 네트워크와 호스트 포트를 분리한 로컬 PostgreSQL 두 대에서 백업과 복원을 한 번씩 수행한다. 공지 A를 커밋한 뒤 읽기 전용 스냅샷을 내보내 `pg_dump`에서 재사용한다. 백업이 끝난 뒤 공지 B를 커밋하고 조회한 시점에 PC에서 모의 장애를 선언한다. 이후 새 빈 DB를 준비하고 `pg_restore`와 SQL 조회로 A가 일치하고 B가 없는지 확인한다. 실험용 컨테이너·볼륨과 임시 백업은 종료 시 정리한다.

2026-12-03 실측은 RPO 약 **0.951초**(스냅샷 요청·응답 기준 **0.882~1.021초**), DB 복원 RTO **6.820초**였다. 원본 장애 시점 2건 중 A 한 건이 복원됐다. 같은 PC의 단조 시계로 측정했고, RTO에는 새 DB 준비와 SQL 검증까지 포함했다. [실측 원본과 타임라인](../evidence/notice-local/rpo-rto/20261203T073259991766Z/measurement.json) · [측정 기준과 단계별 소요 시간](STATUS.md#로컬-postgresql-rporto-측정)

## 인증정보와 제출 제외

scripts/Set-CloudCredentials.ps1은 키를 숨겨 입력받아 Windows 사용자 암호화로 .local/에 보관한다.
scripts/cloud.py는 해당 값을 Terraform 하위 프로세스에만 전달하고 출력에서 키를 제거한다.
대화·코드·보고서에 키 원문을 넣지 않는다.

.local/, .terraform/, *.tfstate*, 실제 tfvars, tfplan, SSH 개인키는 제출/공개에서 제외한다.
.gitignore는 Git용 규칙이다. 압축 제출물은 별도로 제외 목록을 적용해야 한다.

## 로컬 공지 API v0.2.0

Docker Desktop을 실행한 뒤 PowerShell에서 아래 명령을 사용한다. PostgreSQL 접속에 쓸 비밀번호는 첫 실행 때만 생성하고 `.env.notices`에 저장한다. 이 파일은 Git과 과제 제출물에서 제외한다.

```powershell
# 프로젝트 루트의 PowerShell에서 실행
if (-not (Test-Path -LiteralPath '.env.notices')) {
    $noticeBytes = [byte[]]::new(32)
    $noticeRandom = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $noticeRandom.GetBytes($noticeBytes) } finally { $noticeRandom.Dispose() }
    $noticePassword = [BitConverter]::ToString($noticeBytes).Replace('-', '')
    [IO.File]::WriteAllText(
        (Join-Path (Get-Location).Path '.env.notices'),
        "NOTICES_DB_PASSWORD=$noticePassword" + [Environment]::NewLine
    )
    Remove-Variable noticePassword, noticeBytes, noticeRandom
}
docker compose --env-file .env.notices up --build -d --wait
```

API 문서는 <http://127.0.0.1:18080/docs>에서 열 수 있다. API의 호스트 포트는 루프백에 바인딩되며, DB는 Compose 네트워크를 통해 연결된다. 포트가 이미 사용 중이라면 `.env.notices`에 `NOTICES_PORT=18082`를 추가하고 아래 예시의 주소도 바꾼다. 기본 원격 터널은 18081을 사용한다.

```powershell
$base = 'http://127.0.0.1:18080'
$payload = @{ title = '동아리 모임 안내'; body = '금요일 오후에 모입니다.' } | ConvertTo-Json
$response = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$base/notices" `
    -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($payload))
$notice = $response.Content | ConvertFrom-Json
Invoke-RestMethod "$base/notices?page=1&page_size=20"
Invoke-RestMethod "$base/notices/$($notice.id)"
Invoke-RestMethod "$base/health/live"
Invoke-RestMethod "$base/health/ready"
Invoke-RestMethod "$base/version"
$requestId = [string]@($response.Headers['X-Request-ID'])[0]
docker compose --env-file .env.notices logs --no-color --no-log-prefix api |
    Select-String -SimpleMatch $requestId
```

제목은 앞뒤 공백을 제거한 뒤 1~120자, 본문은 1~5,000자다. 등록은 201, 잘못된 입력은 422, 존재하지 않는 공지 조회는 404를 반환한다. 목록은 등록 시각과 ID의 내림차순으로 정렬하며 `page`와 `page_size`를 받는다. `has_next`는 다음 페이지가 있는지 나타낸다.

`live`는 API의 HTTP 응답 여부를 확인한다. `ready`는 PostgreSQL에 접속해 공지 테이블을 읽을 수 있는지 확인하고, 실패하면 503을 반환한다. 요청 로그에는 UTC 시각, 요청 ID, 메서드, 경로, 상태 코드, 처리시간(ms)이 찍힌다. 응답의 `X-Request-ID`와 로그의 `request_id`가 같다. 로그는 요청 본문과 쿼리 문자열을 생략하며, 매칭되지 않은 경로는 `<unmatched>`로 표시한다.

```powershell
python -m unittest discover -s scripts -p test_notice_api.py -v
docker compose --env-file .env.notices down
```

통합 시험은 실행 중인 로컬 Compose 프로젝트에 시험 공지를 등록하고 API를 재시작한다. DB도 잠시 중단한 뒤 다시 시작한다. `down` 후에도 PostgreSQL의 `notices_data` 볼륨은 유지된다. 같은 볼륨을 재사용할 때는 초기 비밀번호 파일을 유지한다. SQL 스키마는 새 볼륨을 초기화할 때 적용된다.

검증 결과와 다음 작업은 [상태 문서](STATUS.md)에 기록했다.
