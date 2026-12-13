# 월간 운영비와 사용자당 비용

## 12월 13일 결제 확인과 평가 기간

개인 지출로 확인된 금액은 **Vercel Pro US$20**이다. 12월 13일 계정에서 Pro 활성 상태와 미납액 $0, 다음 청구 예상액 $20을 확인했다. 다음 청구 예상액은 이번 결제 총액에 더하지 않았다. 같은 결제 주기 안의 12월 24일까지 별도 상품을 추가하지 않고 평가를 진행한다. 초과 사용료와 이후 갱신은 별도다. [Pro 요금](https://vercel.com/docs/plans/pro-plan) · [지출 관리](https://vercel.com/docs/spend-management)

학생용 Solid Cloud는 교육 할당량에서 운영 중이며 개인 결제 내역은 보고되지 않았다. 별도의 청구서를 확인하지 못해 총비용을 $0으로 확정하지 않았다. 가정한 100명으로 확인된 결제액만 나누면 1인당 $0.20이다. 아래의 $32·$44·$92는 유료 클라우드로 옮기는 가정이며 각각 Vercel 비용을 이미 포함한다.

## 12월 11일 기준 이전 비용 추정

**2026년 12월 11일 KST 기준.** 실제로 확인한 Solid Cloud 자원은 실행 중인 Small VM 6대와 할당된 루트 디스크 120 GiB다. Solid Cloud와 Vercel의 실제 월 청구액 및 실제 월간 활성 사용자 수는 확인하지 못했다. AWS Lightsail 서울 리전에 옮기고 Vercel Pro를 사용한다는 유료 운영 예시에서 **기본 서비스는 월 $32, 읽기 대기를 포함한 최소 운영 구성은 월 $44, 시험 환경까지 모두 유지하면 월 $92**다. 월간 활성 사용자 100명 가정에서는 각각 **$0.32, $0.44, $0.92/명**이다.

## 실제로 확인한 자원

12월 11일 22:22 KST 읽기 전용 조사에서 실행 중인 VM 6대, 장착된 루트 볼륨 6개, 별도 데이터 볼륨 0개를 확인했다. Small VM 한 대에는 1 vCPU, 메모리 2 GiB, 루트 디스크 20 GiB가 할당됐다. 루트 디스크 120 GiB는 할당 용량이다. 30일 내내 같은 수량을 운용하면 대당 720 VM·시간이며, 실제 월간 가동 시간은 확인하지 못했다. [자원 조사 원본](../evidence/deployment-scope/20261211T132211772634Z/read-only-inventory.json)

| 구성 | Solid Cloud VM | 루트 디스크 할당 | 30일 연속 운용 가정 |
|---|---:|---:|---:|
| 기본 공지 서비스 | 1대 | 20 GiB | 720 VM·시간 |
| 공개 읽기 대기 포함 최소 운영 | 2대 | 40 GiB | 1,440 VM·시간 |
| 시험 환경을 포함한 현재 프로젝트 전체 | 6대 | 120 GiB | 4,320 VM·시간 |

최소 운영 구성의 2대는 기본 공지 서비스 VM과 기존 격리 시험 VM 중 읽기 전용 API·대기 PostgreSQL을 함께 실행하는 1대다. 6대에는 기본 서비스 1대, API 장애 전환 시험 3대, 별도 접속·DB 전환 시험 2대가 포함된다. 읽기 대기로 재사용한 VM은 6대에 이미 포함돼 있다. [운영 읽기 우회 증빙](../evidence/notice-service-vm/operational-db-read-failover/20261211T125233987140Z/verification.json) · [보고서의 배치별 자원](REPORT.md#10-비용상용화-검토와-회고)

대학 공개 자료는 교육용 VM 제공과 쿼터 내 자원 할당을 안내한다. 학생 계정의 VM·디스크·전송 단가와 청구 내역은 확인할 수 없어 Solid Cloud 실청구 월 비용은 **미확인**이다. 이후 12월 11일 Vercel Hobby와 당시 납부액 $0.00을 확인했다. [확인 범위](REPORT.md#10-비용상용화-검토와-회고) [단국대학교 Solid Cloud 2.0](https://cms.dankook.ac.kr/web/swcup/solid-cloud-2.0) · [SOLID Cloud 이용 안내](https://sites.google.com/boanlab.com/lab/solid-cloud)

## 공개 요금 기반 월간 예산

AWS 예시로 서울 리전(`ap-northeast-2`)에서 Linux/Unix와 공인 IPv4를 제공하는 Lightsail **Small-2GB** 번들을 VM 한 대당 월 **$12**로 잡았다. 공개 사양은 2 vCPU, 메모리 2 GB, SSD 60 GB, 월 전송 허용량 3 TB다. AWS 공개 사양의 단위를 그대로 표기했으며, 실제 Solid Cloud 자원과 사양이 다르다. SSD는 번들에 포함된다. 표는 한 청구월 내내 리소스를 유지해 적용되는 월 정가를 사용했다. Lightsail은 월 상한까지 시간제로 과금하며 정지한 인스턴스에도 요금이 붙는다. [AWS Lightsail 요금](https://aws.amazon.com/lightsail/pricing/) · [서울 리전 지원](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-regions-and-availability-zones-in-amazon-lightsail.html) · [시간 과금 및 전송량 안내](https://aws.amazon.com/lightsail/faq/#billing-and-account-management)

| 구성 | Lightsail 월 비용 | Hobby 조건 충족 시 월 합계 | Hobby 시 1인당 월 비용 | Pro 예시 월 합계 | Pro 시 1인당 월 비용 |
|---|---:|---:|---:|---:|---:|
| 기본 공지 서비스 | $12 | $12 | $0.12 | $32 | $0.32 |
| 공개 읽기 대기 포함 최소 운영 | $24 | $24 | $0.24 | $44 | $0.44 |
| 시험 환경을 포함한 6대 | $72 | $72 | $0.72 | $92 | $0.92 |

- **Hobby** 월 기본료는 $0이다. 약관상 개인 또는 비상업적 사용과 무료 사용량 한도 충족을 가정했다. Blob 한도는 저장량 월 1 GB, 단순 작업 10,000건, 고급 작업 2,000건, 전송량 10 GB다. Blob 한도를 넘으면 이용이 제한될 수 있다. 공지 동기화 타이머는 약 1분마다 원본을 검사하며 이전에 게시한 내용과 달라졌을 때 Blob에 전송한다. [Vercel Hobby](https://vercel.com/docs/plans/hobby) · [Vercel 이용 약관](https://vercel.com/legal/terms) · [Blob 요금](https://vercel.com/docs/vercel-blob/usage-and-pricing#pricing) · [동기화 타이머](../deploy/notice-review-sync.timer) · [게시 조건](../scripts/notice_review_publish.py)
- **Pro** 배포 권한이 있는 팀 좌석 1개와 월 $20 사용 크레딧을 포함한 기본료 $20를 Vercel 배포 한 곳에 적용했다. Blob과 함수 등 적용 대상 사용량이 포함 크레딧과 할당량 안에 든다고 가정했다. 초과 사용량과 추가 유료 좌석은 별도 과금된다. [Vercel Pro 요금](https://vercel.com/docs/plans/pro-plan#pro-plan-pricing) · [Vercel Blob 요금](https://vercel.com/docs/vercel-blob/usage-and-pricing)
- **산식.** 월 비용은 VM 대수 × $12 + Vercel 기본료다. 포함된 디스크에는 별도 요금을 더하지 않았다. 세금, 전송량 초과, 추가 디스크, 스냅샷·외부 백업, 별도 도메인·관리형 서비스·유료 모니터링, 운영 인건비는 표에서 제외했다. 무료 체험과 할인은 적용하지 않았다. [AWS Lightsail 요금](https://aws.amazon.com/lightsail/pricing/) · [Vercel Pro 요금](https://vercel.com/docs/plans/pro-plan)
- **HTTPS 중계.** 현재 스크립트가 사용하는 localhost.run의 무료 임시 중계를 기준으로 추가 기본료를 $0으로 놓았다. 임시 중계 주소는 바뀔 수 있고 무료 대역폭은 공유된다. 고정 중계 주소가 필요해 Custom Domain 요금제를 별도로 선택하면 공개 단가 월 $9 상당(연간 청구)을 위 기본료에 따로 더하는 가정이 된다. [현재 SSH 중계 코드](../scripts/notice_festival_relay.py) · [무료 중계 조건](https://localhost.run/docs/free-tier) · [고정 주소 단가](https://localhost.run/docs/custom-domains)
- **사용자 분모.** 보고서의 구성원 100명 가정에 맞춰 그달에 100명 모두 접속했다고 두었다. 사용자당 월 비용은 월 합계 ÷ 100명이다. 접속 인원 수를 실제로 확인하면 월 합계를 그달 활성 사용자 수로 나눈다. [서비스 규모 가정](REPORT.md)

## 변경에 따른 비용

- 운영 읽기 우회는 기존 시험 VM을 재사용해 프로젝트 전체에 VM·디스크를 추가로 할당하지 않았다. 별도 유료 운영 구성에서 기본 VM 1대에 읽기 대기 VM 1대를 더하면 이 예시의 기본료는 월 $12, 100명 기준으로 월 $0.12/명 증가한다. 공개 읽기 우회와 시험 VM 유지에 드는 비용을 판단할 때 2대 운영 구성과 6대 전체 구성을 비교할 수 있다. [운영 읽기 우회 증빙](../evidence/notice-service-vm/operational-db-read-failover/20261211T125233987140Z/verification.json)
- S2의 PostgreSQL 연결 풀은 기존 VM에 적용했고 추가 할당은 VM **0대**, 디스크 **0 GiB**였다. 같은 번들을 유지하면 위 계산의 VM 기본료 증분은 $0이다. 청구액 절감은 측정하지 않았다. [S2 배포 검증](../evidence/notice-service-vm/s2-growth/deployment.json) · [S2 변경 기록](../scenarios/S2-growth.md#변경-내용과-비용)

## 12월 12일 S2 성장 비용 분석

단국대학교 재학생에게 제공된 Solid Cloud 교육용 할당량 안에서 **학생 개인 부담은 0원**이다. 학교가 부담하는 금액은 확인하지 못했다. 이번 비교에서 Terraform 변경과 VM·디스크 추가 할당은 없었다. 연결 풀은 DB 연결 작업을 줄였지만 같은 공지를 보내는 HTTP 요청 수와 본문 크기는 그대로다.

| 30일 중 하루 2시간의 목록 조회 | 월 요청 수 | 응답 본문 합계 | 유료 이전 시 월 예산 |
|---|---:|---:|---:|
| 매일 2 RPS | 432,000건 | 2.55 GB | $44 |
| 축제 3일만 20 RPS, 나머지 2 RPS | 820,800건 | 4.85 GB | $44 |
| 매일 20 RPS | 4,320,000건 | 25.54 GB | $64 |

가정한 월 요청 수는 7,200초 × (평시 일수 × 2 + 혼잡 일수 × 20)이다. 보고서 10절의 읽기 대기 포함 VM 2대와 Vercel Pro 기본료 합계 $44에 [Flat Rate CDN](https://vercel.com/docs/pricing/flat-rate-cdn)을 적용했다. 목록 한 건을 CDN 요청 한 건으로 보고, 월 100만 건을 넘는 수요가 이어지면 다음 주기 1,000만 건 구간에 월 $20를 더한다. 다른 트래픽과 별도 과금은 제외했다. VM 내부 시험에는 이 CDN을 거치지 않았다.

실습 공지 6건의 목록 응답 본문 5,911바이트를 십진 GB로 환산했다. [격리 VM 실측](../evidence/notice-service-vm/s2-festival/61e2e48181259bc1/measurement.json) 외에 월 가동 시간과 이용 일수는 예산 가정이다. 100 MAU 고정 시 월 $0.44/명에서 $0.64/명까지 달라진다. MAU는 가상 관람객과 별도로 둔 가정이다. 축제 3일이면 100만 요청까지 179,200건이 남는다. 정적 파일·상세 조회·같은 팀의 다른 요청이 이를 소진할 수 있다. 매일 2시간씩 20 RPS가 지속되면 용량 단계가 올라 월 예산이 $20(45.5%) 증가한다. 함수·Blob 등은 포함 한도 이내로 가정했다. 일시적인 피크만으로 이 금액이 부과되지는 않는다. [Vercel Pro 요금](https://vercel.com/docs/plans/pro-plan) · [CDN 단계와 적용 시점](https://vercel.com/docs/pricing/flat-rate-cdn)

**운영 판단.** 월 80만 요청에 도달하면 남은 행사 일정과 할당량을 확인하는 기준을 제안한다. 우천 안내처럼 즉시 반영할 공지는 최신성을 우선하고, 같은 목록을 불필요하게 다시 요청하는 횟수부터 줄인다. 비용 경보와 요청 최적화는 후속 과제다.

## S2 목록 캐시 적용 범위

두 조건에서 각각 3,600건을 모두 처리했다. 캐시를 켜자 목록 SQL은 3,600회에서 90회로 97.50% 줄었다. 적중은 3,510건(97.50%)이었다. 요청 ID 7,200개를 API 로그와 대조했고, PostgreSQL의 pg_stat_statements 집계가 각 구간의 캐시 미적중 또는 우회 횟수와 일치했다.

VM과 디스크를 추가하지 않았다. 응답 크기는 5,911바이트로 같았고 조건별 전송 본문은 21.28 MB였다. DB 조회 작업은 줄었지만 부록 A의 CDN 요청량과 월 예산 가정은 그대로다. 실제 청구액 절감이나 증설을 피할 수 있는 기간은 측정하지 않았다.

[VM 원본](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/measurement.json) · [검산 결과](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/verification.json) · [비교 화면](../evidence/notice-service-vm/s2-cache/20261212T080545773588Z/comparison.png) · [측정 코드](../scripts/measure_s2_cache.py) · [재현 절차](../scenarios/S2-growth.md)
