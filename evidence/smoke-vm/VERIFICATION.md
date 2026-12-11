# 단일 Ubuntu VM 생성·접속·정리 검증

## 결과

요청한 시험 범위를 실제 Solid Cloud에서 완료했다.

| 검사 | 실제 확인 결과 |
|---|---|
| 로컬 API 인증 | 암호화된 로컬 키를 사용한 자원 목록 조회 성공 |
| Terraform init | cloudstack/cloudstack 0.5.0 설치, lock 파일 생성 |
| terraform fmt -check | 통과 |
| terraform validate | 통과 |
| 생성 plan | cloudstack_instance.pilot 한 개 생성, 변경·삭제 없음 |
| apply | 자원 한 개 생성 성공. Provider 표시 생성 소요 시간 25초 |
| 실제 VM | Running, Ubuntu_24.04, 1 vCPU, 메모리 2048MiB, ROOT 볼륨 20GiB |
| SSH | VPN 경로로 공개키 인증 성공 |
| VM 내부 확인 | Ubuntu 24.04, ubuntu 사용자, 예상 hostname과 cloud-init 표식 일치 |
| 정리 plan | 정확히 이 시험 VM 한 개만 삭제, expunge=true |
| 정리 apply | 자원 한 개 삭제 성공. Provider 표시 삭제 소요 시간 16초 |
| 최종 Terraform state | 관리 자원 0개 |
| 최종 CloudStack 조회 | VM 0개, 볼륨 0개. 시험 VM의 Destroyed 레코드 및 소유 ROOT 볼륨도 없음 |
| 기존 네트워크 | Shared Network 유지 |
| 키 원문 검사 | 당시 로컬 파일 28개에서 사용 중인 API/Secret Key의 원문 일치 0건 |

실제 IP와 자원 ID는 이 문서에 넣지 않았다. VM·볼륨 개수는 시험 전후 모두 0개였다.
25초와 16초는 이번 단일 실행에서 Provider가 표시한 시간이며 일반적인 성능 보장이 아니다.

## 증거 파일

- plan-review.json: 생성 plan의 자원 범위 검사
- creation.json: 실제 VM 상태·사양
- ssh-verification.json: SSH 및 OS/초기화 표식 확인
- destroy-plan-review.json: 삭제 대상의 소유권·범위 검사
- cleanup-verification.json: state와 실제 API의 정리 결과 대조
- credential-check.json: 현재 키의 원문 일치 검사 범위·결과

키 원문 일치 검사는 범용 시크릿 스캐너가 아니다. .local/, .terraform/, tfstate, 실제 tfvars, tfplan, 개인키는 제출물에서 제외해야 한다.

## 확인한 경계

이번 결과는 이 계정·시점·Ubuntu 이미지·Small 사양·Shared Network 조합의 생성/SSH/삭제 경로를 입증한다.
다른 네트워크의 권한, 로드 밸런싱, 백업·복구, 부하, SLO, 정적 분석과 운영 에이전트는 후속 단계다.
