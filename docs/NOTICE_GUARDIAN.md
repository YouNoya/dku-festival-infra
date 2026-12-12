# 기본 VM 상시 감시와 제한된 PostgreSQL 시작

[기본 서비스](NOTICE_VM.md)의 systemd 서비스 `notice-guardian.service`가 VM 내부에서만 동작한다. 감시와 실행은 PC의 전원·VPN에 의존하지 않는다. 운영자 확인용 SSH에는 학교 VPN이 필요하다. Vercel의 공개 S1 버튼은 별도 시험 환경을 제어한다.

## 현재 상태 확인

프로젝트 루트의 PowerShell에서 실행한다. PC에는 기존 서비스용 Terraform 상태, 등록된 SSH 키와 호스트 정보가 필요하다.

```powershell
python -B -X utf8 scripts/notice_guardian_ops.py status
python -B -X utf8 scripts/notice_guardian_ops.py alerts
python -B -X utf8 scripts/notice_guardian_ops.py alerts --json
```

- `active=active`와 `boot=enabled`는 현재 실행과 부팅 시 자동 시작 설정을 뜻한다. `observed`는 마지막 관측 시각, `trusted_at`은 정상 기준을 확보한 시각이다. 둘 다 UTC로 표시된다. 시각이 오래됐으면 정상으로 간주하지 않는다.
- `sample`은 VM 로컬 HTTP 응답이다. `streaming`은 주 DB에서 기대한 복제 연결 한 개가 스트리밍 중임을 뜻한다. 대기 DB가 최신 쓰기를 전부 반영했다는 보장은 없다.
- VM의 `/var/lib/notice-guardian/guard.sqlite3`에 장애·보류 사유·명령 결과·회복을 기록한다. PC 조회는 최근 30건이다. 사건 ID는 같은 장애를 묶는다. 기존 PC의 복구 제안 ID와는 용도가 다르다.
- 이 서비스는 외부 수신 포트를 열지 않는다. VM이 중단되면 감시와 발송도 멈춘다. Vercel 경로, VM 자체 장애와 알림 채널 가용성을 감시하려면 별도 외부 관측이 필요하다.

## 정책

평시 15초마다 live, ready, 목록을 동시에 읽는다. 이상 후 1초 간격으로 재확인하되 이전 요청이 끝나야 다음 묶음을 시작한다. 응답 제한은 4초다. 오래 지속되는 장애는 90초 후 2초 간격으로 확인한다.

1. 이상이 세 번 지속되면 사건 한 건을 생성한다. 각 경로의 세 표본이 5초 이내이며 최신 응답이 3초 이내이고, live 200과 ready·목록 503이 모두 연속으로 확인돼야 시작 후보가 된다. 시간 초과는 503으로 계산하지 않는다.
2. 정상 표본에서 주 DB의 쓰기 가능 여부와 복제 상태를 확인한다. 45초 이내의 기준과 같은 API 및 DB 컨테이너이고, 지정된 데이터 볼륨과 정상 API가 유지되며 DB가 그 사이 종료돼야 한다. 여유 공간은 1 GiB와 전체의 10% 중 큰 값보다 많아야 한다.
3. 평소에는 예기치 않은 종료 코드 1·2만 검토한다. 종료 직전 Docker 이벤트에서 종료 근거가 없거나 운영자 중지·강제 종료·메모리 부족 정황이 있으면 보류한다. 최근 DB 로그의 심각한 오류·손상·디스크 오류 징후도 확인한다. 이 규칙으로 모든 장애 원인을 식별할 수는 없다. 정상 종료, 미확인 상태, 점검 중, 반복 장애도 보류한다.
4. 기존 승인 실행기와 같은 VM 잠금 아래 상태와 HTTP 응답을 재확인한다. SQLite에 종료 건과 사건을 선점한 뒤 같은 컨테이너만 시작한다. 같은 종료 건당 한 번만 시도한다. 자동 시작은 직전 시작 시도에서 한 시간이 지나야 한다. 반복 장애의 별도 Slack 승인 시작도 한 시간에 최대 한 건이다. 명령 결과가 불확실해도 재발행하지 않는다. 보류된 사건은 자동으로 승인되지 않는다.
5. 세 경로가 세 번 연속 200이고 컨테이너가 정상이며 검증 공지 상세가 일치하고 복제 연결이 돌아와야 회복으로 기록한다. 회복이 지연되면 확인 필요 알림을 남기고 관측을 이어간다. 감시기 자체가 재시작되면 기존 장애는 새로 시작하지 않는다. 재시작 후에는 검증 공지의 목록·상세 비교 기준을 다시 수집한다.

