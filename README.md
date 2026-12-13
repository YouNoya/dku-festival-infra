# 단국대학교 축제 공지 인프라

공연 장소가 갑자기 바뀌면 관람객이 한꺼번에 공지를 엽니다. 이때 **DB가 멈춰도 공지를 읽을 수 있는지**, **조회 요청이 10배 늘어도 빠르게 응답하는지**를 Solid Cloud에서 검증했습니다. 설계 우선순위는 가용성, 성능과 확장 순입니다.

**[YouTube 시연 영상 보기](https://youtu.be/rbYHlRBRXxk)** · [축제 공지 보기](https://dku-festival-review-2026.vercel.app/festival) · [시연 홈](https://dku-festival-review-2026.vercel.app/) · [보고서 PDF](docs/REPORT.pdf) · [Markdown](docs/REPORT.md) · [실측 증빙 목록](docs/SUBMISSION_EVIDENCE.md) · [GitHub 소스](https://github.com/YouNoya/dku-festival-infra) · [Terraform CI](https://github.com/YouNoya/dku-festival-infra/actions/workflows/terraform-ci.yml)

> 단국대학교 축제를 가정한 기말과제입니다. 공지 내용은 가상이며, 아래 결과는 실제 시험에서 측정했습니다. 공개 페이지는 학교 VPN 없이 열립니다. 관람객은 조회만 할 수 있고 공지 등록은 관리자에게만 허용됩니다.

## 직접 확인하기

| 궁금한 점 | 시연 방법 | 확인할 결과 |
| --- | --- | --- |
| DB가 멈추면 어떻게 복구하나요? | [S1 승인 복구](https://dku-festival-review-2026.vercel.app/demo/approval.html)에서 **S1 시험 시작** → 승인 대기가 뜨면 85초 안에 시작한 브라우저 또는 등록된 관리자 Slack에서 **복구 승인** | 장애 때의 HTTP 503, 승인 후 DB 시작 횟수, 공지 상세 조회 회복 |
| 관람객이 10배 늘면 어떻게 되나요? | [S2 부하 시험](https://dku-festival-review-2026.vercel.app/demo/growth.html)에서 **S2 부하 시험 시작** → 약 4분 후 **이번 회차 증빙 보기** | 같은 요청률에서 연결 풀 적용 전후의 처리시간, 신규 DB 세션, 요청 ID와 서버 로그 |
| 승인 없이 다른 DB가 이어받을 수 있나요? | [자동 장애 전환](https://dku-festival-review-2026.vercel.app/demo/live.html)을 시작하고 [관람객 화면](https://dku-festival-review-2026.vercel.app/festival?observe=1)을 함께 열기 | 시험 공지 조회 실패와 회복, 응답한 API의 변화 |

**시험을 시작하지 않고도** [최근 공개 S1 타임라인](https://dku-festival-review-2026.vercel.app/demo/index.html)을 재생하거나 아래 명령으로 S2 기록을 검산할 수 있습니다. 실시간 시험은 한 번에 한 회차만 실행하며, 남은 회차가 있어야 시작할 수 있습니다.

공개 S1·S2와 자동 장애 전환 시험 중에는 **모든 방문자의 공지 조회**가 해당 격리 시험 API로 연결됩니다. 시험 종료 후 기본 서비스로 돌아옵니다.

### S2 실시간 체험

시험 중계에서 응답을 받지 못하면 **시험 중계 재연결 중**이라는 안내와 함께 기존 운영 조회 경로를 사용합니다. 기본 API, 대기 DB, 저장본 순으로 확인하며 우회한 응답은 S2 전환 확인과 부하 표본에서 제외합니다. 시험 API가 실제로 반환한 오류는 그대로 표시합니다.

[축제 공지](https://dku-festival-review-2026.vercel.app/festival)와 [S2 부하 시험](https://dku-festival-review-2026.vercel.app/demo/growth.html)을 나란히 열어 시험을 시작하세요. 공지 목록이나 상세에서 회차, 목표 요청률, 연결 방식과 이번 조회 시간을 확인할 수 있습니다. 시험 화면에서 기준 측정이 끝나면 실측한 요청률과 신규 세션 수에 따라 연결 풀을 자동 적용하거나 보류합니다. [12월 13일 재검증](./evidence/notice-service-vm/s2-festival-auto/57f911c03c5d4ae7/public-result.json)에서 초당 20회 목표의 앱 p95는 25.921 → 11.631 ms로 줄었습니다. [브라우저 목록·상세 110건](./evidence/notice-service-vm/s2-festival-auto/57f911c03c5d4ae7/checks.json)은 모두 HTTP 200이었습니다. [자동 대응 조건과 검산 방법](scenarios/S2-growth.md)

## 12월 13일 공개 S1 · 웹과 Slack 중 한 번만 승인

**공개 S1을 시작하면 모든 방문자의 축제 공지 목록과 상세에서 일시적으로 HTTP 503이 발생합니다.** [축제 공지](https://dku-festival-review-2026.vercel.app/festival)를 열어 두고, 별도 탭에서 [S1 시험 시작](https://dku-festival-review-2026.vercel.app/demo/approval.html)을 누르세요. 공지에 표시된 회차와 Slack 카드가 같은지 확인한 뒤 승인하세요. 새로고침 없이 오류와 회복을 볼 수 있습니다. 운영 DB는 계속 실행되고 공개 조회만 한시적으로 시험 DB에 연결됩니다. 거절·만료 시 기본 경로 복귀와 승인 복구를 구분합니다. [공개 화면과 실행 기록](evidence/notice-service-vm/s1-festival/20261213/observed.json) · [DB 시작·Slack 전송 결과](evidence/notice-service-vm/s1-festival/20261213/vm.json)

시작한 브라우저와 관리자 Slack에서 같은 제안을 확인합니다. 85초 안에 웹 승인이나 Slack 승인·거절 중 먼저 저장된 결정만 적용됩니다. 웹으로 승인할 때 Slack 계정은 필요 없습니다. 기본 서비스의 90초 반복 장애 정책은 별도로 유지합니다.

공개 S1에서는 장애 감지 → 승인 카드 → 승인 확인 → DB 시작 요청 → 명령 성공 → 조회 회복 순으로 알립니다. 승인 이후에는 **웹 평가자** 또는 **Slack 관리자**가 표시됩니다. [12월 13일 실측](evidence/notice-service-vm/public-slack/c0277404a3eb3bb5/observed.json)에서 Slack 승인 후 격리 DB가 한 번 시작됐고, 감지부터 회복까지 43.449초가 걸렸습니다. [단계별 메시지](evidence/notice-service-vm/public-slack/c0277404a3eb3bb5/slack-messages.json)와 승인 카드 1건 모두 Slack 전송에 성공했습니다.

[실제 Slack 승인과 웹 중복 차단 기록](evidence/notice-service-vm/public-slack/162d8d6ddb09a6b2/observed.json)에서 Slack 승인 후 웹 요청은 HTTP 409, 격리 DB 시작 1회, 중복 0회, 기존 공지 상세 200을 확인했습니다. 최초 503부터 회복 확인까지 26.532초가 걸렸습니다. [연결 절차와 제약](docs/SLACK_APPROVAL.md)

## 아키텍처 · 2026년 12월 13일

관람객이 보는 주소는 하나입니다. 평소에는 운영 공지를 읽고, 공개 시험이 진행되는 동안에는 해당 회차의 격리 API에서 응답을 받습니다. 등록은 관리자만 할 수 있으며 항상 운영 DB에 기록합니다.

![관람객의 공지 조회와 관리자 등록 경로를 구분한 구성도](docs/assets/architecture-01.png)

[편집 가능한 draw.io 원본 4장](docs/DKU-Festival-Architecture.xml) · [공개 경로](docs/assets/architecture-01.png) · [VM 6대와 배포](docs/assets/architecture-02.png) · [S1·S2 판단 기준](docs/assets/architecture-03.png) · [장애 전환](docs/assets/architecture-04.png)

- **조회**는 Vercel에서 Solid Cloud의 기본 FastAPI로 전달합니다. 기본 경로가 실패하면 읽기 전용 대기 PostgreSQL을 조회하고, 그 경로까지 실패하면 Vercel Blob의 마지막 공개 저장본을 사용합니다.
- **운영 DB의 변경 내역**은 비동기로 복제하므로 대기 DB에 최근 공지가 늦게 보일 수 있습니다. 기본 DB가 중단되면 관리자 쓰기도 중단됩니다.
- **배포**는 Terraform으로 Solid Cloud VM을 만들고 Docker Compose로 API와 DB를 실행합니다. [Terraform 관리 범위](docs/DEPLOYMENT_SCOPE.md)에서 기존 네트워크, VM 내부 설정, Vercel 구성을 구분했습니다.

## 12월 13일 공개 시험 결과

![웹과 Slack의 단일 승인, S2 측정값에 따른 연결 풀 전환](docs/assets/architecture-03.png)

| 시험 | 실측 결과 | 확인할 근거 |
|---|---|---|
| S1 · Slack 승인 | 첫 503부터 연속 정상 확인까지 **31.246초**. 격리 DB 시작 1회, 추가 시작 0회 | [승인 경로와 회복](evidence/notice-service-vm/public-review-20261213/s1.json) |
| S2 · 20 RPS 비교 | 앱 p95 **31.145 → 11.589 ms**, 신규 세션 **313 → 8건**. 전후 각각 300/300건 성공 | [정책과 전환](evidence/notice-service-vm/public-review-20261213/s2.json) · [전체 요청 및 로그](evidence/notice-service-vm/public-review-20261213/proof.json) |
| 자동 장애 전환 | 중단 요청부터 B의 첫 200까지 **30.632초**, 연속 세 번 200까지 **31.854초** | [노드 A에서 B로 전환](evidence/notice-service-vm/public-review-20261213/failover.json) |

S1은 운영자가 승인한 뒤 같은 격리 DB를 시작하고, 자동 전환은 대기 DB를 승격합니다. S2의 11개 구간에서 총 1,770건이 서버 로그와 일치했습니다. 40 RPS는 풀 적용 후에만 추가로 측정했습니다. [회차별 검산](evidence/notice-service-vm/public-review-20261213/verification.json)

Solid Cloud 교육용 자원은 학생 개인 부담 0원이며 Vercel Pro 전환 시 20달러를 결제했습니다. [실제 결제와 유료 이전 예산](docs/REPORT.md#교육용-자원과-실제-결제-내역)

### 이전 통합 시험 · 12월 12일 22:59~23:03 KST

| 시험 | 확인 결과 |
|---|---|
| [공개 S1](evidence/notice-service-vm/integration-20261212/4d92c52c1d8e1466/observed.json) | 같은 웹 세션에서 새 제안 1건 대리 승인. 첫 503부터 회복 검증까지 12.552초. 시작 1회, 중복 0회 |
| [공개 S2](evidence/notice-service-vm/integration-20261212/ad30887d7572c379/verification.json) | 1,770건 성공 및 로그 대조. 20 RPS에서 앱 p95 23.813 → 4.813ms, 신규 세션 313 → 8건 |

12월 12일에는 공개 S1 웹 승인과 별도의 Slack 승인 실험을 진행했다. 현재 공개 S1은 웹과 Slack을 통합했다. 시험용 API의 연결 풀 변경과 측정 기준은 [보고서 부록 C](docs/REPORT.md#부록-c-12월-12일-공개-시험에서-확인한-장애-대응과-성장-대응)에 정리했습니다. 아래 이전 회차와 구분해 읽어 주세요.

```powershell
python -B -X utf8 scripts/verify_s2_festival.py evidence/notice-service-vm/integration-20261212/ad30887d7572c379
```

## 기본 VM 상시 감시와 무인 복구

VM의 감시기가 로컬 API와 DB를 확인하고, 허용된 종료 상태에만 한 번 시작을 시도합니다. 정비·반복 장애·원인 불명 상태에서는 운영자에게 확인을 요청합니다. 공개 S1의 수동 승인 시험과 별도입니다.

정상 종료 한 건을 사전 허용한 두 번째 시험에서 중단 확인 후 **9.662초에 감지**, **18.734초에 회복 확인**을 마쳤습니다. 감시기 시작 1회, 보조 타이머 시작 0회입니다. 첫 시험에서는 타임아웃으로 보류해 타이머가 시작했습니다.

```powershell
python -B -X utf8 scripts/notice_guardian_ops.py status
python -B -X utf8 scripts/notice_guardian_ops.py alerts
```

별도 [Slack 통합 시험](evidence/notice-service-vm/guardian-slack/notice-slack-f896ca1789cc/README.md)에서는 격리 DB의 중단 확인 후 16.717초에 조회·복제 회복을 확인했습니다. Slack 채널에서 같은 사건의 감지, 시작 요청, 명령 성공, 회복 알림 4건을 대조했습니다.

[휴대폰 승인과 실제 시험 DB 복구](evidence/notice-service-vm/guardian-slack-approval/notice-approve-22c56cebc44e/README.md)에서 Slack 승인 수신부터 회복 확인까지 **30.233초**가 걸렸습니다. 감지부터는 승인 대기를 포함해 **57.288초**였습니다. 시험 DB 시작 1회, 보조 타이머 개입 0회입니다.

[Slack 본인 승인과 버튼 시험](docs/SLACK_APPROVAL.md) · [알림함·Slack 연결과 점검 절차](docs/NOTICE_GUARDIAN.md) · [실험 근거](evidence/notice-service-vm/unattended/README.md)

## S1 · DB 장애를 감지하고 승인 후 복구하기

앱은 응답하지만(`live` 200) DB 준비 상태와 공지 목록에서 각각 세 번 연속 503이 관측되면 감시기가 DB 상태를 확인합니다. PostgreSQL 컨테이너의 종료를 확인해야 시작을 제안합니다. LangGraph는 승인 대기 지점을 저장하고, 실행기는 SQLite의 승인 이력과 실제 DB 상태를 다시 확인합니다.

| 시험 | 확인한 결과 |
| --- | --- |
| [12월 10일 공개 승인 복구](evidence/notice-service-vm/latest-s1-timeline/20261210T113553117757Z/verification.json) | 첫 503부터 연속 정상 응답과 상세 조회 확인까지 **15.540초**. DB 시작 **1회**, 중복 재개로 추가된 시작 **0회** |
| [12월 4일 기본 VM](evidence/notice-service-vm/s1-langgraph/20261204T062902849772Z/summary.json) | 승인 대기 중 프로세스를 종료한 뒤 새 프로세스에서 같은 제안을 재개했습니다. 첫 503부터 준비 상태와 목록이 각각 세 번 연속 200이 될 때까지 **28.063초** |

두 회차는 환경과 측정 종료 조건이 달라 복구 속도를 직접 비교하지 않습니다. [S1 타임라인과 제안 누락 원인](scenarios/S1-outage.md) · [승인 복구와 보조 타이머 대조](evidence/submission/captures/20261211/s1-approval.png)

## S2 · 공지 조회 요청이 10배 늘었을 때

12월 12일에는 가상 관람객 한 명이 5초에 한 번씩 목록을 조회하도록 요청 시각을 나눴습니다. **10명은 초당 2건, 100명은 초당 20건**에 해당합니다. 같은 시험 DB와 축제 공지 6건을 유지하고 PostgreSQL 연결 풀 크기를 0에서 4로 바꿨습니다.

| 100명 구간 · 각 15초 | 연결 풀 끔 | 최대 4개 | 변화 |
| --- | ---: | ---: | ---: |
| 실제 요청률 | 19.999건/초 | 20.000건/초 | 목표 20건/초 |
| HTTP 200 | 300/300 | 300/300 | 성공률 100% 유지 |
| VM 앱 처리시간 p95 | 32.383 ms | 5.625 ms | **82.63% 단축** |
| 신규 DB 세션 | 313개 | 8개 | **305개 감소** |

풀 적용 후에는 20건/초 구간 요청의 95%가 5.625 ms 이내에 처리됐습니다. 측정기는 시험 VM 내부에서 요청을 보냈고, 앱 처리시간은 서버 로그에서 확인했습니다. 전체 1,770건이 성공했고 요청 ID도 모두 일치했습니다. 풀 적용 후에만 추가한 초당 40건 구간은 600/600건이 성공했습니다. 최대 처리량은 확인하지 않았습니다.

[12월 12일 측정 데이터](evidence/notice-service-vm/s2-festival/61e2e48181259bc1/measurement.json) · [검산 결과](evidence/notice-service-vm/s2-festival/61e2e48181259bc1/verification.json) · [조건·비용·포스트모템](scenarios/S2-growth.md)

### 별도 실험 · 같은 목록을 반복해서 읽을 때

목록 캐시를 2초로 설정하자 같은 3,600건을 처리하는 동안 목록 SQL 실행이 **3,600회에서 90회로 감소**했습니다. 캐시 적중률은 **97.50%**였습니다. API 기본값은 캐시 끔입니다. 공개 S2 버튼은 연결 풀의 효과를 비교하며, 캐시 실험은 따로 수행했습니다. 실제 요금 절감액은 측정하지 않았습니다.

![목록 캐시 적용 전후 요청 수와 DB 조회 비교](evidence/notice-service-vm/s2-cache/20261212T080545773588Z/comparison.png)

[캐시 측정 데이터](evidence/notice-service-vm/s2-cache/20261212T080545773588Z/measurement.json) · [검산 결과](evidence/notice-service-vm/s2-cache/20261212T080545773588Z/verification.json) · [12월 2일 기본 VM 연결 풀 비교 그래프](docs/assets/s2-connection-pool.png) · [12월 11일 40건/초 별도 시험](evidence/notice-service-vm/s2-public-extended/20261211T074626078352Z/public-evidence.json)

## 관람객이 실제로 기다린 시간

12월 12일 공개 사이트에서 Chrome으로 첫 목록 → 상세 → 목록 복귀를 각 5회 측정했습니다. 전송 압축과 목록 변경 확인을 적용한 뒤 **첫 목록이 보이기까지 걸린 시간의 중앙값은 2.682초에서 1.097초로 줄었습니다.**

| 동작 | 변경 전 화면 표시 | 개선 후 화면 표시 | 개선 후 최신 API 응답 |
| --- | ---: | ---: | ---: |
| 첫 목록 | 2.682초 | 1.097초 | 1.029초 |
| 상세 열기 | 1.298초 | 0.006초 | 1.135초 |
| 목록 복귀 | 2.394초 | 0.006초 | 1.027초 |

상세와 복귀의 **0.006초는 미리보기 시간**입니다. 같은 탭에서 15초 이내에 받은 정상 목록을 먼저 보여 주고, 매번 서버에 최신 내용을 확인합니다. 최종 15건 모두 기본 Solid Cloud 경로에서 HTTP 200을 받았습니다. [미리보기 없이 조회](https://dku-festival-review-2026.vercel.app/festival?observe=1) · [측정 방법과 한계](evidence/notice-service-vm/public-latency/20261212/README.md) · [브라우저 표본](evidence/notice-service-vm/public-latency/20261212/measurement.json)

## 가용성과 데이터 복구

| 시험 범위 | 관측 결과 |
| --- | --- |
| [기본 DB 정지 중 공개 조회](evidence/notice-service-vm/operational-db-read-failover/20261211T125233987140Z/verification.json) | 대기 DB에서 목록·상세 **4/4건 HTTP 200**. 공지 6건 일치, 원본 복구 후 복제 재개 |
| [외부 중계 중단](evidence/notice-service-vm/public-read-fallback/20261211T123610922981Z/verification.json) | 같은 공개 주소에서 저장본으로 목록·상세 조회 성공 |
| [API VM 한 대 중단](docs/NOTICE_FAILOVER.md) | 전환 중 503 두 건. 중단 요청부터 연속 정상 확인까지 **6.112초**. A가 꺼진 동안 B가 **101/101건** 처리 |
| [격리 DB 자동 승격](docs/NOTICE_AUTO_FAILOVER.md) | Patroni가 대기 DB를 승격하고 기존 주 DB가 대기 노드로 재합류. 운영 환경에서는 조회만 전환 |
| [VPN·SSH 경로의 30분 가용성](evidence/notice-service-vm/read-availability/20261203T090202354533Z/summary.json) | 목록·상세 각각 **360/360건** 성공으로 경로별 목표 99.0% 충족. 공개 사이트의 월간 가용성은 미측정 |
| [격리 로컬 백업 복원](evidence/notice-local/rpo-rto/20261203T073259991766Z/measurement.json) | 백업 기준부터 모의 장애까지 약 **0.951초**, 장애 선언부터 복원 검증까지 **6.820초**. 백업 이후 공지 1건은 미복원 |

## 실행과 재현

제출본의 압축을 푼 상위 폴더에서 PowerShell을 열고 학번을 실제 숫자로 바꾸세요. 대괄호까지 실제 폴더 이름이므로 아래 한 줄로 이동합니다. 이미 프로젝트 루트라면 생략하세요.

```powershell
Set-Location -LiteralPath '.\[학번]'
```

### 저장된 결과 검산

프로젝트 루트에서 Python으로 실행합니다. 아래 명령은 저장된 표본을 읽으며, VPN 연결이나 새 부하 시험이 필요 없습니다.

```powershell
# 12월 13일 공개 회차 → 이전 자동 전환 회차 → 초기 전후 비교
python -B -X utf8 scripts/verify_s2_festival.py evidence/notice-service-vm/public-review-20261213
python -B -X utf8 scripts/verify_s2_festival.py evidence/notice-service-vm/s2-festival-auto/57f911c03c5d4ae7
python -B -X utf8 scripts/verify_s2_festival.py evidence/notice-service-vm/s2-festival/61e2e48181259bc1
python -B -X utf8 scripts/verify_s2_cache.py evidence/notice-service-vm/s2-cache/20261212T080545773588Z
```

### 로컬 화면 미리보기

Python과 Node.js가 설치된 환경에서 다음 명령을 실행한 뒤 [로컬 체험 홈](http://127.0.0.1:18766/)을 엽니다. 예시 공지와 저장된 기록으로 화면을 확인할 수 있습니다. 종료하려면 `Ctrl+C`를 누릅니다.

```powershell
$reviewBundle = python -B -X utf8 scripts/build_review_site.py
node scripts/preview_review_site.cjs $reviewBundle 18766
```

실제 API와 PostgreSQL은 [로컬 Docker Compose 실행 안내](docs/RUNBOOK.md#로컬-공지-api-v020)를 따릅니다. Solid Cloud VM에 직접 접속할 때는 학교 VPN이 필요합니다.

### 테스트와 CI

12월 13일 제출 후보에서 로컬 Python **156개**와 웹 Node.js **29개**를 통과했습니다. 웹 테스트는 제출 후보에서 새로 빌드한 파일 38개를 사용했습니다. Docker 통합 시험과 실제 VM 실험은 각 증빙의 실행 시점을 기준으로 구분합니다.

Python 가상 환경을 활성화하고 Node.js와 npm이 설치된 상태에서 실행합니다. Node가 대괄호를 패턴으로 처리하지 않도록 테스트 파일은 아래 상대 경로로 지정합니다. 종료 코드와 함께 실행 건수를 확인하세요.

```powershell
python -m pip install -r scripts/requirements-langgraph.txt
npm ci --prefix review-site --ignore-scripts
Push-Location -LiteralPath .\scripts
try {
    python -B -X utf8 -m unittest test_notice_slack test_notice_guardian test_notice_approvals test_notice_recovery_graph test_notice_recovery test_notice_watch test_notice_diagnosis test_notice_s1_live test_notice_growth_demo test_verify_s2_festival test_festival_public test_festival_transfer test_notice_release test_s2_pair test_notice_ha_entry test_festival_notice_write test_notice_review_publish
} finally { Pop-Location }
$env:REVIEW_BUNDLE = python -B -X utf8 scripts/build_review_site.py
node --test "scripts/test_*.cjs"
Remove-Item Env:REVIEW_BUNDLE
```

[12월 13일 결과 요약](docs/SUBMISSION_EVIDENCE.md) · [CI 7회차 기록](evidence/github-actions/20261213-terraform-ci/verification.json)

GitHub Actions는 push와 pull request에서 **Terraform 네 구성**의 형식, 초기화, 유효성, TFLint를 검사합니다. 앱 테스트는 로컬에서 실행하며, GitHub에 푸시해도 클라우드 배포는 실행되지 않습니다. [워크플로](.github/workflows/terraform-ci.yml) · [GitHub Actions 실행 목록](https://github.com/YouNoya/dku-festival-infra/actions/workflows/terraform-ci.yml)

| 목적 | 문서 |
| --- | --- |
| 운영·재현 | [전체 실행 안내](docs/RUNBOOK.md) · [저장된 증빙 진단](docs/RUNBOOK.md#저장된-실험-증빙-진단) · [기본 VM 접속](docs/NOTICE_VM.md) |
| 구축·재생성 | [배포 범위](docs/DEPLOYMENT_SCOPE.md) · [서비스 VM 삭제 후 재생성](docs/RUNBOOK.md#서비스용-terraform-삭제-후-재생성) |
| 설계·비용 | [보고서](docs/REPORT.md) · [월 비용과 사용자당 비용](docs/COST_ESTIMATE.md) · [프로젝트 진행 기록](docs/STATUS.md) |

## 인증정보와 제출 제외

API 키, 비밀번호, SSH 개인키, 실제 `tfvars`·`tfstate`·`tfplan`, `.local/`, `.terraform/`, `.env`, DB 백업 원본은 Git과 제출물에서 제외합니다. [제출용 증빙 기준](docs/SUBMISSION_EVIDENCE.md) · [라이선스·출처](THIRD_PARTY.md) · [AI 활용 기록](ai-log.md)
