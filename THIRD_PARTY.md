# 외부 소프트웨어와 라이선스

2026년 12월 4일 KST 기준 · 과제 안내서 6쪽의 라이선스·출처 항목

이 문서는 공지 API, Solid Cloud 배포, 장애 대응 에이전트와 시험에 사용한 외부 구성요소 **30개**를 기록한다. 같은 항목에 애플리케이션과 공식 컨테이너 이미지를 함께 기술한 경우 한 항목으로 셌다. **고정**은 소스나 lock 파일의 명시, **실측**은 프로젝트 실행 기록, **이번 로컬 조회**는 문서 작성 시 로컬에서 실행한 버전 명령, **태그**는 이미지·CDN 참조의 식별값을 뜻한다.

제출 범위는 프로젝트 소스·설정·의존성 선언, 보고서와 마스킹한 증빙을 기준으로 삼았다. 표의 **목록·출처 고지**는 이 문서와 의존성 선언을 제출물에 포함하는 조치다. 코드에서 설치 경로나 패키지 버전을 참조하는 구성요소의 바이너리·wheel·이미지·가상환경과 Provider 캐시는 제출 ZIP에서 제외한다. 이번 검토에서 확인한 제출 후보에는 해당 구성요소의 벤더링 소스나 바이너리 사본이 없다. [제출 제외 기준](README.md#인증정보와-제출-제외)

## 애플리케이션과 장애 대응

| 구성요소 | 역할 | 버전 또는 태그 | 버전 확인 근거 | 라이선스 | 공식 출처 | 제출 조치 |
|---|---|---|---|---|---|---|
| FastAPI | 공지 HTTP API | 0.135.3 · 고정 | [API 의존성](notice-api/requirements.txt) | MIT | [PyPI 0.135.3](https://pypi.org/project/fastapi/0.135.3/) | 목록·출처 고지 |
| Uvicorn | ASGI 서버 | 0.41.0 · 고정 | [API 의존성](notice-api/requirements.txt), [Dockerfile](notice-api/Dockerfile) | BSD-3-Clause | [PyPI 0.41.0](https://pypi.org/project/uvicorn/0.41.0/) | 목록·출처 고지 |
| Psycopg | PostgreSQL DB 드라이버 | 3.3.3 · 고정 | [API 의존성](notice-api/requirements.txt) | LGPL-3.0-only | [PyPI 3.3.3](https://pypi.org/project/psycopg/3.3.3/) · [해당 버전 LICENSE](https://raw.githubusercontent.com/psycopg/psycopg/3.3.3/LICENSE.txt) | 목록·출처 고지. wheel·이미지 미동봉 |
| psycopg-binary | DB 드라이버의 바이너리 확장 | 3.3.3 · CPython용 `binary` extra 고정 | [API 의존성](notice-api/requirements.txt), [PyPI 3.3.3](https://pypi.org/project/psycopg/3.3.3/)의 extra 메타데이터 | LGPL-3.0-only, wheel 내부 번들은 별도 고지 | [PyPI 3.3.3](https://pypi.org/project/psycopg-binary/3.3.3/) | 목록·출처 고지. wheel·이미지 미동봉 |
| psycopg-pool | PostgreSQL 연결 풀 | 3.3.0 · 고정 | [API 의존성](notice-api/requirements.txt) | LGPL v3 · 해당 wheel의 `LICENSE.txt` | [PyPI 3.3.0](https://pypi.org/project/psycopg-pool/3.3.0/) · [LICENSE가 든 공식 wheel](https://files.pythonhosted.org/packages/e7/c3/26b8a0908a9db249de3b4169692e1c7c19048a9bc41a4d3209cee7dbb758/psycopg_pool-3.3.0-py3-none-any.whl) | 목록·출처 고지. wheel·이미지 미동봉 |
| Pydantic | 요청 검증·응답 모델 | API 컨테이너의 정확한 설치 버전 미확인 | [앱의 직접 import](notice-api/app.py), [PyPI 0.135.3](https://pypi.org/project/fastapi/0.135.3/) 배포 메타데이터의 `pydantic>=2.9.0` | MIT | [공식 LICENSE](https://raw.githubusercontent.com/pydantic/pydantic/main/LICENSE) | 목록·출처 고지 |
| LangGraph | 승인 대기·재개 흐름 | 1.2.25 · 고정·실측 | [그래프 의존성](scripts/requirements-langgraph.txt), [로컬 그래프 검증](evidence/submission/masked/notice-local/langgraph-recovery/20261203T115034828061Z/verification.json) | MIT | [PyPI 1.2.25](https://pypi.org/project/langgraph/1.2.25/) | 목록·출처 고지 |
| langgraph-checkpoint | 그래프 상태와 직렬화 | 4.3.2 · 로컬 실측 | [로컬 그래프 검증](evidence/submission/masked/notice-local/langgraph-recovery/20261203T115034828061Z/verification.json), [복구 그래프 코드](scripts/notice_recovery_graph.py) | MIT | [PyPI 4.3.2](https://pypi.org/project/langgraph-checkpoint/4.3.2/) | 목록·출처 고지 |
| langgraph-checkpoint-sqlite | SQLite 체크포인트 어댑터 | 3.1.3 · 고정·실측 | [그래프 의존성](scripts/requirements-langgraph.txt), [로컬 그래프 검증](evidence/submission/masked/notice-local/langgraph-recovery/20261203T115034828061Z/verification.json) | MIT | [PyPI 3.1.3](https://pypi.org/project/langgraph-checkpoint-sqlite/3.1.3/) | 목록·출처 고지 |
| LangSmith Python SDK | 복구 CLI에서 트레이싱 비활성화 | 0.16.6 · 고정·실측 | [그래프 의존성](scripts/requirements-langgraph.txt), [로컬 그래프 검증](evidence/submission/masked/notice-local/langgraph-recovery/20261203T115034828061Z/verification.json) | MIT | [PyPI 0.16.6](https://pypi.org/project/langsmith/0.16.6/) | 목록·출처 고지 |
| SQLite | 승인·실행·그래프 상태 저장 | 3.42.0 · 이번 로컬 기본 CPython 조회 | `sqlite3.sqlite_version`과 [승인 저장소 코드](scripts/notice_approvals.py) | 코어 소스 퍼블릭 도메인 | [SQLite 저작권 정책](https://www.sqlite.org/copyright.html) · [3.42.0 릴리스](https://www.sqlite.org/releaselog/3_42_0.html) | 목록·출처 고지. SQLite 바이너리 미동봉 |
| Swagger UI | FastAPI `/docs`의 브라우저 UI | `swagger-ui-dist@5` · CDN의 정확한 패치 버전 미확인 | [FastAPI 0.135.3 기본 URL](https://raw.githubusercontent.com/fastapi/fastapi/0.135.3/fastapi/openapi/docs.py), [Swagger UI 검증 기록](docs/STATUS.md#solid-cloud-원격-배포와-검증) | Apache-2.0 | [Swagger UI LICENSE](https://raw.githubusercontent.com/swagger-api/swagger-ui/main/LICENSE) | 목록·출처 고지. JS·CSS 사본 미동봉 |

## 컨테이너와 서버 환경

| 구성요소 | 역할 | 버전 또는 태그 | 버전 확인 근거 | 라이선스 | 공식 출처 | 제출 조치 |
|---|---|---|---|---|---|---|
| CPython과 `python` 공식 이미지 | 로컬 복구 CLI와 API 이미지의 Python 런타임 | 로컬 3.12.0 · 이번 로컬 조회. `python:3.13-slim-bookworm` · 태그, 패치·다이제스트 미확인 | `python -B` 조회, [API Dockerfile](notice-api/Dockerfile) | CPython은 PSF License v2 및 동봉 고지. Docker 패키징 소스 MIT. Debian 패키지별 라이선스 별도 | [3.12.0 LICENSE](https://raw.githubusercontent.com/python/cpython/v3.12.0/LICENSE) · [3.13 라이선스](https://docs.python.org/3.13/license.html) · [공식 이미지 태그](https://hub.docker.com/v2/repositories/library/python/tags/3.13-slim-bookworm) · [패키징 LICENSE](https://raw.githubusercontent.com/docker-library/python/master/LICENSE) · [Debian](https://www.debian.org/legal/licenses/) | 목록·출처 고지. 런타임·이미지 미동봉 |
| PostgreSQL과 `postgres` 공식 이미지 | 서비스 DB, 백업·복원 도구 | 17.11 · 서버 실측 및 `postgres:17.11` 태그. 이미지 다이제스트 미확인 | [Compose 설정](compose.yaml), [DB 복원 증빙](evidence/submission/masked/notice-service-vm/backup-restore/20261202T135847309980Z/verification.json) | PostgreSQL License. Docker 패키징 소스 MIT. 이미지 내부 패키지별 라이선스 별도 | [17.11 릴리스](https://www.postgresql.org/docs/17/release-17-11.html) · [17.11 저작권 원문](https://raw.githubusercontent.com/postgres/postgres/REL_17_11/COPYRIGHT) · [공식 이미지 태그](https://hub.docker.com/v2/repositories/library/postgres/tags/17.11) · [패키징 LICENSE](https://raw.githubusercontent.com/docker-library/postgres/master/LICENSE) | 목록·출처 고지. DB 이미지·덤프 미동봉 |
| Docker Engine (Moby) | 컨테이너 실행 | 29.10.1 · 기본 VM 및 로컬 실행 기록 | [배포 기록](docs/STATUS.md#solid-cloud-원격-배포와-검증) | Apache-2.0 | [docker-v29.10.1 LICENSE](https://raw.githubusercontent.com/moby/moby/docker-v29.10.1/LICENSE) | 목록·출처 고지. 엔진 바이너리 미동봉 |
| Docker CLI | 빌드·컨테이너 명령 호출 | 29.10.1 · 이번 로컬 조회 | `docker --version`, [부트스트랩](deploy/bootstrap-notice-vm.sh)의 `docker-ce-cli` | Apache-2.0 | [v29.10.1 LICENSE](https://raw.githubusercontent.com/docker/cli/v29.10.1/LICENSE) | 목록·출처 고지. CLI 바이너리 미동봉 |
| Docker Compose | 서비스 빌드·배포·시험 구성 실행 | v5.8.1 · 배포 기록 및 이번 로컬 조회 | [배포 기록](docs/STATUS.md#solid-cloud-원격-배포와-검증), `docker compose version` | Apache-2.0 | [v5.8.1 LICENSE](https://raw.githubusercontent.com/docker/compose/v5.8.1/LICENSE) | 목록·출처 고지. 플러그인 미동봉 |
| Docker Buildx | 컨테이너 빌드용 플러그인 | 설치 버전 미확인 | [부트스트랩](deploy/bootstrap-notice-vm.sh)의 `docker-buildx-plugin` | Apache-2.0 · 상류 라이선스 | [공식 LICENSE](https://raw.githubusercontent.com/docker/buildx/master/LICENSE) | 목록·출처 고지. 플러그인 미동봉 |
| containerd | Docker Engine 하위 컨테이너 런타임 | 설치 버전 미확인 | [부트스트랩](deploy/bootstrap-notice-vm.sh)의 `containerd.io` | Apache-2.0 · 상류 라이선스 | [공식 LICENSE](https://raw.githubusercontent.com/containerd/containerd/main/LICENSE) | 목록·출처 고지. 런타임 바이너리 미동봉 |
| Docker Desktop | Windows 로컬 컨테이너 실행 환경 | Desktop 앱 버전 미확인 | [로컬 실행 절차](README.md#로컬-공지-api-v020), [로컬 시험 기록](docs/STATUS.md#로컬-postgresql-rporto-측정) | Docker Desktop 별도 구독 약관 | [Docker Desktop 공식 약관 안내](https://docs.docker.com/subscription-billing/desktop-license/) | 사용 환경에 기재. 설치 프로그램 미동봉 |
| HAProxy | 시험 게이트웨이의 API 부하분산·헬스체크 | Ubuntu 24.04 패키지 · 설치 버전 미확인 | [설치 코드](scripts/notice_failover.py), [장애 전환 기록](docs/NOTICE_FAILOVER.md) | 주 프로그램 GPL-2.0-or-later, 공개 헤더 LGPL v2.1 | [상류 LICENSE](https://raw.githubusercontent.com/haproxy/haproxy/master/LICENSE) · [Ubuntu 패키지](https://packages.ubuntu.com/noble/net/haproxy) | 목록·출처 고지. HAProxy 바이너리 미동봉 |
| Ubuntu | Solid Cloud VM 게스트 OS | 24.04 LTS · 배포 기록. 템플릿 이미지 빌드 미확인 | [배포 기록](docs/NOTICE_VM.md), [VM 선택 코드](scripts/notice_cloud.py) | 구성 패키지별 라이선스 및 Canonical 정책 | [Canonical IPRights 정책](https://canonical.com/legal/intellectual-property-policy) | 사용 환경에 기재. OS 이미지 미동봉 |
| cloud-init | VM 초기화·SSH 공개키 배치 | 설치 버전 미확인 | [초기화 템플릿](terraform/notice-service/cloud-init.yaml.tftpl), [배포 검증 코드](scripts/deploy_notice_vm.py) | 상류 GPLv3 또는 Apache-2.0 이중 라이선스 안내 | [공식 LICENSE](https://raw.githubusercontent.com/canonical/cloud-init/main/LICENSE) | 목록·출처 고지. 패키지 미동봉 |

## 인프라·연결 및 검사 도구

| 구성요소 | 역할 | 버전 또는 태그 | 버전 확인 근거 | 라이선스 | 공식 출처 | 제출 조치 |
|---|---|---|---|---|---|---|
| Terraform CLI | 인프라 배포·삭제·정적 검사 | v1.16.2 · 검사 기록 | [실행 버전 원본](evidence/terraform-static-analysis/20261204T102550386337Z/verification.json) | Business Source License 1.1 (BUSL-1.1, 소스 공개형) | [v1.16.2 LICENSE](https://raw.githubusercontent.com/hashicorp/terraform/v1.16.2/LICENSE) | 목록·출처 고지. 실행 파일 미동봉 |
| Apache CloudStack Terraform Provider (`cloudstack/cloudstack`) | Solid Cloud 자원 생성·삭제 | 0.5.0 · lock 파일로 고정 | [서비스 lock](terraform/notice-service/.terraform.lock.hcl), [이중화 lock](terraform/notice-failover/.terraform.lock.hcl) | Apache-2.0 | [v0.5.0 LICENSE](https://raw.githubusercontent.com/cloudstack/terraform-provider-cloudstack/v0.5.0/LICENSE) | 목록·출처 고지. Provider 캐시 미동봉 |
| TFLint | Terraform 정적 분석 | 0.66.0 · 검사 기록 | [실행 버전 원본](evidence/terraform-static-analysis/20261204T102550386337Z/verification.json) | MPL-2.0 | [v0.66.0 LICENSE](https://raw.githubusercontent.com/terraform-linters/tflint/v0.66.0/LICENSE) | 목록·출처 고지. 실행 파일 미동봉 |
| TFLint Terraform Language Ruleset | Terraform 언어 `recommended` 규칙 | 0.17.0 · TFLint 내장 버전 기록 | [검사 원본](evidence/terraform-static-analysis/20261204T102550386337Z/verification.json), [검사 설정](terraform/notice-service/.tflint.hcl) | MPL-2.0 | [v0.17.0 LICENSE](https://raw.githubusercontent.com/terraform-linters/tflint-ruleset-terraform/v0.17.0/LICENSE) | 목록·출처 고지. 규칙집 바이너리 미동봉 |
| OpenSSH | VM 접속·포트 포워딩 | Windows 9.5p2 · 이번 로컬 조회. Ubuntu 패키지 버전 미확인 | `ssh -V`, [배포 코드](scripts/deploy_notice_vm.py) | BSD 계열 등 구성요소별 고지 | [Microsoft Win32-OpenSSH](https://github.com/PowerShell/Win32-OpenSSH) · [포팅 소스 LICENCE](https://raw.githubusercontent.com/PowerShell/openssh-portable/latestw_all/LICENCE) | 목록·출처 고지. SSH 실행 파일·키 미동봉 |
| curl | 패키지 저장소 키 다운로드·조회 측정 | Windows 8.22.0 · 이번 로컬 조회. Ubuntu 패키지 버전 미확인 | `curl.exe --version`, [부트스트랩](deploy/bootstrap-notice-vm.sh), [조회 측정 코드](scripts/measure_notice_availability.py) | curl 라이선스 (COPYING) | [8.22.0 COPYING](https://raw.githubusercontent.com/curl/curl/curl-8_22_0/COPYING) | 목록·출처 고지. 실행 파일 미동봉 |
| OpenSSL | DB 초기 설정의 난수 생성 | Ubuntu 설치 버전 미확인 | [기동 스크립트](deploy/start-notice-vm.sh), [부트스트랩](deploy/bootstrap-notice-vm.sh) | Apache-2.0 · 상류 3.0 계열의 라이선스 | [OpenSSL 3.0 LICENSE](https://raw.githubusercontent.com/openssl/openssl/openssl-3.0/LICENSE.txt) | 목록·출처 고지. 실행 파일·라이브러리 미동봉 |
| cloudflared | 시험 VM에서 Vercel 관람객 조회를 받는 임시 HTTPS 연결 | 2026.12.0 · Linux amd64 공식 체크섬 확인 | [설치 코드](scripts/host_notice_s1.py) · [공식 릴리스](https://github.com/cloudflare/cloudflared/releases/tag/2026.12.0) | Apache-2.0 | [버전별 LICENSE](https://raw.githubusercontent.com/cloudflare/cloudflared/2026.12.0/LICENSE) | 목록·출처 고지. 실행 파일 미동봉 |

## 버전이 남은 범위

- Pydantic은 FastAPI의 의존성으로 설치되지만 프로젝트 코드가 직접 가져와 표에 포함했다. 로컬 Docker 엔진에 연결할 수 없어 기존 API 이미지 안의 정확한 설치 버전은 대조하지 못했다. Python 공식 이미지의 패치·다이제스트, PostgreSQL 이미지 다이제스트와 Swagger UI CDN 패치 버전도 기록에서 확인되지 않았다.
- HAProxy, Docker Buildx, containerd, Docker Desktop, cloud-init, Ubuntu 쪽 OpenSSH·curl·OpenSSL은 정확한 설치 버전이 기록에 없다. Windows의 OpenSSH·curl 버전과 기본 CPython의 SQLite 버전은 이번 로컬 관측에만 적용한다. Ubuntu OS의 기본 셸·패키지 관리자·서비스 매니저 등은 게스트 환경의 일부로 사용한다.
- ABI에 따라 달라질 수 있는 psycopg-binary wheel 내부의 libpq 등과 이미지·가상환경의 하위 패키지 일체는 현재 소스 ZIP에 들어가지 않는다. 이미지나 wheel을 제출 범위에 추가하면 해당 다이제스트 또는 배포 파일의 라이선스와 동봉 고지를 기준으로 다시 확인한다. 특히 Docker 공식 이미지 패키징의 라이선스와 이미지 내부의 Debian·런타임 패키지 라이선스를 각각 확인한다.

## 최종 ZIP 고지와 배포 범위 변경 시 조치

1. 현재 소스 중심 ZIP에는 `THIRD_PARTY.md`, 의존성 선언과 Terraform lock 파일을 포함한다. `.local/`, `.terraform/`, 실제 상태·입력 파일, 백업 데이터와 함께 외부 실행 파일, wheel·가상환경 사본, 컨테이너·OS 이미지 아카이브는 목록에서 제외하는지 ZIP 생성 시 확인한다.
2. 외부 소스나 바이너리를 추가로 배포하는 경우 MIT·BSD·PostgreSQL 라이선스의 저작권 표시와 라이선스·면책을 해당 배포물에 유지한다. Apache-2.0에는 라이선스 사본과 해당 고지를 포함하고, 원본에 NOTICE가 있으면 적용되는 내용을 전달하며 수정 파일에는 변경을 표시한다. TFLint 등 MPL-2.0 대상의 실행 파일을 동봉할 경우 해당 범위의 소스와 입수 방법에 관한 조건을 확인한다. Terraform CLI 사본을 동봉할 경우 해당 버전의 BUSL 고지 조건을 적용한다. [Apache-2.0 제4조](https://www.apache.org/licenses/LICENSE-2.0) · [MPL-2.0 제3조](https://www.mozilla.org/en-US/MPL/2.0/) · [Terraform v1.16.2 LICENSE](https://raw.githubusercontent.com/hashicorp/terraform/v1.16.2/LICENSE) · [PostgreSQL 17.11 저작권](https://raw.githubusercontent.com/postgres/postgres/REL_17_11/COPYRIGHT)
3. HAProxy 실행 파일을 동봉할 경우 GPL의 라이선스와 해당 소스 제공 방법을 확인한다. Psycopg 계열이 포함된 이미지 등을 동봉할 경우 LGPL v3의 라이브러리 고지와 라이선스, 해당 소스 제공 및 결합물의 교체·재연결 조건을 검토한다. `THIRD_PARTY.md`는 현재 소스 ZIP의 출처 문서이며 외부 소프트웨어 원본을 동봉하는 경우에는 해당 배포물에 필요한 고지도 함께 넣는다. [GPL v2 제3조](https://spdx.org/licenses/GPL-2.0-or-later.html) · [LGPL v3 제4조](https://spdx.org/licenses/LGPL-3.0-only.html)