자동화 범위는 같은 DB 컨테이너의 시작으로 한정한다. API 재배포, 대기 DB 승격, 복원, 볼륨 삭제와 임의 명령 실행 기능은 없다. 역할 판단은 장애 직전 정보에 의존하므로 수동 승격과 유지보수 전에 반드시 자동 시작을 일시 정지한다.

## 운영자 확인과 승인

[Slack 승인 사용법과 실측 범위](SLACK_APPROVAL.md)를 참고한다. 승인 카드가 없거나 만료된 경우 아래 수동 점검 절차를 따른다.

1. **운영자 확인 필요** 알림의 사건 ID, UTC 시각, 보류 사유를 확인한다. `alerts --json`의 같은 사건에 있는 HTTP 상태·요청 ID와 DB 상태를 검토한다. 감시 장애나 연결 문제는 DB 장애로 단정하지 않는다.
2. 점검, 반복 장애, 메모리·디스크 문제, 복제 역할 불일치가 의심되면 원인을 먼저 조사한다. 특히 다른 DB가 이미 주 역할을 맡았다면 기존 DB를 시작하지 않는다.
3. 동일 컨테이너 재시작이 적절한 경우 VPN에서 `python -B -X utf8 scripts/watch_notice.py`로 현재 장애를 다시 확인한다. 별도 PowerShell에서 `python -B -X utf8 scripts/notice_approvals.py list`와 `show <제안ID>`로 새 근거를 확인한다. [기존 LangGraph 승인 절차](RUNBOOK.md#solid-cloud-s1-langgraph-연결과-실측)를 따른다. 기존 제안의 대상과 감지 시각이 현재 장애에 부합하는지 확인하며, 실험을 만드는 명령은 실행하지 않는다.
4. 운영자가 승인하지 않으면 보류한다. 사람의 판단이 필요한 새 명령은 따로 검토하고 승인 범위를 확대하지 않는다. 운영자 표시 이름은 본인 인증을 대신하지 않는다. PC 운영 계정과 SSH 접근 권한을 제한한다.

기본 VM 정비 전에는 아래 첫 명령으로 자동 시작을 정지한다. 관측은 계속된다. 정비 종료 후 역할과 상태를 확인한 뒤 두 번째 명령으로 정책을 다시 켠다. 이전 사건을 소급 실행하지 않는다.

```powershell
python -B -X utf8 scripts/notice_guardian_ops.py pause
python -B -X utf8 scripts/notice_guardian_ops.py enable
```

## 선택 사항 · Slack 개인 알림

[Slack 공식 Incoming Webhooks 설정 안내](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/)에 따라 본인 전용 비공개 채널에 웹훅을 만든 뒤 대화형 PowerShell에서 설정한다. 이 작업은 연결 확인 메시지 발송을 예약한다. 웹훅 주소는 채팅, 명령 인수, Git에 넣지 않는다. VM에 루트 전용 파일로 저장되므로 이 파일도 백업·제출에서 제외한다.

```powershell
python -B -X utf8 scripts/notice_guardian_ops.py set-slack
# 숨김 입력란에만 웹훅 URL을 입력
python -B -X utf8 scripts/notice_guardian_ops.py alerts
```

- 설정 이후 발생한 알림만 전송한다. `local`은 VM 보관만, `queued`는 전송 대기, `sent`는 Slack의 정상 응답, `failed`는 최대 5회 시도 후 실패를 뜻한다. 수신 여부는 해당 채널에서도 확인한다. 재시도 중 중복 수신이 가능하다.
- 한국 시각, 사건 ID 앞 8자리, 상태 이름과 단계별 HTTP 응답·DB 상태·보류 사유를 요약한다. 회복 시에는 감지 이벤트부터 회복 확인까지 걸린 시간을 표시한다. 공지 본문과 운영 인증정보는 제외한다. 일반 알림은 제어 기능이 없다. 반복 장애의 별도 승인 카드만 등록한 사용자에게 허용한다. 연결 해제는 `python -B -X utf8 scripts/notice_guardian_ops.py remove-slack`이다. 필요하면 Slack에서도 웹훅을 폐기한다.

## 격리 DB와 Slack 통합 시험

학교 VPN과 SSH, 최신 감시기 설치, 비공개 웹훅 설정 및 기본 서비스 정상 상태가 필요하다. 다음 명령은 실제 알림을 보낸다. 기본 서비스 VM에서 별도 Compose 프로젝트의 시험 DB만 한 번 중단한다. 공개 S1 버튼과 운영용 승인 DB는 사용하지 않는다.

```powershell
python -B -u -X utf8 scripts/verify_guardian_slack.py --isolated
```

같은 이미지로 API·DB·복제본을 구성한다. 기존 공지와 분리된 시험 공지를 등록하고 VM 측 60초 보조 타이머를 확인한다. 중단 후 감시기가 실제 HTTP와 컨테이너 상태를 확인하고 같은 DB를 시작한다. 임시 감시 기록은 별도 SQLite에 두고 결과는 `evidence/notice-service-vm/guardian-slack/<회차>/verification.json`에 보관한다. 기본 서비스의 `alerts`에는 격리 시험 이력이 나오지 않는다. SSH가 끊겨도 VM에서 시험이 계속되므로 같은 명령을 곧바로 반복하지 않는다.

`webhook_verified`는 웹훅 성공과 복구 검증 결과다. 채널에서 사건 번호와 4단계를 따로 대조한다. [12월 12일 시험과 수신 확인](../evidence/notice-service-vm/guardian-slack/notice-slack-f896ca1789cc/README.md)

기본 서비스의 최근 1시간 이내 자동 시작 시도는 새 장애에도 재시도를 차단한다. 반복 종료 때 원인 확인 없이 재기동하는 일을 막기 위한 운영 정책이다. 같은 종료에 대한 중복 차단은 별개이며 1시간이 지나도 기존 사건을 자동으로 재실행하지 않는다.

## 설치와 검증

[감시기](../scripts/notice_guardian.py) · [서비스 정의](../deploy/notice-guardian.service) · [운영 CLI](../scripts/notice_guardian_ops.py) · [회귀 시험](../scripts/test_notice_guardian.py)

```powershell
python -B -X utf8 -m unittest discover -s scripts -p test_notice_guardian.py -v
```

기본 VM에는 설치를 완료했다. 재구축 시 준비된 기본 VM의 서비스·복제·검증 공지를 확인한 뒤 `python -B -X utf8 scripts/notice_guardian_ops.py install`로 설치한다. 루트 권한으로 실행되므로 승인한 소스만 설치한다. 이 명령은 감시기를 재시작한다. 서비스 부팅 설정은 Docker 컨테이너 자체의 자동 시작을 보장하지 않는다.

> **실제 DB를 중단하는 시험**은 별도 승인과 점검 시간 확보 후에만 `python -B -X utf8 scripts/verify_notice_guardian.py`로 수행한다. 실행 전 정상 시각과 컨테이너, 버전, 복제, 데이터, 디스크 및 보조 타이머를 확인한다. 기본 VM의 관리자 등록이 일시적으로 실패할 수 있다. 보조 타이머는 SSH와 독립적으로 60초 후 같은 DB가 멈춰 있을 때만 시작한다. 시험은 해당 컨테이너와 종료 시각에 한해 코드 0을 허용한다. 중단 후 문제가 발생하면 타이머와 상태부터 확인하고 반복 중단하지 않는다.

[두 회차 결과와 측정 한계](../evidence/notice-service-vm/unattended/README.md)
